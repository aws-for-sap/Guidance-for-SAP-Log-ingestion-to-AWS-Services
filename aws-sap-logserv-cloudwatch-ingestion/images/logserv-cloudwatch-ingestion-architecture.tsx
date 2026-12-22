// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
// SAP LogServ CloudWatch ingestion architecture and data flow (Integration). Drawn to the sap-on-aws-diagrams
// standard on aws-archify, aligned with the recommended deployment pattern figure of the guidance repository.
// Sources:
//   - Customer side: deployment/logserv-cw-connector-ec2.yaml and the connector code.
//     EC2 in the private subnet runs the connector from cron; same-Region S3 traffic uses the S3 gateway endpoint;
//     CloudWatch Logs traffic leaves through the NAT gateway and the internet gateway (PrivateDefaultRoute,
//     PublicDefaultRoute); Session Manager needs no inbound rule (the session is opened by the SSM agent outbound).
//   - Source bucket: the connector reads the bucket named in SourceBucketName. In the recommended pattern this is the
//     Destination bucket in the Staging account, which the SAP LogServ Log Forwarder fills from the SAP managed account.
//     The connector assumes a reader role in the Staging account (source.role_arn, CrossAccountRoleArns).
// AWS Cloud > Region holds both accounts (the same Region): the S3 gateway endpoint reaches only same-Region buckets.
import { Diagram, Group, HStack, VStack, ZStack, Node, Arrow, Rect, Anchor, type Figure } from "../src/engine.tsx";
import {
  AmazonEC2Instance, AmazonVPCNATGateway, AmazonVPCEndpoints,
  AmazonCloudWatchLogs, AWSSystemsManagerSessionManager, AmazonVPCInternetGateway,
} from "../src/icons/resource.js";
import { AmazonSimpleStorageService } from "../src/icons/service.js";

const CONNECT = "#0070C0";  // active connection flow
const STORAGE = "#69AE34";  // storage flow
const OTHER = "#000000";

const COL = 104;
const blank = (w: number, h: number) => <Rect w={w} h={h} stroke="none" fill="none" />;
const cell = (node: Figure, w = COL) => <ZStack>{blank(w, 8)}{node}</ZStack>;
// Subnet cell: indented so the vertical EC2 -> NAT arrow runs right of the subnet title text (aws-archify L117).
const SUB_IND = 80;
const SUB_W = 144;
const subCell = (node: Figure) => <HStack gap={0}>{blank(SUB_IND, 8)}{cell(node, SUB_W)}</HStack>;

// Vertical offsets. Row A: CloudWatch Logs, internet gateway, NAT gateway, Destination bucket. Row B: Session
// Manager, EC2, S3 endpoint, workspace bucket. The Destination bucket sits on row A, so the read arrow runs along it.
const ROW_A_DROP = 96;
const ROW_B_GAP = 88;
const IGW_DROP = 48;
const EP_DROP = 224;
const WS_DROP = 272;
const STG_DROP = 96;

export default (
  <Diagram
    place="doc" layout="row" gap={24} align="start"
  >
    <Group kind="aws-cloud" id="cloud" label="AWS Cloud">
      <Group kind="region" id="region" label="Region">
        <HStack gap={48} align="start">
          <Group kind="account" id="cust" label="Ingestion account">
            <HStack gap={16} align="start">
              <VStack gap={0} align="start">
                {blank(8, ROW_A_DROP)}
                {cell(<Node id="cwl" icon={AmazonCloudWatchLogs} label={"Amazon CloudWatch\nLogs"} />, 128)}
                {blank(8, ROW_B_GAP)}
                {cell(<Node id="ssm" icon={AWSSystemsManagerSessionManager} label={"AWS Systems Manager\nSession Manager"} />, 128)}
              </VStack>
              <Group kind="vpc" id="vpc" label="Connector VPC">
                <HStack gap={16} align="start">
                  <VStack gap={0} align="start">
                    {blank(8, IGW_DROP)}
                    {cell(<Node id="igw" icon={AmazonVPCInternetGateway} label={"Internet\ngateway"} />, 48)}
                  </VStack>
                  <VStack gap={16} align="start">
                    <Group kind="public-subnet" id="pub" label="Public subnet" padBottom={24}>
                      {subCell(<Node id="nat" icon={AmazonVPCNATGateway} label={"NAT gateway"} />)}
                    </Group>
                    <Group kind="private-subnet" id="priv" label="Private subnet">
                      {subCell(<Node id="ec2" icon={AmazonEC2Instance} label={"CloudWatch Ingestion\nconnector\n(Amazon EC2)"} />)}
                    </Group>
                  </VStack>
                  <VStack gap={0} align="start">
                    {blank(8, EP_DROP)}
                    {cell(<Node id="s3ep" icon={AmazonVPCEndpoints} label={"Amazon S3\ngateway endpoint"} />)}
                  </VStack>
                </HStack>
              </Group>
              <VStack gap={0} align="start">
                {blank(8, WS_DROP)}
                {cell(<Node id="ws" icon={AmazonSimpleStorageService} label={"Workspace bucket\n(Amazon S3)"} />, 112)}
              </VStack>
            </HStack>
          </Group>

          <VStack gap={0} align="start">
            {blank(8, STG_DROP)}
            <Group kind="account" id="stg" label="Staging account">
              {cell(<Node id="dst" icon={AmazonSimpleStorageService} label={"Destination bucket\n(Amazon S3)"} />, 144)}
            </Group>
          </VStack>
        </HStack>
      </Group>
    </Group>

    <Anchor id="natIn" x="ec2" y={320} />

    <Arrow from="ec2" to="s3ep" color={STORAGE} />
    <Arrow from="s3ep" to="dst" fromSide="top" toSide="left" color={STORAGE}>assume role, read</Arrow>
    <Arrow from="s3ep" to="ws" head="both" color={STORAGE}>state</Arrow>
    <Arrow from="ec2" to="natIn" fromSide="top" toSide="bottom" color={CONNECT} />
    <Arrow from="nat" to="igw" color={CONNECT} labelAt="end">PutLogEvents</Arrow>
    <Arrow from="igw" to="cwl" color={CONNECT} />
    <Arrow from="ec2" to="ssm" color={OTHER} dashed>outbound session</Arrow>
  </Diagram>
);
