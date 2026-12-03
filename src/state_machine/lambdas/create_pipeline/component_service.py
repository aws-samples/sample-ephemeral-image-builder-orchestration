"""Creates Image Builder components from component files in S3."""
import logging
import os
import time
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

logger = logging.getLogger()

s3_client = boto3.client('s3')
imagebuilder_client = boto3.client('imagebuilder')


class RetryableException(Exception):
    """Raised for transient errors that should be retried."""
    pass


def create_components_from_recipe(
    recipe_bucket: str,
    recipe: dict,
    execution_id: str
) -> list:
    """Create a component for each entry in the recipe's components list.

    Args:
        recipe_bucket: S3 bucket that contains the component files.
        recipe: Parsed recipe file.
        execution_id: Execution ID, added to each component as a tag.

    Returns:
        list: Component ARNs, in the order of the recipe's components list.

    Raises:
        ValueError: If an entry has no componentKey, a component file is
            missing or can't be read, or Image Builder rejects a component.
        RetryableException: If a transient Image Builder error persists after 3
            attempts.
        ClientError: For any other S3 or Image Builder error.
    """
    component_arns = []
    timestamp = int(time.time())
    
    for index, component_ref in enumerate(recipe['components']):
        component_key = component_ref.get('componentKey')
        
        if not component_key:
            error_msg = f"Component at index {index} missing 'componentKey' field"
            logger.error(error_msg)
            raise ValueError(error_msg)
        
        try:
            logger.info(f"Retrieving component from s3://{recipe_bucket}/{component_key}")
            response = s3_client.get_object(
                Bucket=recipe_bucket,
                Key=component_key,
                ExpectedBucketOwner=os.environ['EXPECTED_BUCKET_OWNER']
            )
            component_yaml = response['Body'].read().decode('utf-8')
        except ClientError as e:
            error_code = e.response.get('Error', {}).get('Code', '')
            
            if error_code == 'NoSuchKey':
                error_msg = f"Component file not found: s3://{recipe_bucket}/{component_key}"
                logger.error(error_msg)
                raise ValueError(error_msg) from e
            elif error_code == 'AccessDenied':
                error_msg = f"Access denied to component file: s3://{recipe_bucket}/{component_key}"
                logger.error(error_msg)
                raise ValueError(error_msg) from e
            else:
                logger.error(f"S3 error retrieving component: {error_code}", exc_info=True)
                raise
        
        component_name = f"ephemeral-component-{timestamp}-{index}"
        
        try:
            component_arn = create_imagebuilder_component(
                component_name=component_name,
                component_yaml=component_yaml,
                version=recipe['version'],
                execution_id=execution_id
            )
            component_arns.append(component_arn)
        except Exception as e:
            error_msg = f"Failed to create component {component_name}: {str(e)}"
            logger.error(error_msg, exc_info=True)
            raise
    
    return component_arns


@retry(
    retry=retry_if_exception_type(RetryableException),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=2) + wait_random(0, 1),
    before_sleep=before_sleep_log(logger, logging.WARNING),
    reraise=True,
)
def create_imagebuilder_component(
    component_name: str,
    component_yaml: str,
    version: str,
    execution_id: str
) -> str:
    """Create a Linux component, retrying transient errors.

    Args:
        component_name: Unique component name.
        component_yaml: Component document in YAML.
        version: Semantic version for the component.
        execution_id: Execution ID, added to the component as a tag.

    Returns:
        str: Component build version ARN.

    Raises:
        RetryableException: If throttling or a service error persists after 3
            attempts.
        ValueError: If Image Builder rejects the parameters, or a component
            with this name already exists.
        ClientError: For any other Image Builder error.
    """
    try:
        logger.info(f"Creating component: {component_name}")
        
        create_response = imagebuilder_client.create_component(
            name=component_name,
            semanticVersion=version,
            description=f"Ephemeral component for execution {execution_id}",
            platform='Linux',
            data=component_yaml,
            tags={
                'Ephemeral': 'true',
                'ExecutionId': execution_id,
                'CreatedBy': 'ephemeral-orchestration'
            }
        )
        
        component_arn = create_response['componentBuildVersionArn']
        logger.info(f"Created component: {component_arn}")
        
        return component_arn
        
    except ClientError as e:
        error_code = e.response.get('Error', {}).get('Code', '')
        error_message = e.response.get('Error', {}).get('Message', '')
        
        if error_code in ['ThrottlingException', 'ServiceException', 'ServiceUnavailableException']:
            logger.warning(f"Retryable error creating component: {error_code}")
            raise RetryableException(f"Component creation failed: {error_message}") from e
        elif error_code == 'InvalidParameterException':
            error_msg = f"Invalid component definition for {component_name}: {error_message}"
            logger.error(error_msg)
            raise ValueError(error_msg) from e
        elif error_code == 'ResourceAlreadyExistsException':
            error_msg = f"Component {component_name} already exists: {error_message}"
            logger.error(error_msg)
            raise ValueError(error_msg) from e
        else:
            logger.error(f"Non-retryable error creating component: {error_code}", exc_info=True)
            raise
