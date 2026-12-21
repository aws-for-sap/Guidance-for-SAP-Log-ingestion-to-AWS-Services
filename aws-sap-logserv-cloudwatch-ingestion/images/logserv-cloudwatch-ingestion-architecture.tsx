// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
// SAP LogServ CloudWatch ingestion architecture and data flow (Integration). Drawn to the sap-on-aws-diagrams
// standard on aws-archify, based on the forwarder figure. Redrawn 2026-12-21 with the API labels of the published figure.
// Sources:
//   - Customer side: deployment/logserv-cw-connector-ec2.yaml and the connector code.
//     EC2 in the private subnet runs the connector from cron; same-Region S3 traffic uses the S3 gateway endpoint;
//     CloudWatch Logs traffic leaves through the NAT gateway and the internet gateway (PrivateDefaultRoute,
//     PublicDefaultRoute); Session Manager needs no inbound rule (the session is opened by the SSM agent outbound).
//   - SAP side: SAP LogServ L200 page, https://docs.aws.amazon.com/sap/latest/general/rise-observability-options-logserv.html
//     (DLZ feeds the per-customer CLZ, an Amazon S3 bucket in the SAP RISE managed account).
// AWS Cloud > Region holds both accounts (the same Region): the S3 gateway endpoint reaches only same-Region buckets.
// RIGHT-01: the SAP managed account is the right-most column.
import { Diagram, Group, HStack, VStack, ZStack, Node, Arrow, Rect, Anchor, type Figure } from "../src/engine.tsx";
import {
  Logs, AmazonSimpleStorageServiceBucket, AmazonEC2Instance, AmazonVPCNATGateway, AmazonVPCEndpoints,
  AmazonCloudWatchLogs, AWSSystemsManagerSessionManager, AmazonVPCInternetGateway,
} from "../src/icons/resource.js";

const CONNECT = "#0070C0";
const STORAGE = "#69AE34";
const OTHER = "#000000";

const COL = 104;
const blank = (w: number, h: number) => <Rect w={w} h={h} stroke="none" fill="none" />;
const cell = (node: Figure, w = COL) => <ZStack>{blank(w, 8)}{node}</ZStack>;
// Subnet cell: indented so the vertical EC2 -> NAT arrow runs right of the subnet title text (aws-archify L117).
const SUB_IND = 80;
const subCell = (node: Figure) => <HStack gap={0}>{blank(SUB_IND, 8)}{cell(node)}</HStack>;

// Vertical offsets (measured with measure.ts). Row A: CloudWatch Logs, internet gateway, NAT gateway, LogServ
// bucket. Row B: Session Manager, EC2, S3 endpoint, workspace bucket. The DLZ sits under the LogServ bucket and
// feeds it from below, so the arrow never crosses the account title.
const ROW_A_DROP = 96;
const ROW_B_GAP = 72;
const IGW_DROP = 48;
const EP_DROP = 224;
const WS_DROP = 272;
const SAP_DROP = 96;
const SAP_GAP = 24;

export default (
  <Diagram
    layout="row" gap={24} align="start"
  >
    <Group kind="aws-cloud" id="cloud" label="AWS Cloud">
      <Group kind="region" id="region" label="Region">
        <HStack gap={16} align="start">
          <Group kind="account" id="cust" label="Customer AWS account">
            <HStack gap={16} align="start">
              <VStack gap={0} align="start">
                {blank(8, ROW_A_DROP)}
                {cell(<Node id="cwl" icon={AmazonCloudWatchLogs} label={"Amazon\nCloudWatch\nLogs"} />, 88)}
                {blank(8, ROW_B_GAP)}
                {cell(<Node id="ssm" icon={AWSSystemsManagerSessionManager} label={"AWS Systems\nManager\nSession\nManager"} />, 88)}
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
                      {subCell(<Node id="ec2" icon={AmazonEC2Instance} label={"Amazon EC2\nconnector\n(cron, 15 min)"} />)}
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
                {cell(<Node id="ws" icon={AmazonSimpleStorageServiceBucket} label={"Workspace\nAmazon S3\nbucket (cursor,\nlock)"} />, 96)}
              </VStack>
            </HStack>
          </Group>

          <VStack gap={0} align="start">
            {blank(8, SAP_DROP)}
            <Group kind="account" id="sap" label="RISE with SAP managed account">
              {cell(<Node id="clz" icon={AmazonSimpleStorageServiceBucket} label={"LogServ Amazon S3\nbucket (CLZ)"} />, 248)}
            </Group>
            {blank(8, SAP_GAP)}
            <Group kind="generic" id="logserv" label="SAP LogServ">
              {cell(<Node id="dlz" icon={Logs} label={"SAP LogServ Data\nLanding Zone (DLZ)"} />, 248)}
            </Group>
          </VStack>
        </HStack>
      </Group>
    </Group>

    <Anchor id="natIn" x="ec2" y={320} />
    <Anchor id="clzIn" below="clz" />

    <Arrow from="dlz" to="clzIn" fromSide="top" toSide="bottom" color={STORAGE}>feeds</Arrow>
    <Arrow from="ec2" to="s3ep" color={CONNECT} />
    <Arrow from="s3ep" to="clz" fromSide="top" toSide="left" color={CONNECT}>{"s3:ListBucket,\ns3:GetObject"}</Arrow>
    <Arrow from="s3ep" to="ws" color={STORAGE}>state</Arrow>
    <Arrow from="ec2" to="natIn" fromSide="top" toSide="bottom" color={CONNECT} />
    <Arrow from="nat" to="igw" color={CONNECT} labelAt="end">PutLogEvents</Arrow>
    <Arrow from="igw" to="cwl" color={CONNECT} />
    <Arrow from="ssm" to="ec2" color={OTHER} dashed>admin session</Arrow>
  </Diagram>
);
