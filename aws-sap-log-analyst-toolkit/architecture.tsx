// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
// SAP AI Log Analyst toolkit architecture (Integration). Drawn to the sap-on-aws-diagrams standard on aws-archify.
// Based on the SAP LogServ forwarder figure (left-to-right data flow, one column per stage).
// Revision 2026-12-21: labels follow the repository figure (deploy templates, send-command, SSM documents,
// runs documents, PutLogEvents, Logs Insights, InvokeModel); Windows arrows labeled; one operator icon;
// EC2 captions name the service; send-command is a management action (OTHER, black).
//
//   Operator --deploy templates--> CloudFormation stacks --SSM documents--> Systems Manager Run Command
//   Operator --send-command--> Run Command --runs documents--> SAP hosts on Linux --PutLogEvents--> CloudWatch Logs --Logs Insights--> SAP AI Log Analyst
//                              Run Command --runs documents--> Windows hosts ----PutLogEvents-----^                                  | InvokeModel
//                                                                                                                                  Amazon Bedrock
import { Diagram, Group, HStack, VStack, ZStack, Node, Arrow, Rect, Anchor, type Figure } from "../src/engine.tsx";
import {
  User, AmazonEC2Instances, AmazonEC2Instance, AWSCloudFormationStack, AWSSystemsManagerRunCommand,
  AmazonCloudWatchLogs,
} from "../src/icons/resource.js";
import { AmazonBedrock } from "../src/icons/service.js";

// SAP arrow colour scheme (SAP on AWS Diagram Repository, Icons and Format slide).
const CONNECT = "#0070C0";  // active connection flow: log delivery, queries, API calls
const OTHER = "#000000";    // deployment and management

const COL = 152;
const GAP = 64;
const ROW = 120;
const OP_DROP = 240;  // drops the operator to the Run Command row (measured)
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
        <HStack gap={GAP} align="start">
          <VStack gap={0}>
            {cell(<Node id="cfn" icon={AWSCloudFormationStack} label={"AWS CloudFormation\nstacks"} />)}
            {blank(8, 24)}
            {cell(<Node id="ssm" icon={AWSSystemsManagerRunCommand} label={"AWS Systems Manager\nRun Command"} />, COL, 32)}
          </VStack>

          <VStack gap={0}>
            {blank(8, ROW + 24)}
            {cell(<Node id="linux" icon={AmazonEC2Instances} label={"SAP hosts on Linux\n(Amazon EC2)\nCloudWatch agent"} />, COL, 16)}
            {cell(<Node id="win" icon={AmazonEC2Instances} label={"Windows hosts\n(Amazon EC2)\nprint, SAP EHS WWI\nCloudWatch agent"} />)}
          </VStack>

          <VStack gap={0}>
            {blank(8, ROW + 24)}
            {cell(<Node id="cwl" icon={AmazonCloudWatchLogs} label={"Amazon CloudWatch Logs\n/sap/ log groups"} />, 168, 32)}
          </VStack>

          <VStack gap={0}>
            <ZStack>{blank(168, ROW + 24)}<Node id="br" icon={AmazonBedrock} label={"Amazon Bedrock"} /></ZStack>
            {cell(<Node id="ala" icon={AmazonEC2Instance} label={"SAP AI Log Analyst\n(Amazon EC2)\nai-log-analyst-run-batch\n(cron)"} />, 168, 8)}
          </VStack>
        </HStack>
      </Group>
    </Group>

    <Anchor id="ssmTap" below="ssm" />
    <Anchor id="cwlIn" below="cwl" />

    <Arrow from="op" to="cfn" fromSide="top" toSide="left" color={OTHER}>deploy templates</Arrow>
    <Arrow from="op" to="ssm" color={OTHER}>send-command</Arrow>
    <Arrow from="cfn" to="ssm" color={OTHER}>SSM documents</Arrow>
    <Arrow from="ssm" to="linux" color={OTHER} labelAt="start">runs documents</Arrow>
    <Arrow from="ssmTap" to="win" fromSide="bottom" toSide="left" color={OTHER}>runs documents</Arrow>
    <Arrow from="linux" to="cwl" color={CONNECT}>PutLogEvents</Arrow>
    <Arrow from="win" to="cwlIn" fromSide="right" toSide="bottom" color={CONNECT}>PutLogEvents</Arrow>
    <Arrow from="cwl" to="ala" color={CONNECT}>Logs Insights</Arrow>
    <Arrow from="ala" to="br" fromSide="top" toSide="bottom" color={CONNECT}>InvokeModel</Arrow>
  </Diagram>
);

