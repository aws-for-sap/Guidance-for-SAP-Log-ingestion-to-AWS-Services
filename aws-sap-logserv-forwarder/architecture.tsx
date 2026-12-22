// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
// SAP LogServ log forwarder: Staging account on the left, SAP managed account on the right.
// Names, icons, arrow labels and colors follow the recommended deployment pattern figure.
import { Diagram, Group, HStack, VStack, ZStack, Node, Arrow, Rect, type Figure } from "../src/engine.tsx";
import { AmazonSimpleQueueServiceQueue, AWSLambdaLambdaFunction } from "../src/icons/resource.js";
import { AmazonSimpleStorageService, AmazonCloudWatch } from "../src/icons/service.js";

const CONNECT = "#0070C0";  // active connection flow
const STORAGE = "#69AE34";  // storage flow
const PAD = 16;
const W = 144;              // node cell width

const blank = (w: number, h: number) => <Rect w={w} h={h} stroke="none" fill="none" />;
const cellOf = (node: Figure, w = W) => <ZStack>{blank(w, 8)}{node}</ZStack>;

export default (
  <Diagram place="doc" layout="row" gap={0} align="start">
    <Group kind="aws-cloud" id="cloud" label="AWS Cloud" pad={PAD}>
      <Group kind="region" id="reg" label="Region" pad={PAD}>
        <VStack gap={32} align="end">
          <HStack gap={64} align="start">
            <Group kind="account" id="accA" label="Staging account" pad={PAD}>
              <HStack gap={64} align="start">
                <VStack gap={0}>{cellOf(<Node id="stg" icon={AmazonSimpleStorageService} label={"Destination bucket\n(Amazon S3)"} />)}{blank(W, 16)}</VStack>
                <VStack gap={0}>{cellOf(<Node id="fwd" icon={AWSLambdaLambdaFunction} label={"SAP LogServ\nLog Forwarder"} />)}{blank(W, 16)}</VStack>
              </HStack>
            </Group>
            <Group kind="account" id="accS" label="SAP managed account" pad={PAD}>
              <HStack gap={64} align="start">
                <VStack gap={0}>{cellOf(<Node id="sqs" icon={AmazonSimpleQueueServiceQueue} label={"SAP LogServ\nAmazon SQS queue"} />)}{blank(W, 16)}</VStack>
                <VStack gap={0}>{cellOf(<Node id="s3" icon={AmazonSimpleStorageService} label={"SAP LogServ\nAmazon S3 bucket"} />)}{blank(W, 16)}</VStack>
              </HStack>
            </Group>
          </HStack>
          <Node id="cw" icon={AmazonCloudWatch} label="Amazon CloudWatch" />
        </VStack>
      </Group>
    </Group>

    <Arrow from="fwd" to="stg" color={STORAGE}>copy</Arrow>
    <Arrow from="fwd" to="s3" fromSide="top" toSide="top" color={STORAGE}>read</Arrow>
    <Arrow from="sqs" to="fwd" color={CONNECT}>pull</Arrow>
    <Arrow from="s3" to="sqs" color={CONNECT}>event</Arrow>
  </Diagram>
);
