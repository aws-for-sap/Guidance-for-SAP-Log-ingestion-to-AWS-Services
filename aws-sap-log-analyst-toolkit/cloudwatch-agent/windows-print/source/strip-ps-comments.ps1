# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

# Strip comments, indentation and blank lines from a PowerShell script using the
# Windows PowerShell 5.1 TOKENIZER (never regex), for the Windows SSM document
# build. Called by build-windows-template.py; not run on any host.
#
# What it does, in two tokenizer-driven passes:
#   pass 1  every Comment token is removed (full-line, trailing, inline or block),
#           except the kept ones below. The bodies of the allow-listed script
#           here-strings ($printerScriptBody, $spoolScriptBody) are tokenized as
#           scripts of their own and stripped the same way, then re-embedded.
#   pass 2  the result is re-tokenized; on every line that does NOT start inside
#           a multi-line token (a here-string, or any other string spanning lines)
#           leading spaces/tabs are removed, and the line is dropped if empty.
# A newline is never removed except by dropping a whole blank line, so two
# statements are never joined.
#
# Kept comments:
#   # >>> BEGIN X / # <<< END X   verbatim - they let the script be sliced for testing
#   # Region N - text             rewritten to "# Region N" - same reason
#   #requires ...                 verbatim - it is functional
#   comment-based help (.SYNOPSIS etc.)  verbatim - Get-Help would read it
#
# Run:  powershell.exe -NoProfile -ExecutionPolicy Bypass -File source\strip-ps-comments.ps1 `
#           -InPath step.ps1 -OutPath step.stripped.ps1 -ReportPath report.json

param(
    [string]$InPath,
    [string]$OutPath,
    [string]$ReportPath,
    [string]$ScriptHereStringVariables = 'printerScriptBody,spoolScriptBody',
    [string]$ExpectScriptHereStrings = '2'
)

$ErrorActionPreference = 'Stop'

if ($PSVersionTable.PSVersion.Major -ne 5) {
    throw ('Windows PowerShell 5.1 is required (the hosts run 5.1); this is ' + $PSVersionTable.PSVersion)
}
if (-not $InPath -or -not $OutPath -or -not $ReportPath) {
    throw '-InPath, -OutPath and -ReportPath are all required'
}

