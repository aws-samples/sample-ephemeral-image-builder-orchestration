"""Handles POST /pipelines and starts a Step Functions execution for a recipe."""
import json
import logging
import os
import time
import random
import re
import string
import boto3
from botocore.exceptions import ClientError
from datetime import datetime
from aws_xray_sdk.core import patch_all

patch_all()

logger = logging.getLogger()
logger.setLevel(os.environ.get('LOG_LEVEL', 'INFO'))

stepfunctions_client = boto3.client('stepfunctions')

RECIPE_BUCKET = os.environ.get('RECIPE_BUCKET')
INFRASTRUCTURE_CONFIG_ARN = os.environ.get('INFRASTRUCTURE_CONFIG_ARN')
DISTRIBUTION_CONFIG_ARN = os.environ.get('DISTRIBUTION_CONFIG_ARN')
STATE_MACHINE_ARN = os.environ.get('STATE_MACHINE_ARN')
RECIPE_KEY_PATTERN = re.compile(r'^recipes/[A-Za-z0-9._-]{1,200}\.json$')



class ValidationError(Exception):
    """Raised when the request or configuration is invalid."""
    pass


def generate_pipeline_name():
    """Generate a unique name for the pipeline and the execution.

    Returns:
        str: Name in the form ephemeral-{timestamp}-{random}.
    """
    timestamp = int(time.time())
    random_suffix = ''.join(random.choices(string.ascii_lowercase + string.digits, k=8))
    return f"ephemeral-{timestamp}-{random_suffix}"

def validate_env_vars():
    """Check that all required environment variables are set.

    Raises:
        ValidationError: If RECIPE_BUCKET, INFRASTRUCTURE_CONFIG_ARN,
            DISTRIBUTION_CONFIG_ARN, or STATE_MACHINE_ARN is not set.
    """
    if not RECIPE_BUCKET:
        raise ValidationError("RECIPE_BUCKET is missing")
    if not INFRASTRUCTURE_CONFIG_ARN:
        raise ValidationError("INFRASTRUCTURE_CONFIG_ARN is missing")
    if not DISTRIBUTION_CONFIG_ARN:
        raise ValidationError("DISTRIBUTION_CONFIG_ARN is missing")
    if not STATE_MACHINE_ARN:
        raise ValidationError("STATE_MACHINE_ARN is missing")

def validate_input(body):
    """Validate the request body and read the recipe key.

    Args:
        body: Parsed request body.

    Returns:
        str: The recipeKey value, with surrounding whitespace removed.

    Raises:
        ValidationError: If the body is empty, or recipeKey is missing, not a
            string, or doesn't match recipes/<name>.json.
    """
    if not body:
        raise ValidationError("Request body is required")
    
    recipe_key = body.get('recipeKey')
    
    if not recipe_key:
        raise ValidationError("recipeKey parameter is required")
    if not isinstance(recipe_key, str):
        raise ValidationError("recipeKey must be a string")

    recipe_key = recipe_key.strip()
    
    if not RECIPE_KEY_PATTERN.fullmatch(recipe_key):
        raise ValidationError("recipeKey must look like recipes/<name>.json")
    
    return recipe_key

def execute_statemachine(recipe_key):
    """Start a state machine execution for a recipe.

    Args:
        recipe_key: S3 key of the recipe file in the recipe bucket.

    Returns:
        dict: StartExecution response, including executionArn and startDate.

    Raises:
        ClientError: If StartExecution fails, including ExecutionAlreadyExists.
    """
    pipeline_name = generate_pipeline_name()
    logger.info(f"Generated pipeline name: {pipeline_name}")
    
    execution_input = {
        'recipeBucket': RECIPE_BUCKET,
        'recipeKey': recipe_key,
        'pipelineName': pipeline_name,
        'infrastructureConfigurationArn': INFRASTRUCTURE_CONFIG_ARN,
        'distributionConfigurationArn': DISTRIBUTION_CONFIG_ARN
    }
    
    logger.info(f"Starting Step Functions execution with input: {execution_input}")
    response = stepfunctions_client.start_execution(
        stateMachineArn=STATE_MACHINE_ARN,
        name=pipeline_name,
        input=json.dumps(execution_input)
    )

    return response


def lambda_handler(event, context):
    """Handle POST /pipelines.

    Args:
        event: API Gateway proxy event with a JSON body containing recipeKey.
        context: Lambda context object.

    Returns:
        dict: API Gateway response. 202 with executionArn, executionId, and
            startTime, or 400, 409, 500, or 503 with an error message.
    """
    logger.info(
        "Trigger Lambda invoked: requestId=%s",
        event.get('requestContext', {}).get('requestId')
    )
    
    status_code = 500
    error = "Internal server error"
    message = "An unexpected error occurred while processing your request"
    
    try:
        try:
            validate_env_vars()
        except ValidationError as e:
            logger.error(f"Missing required environment variables: {e}")

            status_code = 500
            error = "Internal configuration error"
            message = "Lambda function is not properly configured"
            raise


        try:
            body = json.loads(event.get('body', '{}'))
            recipe_key = validate_input(body)
        except json.JSONDecodeError as e:
            logger.error(f"Invalid JSON in request body: {e}")
            
            status_code = 400
            error = "Invalid JSON in request body"
            message = str(e)
            raise
        except ValidationError as e:
            logger.error(f"Input validation failed: {e}")
            
            status_code = 400
            error = "Invalid input"
            message = str(e)
            raise
        
        try:
            response = execute_statemachine(recipe_key)
        except stepfunctions_client.exceptions.ExecutionAlreadyExists as e:
            logger.error(f"Execution already exists: {e}")

            status_code = 409
            error = "Execution already exists"
            message = "A pipeline with this name is already running. Please try again."
            raise
        except ClientError as e:
            error_code = e.response.get('Error', {}).get('Code', '')
            error_message = e.response.get('Error', {}).get('Message', '')
            
            if error_code == 'InvalidArn':
                logger.error(f"Invalid state machine ARN: {error_message}")
                status_code = 500
                error = "Internal configuration error"
                message = "State machine ARN is invalid"
            elif error_code == 'InvalidExecutionInput':
                logger.error("Step Functions error %s: %s", error_code, error_message)
                status_code = 400
                error = "Invalid input"
                message = "Execution input validation failed"
            elif error_code == 'StateMachineDoesNotExist':
                logger.error(f"State machine does not exist: {error_message}")
                status_code = 500
                error = "Internal configuration error"
                message = "State machine is not properly configured"
            elif error_code == 'ThrottlingException':
                logger.error(f"Step Functions API throttled: {error_message}")
                status_code = 503
                error = "Service temporarily unavailable"
                message = "Too many requests, please try again later"
            else:
                logger.error("Step Functions error %s: %s", error_code, error_message, exc_info=True)
                status_code = 500
                error = "Internal server error"
                message = "Failed to start execution"
            raise
        
        execution_arn = response['executionArn']
        execution_id = execution_arn.split(':')[-1]
        start_time = response['startDate'].isoformat()
        
        logger.info(f"Step Functions execution started: {execution_arn}")
        
        result = {
            'executionArn': execution_arn,
            'executionId': execution_id,
            'startTime': start_time
        }
        
        
        return {
            'statusCode': 202,
            'headers': {'Content-Type': 'application/json'},
            'body': json.dumps(result)
        }
    
    except Exception as e:
        logger.error(f"Unexpected error: {e}", exc_info=True)
        return {
            'statusCode': status_code,
            'headers': {'Content-Type': 'application/json'},
            'body': json.dumps({
                'error': error,
                'message': message
            })
        }
