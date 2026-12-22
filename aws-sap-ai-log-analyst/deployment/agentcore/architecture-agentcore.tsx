// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
// SAP on AWS architecture diagram.
// SAP AI Log Analyst, deployment option B: Amazon Bedrock AgentCore Runtime. Callers on the left, the AIOps account
// in the middle, one Ingestion account (Amazon CloudWatch Logs) in each of two other Regions on the right.
// Names and colors follow the recommended deployment pattern figure.
import { Diagram, Group, HStack, VStack, ZStack, Node, Arrow, Anchor, Raw, Rect, type Figure } from "../src/engine.tsx";
import { Users, Client, AmazonCloudWatchLogs, AmazonEventBridgeScheduler, AmazonSimpleNotificationServiceTopic } from "../src/icons/resource.js";
import { AmazonSimpleStorageService, AmazonBedrock, AmazonBedrockAgentCore } from "../src/icons/service.js";

const CONNECT = "#0070C0";  // active connection flow
const STORAGE = "#69AE34";  // storage flow
const PAD = 16;
const P = 128;              // row pitch: distance between the icon tops of two rows

const blank = (w: number, h: number) => <Rect w={w} h={h} stroke="none" fill="none" />;
const cellOf = (node: Figure, w: number) => <ZStack>{blank(w, 8)}{node}</ZStack>;
// a row slot: the node cell followed by a spacer, so that every row keeps the same pitch
const row = (node: Figure, w: number, used: number) => (
  <VStack gap={0} align="start">{cellOf(node, w)}{blank(8, P - used)}</VStack>
);

const UTOP = 96;   // lifts the callers column to the first row
const RTOP = 232;  // lowers the first Ingestion account so its icon sits level with the assume role exit
const WB = 136;    // runtime column width
const WC = 128;    // target column width

const region = (n: string) => (
  <Group kind="region" id={`reg${n}`} label={`Region ${n}`} pad={PAD}>
    <Group kind="account" id={`acc${n}`} label="Ingestion account" pad={PAD}>
      {cellOf(<Node id={`cwl${n}`} icon={AmazonCloudWatchLogs} label={"Amazon CloudWatch\nLogs"} />, WC)}
    </Group>
  </Group>
);

export default (
  <Diagram place="doc" layout="row" gap={32} align="start">
    <VStack gap={0} align="start">
      {blank(8, UTOP)}
      {row(<Node id="rec" icon={Users} label={"Report\nrecipients"} />, 88, 88)}
      {row(<Node id="ops" icon={Users} label="Operators" />, 88, 72)}
      {row(<Node id="cli" icon={Client} label={"Client or\ncron host"} />, 88, 88)}
    </VStack>

    <Group kind="region" id="regA" label="AIOps Region" pad={PAD}>
      <Group kind="account" id="accA" label="AIOps account" pad={PAD} padLeft={56}>
        <HStack gap={88} align="start">
          <VStack gap={0} align="start">
            {row(<Node id="sns" icon={AmazonSimpleNotificationServiceTopic} label={"Amazon SNS topic\n(optional)"} />, WB, 88)}
            {row(<Node id="s3" icon={AmazonSimpleStorageService} label={"S3 data lake\n(Amazon S3)"} />, WB, 88)}
            {row(<Node id="rt" icon={AmazonBedrockAgentCore} label={"SAP AI Log Analyst\n(Amazon Bedrock\nAgentCore Runtime)"} />, WB, 104)}
            {blank(8, 40)}
            {row(<Node id="sch" icon={AmazonEventBridgeScheduler} label={"Amazon EventBridge\nScheduler"} />, WB, 120)}
          </VStack>
          <VStack gap={0} align="start">
            {blank(8, P)}
            {row(<Node id="bed" icon={AmazonBedrock} label="Amazon Bedrock" />, WC, 72)}
          </VStack>
        </HStack>
      </Group>
    </Group>

    <VStack gap={40} align="start">
      {blank(8, RTOP)}
      {region("1")}
      {region("2")}
    </VStack>

    <Anchor id="j" x="rt" y="rt" dx={-104} />
    <Anchor id="ra" x="rt" y="rt" dx={32} dy={16} />
    <Anchor id="j1" x="rt" y="rt" dx={88} dy={16} />
    <Anchor id="j2" x="rt" y="rt" dx={120} dy={16} />

    <Arrow from="cli" to="rt" labelAt="end" color={CONNECT}>invoke</Arrow>
    <Arrow from="sch" to="j" fromSide="left" toSide="bottom" head="none" color={CONNECT}>invoke</Arrow>
    <Arrow from="ra" to="j1" head="none" color={CONNECT} />
    <Arrow from="j1" to="sns" toSide="right" color={CONNECT}>publish</Arrow>
    <Arrow from="j1" to="j2" head="none" color={CONNECT} />
    <Arrow from="j2" to="bed" toSide="left" labelAt="end" color={CONNECT}>invoke</Arrow>
    <Anchor id="tr" x={592} y="rt" dy={16} />
    <Raw>{`<circle cx="592" cy="392" r="4" fill="#0070C0" />`}</Raw>
    <Arrow from="j2" to="tr" head="none" labelAt="end" color={CONNECT}>assume role</Arrow>
    <Arrow from="tr" to="cwl1" fromSide="right" toSide="left" color={CONNECT} />
    <Arrow from="tr" to="cwl2" fromSide="bottom" toSide="left" color={CONNECT} />
    <Arrow from="sns" to="rec" labelAt="end" color={CONNECT}>email</Arrow>
    <Arrow from="rt" to="s3" fromSide="top" toSide="bottom" head="both" color={STORAGE}>{"config, outputs"}</Arrow>
    <Arrow from="ops" to="s3" labelAt="end" color={STORAGE}>upload</Arrow>
  </Diagram>
);
