# Security

This repository contains sample code that demonstrates how to orchestrate ephemeral EC2 Image Builder pipelines with AWS Step Functions and AWS Lambda. It is for demonstration and educational purposes, and it is not intended for production use without additional security review, testing and hardening.

## Reporting a vulnerability

If you discover a potential security issue in this project, notify AWS Security through the [vulnerability reporting page](https://aws.amazon.com/security/vulnerability-reporting/) or by email to aws-security@amazon.com. Do not create a public GitHub issue.

## Security posture

- **Authentication**: the Amazon API Gateway API requires AWS Identity and Access Management (IAM) authorization with Signature Version 4.
- **Abuse limits**: the API is throttled, and each Lambda function has reserved concurrency.
- **Input validation**: the API accepts only recipe keys of the form `recipes/<name>.json` and execution IDs in the format it returns. Error responses don't include AWS error messages.
- **Trusted source**: recipes and components are read only from an Amazon S3 bucket owned by the deploying account.
- **Least privilege**: each Lambda function has its own IAM role. Image Builder and Amazon S3 permissions are limited to the deploying account and AWS Region, except read access to AWS-managed parent images.
- **Logging**: the functions don't log request events, request headers or caller identities.
- **Network**: build instances run in a private subnet without public IP addresses and require IMDSv2. Their outbound traffic goes through a NAT gateway, and S3 traffic goes through an S3 gateway endpoint.
- **Storage**: the S3 buckets block public access, are encrypted, have versioning turned on, and deny requests that don't use TLS. Access to the recipe bucket is logged.

## Before you use this sample in production

The following trade-offs keep the sample simple. Review them against your requirements:

- **Lambda functions run outside a VPC.** They call only AWS APIs. For network-level control of their outbound traffic, run them in private subnets with interface VPC endpoints for `states`, `imagebuilder`, `logs` and `xray`, an S3 gateway endpoint, and HTTPS-only egress.
- **The Step Functions role uses `Resource: "*"` for CloudWatch Logs delivery actions**, because these actions don't support resource-level permissions. Keep the role dedicated to this state machine, add `aws:SourceAccount` and `aws:SourceArn` conditions to its trust policy, and alert on `PutResourcePolicy` in AWS CloudTrail.
- **Image Builder create and delete permissions cover the whole account and Region.** If other teams use Image Builder in the account, name every created resource `ephemeral-*` (image recipe names currently come from the recipe file) and scope the roles to that prefix, or use `aws:RequestTag/Ephemeral` and `aws:ResourceTag/Ephemeral` conditions.
- **Write access to the recipe bucket controls what goes into every AMI.** Components run as root on the build instance. Limit `s3:PutObject` on `recipes/` and `components/` to a CI/CD role, use a separate bucket for AWS SAM deployment artifacts, and turn on CloudTrail data events for the bucket.
- **The example stack has no VPC Flow Logs.** Add an `AWS::EC2::FlowLog` to an encrypted log group or bucket with a set retention period if you need a record of what build instances contact.
- **The build instance security group allows all outbound traffic.** Restrict it to TCP 443, or replace the NAT gateway with interface VPC endpoints and a private package mirror.
- **The example stack uses one NAT gateway in one Availability Zone.** If that zone is unavailable, builds fail until it recovers. For higher availability, add a subnet and a NAT gateway in a second zone. If build instances must not reach the internet at all, replace the NAT gateway with interface VPC endpoints for `ssm`, `ssmmessages`, `ec2messages`, `logs` and `imagebuilder`, and change the components so they don't download packages from the internet.
- **The example components are examples.** Review them, especially `security-hardening.yaml`, against your organization's standards.
