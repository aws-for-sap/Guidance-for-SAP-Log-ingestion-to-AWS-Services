// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
// SAP AI Log Analyst MCP server, two hosting options (Integration). Drawn to the sap-on-aws-diagrams standard on aws-archify.
// Names, icons and colors follow the recommended deployment pattern figure (AIOps Region, AIOps account, S3 data lake,
// SAP AI Log Analyst, MCP client or AIOps agent, green "read only" arrow into the S3 data lake).
//
//   MCP client or      AIOps Region > AIOps account
//   AIOps agent        Option A: Amazon EC2          Session Manager --port forwarding--> [VPC: AZ: public subnet (NAT gateway),
//        |                                                                                   private subnet (MCP server on EC2)] --> S3 gateway endpoint --read only--+
//        |             Option B: AgentCore Runtime   MCP server on Amazon Bedrock AgentCore Runtime ----------------------read only---------------------------------+--> S3 data lake <--write results-- SAP AI Log Analyst
//
// Grounded in deployment/ai-log-analyst-mcp-ec2.yaml (one AZ, public subnet with NAT gateway, private subnet, S3 gateway
// endpoint, Session Manager only, port 3077 on loopback) and deployment/agentcore/README.md (HTTPS, IAM SigV4 or JWT).
import { Diagram, Group, HStack, VStack, ZStack, Node, Arrow, Rect, type Figure } from "../src/engine.tsx";
import {
  Client, AmazonEC2Instance, AmazonVPCNATGateway, AmazonVPCEndpoints,
} from "../src/icons/resource.js";
import { AmazonSimpleStorageService, AWSSystemsManager, AmazonBedrockAgentCore } from "../src/icons/service.js";

const CONNECT = "#0070C0";  // client access, service calls
const STORAGE = "#69AE34";  // data lake reads and writes
const PAD = 16;
const INDENT = 56;          // pushes a node right of its subnet title

const blank = (w: number, h: number) => <Rect w={w} h={h} stroke="none" fill="none" />;
const cellOf = (node: Figure, w = 120) => <ZStack>{blank(w, 8)}{node}</ZStack>;
const indented = (node: Figure) => <HStack gap={0}>{blank(INDENT, 8)}{cellOf(node, 136)}</HStack>;

const SSM_TOP = 304;   // lowers Session Manager to the MCP server row (measured)
const EP_TOP = 256;    // lowers the S3 gateway endpoint to the same row (measured)
const LAKE_TOP = 472; // puts the data lake halfway between the two option rows (measured)
const CLI_TOP = 448;  // puts the client on the MCP server row (measured)
const B_PAD = 232;     // keeps the AgentCore node under the VPC and gives both option groups one width (measured)

export default (
  <Diagram place="doc" layout="row" gap={16} align="start">
    <VStack gap={0} align="start">{blank(8, CLI_TOP)}{cellOf(<Node id="client" icon={Client} label={"MCP client or\nAIOps agent"} />, 120)}</VStack>

    <Group kind="region" id="reg" label="AIOps Region" pad={PAD}>
      <Group kind="account" id="acc" label="AIOps account" pad={PAD}>
        <HStack gap={16} align="start">
          <VStack gap={24} align="start">
            <Group kind="generic" id="optA" label="Option A: Amazon EC2" pad={PAD}>
              <HStack gap={64} align="start">
                <VStack gap={0} align="start">
                  {blank(8, SSM_TOP)}
                  {cellOf(<Node id="ssm" icon={AWSSystemsManager} label={"AWS Systems\nManager\nSession Manager"} />, 112)}
                </VStack>
                <Group kind="vpc" id="vpc" label="MCP server VPC" pad={PAD}>
                  <HStack gap={16} align="start">
                    <Group kind="availability-zone" id="az" label="Availability Zone" pad={PAD}>
                      <VStack gap={24} align="start">
                        <Group kind="public-subnet" id="pub" label="Public subnet" pad={PAD}>
                          {indented(<Node id="nat" icon={AmazonVPCNATGateway} label="NAT gateway" />)}
                        </Group>
                        <Group kind="private-subnet" id="prv" label="Private subnet" pad={PAD}>
                          {indented(<Node id="ec2" icon={AmazonEC2Instance} label={"SAP AI Log Analyst\nMCP server\n(Amazon EC2)"} />)}
                        </Group>
                      </VStack>
                    </Group>
                    <VStack gap={0} align="start">
                      {blank(8, EP_TOP)}
                      {cellOf(<Node id="ep" icon={AmazonVPCEndpoints} label={"S3 gateway\nendpoint"} />, 96)}
                    </VStack>
                  </HStack>
                </Group>
              </HStack>
            </Group>

            <HStack gap={0} align="start">
              {blank(B_PAD, 8)}
              <Group kind="generic" id="optB" label="Option B: AgentCore Runtime" pad={PAD}>
                {cellOf(<Node id="ac" icon={AmazonBedrockAgentCore} label={"SAP AI Log Analyst\nMCP server\n(Amazon Bedrock\nAgentCore Runtime)"} />, 144)}
              </Group>
            </HStack>
          </VStack>

          <VStack gap={0} align="start">
            {blank(8, LAKE_TOP)}
            <HStack gap={16} align="start">
              {cellOf(<Node id="lake" icon={AmazonSimpleStorageService} label={"S3 data lake\n(Amazon S3)"} />, 112)}
              {cellOf(<Node id="ana" icon={AmazonEC2Instance} label={"SAP AI Log Analyst\n(Amazon EC2)"} />, 136)}
            </HStack>
          </VStack>
        </HStack>
      </Group>
    </Group>

    {/* Client access paths (blue): Session Manager port forwarding, or HTTPS to AgentCore Runtime. */}
    <Arrow from="client" to="ssm" fromSide="right" toSide="left" color={CONNECT} />
    <Arrow from="ec2" to="nat" fromSide="top" toSide="bottom" color={CONNECT}>{"HTTPS"}</Arrow>
    <Arrow from="ssm" to="ec2" color={CONNECT} labelAt="start">{"port\nforwarding"}</Arrow>
    <Arrow from="client" to="ac" fromSide="bottom" toSide="left" color={CONNECT} labelAt="end">{"HTTPS"}</Arrow>

    {/* Read-only data lake access (green, storage). */}
    <Arrow from="ec2" to="ep" color={STORAGE} />
    <Arrow from="ep" to="lake" fromSide="right" toSide="top" color={STORAGE} labelAt="end">{"read only"}</Arrow>
    <Arrow from="ac" to="lake" fromSide="right" toSide="bottom" color={STORAGE} labelAt="end">{"read only"}</Arrow>
    <Arrow from="ana" to="lake" fromSide="left" toSide="right" color={STORAGE}>{"write\nresults"}</Arrow>
  </Diagram>
);
