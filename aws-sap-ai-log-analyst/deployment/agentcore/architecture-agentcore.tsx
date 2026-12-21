// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
// SAP on AWS integration diagram (sap-on-aws-diagrams).
// SAP AI Log Analyst, deployment option B: Amazon Bedrock AgentCore Runtime. Callers on the left, the analyst account
// in the middle, the SAP workload account (log groups) on the right (RIGHT-01).
import { Diagram, Group, HStack, VStack, ZStack, Node, Arrow, Anchor, Rect, type Figure } from "../src/engine.tsx";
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

const UTOP = 144;  // lifts the callers column to the first row
const RTOP = 272;  // lowers the workload account so its icon sits level with the assume role exit
const WB = 136;    // runtime column width
const WC = 128;    // target column width

export default (
  <Diagram place="doc" layout="row" gap={8} align="start">
    <VStack gap={0} align="start">
      {blank(8, UTOP)}
      {row(<Node id="rec" icon={Users} label={"Report\nrecipients"} />, 88, 88)}
      {row(<Node id="ops" icon={Users} label="Operators" />, 88, 72)}
      {row(<Node id="cli" icon={Client} label={"Client or\ncron host"} />, 88, 88)}
    </VStack>

    <Group kind="aws-cloud" id="cloud" label="AWS Cloud" pad={PAD}>
      <HStack gap={16} align="start">
        <Group kind="region" id="regA" label="Analyst Region" pad={PAD}>
          <Group kind="account" id="accA" label="Analyst account" pad={PAD} padLeft={56}>
            <HStack gap={88} align="start">
              <VStack gap={0} align="start">
                {row(<Node id="sns" icon={AmazonSimpleNotificationServiceTopic} label={"Amazon SNS topic\n(optional)"} />, WB, 88)}
                {row(<Node id="s3" icon={AmazonSimpleStorageService} label={"Workspace bucket\n(Amazon S3)"} />, WB, 88)}
                {row(<Node id="rt" icon={AmazonBedrockAgentCore} label={"SAP AI Log Analyst\n(Amazon Bedrock\nAgentCore Runtime)"} />, WB, 104)}
                {blank(8, 40)}
                {row(<Node id="sch" icon={AmazonEventBridgeScheduler} label={"Amazon EventBridge\nScheduler"} />, WB, 120)}
              </VStack>
              <VStack gap={0} align="start">
                {blank(8, P)}
                {row(<Node id="bed" icon={AmazonBedrock} label="Amazon Bedrock" />, WC, 72)}
                {blank(8, P + 40)}
                {row(<Node id="cwa" icon={AmazonCloudWatchLogs} label={"Amazon CloudWatch\nLogs"} />, WC, 120)}
              </VStack>
            </HStack>
          </Group>
        </Group>

        <VStack gap={0} align="start">
          {blank(8, RTOP)}
          <Group kind="region" id="regB" label="Workload Region" pad={PAD}>
            <Group kind="account" id="accB" label="SAP workload account" pad={PAD}>
              {cellOf(<Node id="cwb" icon={AmazonCloudWatchLogs} label={"Amazon CloudWatch\nLogs"} />, WC)}
            </Group>
          </Group>
        </VStack>
      </HStack>
    </Group>

    <Anchor id="j" x="rt" y="rt" dx={-104} />
    <Anchor id="ra" x="rt" y="rt" dx={32} dy={16} />
    <Anchor id="j1" x="rt" y="rt" dx={88} dy={16} />
    <Anchor id="j2" x="rt" y="rt" dx={120} dy={16} />
    <Anchor id="j3" x="rt" y="rt" dx={152} dy={16} />

    <Arrow from="cli" to="rt" labelAt="end" color={CONNECT}>invoke</Arrow>
    <Arrow from="sch" to="j" fromSide="left" toSide="bottom" head="none" color={CONNECT}>invoke</Arrow>
    <Arrow from="ra" to="j1" head="none" color={CONNECT} />
    <Arrow from="j1" to="sns" toSide="right" color={CONNECT}>publish</Arrow>
    <Arrow from="j1" to="j2" head="none" color={CONNECT} />
    <Arrow from="j2" to="bed" toSide="left" labelAt="end" color={CONNECT}>invoke</Arrow>
    <Arrow from="j2" to="j3" head="none" color={CONNECT} />
    <Arrow from="j3" to="cwa" toSide="left" labelAt="end" color={CONNECT}>query logs</Arrow>
    <Arrow from="j3" to="cwb" color={CONNECT}>assume role</Arrow>
    <Arrow from="sns" to="rec" labelAt="end" color={CONNECT}>email</Arrow>
    <Arrow from="rt" to="s3" fromSide="top" toSide="bottom" head="both" color={STORAGE}>{"config, outputs"}</Arrow>
    <Arrow from="ops" to="s3" labelAt="end" color={STORAGE}>upload</Arrow>
  </Diagram>
);
