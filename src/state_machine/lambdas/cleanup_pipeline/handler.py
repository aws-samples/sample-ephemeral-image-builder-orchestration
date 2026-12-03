"""Deletes the ephemeral Image Builder pipeline, recipe, and components."""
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


class RetryableException(Exception):
    """Raised for transient errors that should be retried."""
    pass


class ValidationException(Exception):
    """Raised for invalid input."""
    pass


@retry(
    retry=retry_if_exception_type(RetryableException),
    stop=stop_after_attempt(5),
    wait=wait_exponential(multiplier=2) + wait_random(0, 1),
    before_sleep=before_sleep_log(logger, logging.WARNING),
    reraise=True,
)
def delete_pipeline_with_retry(pipeline_arn):
    """Delete an image pipeline, retrying transient errors.

    A pipeline that no longer exists is treated as deleted.

    Args:
        pipeline_arn: Image pipeline ARN.

    Raises:
        RetryableException: If throttling, ResourceInUseException, or a service
            error persists after 5 attempts.
        ValidationException: If Image Builder rejects the ARN.
        ClientError: For any other Image Builder error.
    """
    try:
        logger.info(f"Deleting pipeline: {pipeline_arn}")
        imagebuilder_client.delete_image_pipeline(imagePipelineArn=pipeline_arn)
        logger.info(f"Successfully deleted pipeline: {pipeline_arn}")
    except ClientError as e:
        error_code = e.response.get('Error', {}).get('Code', '')
        error_message = e.response.get('Error', {}).get('Message', '')
        
        if error_code in ['ThrottlingException', 'ResourceInUseException', 'ServiceException']:
            logger.warning(f"Retryable error deleting pipeline: {error_code}")
            raise RetryableException(f"Pipeline deletion failed: {error_message}") from e
        elif error_code == 'ResourceNotFoundException':
            logger.info(f"Pipeline already deleted: {pipeline_arn}")
        elif error_code == 'InvalidParameterException':
            error_msg = f"Invalid pipeline ARN: {error_message}"
            logger.error(error_msg)
            raise ValidationException(error_msg) from e
        else:
            logger.error(f"Non-retryable error deleting pipeline: {error_code}", exc_info=True)
            raise


@retry(
    retry=retry_if_exception_type(RetryableException),
    stop=stop_after_attempt(5),
    wait=wait_exponential(multiplier=2) + wait_random(0, 1),
    before_sleep=before_sleep_log(logger, logging.WARNING),
    reraise=True,
)
def delete_recipe_with_retry(recipe_arn):
    """Delete an image recipe, retrying transient errors.

    A recipe that no longer exists is treated as deleted.

    Args:
        recipe_arn: Image recipe ARN.

    Raises:
        RetryableException: If throttling, ResourceInUseException, or a service
            error persists after 5 attempts.
        ValidationException: If Image Builder rejects the ARN.
        ClientError: For any other Image Builder error.
    """
    try:
        logger.info(f"Deleting recipe: {recipe_arn}")
        imagebuilder_client.delete_image_recipe(imageRecipeArn=recipe_arn)
        logger.info(f"Successfully deleted recipe: {recipe_arn}")
    except ClientError as e:
        error_code = e.response.get('Error', {}).get('Code', '')
        error_message = e.response.get('Error', {}).get('Message', '')
        
        if error_code in ['ThrottlingException', 'ResourceInUseException', 'ServiceException']:
            logger.warning(f"Retryable error deleting recipe: {error_code}")
            raise RetryableException(f"Recipe deletion failed: {error_message}") from e
        elif error_code == 'ResourceNotFoundException':
            logger.info(f"Recipe already deleted: {recipe_arn}")
        elif error_code == 'InvalidParameterException':
            error_msg = f"Invalid recipe ARN: {error_message}"
            logger.error(error_msg)
            raise ValidationException(error_msg) from e
        else:
            logger.error(f"Non-retryable error deleting recipe: {error_code}", exc_info=True)
            raise


@retry(
    retry=retry_if_exception_type(RetryableException),
    stop=stop_after_attempt(5),
    wait=wait_exponential(multiplier=2) + wait_random(0, 1),
    before_sleep=before_sleep_log(logger, logging.WARNING),
    reraise=True,
)
def delete_component_with_retry(component_arn):
    """Delete a component build version, retrying transient errors.

    A component that no longer exists is treated as deleted.

    Args:
        component_arn: Component build version ARN.

    Raises:
        RetryableException: If throttling, ResourceInUseException, or a service
            error persists after 5 attempts.
        ValidationException: If Image Builder rejects the ARN.
        ClientError: For any other Image Builder error.
    """
    try:
        logger.info(f"Deleting component: {component_arn}")
        imagebuilder_client.delete_component(componentBuildVersionArn=component_arn)
        logger.info(f"Successfully deleted component: {component_arn}")
    except ClientError as e:
        error_code = e.response.get('Error', {}).get('Code', '')
        error_message = e.response.get('Error', {}).get('Message', '')
        
        if error_code in ['ThrottlingException', 'ResourceInUseException', 'ServiceException']:
            logger.warning(f"Retryable error deleting component: {error_code}")
            raise RetryableException(f"Component deletion failed: {error_message}") from e
        elif error_code == 'ResourceNotFoundException':
            logger.info(f"Component already deleted: {component_arn}")
        elif error_code == 'InvalidParameterException':
            error_msg = f"Invalid component ARN: {error_message}"
            logger.error(error_msg)
            raise ValidationException(error_msg) from e
        else:
            logger.error(f"Non-retryable error deleting component: {error_code}", exc_info=True)
            raise


