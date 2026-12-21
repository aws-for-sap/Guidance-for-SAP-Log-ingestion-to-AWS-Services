// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
// AI Log Analyst MCP Server architecture (Integration). Drawn to the sap-on-aws-diagrams standard on aws-archify.
// Based on the SAP LogServ forwarder figure (column layout, separate sample in a generic group).
// Revision 2026-12-21: availability-zone group around the private subnet; S3 data arrows green (STORAGE), service
// calls blue (CONNECT), no black arrows; AI Log Analyst, CloudWatch Logs and the data lake share one row so each arrow
// is straight; compute named on every instance.
//
//   User workstation   AWS Cloud / Region
//   MCP client --> Session Manager --> [MCP server VPC: AZ: private subnet: EC2 MCP server]
//        |                                                   | read only
//        +--> AgentCore Runtime --read only--> S3 data lake <--writes-- [Separate sample: AI Log Analyst (EC2)] <--read logs-- CloudWatch Logs
//                                                                          | analyze (up)                                          ^ log data
//                                                                       Amazon Bedrock                                   [SAP VPC: SAP systems]
//
// Grounded in server.py (transports, loopback bind), s3_client.py (list and get only), deployment/ai-log-analyst-mcp-ec2.yaml
// (one AZ, private subnet, Session Manager, port 3077), deployment/agentcore/README.md (inbound IAM or JWT), README.md
// (AI Log Analyst analyzes CloudWatch Logs with Amazon Bedrock and writes the S3 data lake).
import { Diagram, Group, HStack, VStack, ZStack, Node, Arrow, Rect, Anchor, type Figure } from "../src/engine.tsx";
import {
  Client, AmazonEC2Instance, AmazonEC2Instances, AmazonSimpleStorageServiceBucket, AmazonCloudWatchLogs,
} from "../src/icons/resource.js";
import { AWSSystemsManager, AmazonBedrockAgentCore, AmazonBedrock } from "../src/icons/service.js";

// SAP arrow colour scheme (SAP on AWS Diagram Repository, "Icons and Format").
const CONNECT = "#0070C0";  // service calls, client access
const STORAGE = "#69AE34";  // data lake reads and writes

const COL_GAP = 24;
const R2 = 344;   // drop from the top of the Region content to row 2 (measured)
const blank = (w: number, h: number) => <Rect w={w} h={h} stroke="none" fill="none" />;
const cell = (node: Figure, w: number) => <ZStack>{blank(w, 8)}{node}</ZStack>;

export default (
  <Diagram place="doc" layout="row" gap={COL_GAP} align="start">
    <VStack gap={0} align="start">
      {blank(8, 296)}
      <Group kind="datacenter" id="ws" label="User workstation">
        {cell(<Node id="client" icon={Client} label={"MCP client\n(Kiro, Amazon Q\nDeveloper)"} />, 112)}
      </Group>
    </VStack>

    <Group kind="aws-cloud" id="cloud" label="AWS Cloud">
      <Group kind="region" id="region" label="Region">
        <HStack gap={COL_GAP} align="start">
          <VStack gap={0} align="start">
            {blank(8, 144)}
            {cell(<Node id="ssm" icon={AWSSystemsManager} label={"AWS Systems\nManager Session\nManager"} />, 112)}
          </VStack>
          {blank(8, 8)}

          <VStack gap={48} align="start">
            <Group kind="vpc" id="vpc" label="MCP server VPC">
              <Group kind="availability-zone" id="az" label="Availability Zone">
                <Group kind="private-subnet" id="priv" label="Private subnet">
                  {cell(<Node id="ec2" icon={AmazonEC2Instance} label={"AI Log Analyst\nMCP Server\n(Amazon EC2)"} />, 120)}
                </Group>
              </Group>
            </Group>
            {cell(<Node id="ac" icon={AmazonBedrockAgentCore} label={"Amazon Bedrock\nAgentCore Runtime"} />, 200)}
          </VStack>

          <VStack gap={0} align="start">
            {blank(8, R2)}
            {cell(<Node id="s3" icon={AmazonSimpleStorageServiceBucket} label={"Amazon S3\ndata lake"} />, 96)}
          </VStack>

          <VStack gap={0} align="start">
            {blank(8, 96)}
            <Group kind="generic" id="ala" label="Separate sample">
              <VStack gap={128} align="start">
                {cell(<Node id="bedrock" icon={AmazonBedrock} label={"Amazon Bedrock"} />, 136)}
                {cell(<Node id="app" icon={AmazonEC2Instance} label={"SAP AI Log Analyst\n(Amazon EC2)"} />, 128)}
              </VStack>
            </Group>
          </VStack>

          <VStack gap={0} align="center">
            {blank(8, 96)}
            <Group kind="vpc" id="sapvpc" label="SAP VPC">
              {cell(<Node id="sap" icon={AmazonEC2Instances} label={"SAP systems\n(Amazon EC2)"} />, 96)}
            </Group>
            {blank(8, 96)}
            {cell(<Node id="cwl" icon={AmazonCloudWatchLogs} label={"Amazon CloudWatch\nLogs"} />, 128)}
          </VStack>
        </HStack>
      </Group>
    </Group>

    {/* Client access paths (blue): Session Manager port forwarding, or HTTPS to AgentCore Runtime. */}
    <Arrow from="client" to="ssm" fromSide="right" toSide="left" color={CONNECT} />
    <Arrow from="ssm" to="ec2" color={CONNECT} labelAt="start">{"port\nforwarding"}</Arrow>
    <Arrow from="client" to="ac" fromSide="right" toSide="left" color={CONNECT} labelAt="end">{"HTTPS"}</Arrow>

    {/* Read-only data lake access (green, storage). */}
    <Arrow from="ec2" to="s3" fromSide="right" toSide="top" color={STORAGE} labelAt="start">{"read only"}</Arrow>
    <Arrow from="ac" to="s3" color={STORAGE} labelAt="start">{"read only"}</Arrow>

    {/* Separate sample: reads the SAP log groups, calls Amazon Bedrock, writes the data lake. */}
    <Arrow from="sap" to="cwl" fromSide="bottom" toSide="top" color={CONNECT}>log data</Arrow>
    <Arrow from="cwl" to="app" fromSide="left" toSide="right" color={CONNECT} labelAt="start">{"read\nlogs"}</Arrow>
    <Arrow from="app" to="bedrock" fromSide="top" toSide="bottom" color={CONNECT}>analyze</Arrow>
    <Arrow from="app" to="s3" color={STORAGE} labelAt="start">writes</Arrow>
  </Diagram>
);