$allow = @($ScriptHereStringVariables.Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
$expect = [int]$ExpectScriptHereStrings

$markerRe = '^# (>>> BEGIN|<<< END) [A-Z-]+$'
$regionRe = '^(# Region \d+)( - .*)?$'
$requiresRe = '^#requires\b'
$helpRe = '(?m)^\s*(#\s*)?\.(SYNOPSIS|DESCRIPTION|PARAMETER|EXAMPLE|INPUTS|OUTPUTS|NOTES|LINK|COMPONENT|ROLE|FUNCTIONALITY|FORWARDHELPTARGETNAME|FORWARDHELPCATEGORY|REMOTEHELPRUNSPACE|EXTERNALHELP)\b'

$skipKinds = @('NewLine', 'LineContinuation', 'EndOfInput')

function Get-Parsed([string]$Text, [string]$Label) {
    $t = $null; $e = $null
    [void][System.Management.Automation.Language.Parser]::ParseInput($Text, [ref]$t, [ref]$e)
    if (@($e).Count -gt 0) {
        $first = @($e)[0]
        throw ('{0}: {1} parse error(s); first at line {2}: {3}' -f $Label, @($e).Count, $first.Extent.StartLineNumber, $first.Message)
    }
    return , $t
}

# Offsets of every line start in $Text.
function Get-LineStarts([string]$Text) {
    $ls = New-Object System.Collections.Generic.List[int]
    $ls.Add(0)
    for ($i = 0; $i -lt $Text.Length; $i++) { if ($Text[$i] -eq "`n") { $ls.Add($i + 1) } }
    return , $ls
}

function Strip-Script {
    param([string]$Text, [string]$Label, [int]$Depth)

    $scope = [ordered]@{
        scope                     = $Label
        chars_in                  = $Text.Length
        lines_in                  = ($Text.Split("`n")).Count
        comment_tokens            = 0
        comments_removed_fullline = 0
        comments_removed_trailing = 0
        comments_removed_inline   = 0
        comments_removed_block    = 0
        comment_chars_removed     = 0
        kept_comments             = @()
        requires_found            = 0
        help_found                = 0
        script_herestrings_stripped = @()
        herestrings_untouched     = @()
        protected_lines           = 0
        lines_dropped_comment_only = 0
        lines_dropped_blank       = 0
        indent_chars_removed      = 0
        chars_out                 = 0
        lines_out                 = 0
    }
    $children = @()

    $tokens = Get-Parsed $Text $Label

    # ---- pass 1: comments and script here-string bodies, as offset edits ----
    $edits = New-Object System.Collections.Generic.List[object]
    $fullLineCommentLines = @{}
    $scriptHereCount = 0
    for ($k = 0; $k -lt $tokens.Count; $k++) {
        $tk = $tokens[$k]
        $ex = $tk.Extent
        $kind = [string]$tk.Kind

        if ($kind -eq 'HereStringLiteral' -or $kind -eq 'HereStringExpandable') {
            $isScript = $false
            $varName = ''
            if ($Depth -eq 0 -and $kind -eq 'HereStringLiteral' -and $k -ge 2 -and
                [string]$tokens[$k - 1].Kind -eq 'Equals' -and
                $tokens[$k - 2] -is [System.Management.Automation.Language.VariableToken]) {
                $varName = $tokens[$k - 2].Name
                if ($allow -contains $varName) { $isScript = $true }
            }
            if (-not $isScript) {
                $scope.herestrings_untouched += ('{0} at line {1}' -f $kind, $ex.StartLineNumber)
                continue
            }
            $scriptHereCount++
            # extent text is  @'<LF>body<LF>'@  - nothing may follow @' on its line
            if (-not $ex.Text.StartsWith("@'`n")) { throw "$Label line $($ex.StartLineNumber): something follows @' on the opening line of `$$varName" }
            if (-not $ex.Text.EndsWith("`n'@")) { throw "$Label line $($ex.EndLineNumber): the '@ terminator of `$$varName is not at column 0" }
            $bodyStart = $ex.StartOffset + 3
            $bodyLen = ($ex.EndOffset - 3) - $bodyStart
            $body = $Text.Substring($bodyStart, $bodyLen)
            if ($body -cne $tk.Value) { throw "$Label line $($ex.StartLineNumber): here-string body offsets do not reproduce the token value" }
            $child = Strip-Script -Text $body -Label ('herestring:' + $varName) -Depth ($Depth + 1)
            $children += $child.report
            $scope.script_herestrings_stripped += $varName
            $edits.Add(@{ start = $bodyStart; end = $bodyStart + $bodyLen; text = $child.text })
            continue
        }

        if ($kind -ne 'Comment') { continue }
        $scope.comment_tokens++
        $ctext = $ex.Text

        if ($ctext -match $requiresRe) {
            $scope.requires_found++
            $scope.kept_comments += $ctext
            continue
        }
        if ($ctext -match $helpRe) {
            $scope.help_found++
            $scope.kept_comments += $ctext
            continue
        }
        if ($ctext -cmatch $markerRe) {
            $scope.kept_comments += $ctext
            continue
        }
        if ($ctext -cmatch $regionRe) {
            $short = $Matches[1]
            $scope.kept_comments += $short
            if ($short -cne $ctext) {
                $edits.Add(@{ start = $ex.StartOffset; end = $ex.EndOffset; text = $short })
                $scope.comment_chars_removed += ($ctext.Length - $short.Length)
            }
            continue
        }

        # removable comment: classify by what surrounds it
        $ls = -1
        if ($ex.StartOffset -gt 0) { $ls = $Text.LastIndexOf([char]10, $ex.StartOffset - 1) }
        $lineStart = $ls + 1
        $le = $Text.IndexOf([char]10, $ex.EndOffset)
        if ($le -lt 0) { $le = $Text.Length }
        $before = $Text.Substring($lineStart, $ex.StartOffset - $lineStart)
        $after = $Text.Substring($ex.EndOffset, $le - $ex.EndOffset)
        $codeBefore = ($before.Trim(' ', "`t").Length -gt 0)
        $codeAfter = ($after.Trim(' ', "`t").Length -gt 0)
        $multiLine = ($ex.StartLineNumber -ne $ex.EndLineNumber)
        $start = $ex.StartOffset
        $repl = ''
        if ($multiLine) {
            # a block comment spanning lines: its newlines are not NewLine tokens,
            # so replacing it with one space leaves the token stream unchanged
            $scope.comments_removed_block++
            $repl = ' '
            if (-not $codeBefore -and -not $codeAfter) { $repl = '' ; $start = $lineStart }
        } elseif (-not $codeBefore -and -not $codeAfter) {
            $scope.comments_removed_fullline++
            $fullLineCommentLines[$ex.StartLineNumber] = $true
            $start = $lineStart
        } elseif ($codeBefore -and -not $codeAfter) {
            $scope.comments_removed_trailing++
            # drop the whitespace before a trailing comment - unless it is an
            # escaped space, which would turn into a line continuation
            $trimmed = $before.TrimEnd(' ', "`t")
            if ($trimmed.EndsWith('`')) { $trimmed = $before.Substring(0, $trimmed.Length + 1) }
            $start = $lineStart + $trimmed.Length
        } else {
            # inline <# #> with code after it (and possibly before)
            $scope.comments_removed_inline++
            if ($codeBefore -and -not ($before.EndsWith(' ') -or $before.EndsWith("`t")) -and
                -not ($after.StartsWith(' ') -or $after.StartsWith("`t"))) { $repl = ' ' }
        }
        $scope.comment_chars_removed += ($ex.EndOffset - $start) - $repl.Length
        $edits.Add(@{ start = $start; end = $ex.EndOffset; text = $repl })
    }

    if ($Depth -eq 0 -and $scriptHereCount -ne $expect) {
        throw ('{0}: expected {1} script here-strings ({2}), found {3}' -f $Label, $expect, ($allow -join ','), $scriptHereCount)
    }

    $sb = New-Object System.Text.StringBuilder
    $pos = 0
    foreach ($e in @($edits | Sort-Object { $_.start })) {
        if ($e.start -lt $pos) { throw "${Label}: overlapping edits at offset $($e.start)" }
        [void]$sb.Append($Text.Substring($pos, $e.start - $pos))
        [void]$sb.Append($e.text)
        $pos = $e.end
    }
    [void]$sb.Append($Text.Substring($pos))
    $mid = $sb.ToString()

    # ---- pass 2: indentation and blank lines, outside multi-line tokens ----
    $midTokens = Get-Parsed $mid ($Label + ' (after comment removal)')
    $starts = Get-LineStarts $mid
    $protect = New-Object bool[] ($starts.Count)
    foreach ($tk in $midTokens) {
        if ($skipKinds -contains [string]$tk.Kind) { continue }
        $ex = $tk.Extent
        if ($ex.StartLineNumber -eq $ex.EndLineNumber) { continue }
        for ($li = $ex.StartLineNumber; $li -lt $ex.EndLineNumber; $li++) {
            # 0-based line index $li is line number $li + 1; it starts inside the token
            if ($starts[$li] -gt $ex.StartOffset -and $starts[$li] -lt $ex.EndOffset) { $protect[$li] = $true }
        }
    }
    $lines = $mid.Split("`n")
    $hadFinalNl = $mid.EndsWith("`n")
    $lastIdx = $lines.Count - 1
    if ($hadFinalNl) { $lastIdx = $lines.Count - 2 }
    $out = New-Object System.Collections.Generic.List[string]
    $dropped = 0
    for ($li = 0; $li -le $lastIdx; $li++) {
        $line = $lines[$li]
        if ($protect[$li]) { $scope.protected_lines++; $out.Add($line); continue }
        $s = $line.TrimStart(' ', "`t")
        if ($s.Length -eq 0) { $dropped++; continue }
        $scope.indent_chars_removed += ($line.Length - $s.Length)
        $out.Add($s)
    }
    $result = ($out -join "`n")
    if ($hadFinalNl) { $result = $result + "`n" }

    $scope.lines_dropped_comment_only = $fullLineCommentLines.Count
    $scope.lines_dropped_blank = $dropped - $fullLineCommentLines.Count
    $scope.chars_out = $result.Length
    $scope.lines_out = ($result.Split("`n")).Count
    [void](Get-Parsed $result ($Label + ' (output)'))

    $scope.children = $children
    return @{ text = $result; report = $scope }
}

$src = [System.IO.File]::ReadAllText($InPath, (New-Object System.Text.UTF8Encoding $false))
if ($src.Contains("`r")) { throw 'input contains CR characters; expected LF only' }
if ($src.Length -gt 0 -and [int]$src[0] -eq 0xFEFF) { throw 'input starts with a BOM' }

$res = Strip-Script -Text $src -Label 'step' -Depth 0

[System.IO.File]::WriteAllText($OutPath, $res.text, (New-Object System.Text.UTF8Encoding $false))
$report = [ordered]@{
    tokenizer = ('System.Management.Automation.Language.Parser, PowerShell ' + $PSVersionTable.PSVersion)
    input     = [System.IO.Path]::GetFileName($InPath)
    step      = $res.report
}
[System.IO.File]::WriteAllText($ReportPath, ($report | ConvertTo-Json -Depth 8), (New-Object System.Text.UTF8Encoding $false))
Write-Output ('stripped {0} -> {1} chars; report {2}' -f $src.Length, $res.text.Length, $ReportPath)
exit 0
