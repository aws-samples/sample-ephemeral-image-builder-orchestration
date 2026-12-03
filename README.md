# Ephemeral EC2 Image Builder Pipeline Orchestration

> **Important**: This sample is for demonstration and educational purposes. It is not intended for production use without additional security review, testing and hardening. See [SECURITY.md](SECURITY.md).

This sample provides a serverless orchestration system for EC2 Image Builder pipelines that are created on demand, run once, and deleted automatically after the build completes.

Persistent Image Builder pipelines count against service quotas and need manual lifecycle management, which becomes a burden when you build AMIs often or maintain many image configurations. In this sample, AWS Step Functions creates the Image Builder pipeline, recipe, and components from configuration files stored in Amazon S3, runs the AMI build, and deletes those temporary resources whether the build succeeds or fails. Amazon API Gateway exposes REST endpoints to start a build and check its status.

## Contents

- [Architecture](#architecture)
- [How it works](#how-it-works)
- [Repository structure](#repository-structure)
- [Prerequisites](#prerequisites)
- [Deployment](#deployment)
- [Usage](#usage)
- [Recipe and component format](#recipe-and-component-format)
- [Monitoring and troubleshooting](#monitoring-and-troubleshooting)
- [Clean up](#clean-up)
- [Costs](#costs)
- [Security](#security)
- [License](#license)

## Architecture

![Architecture diagram](architecture-diagram.png)

The solution is made of two AWS CloudFormation stacks:

| Stack | Template | Resources |
|---|---|---|
| Image Builder infrastructure (example) | `examples/setup.yaml` | Amazon Virtual Private Cloud (Amazon VPC) with a private subnet for build instances, a public subnet with a NAT gateway for their outbound internet access, an S3 gateway endpoint, S3 bucket for recipes and components, S3 bucket for access logs, security group, EC2 instance profile, Image Builder infrastructure configuration, and Image Builder distribution configuration |
| Orchestration | `template.yaml` (AWS SAM) | API Gateway REST API (AWS Identity and Access Management (IAM) authorization), five AWS Lambda functions, Step Functions state machine, IAM roles, and Amazon CloudWatch log groups |

If you already have an Image Builder infrastructure configuration, distribution configuration, and recipe bucket, you can skip the example stack and deploy only `template.yaml`. Your infrastructure configuration must meet the same requirements as the example:

- The instance profile role has the `EC2InstanceProfileForImageBuilder` and `AmazonSSMManagedInstanceCore` managed policies, and read access to the recipe bucket.
- The subnet has outbound access to the AWS Systems Manager endpoints, and to the internet if your components download packages.

## How it works

1. A client calls `POST /pipelines` with the S3 key of a recipe file.
2. The **Trigger** Lambda function starts a Step Functions execution and returns its execution ID.
3. The state machine runs these steps:
   1. **CreatePipeline**: A Lambda function reads the recipe JSON and the component YAML files from S3. It then creates the Image Builder components, an image recipe, and an image pipeline. All of them are tagged `Ephemeral=true` and with the execution ID.
   2. **StartPipelineExecution**: Step Functions starts the pipeline through its AWS SDK integration.
   3. **WaitForBuild** and **MonitorExecution**: Every 60 seconds, a Lambda function checks the image build status, until the build reaches `AVAILABLE` (success), `FAILED`, or `CANCELLED`. The state machine has no overall timeout, so the loop runs until Image Builder reports one of these states.
   4. **Cleanup**: A Lambda function deletes the pipeline, recipe, and components. Cleanup also runs if the pipeline fails to start.

   If **CreatePipeline** fails partway, the execution ends as `FAILED` without cleanup, and any components or recipe it already created stay in the account. Step Functions retries **CreatePipeline** up to 3 times, and each attempt creates resources with new names, so one failed execution can leave several sets behind. You can find them by the `Ephemeral=true` and `ExecutionId` tags.
4. A client calls `GET /pipelines/{executionId}` to get the execution status. When the build succeeds, the output includes the AMI ID.

The AMI that the build produces is not deleted. It stays in your account after the temporary pipeline resources are removed.

## Repository structure

```
.
├── template.yaml                       # AWS SAM template for the orchestration stack
├── src
│   ├── api/lambdas
│   │   ├── trigger/                    # POST /pipelines: starts a Step Functions execution
│   │   └── status/                     # GET /pipelines/{executionId}: returns execution status
│   └── state_machine
│       ├── definition.asl.json         # Step Functions state machine definition
│       └── lambdas
│           ├── create_pipeline/        # Creates components, recipe, and pipeline from S3 files
│           ├── monitor_pipeline/       # Polls the image build status
│           └── cleanup_pipeline/       # Deletes the temporary Image Builder resources
└── examples
    ├── setup.yaml                      # Example Image Builder infrastructure stack
    ├── deploy.sh                       # Deploys setup.yaml, uploads examples, writes samconfig.toml
    ├── recipes/                        # Example recipe files (JSON)
    └── components/                     # Example component files (YAML)
```

## Prerequisites

- An AWS account, and permissions to create the resources listed in [Architecture](#architecture), including IAM roles.
- [AWS CLI v2](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html), configured with credentials for the target account and Region.
- [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html).
- Python 3.11, to match the Lambda runtime in `template.yaml`. You need it for `sam build`.
- Bash, to run `examples/deploy.sh`.
- curl 7.75.0 or later, which supports the `--aws-sigv4` option for calling the IAM-authorized API.
- A Lambda concurrency quota of at least 125 in the target Region. Each of the five functions reserves 5 concurrent executions, and Lambda keeps at least 100 unreserved.

## Deployment

The steps below deploy to `us-east-1`. To use a different Region, set `AWS_REGION` to that Region in step 2, and update the `parentImage` ARNs in the example recipes to that Region.

### Step 1: Clone the repository

```bash
git clone <repository-url>
cd ephemeral-image-builder-orchestration
```

### Step 2: Configure AWS credentials

Export the credentials as environment variables. The AWS CLI, `deploy.sh`, and the AWS SAM CLI use them to deploy the stacks, and curl uses them to sign the API requests in [Usage](#usage).

```bash
export AWS_ACCESS_KEY_ID=<your-access-key-id>
export AWS_SECRET_ACCESS_KEY=<your-secret-key>
export AWS_SESSION_TOKEN=<your-session-token>
export AWS_REGION=us-east-1
```

`AWS_SESSION_TOKEN` is only needed for temporary credentials. Verify the credentials:

```bash
aws sts get-caller-identity
```

The command returns your account ID, user ID, and ARN.

### Optional: Local development

The deployment doesn't need a local Python environment, because `sam build` installs each function's dependencies from its own `requirements.txt`. To run or test the code on your machine, create a virtual environment and install the dependencies of all functions from the root `requirements.txt`:

```bash
python3.11 -m venv venv
source venv/bin/activate    # On Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### Step 3: Deploy the example Image Builder infrastructure

```bash
cd examples
./deploy.sh
```

The script asks you to confirm. Type `yes` to continue. It then does the following:

- Deploys `setup.yaml` as the stack `imagebuilder-infrastructure`.
- Uploads `recipes/` and `components/` to the recipe bucket, under the `recipes/` and `components/` prefixes.
- Writes `samconfig.toml` in the repository root with the recipe bucket name and the Image Builder configuration ARNs. This file is listed in `.gitignore`. It also sets the recipe bucket as the AWS SAM deployment bucket, so `sam deploy` uploads its artifacts to the `sam-deployments/` prefix of that bucket.

If you use your own infrastructure instead, skip this step and pass the values to `sam deploy --guided` in step 4.

### Step 4: Build and deploy the orchestration stack

```bash
cd ..
sam build
sam deploy
```

To use your own infrastructure, run `sam deploy --guided` and provide these parameters:

| Parameter | Description |
|---|---|
| `RecipeBucketName` | S3 bucket that contains your recipe and component files |
| `InfrastructureConfigArn` | ARN of the Image Builder infrastructure configuration |
| `DistributionConfigArn` | ARN of the Image Builder distribution configuration |
| `LogLevel` | Lambda log level: `DEBUG`, `INFO` (default), `WARNING`, or `ERROR` |

### Step 5: Get the API endpoint

```bash
aws cloudformation describe-stacks \
    --stack-name ephemeral-imagebuilder-orchestration \
    --query "Stacks[0].Outputs[?OutputKey=='ApiEndpoint'].OutputValue" \
    --output text
```

## Usage

The API uses IAM authorization, so every request must be signed with AWS Signature Version 4. The caller needs `execute-api:Invoke` permission on the API. The examples below use the `--aws-sigv4` option of curl, with the credential environment variables from step 2.

```bash
export API_ENDPOINT=<ApiEndpoint output from step 5>
```

The `X-Amz-Security-Token` header is required when you use temporary credentials. If you use long-term IAM user credentials, leave out that header.

### Start a build

```bash
curl -X POST "${API_ENDPOINT}/pipelines" \
    -H "Content-Type: application/json" \
    -H "X-Amz-Security-Token: ${AWS_SESSION_TOKEN}" \
    -d '{"recipeKey": "recipes/ubuntu-22-04-base.json"}' \
    --aws-sigv4 "aws:amz:${AWS_REGION}:execute-api" \
    --user "${AWS_ACCESS_KEY_ID}:${AWS_SECRET_ACCESS_KEY}"
```

`recipeKey` must have the form `recipes/<name>.json`, otherwise the request returns `400`. The API doesn't check that the recipe file exists. If the file is missing, the request still returns `202`, and the execution fails at **CreatePipeline** with `Recipe file not found`.

Response (`202 Accepted`):

```json
{
  "executionArn": "arn:aws:states:us-east-1:111122223333:execution:...:ephemeral-...",
  "executionId": "ephemeral-...",
  "startTime": "2026-01-01T00:00:00+00:00"
}
```

### Check build status

```bash
export EXECUTION_ID=<executionId from the previous response>

curl -s "${API_ENDPOINT}/pipelines/${EXECUTION_ID}" \
    -H "X-Amz-Security-Token: ${AWS_SESSION_TOKEN}" \
    --aws-sigv4 "aws:amz:${AWS_REGION}:execute-api" \
    --user "${AWS_ACCESS_KEY_ID}:${AWS_SECRET_ACCESS_KEY}"
```

Response (`200 OK`):

```json
{
  "executionArn": "arn:aws:states:us-east-1:111122223333:execution:...",
  "status": "SUCCEEDED",
  "startTime": "2026-01-01T00:00:00+00:00",
  "stopTime": "2026-01-01T00:30:00+00:00",
  "output": {
    "recipeKey": "recipes/ubuntu-22-04-base.json",
    "pipelineMetadata": { "pipelineArn": "...", "recipeArn": "...", "componentArns": ["..."] },
    "buildStatus": {
      "status": "AVAILABLE",
      "amiId": "ami-0123456789abcdef0",
      "imageArn": "arn:aws:imagebuilder:us-east-1:111122223333:image/ubuntu-22-04-base-.../1.0.0/1"
    },
    "cleanupStatus": { "deleted": true, "deletedResources": ["..."] }
  }
}
```

`output` is the final state of the execution. The example shows the main fields. `stopTime` and `output` are only present after the execution finishes.

`status` is the Step Functions execution status: `RUNNING`, `SUCCEEDED`, `FAILED`, `TIMED_OUT`, or `ABORTED`. The execution also ends as `SUCCEEDED` when the image build fails or is cancelled, because cleanup still completes. To know whether the AMI was built, check `output.buildStatus.status` (`AVAILABLE`, `FAILED`, or `CANCELLED`) and `output.buildStatus.amiId`. `FAILED` means the workflow itself failed, for example when the pipeline could not be created or started. A build usually takes 20 to 40 minutes, depending on the components.

### Error responses

| Code | Cause |
|---|---|
| `400` | Missing or invalid `recipeKey` or `executionId`, or a request body that isn't valid JSON |
| `403` | The request is not signed, or the caller has no `execute-api:Invoke` permission |
| `404` | The execution ID does not exist |
| `409` | A Step Functions execution with the same generated name already exists. Retry the request |
| `500` | The Lambda function is missing configuration, or Step Functions returned an unexpected error. Check the function's logs |
| `503` | Step Functions throttled the request. Retry with backoff |

## Recipe and component format

### Recipe (JSON)

Store recipes in the recipe bucket, for example under `recipes/`. All fields are required.

```json
{
  "name": "ubuntu-22-04-base",
  "version": "1.0.0",
  "description": "Ubuntu 22.04 LTS base image with system updates",
  "parentImage": "arn:aws:imagebuilder:us-east-1:aws:image/ubuntu-server-22-lts-x86/x.x.x",
  "components": [
    { "componentKey": "components/update-system.yaml" }
  ]
}
```

| Field | Description |
|---|---|
| `name` | Base name. A timestamp is appended to make the Image Builder recipe name unique |
| `version` | Semantic version, used for the recipe and its components |
| `description` | Recipe description |
| `parentImage` | Image Builder image ARN, either AWS-managed or from your account, in the same Region as the stack |
| `components` | Ordered list of S3 keys of component YAML files in the recipe bucket |

### Component (YAML)

Components use the [Image Builder component document format](https://docs.aws.amazon.com/imagebuilder/latest/userguide/toe-use-documents.html). The orchestration creates them with platform `Linux`.

```yaml
name: UpdateSystem
description: Update system packages to latest versions
schemaVersion: 1.0
phases:
  - name: build
    steps:
      - name: UpdatePackageManager
        action: ExecuteBash
        inputs:
          commands:
            - apt-get update -y
            - apt-get upgrade -y
```

The `examples/` folder contains recipes for Amazon Linux 2023 and Ubuntu 22.04, including Docker and hardened variants, and the matching components.

## Monitoring and troubleshooting

- **Step Functions**: The state machine logs every state, including input and output, to `/aws/states/<stack-name>-pipeline-orchestration`. AWS X-Ray tracing is turned on for the state machine, the Lambda functions, and the API. Use the Step Functions console to see which state failed.
- **Lambda**: Each function writes to `/aws/lambda/<function-name>`. Set `LogLevel=DEBUG` for more detail.
- **API Gateway**: Access logs are written to `/aws/apigateway/<stack-name>-pipeline-api`.
- **Image Builder**: Each build writes its logs to `/aws/imagebuilder/<recipe-name>`, where the recipe name is the `name` from the recipe file with a timestamp added. The temporary pipeline is deleted after the build, but the image record, its logs, and the AMI remain.

The Step Functions and API Gateway log groups keep logs for 7 days. The Lambda and Image Builder log groups are created automatically and keep logs indefinitely. For production, set retention periods that meet your requirements.

Common issues:

| Symptom | Likely cause |
|---|---|
| `Component file not found` | The `componentKey` doesn't match an object in the recipe bucket |
| `Invalid semantic version` | `version` is not in `major.minor.patch` format |
| Build fails right after it starts | The operating system of `parentImage` doesn't match the component commands, for example `apt-get` on Amazon Linux |
| `AccessDenied` from Image Builder | The infrastructure or distribution configuration ARN doesn't match the stack parameters |
| `InvalidInstanceId` at `LaunchBuildInstance`, or the SSM Agent logs `i/o timeout` for `ssm.<region>.amazonaws.com` | The build instance can't register with Systems Manager. Check that the instance profile role has `AmazonSSMManagedInstanceCore`, and that the subnet has outbound access through the NAT gateway |

## Clean up

To avoid ongoing charges, delete the resources when you no longer need them.

1. Deregister the AMIs that the builds created, and delete their Amazon Elastic Block Store (Amazon EBS) snapshots. Neither stack deletes them. You can also delete the image records in the Image Builder console under **Images**.
2. Delete the orchestration stack:

   ```bash
   sam delete --stack-name ephemeral-imagebuilder-orchestration
   ```

3. Empty the recipe bucket and the access log bucket created by `setup.yaml`. Both buckets have versioning turned on, so delete all object versions too, for example with the **Empty** action in the Amazon S3 console.
4. Delete the infrastructure stack:

   ```bash
   aws cloudformation delete-stack --stack-name imagebuilder-infrastructure
   ```

5. Delete the log groups that the stacks don't remove: `/aws/lambda/ephemeral-imagebuilder-orchestration-*`, and the `/aws/imagebuilder/<recipe-name>` log group of each build.
6. If an execution failed in **CreatePipeline**, delete any components and image recipes tagged `Ephemeral=true` that are left over.

## Costs

You are responsible for the cost of the AWS services used while running this sample. The following estimates use on-demand prices in `us-east-1` at the time of writing, with the default settings of `examples/setup.yaml`. Prices change, so check [AWS Pricing](https://aws.amazon.com/pricing/) or the [AWS Pricing Calculator](https://calculator.aws/) for your Region.

**Fixed cost while the infrastructure stack exists**, whether or not a build is running:

| Resource | Price | Monthly (730 hours) |
|---|---|---|
| NAT gateway | $0.045 per hour | About $32.85 |
| Elastic IP address of the NAT gateway | $0.005 per hour | About $3.65 |
| S3 gateway endpoint | No charge | $0.00 |
| **Total** | | **About $36.50** |

**Cost per build:**

| Resource | Price | Typical build (40 minutes) |
|---|---|---|
| EC2 build instance (`t3.medium`) | $0.0416 per hour | About $0.03 |
| NAT gateway data processing (package downloads) | $0.045 per GB | About $0.01 to $0.05 for 0.2 to 1 GB |
| Step Functions state transitions | $0.025 per 1,000, after 4,000 free per month | Under $0.01, about 130 transitions |
| Lambda, API Gateway, S3 requests, and CloudWatch Logs | Per request or GB | Under $0.01 |

**Cost of the AMIs you keep:** EBS snapshot storage is $0.05 per GB-month, billed on the data stored. An AMI from the example recipes, with an 8 GB root volume, costs up to about $0.40 per month until you deregister it and delete its snapshots.

Image Builder itself has no additional charge. With the example settings, the NAT gateway is most of the cost. Delete the `imagebuilder-infrastructure` stack when you don't need it, as described in [Clean up](#clean-up). The orchestration stack has no fixed cost when no builds are running.

## Security

See [SECURITY.md](SECURITY.md) for the security controls in this sample, the items to review before you use it in production, and how to report a security issue.

## License

This library is licensed under the MIT-0 License. See the [LICENSE](LICENSE) file.
