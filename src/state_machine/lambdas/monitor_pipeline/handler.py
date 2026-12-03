"""Checks the status of an Image Builder image build."""
import logging
import os
import boto3
from botocore.exceptions import ClientError
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
    wait_random,
)
from aws_xray_sdk.core import patch_all

patch_all()

logger = logging.getLogger()
logger.setLevel(os.environ.get('LOG_LEVEL', 'INFO'))

imagebuilder_client = boto3.client('imagebuilder')


class ThrottlingException(Exception):
    """Raised when Image Builder throttles the request, so it can be retried."""
    pass


class ValidationException(Exception):
    """Raised for invalid input."""
    pass


@retry(
    retry=retry_if_exception_type(ThrottlingException),
    stop=stop_after_attempt(5),
    wait=wait_exponential(multiplier=1) + wait_random(0, 1),
    before_sleep=before_sleep_log(logger, logging.WARNING),
    reraise=True,
)
def get_image_status(image_arn):
    """Get an image build version, retrying on throttling.

    Args:
        image_arn: Image build version ARN.

    Returns:
        dict: GetImage response.

    Raises:
        ThrottlingException: If throttling persists after 5 attempts.
        ValidationException: If the ARN is invalid or the image doesn't exist.
        ClientError: For any other Image Builder error.
    """
    try:
        logger.info(f"Calling GetImage API for: {image_arn}")
        response = imagebuilder_client.get_image(imageBuildVersionArn=image_arn)
        return response
    except ClientError as e:
        error_code = e.response.get('Error', {}).get('Code', '')
        error_message = e.response.get('Error', {}).get('Message', '')
        
        if error_code == 'ThrottlingException':
            logger.warning(f"Throttled by Image Builder API, will retry")
            raise ThrottlingException(f"API throttled: {error_message}") from e
        elif error_code == 'InvalidParameterException':
            error_msg = f"Invalid image ARN: {error_message}"
            logger.error(error_msg)
            raise ValidationException(error_msg) from e
        elif error_code == 'ResourceNotFoundException':
            error_msg = f"Image not found: {image_arn}"
            logger.error(error_msg)
            raise ValidationException(error_msg) from e
        else:
            logger.error(f"Non-retryable error: {error_code}", exc_info=True)
            raise


def extract_build_info(response, image_arn):
    """Read the build status and AMI ID from a GetImage response.

    Args:
        response: GetImage response.
        image_arn: Image build version ARN.

    Returns:
        dict: status, amiId (None unless the status is AVAILABLE), and
            imageArn.
    """
    image = response.get('image', {})
    state = image.get('state', {})
    status = state.get('status', 'UNKNOWN')
    
    logger.info(f"Image build status: {status}")
    
    ami_id = None
    if status == 'AVAILABLE':
        output_resources = image.get('outputResources', {})
        amis = output_resources.get('amis', [])
        if amis:
            ami_id = amis[0].get('image')
            logger.info(f"AMI created: {ami_id}")
        else:
            logger.warning("Build status is AVAILABLE but no AMI found in outputResources")
    
    return {
        'status': status,
        'amiId': ami_id,
        'imageArn': image_arn
    }


def lambda_handler(event, context):
    """Check the status of an image build.

    Args:
        event: Step Functions input with imageArn.
        context: Lambda context object.

    Returns:
        dict: status, amiId, and imageArn.

    Raises:
        ValueError: If imageArn is missing or isn't an Image Builder ARN, or
            the image doesn't exist.
        ThrottlingException: If throttling persists after 5 attempts.
        ClientError: For any other Image Builder error.
    """
    logger.info("Monitor Pipeline Lambda invoked: imageArn=%s", event.get('imageArn'))
    
    try:
        image_arn = event.get('imageArn')
        if not image_arn:
            raise ValueError("Missing required input parameter: imageArn")
        
        if not isinstance(image_arn, str) or not image_arn.startswith('arn:aws:imagebuilder:'):
            raise ValueError(f"Invalid image ARN format: {image_arn}")
            
    except (KeyError, ValueError) as e:
        error_msg = f"Input validation failed: {str(e)}"
        logger.error(error_msg)
        raise ValueError(error_msg) from e
    
    logger.info(f"Monitoring image build: {image_arn}")
    
    try:
        response = get_image_status(image_arn)
        
        result = extract_build_info(response, image_arn)
        
        logger.info(
            "Monitor Pipeline completed: status=%s amiId=%s",
            result['status'], result['amiId']
        )
        return result
        
    except ValidationException as e:
        error_msg = f"Validation error: {str(e)}"
        logger.error(error_msg)
        raise ValueError(error_msg) from e
    except Exception as e:
        error_msg = f"Failed to monitor pipeline: {str(e)}"
        logger.error(error_msg, exc_info=True)
        raise
