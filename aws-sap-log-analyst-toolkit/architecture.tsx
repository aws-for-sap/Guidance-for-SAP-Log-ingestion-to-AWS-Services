// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
// SAP AI Log Analyst toolkit architecture (Integration). Drawn to the sap-on-aws-diagrams standard on aws-archify.
// Based on the SAP LogServ forwarder figure (left-to-right data flow, one column per stage).
// Revision 2026-12-21 (accounts): the Region holds a SAP systems account, an Ingestion account and an AIOps account.
// The SAP hosts send logs across accounts to CloudWatch Logs; the analyst assumes a role in the Ingestion account.
// Revision 2026-12-21 (figure fixes): the Bedrock caption sits above its icon so the InvokeModel arrow ends on the
// icon; the Windows PutLogEvents arrow ends on the left edge of the CloudWatch Logs icon; the Windows caption names
// the scheduled tasks.
//
//   Operator --deploy templates--> CloudFormation stacks --SSM documents--> Systems Manager Run Command
//   Operator --send-command--> Run Command --runs documents--> SAP hosts on Linux --PutLogEvents--> CloudWatch Logs --Logs Insights--> SAP AI Log Analyst
//                              Run Command --runs documents--> Windows hosts ----PutLogEvents-----^                                  | InvokeModel
//                                                                                                                                  Amazon Bedrock
import { Diagram, Group, HStack, VStack, ZStack, Node, Arrow, Rect, Anchor, Label, type Figure } from "../src/engine.tsx";
import {
  User, AmazonEC2Instances, AmazonEC2Instance, AWSCloudFormationStack, AWSSystemsManagerRunCommand,
  AmazonCloudWatchLogs,
} from "../src/icons/resource.js";
import { AmazonBedrock } from "../src/icons/service.js";

// SAP arrow colour scheme (SAP on AWS Diagram Repository, Icons and Format slide).
const CONNECT = "#0070C0";  // active connection flow: log delivery, queries, API calls
const OTHER = "#000000";    // deployment and management

const COL = 152;
const GAP = 40;
const ROW = 120;
const UP = 40;       // extra height above the analyst row for the Bedrock icon, so its arrow is a visible run
const ING_TOP = 184;  // drops the Ingestion account so the CloudWatch Logs icon shares the Run Command row (measured)
const OP_DROP = 288 + UP;  // drops the operator to the Run Command row (measured)
const blank = (w: number, h: number) => <Rect w={w} h={h} stroke="none" fill="none" />;
// pad keeps every icon centre on one line: a caption line is 16 px, so a node with fewer lines gets the difference as bottom padding.
const cell = (node?: Figure, w = COL, pad = 0) => <ZStack>{blank(w, ROW)}{node ? <VStack gap={0}>{node}{blank(8, pad)}</VStack> : blank(8, 8)}</ZStack>;

export default (
  <Diagram
   
    layout="row" gap={88} align="start"
  >
    <VStack gap={0}>
      {blank(8, OP_DROP)}
      {cell(<Node id="op" icon={User} label={"Operator\n(AWS CLI)"} />, 96, 32)}
    </VStack>

    <Group kind="aws-cloud" label="AWS Cloud">
      <Group kind="region" label="Region">
        <HStack gap={40} align="start">
          <Group kind="account" label="SAP systems account">
            <HStack gap={GAP} align="start">
              <VStack gap={0}>
                {cell(<Node id="cfn" icon={AWSCloudFormationStack} label={"AWS CloudFormation\nstacks"} />)}
                {blank(8, 24 + UP)}
                {cell(<Node id="ssm" icon={AWSSystemsManagerRunCommand} label={"AWS Systems Manager\nRun Command"} />, COL, 32)}
              </VStack>

              <VStack gap={0}>
                {blank(8, ROW + 24 + UP)}
                {cell(<Node id="linux" icon={AmazonEC2Instances} label={"SAP hosts on Linux\n(Amazon EC2)\nCloudWatch agent"} />, COL, 16)}
                {cell(<Node id="win" icon={AmazonEC2Instances} label={"Windows hosts\n(Amazon EC2)\nprint, SAP EHS WWI\nscheduled tasks\nCloudWatch agent"} />)}
              </VStack>
            </HStack>
          </Group>

          <VStack gap={0} align="start">
            {blank(8, ING_TOP)}
            <Group kind="account" label="Ingestion account">
              {cell(<Node id="cwl" icon={AmazonCloudWatchLogs} label={"Amazon CloudWatch Logs\n/sap/ log groups"} />, 168, 32)}
            </Group>
          </VStack>

          <Group kind="account" label="AIOps account">
            <VStack gap={0}>
              <ZStack>
                {blank(168, ROW + 24 + UP)}
                <VStack gap={8}>
                  <Label>Amazon Bedrock</Label>
                  <Node id="br" icon={AmazonBedrock} />
                  {blank(8, 40)}
                </VStack>
              </ZStack>
              {cell(<Node id="ala" icon={AmazonEC2Instance} label={"SAP AI Log Analyst\n(Amazon EC2)\nai-log-analyst-run-batch\n(cron)"} />, 168, 8)}
            </VStack>
          </Group>
        </HStack>
      </Group>
    </Group>

    <Anchor id="ssmTap" below="ssm" />
    <Anchor id="cwlWin" x="cwl" y="cwl" dx={-24} dy={16} />

    <Arrow from="op" to="cfn" fromSide="top" toSide="left" color={OTHER}>deploy templates</Arrow>
    <Arrow from="op" to="ssm" color={OTHER}>send-command</Arrow>
    <Arrow from="cfn" to="ssm" color={OTHER}>SSM documents</Arrow>
    <Arrow from="ssm" to="linux" color={OTHER} labelAt="start">runs documents</Arrow>
    <Arrow from="ssmTap" to="win" fromSide="bottom" toSide="left" color={OTHER}>runs documents</Arrow>
    <Arrow from="linux" to="cwl" color={CONNECT}>send logs</Arrow>
    <Arrow from="win" to="cwlWin" fromSide="right" toSide="left" color={CONNECT}>send logs</Arrow>
    <Arrow from="ala" to="cwl" color={CONNECT}>assume role</Arrow>
    <Arrow from="ala" to="br" fromSide="top" toSide="bottom" color={CONNECT}>InvokeModel</Arrow>
  </Diagram>
);

