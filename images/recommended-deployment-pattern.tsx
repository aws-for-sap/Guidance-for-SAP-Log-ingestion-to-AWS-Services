// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
// Recommended deployment pattern for SAP log ingestion, drawn with aws-archify.
// Per Region, a Staging account (SAP LogServ Log Forwarder and Destination bucket) and an Ingestion account
// (CloudWatch Ingestion connector). One AIOps account serves all Regions. The SAP managed account is on the right.
import { Diagram, Group, HStack, VStack, ZStack, Node, Arrow, Anchor, Raw, Rect, type Figure } from "../src/engine.tsx";
import { Client, AmazonEC2Instance, AmazonCloudWatchLogs, AmazonSimpleQueueServiceQueue, AWSLambdaLambdaFunction } from "../src/icons/resource.js";
import { AmazonSimpleStorageService, AmazonBedrock } from "../src/icons/service.js";

const CONNECT = "#0070C0";  // active connection flow
const STORAGE = "#69AE34";  // storage flow
const PAD = 16;
const W = 144;              // node cell width

const blank = (w: number, h: number) => <Rect w={w} h={h} stroke="none" fill="none" />;
const cellOf = (node: Figure, w = W) => <ZStack>{blank(w, 8)}{node}</ZStack>;

const accB = (n: string) => (
  <Group kind="account" id={`accB${n}`} label="Ingestion account" pad={PAD}>
    <VStack gap={32}>
      {cellOf(<Node id={`con${n}`} icon={AmazonEC2Instance} label={"CloudWatch Ingestion\nconnector\n(Amazon EC2)"} />)}
      {cellOf(<Node id={`cwl${n}`} icon={AmazonCloudWatchLogs} label={"Amazon CloudWatch\nLogs"} />)}
    </VStack>
  </Group>
);

const accA = (n: string) => (
  <Group kind="account" id={`accA${n}`} label="Staging account" pad={PAD}>
    <VStack gap={32}>
      {cellOf(<Node id={`stg${n}`} icon={AmazonSimpleStorageService} label={"Destination bucket\n(Amazon S3)"} />)}
      <VStack gap={0}>{cellOf(<Node id={`fwd${n}`} icon={AWSLambdaLambdaFunction} label={"SAP LogServ\nLog Forwarder"} />)}{blank(W, 16)}</VStack>
    </VStack>
  </Group>
);

const accS = (n: string) => (
  <Group kind="account" id={`accS${n}`} label="SAP managed account" pad={PAD}>
    <VStack gap={32}>
      {cellOf(<Node id={`s3${n}`} icon={AmazonSimpleStorageService} label={"SAP LogServ\nAmazon S3 bucket"} />)}
      <VStack gap={0}>{cellOf(<Node id={`sqs${n}`} icon={AmazonSimpleQueueServiceQueue} label={"SAP LogServ\nAmazon SQS queue"} />)}{blank(W, 16)}</VStack>
    </VStack>
  </Group>
);

const region = (n: string) => (
  <Group kind="region" id={`reg${n}`} label={`Region ${n}`} pad={PAD}>
    <HStack gap={40} align="start">{accB(n)}{accA(n)}{accS(n)}</HStack>
  </Group>
);

export default (
  <Diagram place="doc" layout="row" gap={32} align="start">
    <Group kind="region" id="regC" label="AIOps Region" pad={PAD}>
      <Group kind="account" id="accC" label="AIOps account" pad={PAD}>
        <VStack gap={168} align="start">
          <HStack gap={24} align="start">
            {blank(W, 8)}
            {cellOf(<Node id="bed" icon={AmazonBedrock} label="Amazon Bedrock" />)}
          </HStack>
          <HStack gap={24} align="start">
            {cellOf(<Node id="lake" icon={AmazonSimpleStorageService} label={"S3 data lake\n(Amazon S3)"} />)}
            {cellOf(<Node id="ana" icon={AmazonEC2Instance} label={"SAP AI Log Analyst\n(Amazon EC2)"} />)}
            {blank(16, 8)}
          </HStack>
          <VStack gap={0}><HStack gap={24} align="start">
            {cellOf(<Node id="mcp" icon={AmazonEC2Instance} label={"SAP AI Log Analyst\nMCP server\n(Amazon EC2)"} />)}
            {cellOf(<Node id="cli" icon={Client} label={"MCP client or\nAIOps agent"} />)}
          </HStack>{blank(W, 16)}</VStack>
        </VStack>
      </Group>
    </Group>

    <VStack gap={40} align="start">
      {region("1")}
      {region("2")}
    </VStack>

    {["1", "2"].map((n) => [
      <Anchor key={`ra${n}`} id={`ra${n}`} x={`fwd${n}`} y={`fwd${n}`} dx={24} dy={-16} />,
      <Anchor key={`pa${n}`} id={`pa${n}`} x={`fwd${n}`} y={`fwd${n}`} dx={32} dy={16} />,
      <Anchor key={`ps${n}`} id={`ps${n}`} x={`sqs${n}`} y={`sqs${n}`} dx={-32} dy={16} />,
      <Anchor key={`rs${n}`} id={`rs${n}`} x={`s3${n}`} y={`s3${n}`} dx={-24} dy={0} />,
    ])}
    <Raw>{`<circle cx="384" cy="360" r="4" fill="#0070C0" />`}</Raw>
    <Arrow from="ana" to="bed" color={CONNECT}>invoke</Arrow>
    <Arrow from="ana" to="lake" color={STORAGE}>{"write\nresults"}</Arrow>
    <Arrow from="mcp" to="lake" color={STORAGE}>read only</Arrow>
    <Arrow from="cli" to="mcp" color={CONNECT}>MCP</Arrow>
    <Arrow from="ana" to="cwl1" color={CONNECT}>assume role</Arrow>
    <Arrow from="ana" to="cwl2" fromSide="right" toSide="left" labelAt="end" color={CONNECT}>assume role</Arrow>
    {["1", "2"].map((n) => [
      <Arrow key={`w${n}`} from={`con${n}`} to={`cwl${n}`} color={CONNECT}>write</Arrow>,
      <Arrow key={`r${n}`} from={`con${n}`} to={`stg${n}`} color={STORAGE}>read</Arrow>,
      <Arrow key={`c${n}`} from={`fwd${n}`} to={`stg${n}`} color={STORAGE}>copy</Arrow>,
      <Arrow key={`e${n}`} from={`ps${n}`} to={`pa${n}`} color={CONNECT}>pull</Arrow>,
      <Arrow key={`x${n}`} from={`ra${n}`} to={`rs${n}`} elbow={false} labelAt="start" labelSide="bottom" color={STORAGE}>read</Arrow>,
      <Arrow key={`n${n}`} from={`s3${n}`} to={`sqs${n}`} color={CONNECT}>event</Arrow>,
    ])}
  </Diagram>
);
