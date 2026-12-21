// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
// SAP on AWS integration diagram (sap-on-aws-diagrams).
// SAP AI Log Analyst, deployment option A: Amazon EC2 in a private subnet. Users on the left, the analyst account in
// the middle, the SAP workload account (log groups) on the right (RIGHT-01).
import { Diagram, Group, HStack, VStack, ZStack, Node, Arrow, Anchor, Rect, type Figure } from "../src/engine.tsx";
import {
  Users, AmazonEC2Instance, AmazonVPCNATGateway, AmazonVPCEndpoints, AmazonCloudWatchLogs,
  AmazonSimpleNotificationServiceTopic,
} from "../src/icons/resource.js";
import { AmazonSimpleStorageService, AmazonBedrock, AWSSystemsManager } from "../src/icons/service.js";

const CONNECT = "#0070C0";  // active connection flow
const STORAGE = "#69AE34";  // storage flow
const PAD = 16;
const W = 104;              // node cell width
const INDENT = 56;          // pushes a node right of its subnet title

const blank = (w: number, h: number) => <Rect w={w} h={h} stroke="none" fill="none" />;
const cellOf = (node: Figure, w = W) => <ZStack>{blank(w, 8)}{node}</ZStack>;
const indented = (node: Figure) => <HStack gap={0}>{blank(INDENT, 8)}{cellOf(node, 136)}</HStack>;


const TOP = 24;    // lifts the left column to the NAT gateway row
const MID = 72;    // gap between the SNS row and the Session Manager row
const UTOP = 168;  // lifts the users column to the same rows
const RTOP = 96;  // lowers the workload account to the endpoint row
const S3_X = 240;  // puts the bucket under the endpoints
const SW = 88;    // narrow cell for the right-hand nodes

export default (
  <Diagram place="doc" layout="row" gap={8} align="start">
    <VStack gap={MID} align="start">
      {blank(8, UTOP)}
      {cellOf(<Node id="rec" icon={Users} label={"Report\nrecipients"} />, 88)}
      {cellOf(<Node id="ops" icon={Users} label="Operators" />, 80)}
    </VStack>

    <Group kind="aws-cloud" id="cloud" label="AWS Cloud" pad={PAD}>
      <HStack gap={16} align="start">
        <Group kind="region" id="regA" label="Analyst Region" pad={PAD}>
          <Group kind="account" id="accA" label="Analyst account" pad={PAD} padLeft={32}>
            <HStack gap={8} align="start">
              <VStack gap={MID} align="start">
                {blank(8, TOP)}
                {cellOf(<Node id="sns" icon={AmazonSimpleNotificationServiceTopic} label={"Amazon SNS topic\n(optional)"} />)}
                {cellOf(<Node id="ssm" icon={AWSSystemsManager} label={"AWS Systems\nManager\nSession Manager"} />)}
              </VStack>

              <VStack gap={24} align="start">
                <HStack gap={8} align="start">
                  <Group kind="vpc" id="vpc" label="Analyst VPC" pad={PAD}>
                    <HStack gap={8} align="start">
                      <VStack gap={24} align="start">
                        <Group kind="public-subnet" id="pub" label="Public subnet" pad={PAD}>
                          {indented(<Node id="nat" icon={AmazonVPCNATGateway} label="NAT gateway" />)}
                        </Group>
                        <Group kind="private-subnet" id="prv" label="Private subnet" pad={PAD}>
                          {indented(<Node id="ec2" icon={AmazonEC2Instance} label={"SAP AI Log Analyst\n(Amazon EC2)"} />)}
                        </Group>
                      </VStack>
                      <VStack gap={0} align="start">
                        {blank(8, 208)}
                        {cellOf(<Node id="ep" icon={AmazonVPCEndpoints} label={"VPC endpoints\n(interface and\nS3 gateway)"} />, 96)}
                        {blank(8, 40)}
                      </VStack>
                    </HStack>
                  </Group>
                  <Rect w={24} h={8} stroke="none" fill="none" /><VStack gap={0} align="start">
                    {blank(8, 256)}
                    {cellOf(<Node id="bed" icon={AmazonBedrock} label="Amazon Bedrock" />, SW)}
                  </VStack>
                </HStack>
                <HStack gap={0}>{blank(S3_X, 8)}{cellOf(<Node id="s3" icon={AmazonSimpleStorageService} label={"Workspace bucket\n(Amazon S3)"} />, 96)}</HStack>
              </VStack>
            </HStack>
          </Group>
        </Group>

        <VStack gap={0} align="start">
          {blank(8, RTOP)}
          <Group kind="region" id="regB" label="Workload Region" pad={PAD}>
            <Group kind="account" id="accB" label="SAP workload account" pad={PAD}>
              {cellOf(<Node id="cwl" icon={AmazonCloudWatchLogs} label={"Amazon CloudWatch\nLogs"} />)}
            </Group>
          </Group>
        </VStack>
      </HStack>
    </Group>

    <Anchor id="natin" below="nat" />
    <Arrow from="ops" to="ssm" labelAt="end" color={CONNECT}>shell</Arrow>
    <Arrow from="ssm" to="ec2" color={CONNECT}>session</Arrow>
    <Arrow from="ec2" to="natin" fromSide="top" toSide="bottom" color={CONNECT}>HTTPS</Arrow>
    <Arrow from="nat" to="sns" color={CONNECT}>publish</Arrow>
    <Arrow from="sns" to="rec" labelAt="start" color={CONNECT}>email</Arrow>
    <Arrow from="ec2" to="ep" color={CONNECT}>HTTPS</Arrow>
    <Arrow from="ep" to="bed" fromSide="right" toSide="left" labelAt="end" color={CONNECT}>invoke</Arrow>
    <Arrow from="nat" to="cwl" fromSide="right" toSide="left" color={CONNECT}>assume role</Arrow>
    <Arrow from="ep" to="s3" fromSide="bottom" toSide="top" head="both" color={STORAGE}>config, outputs</Arrow>
  </Diagram>
);
