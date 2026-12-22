// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
// Deployment pattern without SAP LogServ, drawn with aws-archify.
// The SAP AI Log Analyst toolkit configures the Amazon CloudWatch agent on the customer's own SAP hosts (Amazon EC2)
// through AWS Systems Manager. The hosts write to Amazon CloudWatch Logs in an Ingestion account, which is a different
// account from the SAP systems account. The SAP AI Log Analyst in the AIOps account assumes a reader role and queries
// the log groups.
// No SAP managed account, no SAP LogServ forwarder and no CloudWatch Ingestion connector.
import { Diagram, Group, HStack, VStack, ZStack, Node, Arrow, Anchor, Rect, type Figure } from "../src/engine.tsx";
import { Client, AmazonEC2Instance, AmazonEC2Instances, AmazonCloudWatchLogs, AWSSystemsManagerRunCommand } from "../src/icons/resource.js";
import { AmazonSimpleStorageService, AmazonBedrock } from "../src/icons/service.js";

const CONNECT = "#0070C0";  // active connection flow
const STORAGE = "#69AE34";  // storage flow
const OTHER = "#000000";    // deployment and management
const PAD = 16;
const W = 144;              // node cell width
const ROW = 120;            // Ingestion account row height

const blank = (w: number, h: number) => <Rect w={w} h={h} stroke="none" fill="none" />;
const cellOf = (node: Figure, w = W) => <ZStack>{blank(w, 8)}{node}</ZStack>;
// pad keeps every icon centre of the Ingestion account on one line (a caption line is 16 px).
const rowCell = (node?: Figure, pad = 0) => <ZStack>{blank(W, ROW)}{node ? <VStack gap={0}>{node}{blank(8, pad)}</VStack> : blank(8, 8)}</ZStack>;

const TOP = 144;   // drops the Region so the analyst and Amazon CloudWatch Logs icons share one line (measured)

export default (
  <Diagram place="doc" layout="row" gap={32} align="start">
    <Group kind="region" id="regC" label="AIOps Region" pad={PAD}>
      <Group kind="account" id="accC" label="AIOps account" pad={PAD}>
        <VStack gap={72} align="start">
          <HStack gap={24} align="start">
            {blank(W, 8)}
            {cellOf(<Node id="bed" icon={AmazonBedrock} label="Amazon Bedrock" />)}
          </HStack>
          <HStack gap={24} align="start">
            {cellOf(<Node id="lake" icon={AmazonSimpleStorageService} label={"S3 data lake\n(Amazon S3)"} />)}
            {cellOf(<Node id="ana" icon={AmazonEC2Instance} label={"SAP AI Log Analyst\n(Amazon EC2)\nbatch runner (cron)"} />)}
            {blank(40, 8)}
          </HStack>
          <VStack gap={0}><HStack gap={24} align="start">
            {cellOf(<Node id="mcp" icon={AmazonEC2Instance} label={"SAP AI Log Analyst\nMCP server\n(Amazon EC2)"} />)}
            {cellOf(<Node id="cli" icon={Client} label={"MCP client or\nAIOps agent"} />)}
          </HStack>{blank(W, 16)}</VStack>
        </VStack>
      </Group>
    </Group>

    <VStack gap={0} align="start">
      {blank(8, TOP)}
      <Group kind="region" id="regI" label="Region 1" pad={PAD}>
        <HStack gap={40} align="start">
          <Group kind="account" id="accI" label="Ingestion account" pad={PAD}>
            {rowCell(<Node id="cwl" icon={AmazonCloudWatchLogs} label={"Amazon CloudWatch\nLogs\n/sap/ log groups"} />, 16)}
          </Group>
          <Group kind="account" id="accS" label="SAP systems account" pad={PAD}>
            <HStack gap={0} align="start">{blank(8, 8)}<VStack gap={0} align="start">
              <HStack gap={48} align="start">
                {rowCell(<Node id="linux" icon={AmazonEC2Instances} label={"SAP hosts on Linux\n(Amazon EC2)\nCloudWatch agent"} />, 16)}
                {rowCell(<Node id="ssm" icon={AWSSystemsManagerRunCommand} label={"AWS Systems Manager\nRun Command\n(SSM documents)"} />, 16)}
              </HStack>
              <HStack gap={48} align="start">
                {rowCell(<Node id="win" icon={AmazonEC2Instances} label={"Windows hosts\n(Amazon EC2)\nprint, SAP EHS WWI\nCloudWatch agent"} />, 0)}
                {rowCell()}
              </HStack>
            </VStack></HStack>
          </Group>
        </HStack>
      </Group>
    </VStack>

    <Anchor id="ssmTap" below="ssm" />
    <Anchor id="cwlWin" x="cwl" y="cwl" dx={24} dy={16} />

    <Arrow from="ana" to="bed" color={CONNECT}>invoke</Arrow>
    <Arrow from="ana" to="lake" color={STORAGE}>{"write\nresults"}</Arrow>
    <Arrow from="mcp" to="lake" color={STORAGE}>read only</Arrow>
    <Arrow from="cli" to="mcp" color={CONNECT}>MCP</Arrow>
    <Arrow from="ana" to="cwl" fromSide="right" toSide="left" color={CONNECT}>assume role</Arrow>
    <Arrow from="ssm" to="linux" fromSide="left" toSide="right" color={OTHER} labelAt="start">runs documents</Arrow>
    <Arrow from="ssmTap" to="win" fromSide="bottom" toSide="right" color={OTHER}>runs documents</Arrow>
    <Arrow from="linux" to="cwl" fromSide="left" toSide="right" color={CONNECT}>send logs</Arrow>
    <Arrow from="win" to="cwlWin" fromSide="left" toSide="right" color={CONNECT} labelSide="bottom">send logs</Arrow>
  </Diagram>
);
