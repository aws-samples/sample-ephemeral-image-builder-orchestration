"""Handles GET /pipelines/{executionId} and returns the Step Functions execution status."""
import json
import logging
import os
import re
import boto3
from botocore.exceptions import ClientError
from aws_xray_sdk.core import patch_all

patch_all()

logger = logging.getLogger()
logger.setLevel(os.environ.get('LOG_LEVEL', 'INFO'))

stepfunctions_client = boto3.client('stepfunctions')

STATE_MACHINE_ARN = os.environ.get('STATE_MACHINE_ARN')
EXECUTION_ID_PATTERN = re.compile(r'^ephemeral-\d{10}-[a-z0-9]{8}$')


class ValidationError(Exception):
    """Raised when the request or configuration is invalid."""
    pass


def validate_env_vars():
    """Check that the STATE_MACHINE_ARN environment variable is set.

    Raises:
        ValidationError: If STATE_MACHINE_ARN is not set.
    """
    if not STATE_MACHINE_ARN:
        raise ValidationError("STATE_MACHINE_ARN is missing")

def validate_input(event):
    """Read the execution ID from the request path.

    Args:
        event: API Gateway proxy event.

    Returns:
        str: The executionId path parameter.

    Raises:
        ValidationError: If the executionId path parameter is missing or
            doesn't match the format of the IDs returned by POST /pipelines.
    """
    path_parameters = event.get('pathParameters') or {}
    execution_id = path_parameters.get('executionId')
    
    if not execution_id:
        raise ValidationError("executionId path parameter is required")
    if not EXECUTION_ID_PATTERN.fullmatch(execution_id):
        raise ValidationError("executionId format is invalid")
    
    return execution_id


def get_account_id(context):
    """Read the AWS account ID from the function ARN.

    Args:
        context: Lambda context object.

    Returns:
        str: AWS account ID.
    """
    return context.invoked_function_arn.split(':')[4]

def get_execution_arn(execution_id, account_id):
    """Build the Step Functions execution ARN for an execution ID.

    Args:
        execution_id: Execution name returned by POST /pipelines.
        account_id: AWS account ID.

    Returns:
        str: Execution ARN in the state machine's account and Region.
    """
    region = os.environ.get('AWS_REGION')
    
    state_machine_name = STATE_MACHINE_ARN.split(':')[-1]
    
    return f"arn:aws:states:{region}:{account_id}:execution:{state_machine_name}:{execution_id}"
    
def get_execution_status(execution_arn):
    """Describe a Step Functions execution.

    Args:
        execution_arn: Execution ARN.

    Returns:
        dict: DescribeExecution response, including status, startDate,
            stopDate, and output.

    Raises:
        ClientError: If the execution doesn't exist, the ARN is invalid, or the
            request is throttled.
    """
    
    response = stepfunctions_client.describe_execution(
        executionArn=execution_arn
    )
    
    return response


def parse_execution_output(output_str):
    """Parse the execution output.

    Args:
        output_str: Execution output as a JSON string.

    Returns:
        dict: Parsed output, or None if the output is empty or not valid JSON.
    """
    if not output_str:
        return None
    
    try:
        return json.loads(output_str)
    except json.JSONDecodeError as e:
        logger.warning(f"Failed to parse execution output: {e}")
        return None

def get_result(execution_arn, response):
    """Build the API response body from a DescribeExecution response.

    Args:
        execution_arn: Execution ARN.
        response: DescribeExecution response.

    Returns:
        dict: executionArn, status, and startTime, plus stopTime and output
            when the execution has finished.
    """
    status = response['status']
    logger.info(f"Execution status retrieved successfully: {status}")

    result = {
        'executionArn': execution_arn,
        'status': status,
        'startTime': response['startDate'].isoformat()
    }
    
    stop_time = response.get('stopDate')
    if stop_time:
        result['stopTime'] = stop_time.isoformat()
    
    output_str = response.get('output')
    if output_str:
        parsed_output = parse_execution_output(output_str)
        if parsed_output:
            result['output'] = parsed_output
    
    return result
    

def lambda_handler(event, context):
    """Handle GET /pipelines/{executionId}.

    Args:
        event: API Gateway proxy event with the executionId path parameter.
        context: Lambda context object.

    Returns:
        dict: API Gateway response. 200 with the execution status, or 400, 404,
            500, or 503 with an error message.
    """
    logger.info(
        "Status Lambda invoked: requestId=%s",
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
            execution_id = validate_input(event)
        except ValidationError as e:
            logger.error(f"Input validation failed: {e}")
            
            status_code = 400
            error = "Invalid request"
            message = str(e)
            raise
        
        try:
            account_id = get_account_id(context)
            execution_arn = get_execution_arn(execution_id, account_id)
            logger.info(f"Constructed execution ARN: {execution_arn}")

            response = get_execution_status(execution_arn)
        except ClientError as e:
            error_code = e.response.get('Error', {}).get('Code', '')
            error_message = e.response.get('Error', {}).get('Message', '')
            
            if error_code == 'ExecutionDoesNotExist':
                logger.warning(f"Execution not found for ID: {execution_id}")
                
                status_code = 404
                error = "Execution not found"
                message = f"No execution found with ID: {execution_id}"
                raise
            elif error_code == 'InvalidArn':
                logger.error(f"Invalid execution ARN: {error_message}")
                
                status_code = 400
                error = "Invalid execution ID"
                message = f"The execution ID format is invalid: {execution_id}"
                raise
            elif error_code == 'ThrottlingException':
                logger.error(f"Step Functions API throttled: {error_message}")
                
                status_code = 503
                error = "Service temporarily unavailable"
                message = "Too many requests, please try again later"
                raise
            else:
                logger.error("Step Functions error %s: %s", error_code, error_message, exc_info=True)
                status_code = 500
                error = "Internal server error"
                message = "Failed to retrieve execution status"
                raise
        
        result = get_result(execution_arn, response)
        
        logger.info("Status Lambda completed: status=%s", result['status'])
        
        return {
            'statusCode': 200,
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
