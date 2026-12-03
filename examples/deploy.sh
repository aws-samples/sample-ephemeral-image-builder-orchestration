#!/bin/bash

set -e

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

STACK_NAME="imagebuilder-infrastructure"
REGION="${AWS_REGION:-us-east-1}"

echo -e "${BLUE}========================================${NC}"
echo -e "${BLUE}Image Builder Infrastructure Setup${NC}"
echo -e "${BLUE}========================================${NC}"
echo ""
echo "Stack: $STACK_NAME"
echo "Region: $REGION"
echo ""
echo "This will create:"
echo "  ✓ VPC with private subnet and NAT gateway"
echo "  ✓ S3 bucket for recipes"
echo "  ✓ IAM roles"
echo "  ✓ Security group"
echo "  ✓ Infrastructure config"
echo "  ✓ Distribution config"
echo ""

read -r -p "Continue? (yes/no): " CONFIRM
if [ "$CONFIRM" != "yes" ]; then
    echo "Cancelled"
    exit 0
fi

echo ""
echo -e "${GREEN}Deploying CloudFormation stack...${NC}"

if ! aws cloudformation deploy \
    --template-file setup.yaml \
    --stack-name "$STACK_NAME" \
    --region "$REGION" \
    --capabilities CAPABILITY_NAMED_IAM \
    --no-fail-on-empty-changeset; then
    echo -e "${RED}✗ Deployment failed${NC}"
    exit 1
fi

echo -e "${GREEN}✓ Stack deployed${NC}"
echo ""

echo -e "${GREEN}Retrieving stack outputs...${NC}"

RECIPE_BUCKET=$(aws cloudformation describe-stacks \
    --stack-name "$STACK_NAME" \
    --region "$REGION" \
    --query 'Stacks[0].Outputs[?OutputKey==`RecipeBucketName`].OutputValue' \
    --output text)

INFRA_ARN=$(aws cloudformation describe-stacks \
    --stack-name "$STACK_NAME" \
    --region "$REGION" \
    --query 'Stacks[0].Outputs[?OutputKey==`InfrastructureConfigurationArn`].OutputValue' \
    --output text)

DIST_ARN=$(aws cloudformation describe-stacks \
    --stack-name "$STACK_NAME" \
    --region "$REGION" \
    --query 'Stacks[0].Outputs[?OutputKey==`DistributionConfigurationArn`].OutputValue' \
    --output text)

echo ""
echo -e "${GREEN}✓ Setup complete!${NC}"
echo ""
echo -e "${YELLOW}Outputs:${NC}"
echo "  Recipe Bucket: $RECIPE_BUCKET"
echo "  Infrastructure ARN: $INFRA_ARN"
echo "  Distribution ARN: $DIST_ARN"
echo ""

if [ -d "recipes" ] && [ -d "components" ]; then
    echo -e "${GREEN}Uploading recipes and components...${NC}"
    
    if [ -d "recipes" ]; then
        echo "  Uploading recipes..."
        if aws s3 cp recipes/ "s3://${RECIPE_BUCKET}/recipes/" --recursive --region "$REGION"; then
            echo -e "  ${GREEN}✓ Recipes uploaded${NC}"
        else
            echo -e "  ${YELLOW}⚠ Warning: Recipe upload failed${NC}"
        fi
    fi
    
    if [ -d "components" ]; then
        echo "  Uploading components..."
        if aws s3 cp components/ "s3://${RECIPE_BUCKET}/components/" --recursive --region "$REGION"; then
            echo -e "  ${GREEN}✓ Components uploaded${NC}"
        else
            echo -e "  ${YELLOW}⚠ Warning: Component upload failed${NC}"
        fi
    fi
    
    echo ""
fi

echo -e "${GREEN}Creating samconfig.toml...${NC}"

cat > ../samconfig.toml << EOF
version = 0.1

[default]
[default.deploy]
[default.deploy.parameters]
stack_name = "ephemeral-imagebuilder-orchestration"
region = "${REGION}"
s3_bucket = "${RECIPE_BUCKET}"
s3_prefix = "sam-deployments"
capabilities = "CAPABILITY_IAM"
parameter_overrides = [
    "RecipeBucketName=${RECIPE_BUCKET}",
    "InfrastructureConfigArn=${INFRA_ARN}",
    "DistributionConfigArn=${DIST_ARN}",
    "LogLevel=INFO"
]
confirm_changeset = false
EOF

echo -e "${GREEN}✓ samconfig.toml created${NC}"
echo ""
