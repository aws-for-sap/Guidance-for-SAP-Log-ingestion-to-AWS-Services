# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

# Prove that two PowerShell scripts are behaviourally equivalent at the token
# level: the SOURCE step script of the Windows SSM document and the DEPLOYABLE
# step script the build produced from it. Windows PowerShell 5.1 only.
#
# This is deliberately an independent implementation: it shares no code with
# strip-ps-comments.ps1, so a defect in the stripper cannot also hide here.
#
# Signature of a script = the ordered list of Kind|Text for every token except
# Comment, where
#   - each run of consecutive NewLine tokens collapses to one NL and a leading NL
#     is dropped: removing a blank or comment-only line compares equal, but
#     joining two statements onto one line removes an NL and FAILS, and a ';'
#     replacing a newline FAILS on Kind;
#   - LineContinuation is kept with its text;
#   - an allow-listed script here-string ($printerScriptBody, $spoolScriptBody)
#     is compared as HereStringLiteral|<script:NAME>, and its body gets its own
#     signature, compared separately;
#   - every other token, every other string and here-string included, compares
#     on its full Text.
# Also: 0 parse errors on every script and body on both sides; every {{ P }}
# SSM token sits inside a StringLiteral token on both sides, in the same order;
# and the ordered command names and function names from the AST are equal.
#
# Run:  powershell.exe -NoProfile -ExecutionPolicy Bypass -File source\check-ps-equivalence.ps1 `
#           -SourcePath a.ps1 -DeployablePath b.ps1 [-Label step]

param(
    [string]$SourcePath,
    [string]$DeployablePath,
    [string]$ScriptHereStringVariables = 'printerScriptBody,spoolScriptBody',
    [string]$Label = 'step'
)

$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSVersion.Major -ne 5) { throw 'Windows PowerShell 5.1 is required' }
if (-not $SourcePath -or -not $DeployablePath) { throw '-SourcePath and -DeployablePath are required' }

$scriptVars = @($ScriptHereStringVariables.Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
$script:failures = 0
$script:parseErrors = 0

function Read-Utf8([string]$Path) {
    return [System.IO.File]::ReadAllText($Path, (New-Object System.Text.UTF8Encoding $false))
}

function Parse-Text([string]$Text, [string]$Where) {
    $toks = $null; $errs = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseInput($Text, [ref]$toks, [ref]$errs)
    $n = @($errs).Count
    Write-Host ("  parse  {0,-40} chars={1,-7} tokens={2,-6} errors={3}" -f $Where, $Text.Length, @($toks).Count, $n)
    foreach ($e in @($errs)) { Write-Host ("         line {0}: {1}" -f $e.Extent.StartLineNumber, $e.Message) }
    $script:parseErrors += $n
    return @{ ast = $ast; tokens = $toks }
}

# Returns @{ sig = List[string]; lines = List[int]; bodies = ordered name->text }
function Get-Signature($Tokens, [bool]$TopLevel) {
    $sig = New-Object System.Collections.Generic.List[string]
    $lines = New-Object System.Collections.Generic.List[int]
    $bodies = [ordered]@{}
    $lastWasNl = $true
    $arr = @($Tokens)
    for ($i = 0; $i -lt $arr.Count; $i++) {
        $t = $arr[$i]
        $k = [string]$t.Kind
        if ($k -eq 'Comment') { continue }
        if ($k -eq 'NewLine') {
            if ($lastWasNl) { continue }
            $sig.Add('NL'); $lines.Add($t.Extent.StartLineNumber); $lastWasNl = $true
            continue
        }
        $lastWasNl = $false
        if ($TopLevel -and $k -eq 'HereStringLiteral' -and $i -ge 2 -and
            [string]$arr[$i - 1].Kind -eq 'Equals' -and
            [string]$arr[$i - 2].Kind -eq 'Variable' -and
            ($scriptVars -contains $arr[$i - 2].Name)) {
            $name = $arr[$i - 2].Name
            if ($bodies.Contains($name)) { throw "script here-string `$$name assigned twice" }
            $bodies[$name] = $t.Value
            $sig.Add('HereStringLiteral|<script:' + $name + '>'); $lines.Add($t.Extent.StartLineNumber)
            continue
        }
        $sig.Add($k + '|' + $t.Text); $lines.Add($t.Extent.StartLineNumber)
    }
    return @{ sig = $sig; lines = $lines; bodies = $bodies }
}

function Compare-Signature([string]$Scope, $A, $B) {
    $n = [Math]::Min($A.sig.Count, $B.sig.Count)
    for ($i = 0; $i -lt $n; $i++) {
        if ($A.sig[$i] -cne $B.sig[$i]) {
            Write-Output ("  FAIL   {0}: first difference at significant token {1}" -f $Scope, $i)
            Write-Output ("           source     line {0}: [{1}]" -f $A.lines[$i], $A.sig[$i])
            Write-Output ("           deployable line {0}: [{1}]" -f $B.lines[$i], $B.sig[$i])
            $script:failures++
            return
        }
    }
    if ($A.sig.Count -ne $B.sig.Count) {
        Write-Output ("  FAIL   {0}: significant token counts differ: source {1}, deployable {2}" -f $Scope, $A.sig.Count, $B.sig.Count)
        $script:failures++
        return
    }
    $nl = @($A.sig | Where-Object { $_ -eq 'NL' }).Count
    Write-Output ("  EQUIVALENT  {0}: {1} significant tokens ({2} statement-separating newlines) identical in Kind and Text" -f $Scope, $A.sig.Count, $nl)
}

# every {{ P }} must be inside a StringLiteral token; returns the ordered list
function Get-SsmTokenPlacement([string]$Text, $Tokens, [string]$Where) {
    $out = New-Object System.Collections.Generic.List[string]
    $arr = @($Tokens)
    foreach ($m in [regex]::Matches($Text, '\{\{\s*(\w+)\s*\}\}')) {
        $host_ = $null
        foreach ($t in $arr) {
            if ($t.Extent.StartOffset -le $m.Index -and $t.Extent.EndOffset -ge ($m.Index + $m.Length)) { $host_ = $t; break }
        }
        $kind = 'none'
        if ($host_) { $kind = [string]$host_.Kind }
        if ($kind -ne 'StringLiteral') {
            Write-Host ("  FAIL   {0}: SSM token {1} is inside a {2} token, not a StringLiteral" -f $Where, $m.Value, $kind)
            $script:failures++
        }
        $out.Add($m.Groups[1].Value + '@' + $kind + '|' + $host_.Text)
    }
    return , $out
}

function Get-AstNames($Ast) {
    $cmds = @($Ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.CommandAst] }, $true) |
        ForEach-Object { [string]$_.GetCommandName() })
    $fns = @($Ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true) |
        ForEach-Object { $_.Name })
    return @{ cmds = $cmds; fns = $fns }
}