def lambda_handler(event, context):
    """Delete the ephemeral pipeline, recipe, and components.

    Args:
        event: Step Functions input with pipelineArn, recipeArn, and
            componentArns.
        context: Lambda context object.

    Returns:
        dict: deleted (True if every resource was deleted), deletedResources,
            and failedResources when any deletion failed.

    Raises:
        ValueError: If pipelineArn or recipeArn is missing or isn't an Image
            Builder ARN, or componentArns isn't a list. Deletion errors are
            reported in failedResources instead of raised.
    """
    logger.info("Cleanup Pipeline Lambda invoked: pipelineArn=%s", event.get('pipelineArn'))
    
    try:
        pipeline_arn = event.get('pipelineArn')
        recipe_arn = event.get('recipeArn')
        component_arns = event.get('componentArns', [])
        
        if not pipeline_arn:
            raise ValueError("Missing required input parameter: pipelineArn")
        if not recipe_arn:
            raise ValueError("Missing required input parameter: recipeArn")
        
        if not isinstance(pipeline_arn, str) or not pipeline_arn.startswith('arn:aws:imagebuilder:'):
            raise ValueError(f"Invalid pipeline ARN format: {pipeline_arn}")
        if not isinstance(recipe_arn, str) or not recipe_arn.startswith('arn:aws:imagebuilder:'):
            raise ValueError(f"Invalid recipe ARN format: {recipe_arn}")
        if not isinstance(component_arns, list):
            raise ValueError("componentArns must be a list")
            
    except (KeyError, ValueError) as e:
        error_msg = f"Input validation failed: {str(e)}"
        logger.error(error_msg)
        raise ValueError(error_msg) from e
    
    deleted_resources = []
    deletion_failures = []
    
    # Image Builder requires deleting the pipeline before its recipe, and the recipe before its components
    try:
        delete_pipeline_with_retry(pipeline_arn)
        deleted_resources.append(pipeline_arn)
    except ValidationException as e:
        error_msg = f"Validation error deleting pipeline: {str(e)}"
        logger.error(error_msg)
        deletion_failures.append(pipeline_arn)
    except Exception as e:
        error_msg = f"Failed to delete pipeline after retries: {pipeline_arn}"
        logger.warning(error_msg, exc_info=True)
        deletion_failures.append(pipeline_arn)
    
    try:
        delete_recipe_with_retry(recipe_arn)
        deleted_resources.append(recipe_arn)
    except ValidationException as e:
        error_msg = f"Validation error deleting recipe: {str(e)}"
        logger.error(error_msg)
        deletion_failures.append(recipe_arn)
    except Exception as e:
        error_msg = f"Failed to delete recipe after retries: {recipe_arn}"
        logger.warning(error_msg, exc_info=True)
        deletion_failures.append(recipe_arn)
    
    for component_arn in component_arns:
        try:
            if not isinstance(component_arn, str) or not component_arn.startswith('arn:aws:imagebuilder:'):
                logger.warning(f"Skipping invalid component ARN: {component_arn}")
                deletion_failures.append(component_arn)
                continue
                
            delete_component_with_retry(component_arn)
            deleted_resources.append(component_arn)
        except ValidationException as e:
            error_msg = f"Validation error deleting component: {str(e)}"
            logger.error(error_msg)
            deletion_failures.append(component_arn)
        except Exception as e:
            error_msg = f"Failed to delete component after retries: {component_arn}"
            logger.warning(error_msg, exc_info=True)
            deletion_failures.append(component_arn)
    
    if deletion_failures:
        logger.warning(
            "Cleanup completed with failures. Deleted: %d, Failed: %d, Failed resources: %s",
            len(deleted_resources), len(deletion_failures), deletion_failures
        )
    else:
        logger.info("Cleanup completed successfully. Deleted %d resources.", len(deleted_resources))
    
    result = {
        'deleted': len(deletion_failures) == 0,
        'deletedResources': deleted_resources
    }
    
    if deletion_failures:
        result['failedResources'] = deletion_failures
    
    return result