function Compare-List([string]$Scope, [string]$What, $A, $B) {
    $ja = ($A -join "`n"); $jb = ($B -join "`n")
    if (@($A).Count -eq @($B).Count -and $ja -ceq $jb) {
        Write-Output ("  EQUAL       {0}: {1} ({2}) identical and in order" -f $Scope, $What, @($A).Count)
    } else {
        Write-Output ("  FAIL   {0}: {1} differ (source {2}, deployable {3})" -f $Scope, $What, @($A).Count, @($B).Count)
        $script:failures++
    }
}

$srcText = Read-Utf8 $SourcePath
$depText = Read-Utf8 $DeployablePath
Write-Output ("source     : {0}" -f $SourcePath)
Write-Output ("deployable : {0}" -f $DeployablePath)

$pa = Parse-Text $srcText ($Label + ' (source)')
$pb = Parse-Text $depText ($Label + ' (deployable)')
$sa = Get-Signature $pa.tokens $true
$sb = Get-Signature $pb.tokens $true
Compare-Signature $Label $sa $sb

$ssmA = Get-SsmTokenPlacement $srcText $pa.tokens ($Label + ' (source)')
$ssmB = Get-SsmTokenPlacement $depText $pb.tokens ($Label + ' (deployable)')
Compare-List $Label 'SSM {{ P }} tokens, each inside a StringLiteral' $ssmA $ssmB

$na = Get-AstNames $pa.ast
$nb = Get-AstNames $pb.ast
Compare-List $Label 'command names (CommandAst)' $na.cmds $nb.cmds
Compare-List $Label 'function names (FunctionDefinitionAst)' $na.fns $nb.fns

foreach ($name in $scriptVars) {
    $scope = 'herestring:' + $name
    if (-not $sa.bodies.Contains($name) -or -not $sb.bodies.Contains($name)) {
        Write-Output ("  FAIL   {0}: script here-string missing (source {1}, deployable {2})" -f $scope, $sa.bodies.Contains($name), $sb.bodies.Contains($name))
        $script:failures++
        continue
    }
    $ba = Parse-Text $sa.bodies[$name] ($scope + ' (source)')
    $bb = Parse-Text $sb.bodies[$name] ($scope + ' (deployable)')
    Compare-Signature $scope (Get-Signature $ba.tokens $false) (Get-Signature $bb.tokens $false)
    $xa = Get-AstNames $ba.ast
    $xb = Get-AstNames $bb.ast
    Compare-List $scope 'command names (CommandAst)' $xa.cmds $xb.cmds
    Compare-List $scope 'function names (FunctionDefinitionAst)' $xa.fns $xb.fns
}

Write-Output ''
Write-Output ("parse errors: {0}" -f $script:parseErrors)
if ($script:parseErrors -eq 0 -and $script:failures -eq 0) {
    Write-Output ("RESULT: EQUIVALENT ({0} + {1} script here-string bodies)" -f $Label, $scriptVars.Count)
    exit 0
}
Write-Output ("RESULT: NOT EQUIVALENT - {0} failure(s), {1} parse error(s)" -f $script:failures, $script:parseErrors)
exit 1
