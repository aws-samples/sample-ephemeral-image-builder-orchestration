"""Creates Image Builder image recipes and pipelines."""
import logging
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

imagebuilder_client = boto3.client('imagebuilder')


class RetryableException(Exception):
    """Raised for transient errors that should be retried."""
    pass


@retry(
    retry=retry_if_exception_type(RetryableException),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=2) + wait_random(0, 1),
    before_sleep=before_sleep_log(logger, logging.WARNING),
    reraise=True,
)
def create_imagebuilder_recipe(
    recipe: dict,
    component_arns: list,
    execution_id: str
) -> str:
    """Create an image recipe, retrying transient errors.

    Args:
        recipe: Parsed recipe file.
        component_arns: Component ARNs, in the order they run.
        execution_id: Execution ID, added to the recipe as a tag.

    Returns:
        str: Image recipe ARN.

    Raises:
        RetryableException: If throttling or a service error persists after 3
            attempts.
        ValueError: If Image Builder rejects the parameters, or a recipe with
            this name already exists. Also raised if the version is not a valid
            semantic version.
        ClientError: For any other Image Builder error.
    """
    try:
        timestamp = int(time.time())
        recipe_name = f"{recipe['name']}-{timestamp}"
        
        components = [{'componentArn': arn} for arn in component_arns]
        
        logger.info(f"Creating Image Builder recipe: {recipe_name}")
        create_response = imagebuilder_client.create_image_recipe(
            name=recipe_name,
            description=recipe['description'],
            semanticVersion=recipe['version'],
            components=components,
            parentImage=recipe['parentImage'],
            tags={
                'Ephemeral': 'true',
                'ExecutionId': execution_id,
                'CreatedBy': 'ephemeral-orchestration'
            }
        )
        
        recipe_arn = create_response['imageRecipeArn']
        logger.info(f"Created Image Builder recipe: {recipe_arn}")
        return recipe_arn
        
    except ClientError as e:
        error_code = e.response.get('Error', {}).get('Code', '')
        error_message = e.response.get('Error', {}).get('Message', '')
        
        if error_code in ['ThrottlingException', 'ServiceException', 'ServiceUnavailableException']:
            logger.warning(f"Retryable error creating recipe: {error_code}")
            raise RetryableException(f"Recipe creation failed: {error_message}") from e
        elif error_code == 'InvalidParameterException':
            error_msg = f"Invalid recipe parameters: {error_message}"
            logger.error(error_msg)
            raise ValueError(error_msg) from e
        elif error_code == 'ResourceAlreadyExistsException':
            error_msg = f"Recipe {recipe_name} already exists: {error_message}"
            logger.error(error_msg)
            raise ValueError(error_msg) from e
        elif error_code == 'InvalidVersionNumberException':
            error_msg = f"Invalid semantic version '{recipe['version']}': {error_message}"
            logger.error(error_msg)
            raise ValueError(error_msg) from e
        else:
            logger.error(f"Non-retryable error creating recipe: {error_code}", exc_info=True)
            raise


@retry(
    retry=retry_if_exception_type(RetryableException),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=2) + wait_random(0, 1),
    before_sleep=before_sleep_log(logger, logging.WARNING),
    reraise=True,
)
def create_imagebuilder_pipeline(
    pipeline_name: str,
    recipe_arn: str,
    infrastructure_config_arn: str,
    distribution_config_arn: str,
    execution_id: str
) -> str:
    """Create an image pipeline, retrying transient errors.

    Args:
        pipeline_name: Unique pipeline name.
        recipe_arn: Image recipe ARN.
        infrastructure_config_arn: Infrastructure configuration ARN.
        distribution_config_arn: Distribution configuration ARN.
        execution_id: Execution ID, added to the pipeline as a tag.

    Returns:
        str: Image pipeline ARN.

    Raises:
        RetryableException: If throttling or a service error persists after 3
            attempts.
        ValueError: If Image Builder rejects the parameters, or a pipeline with
            this name already exists. Also raised if a referenced resource
            doesn't exist.
        ClientError: For any other Image Builder error.
    """
    try:
        logger.info(f"Creating Image Builder pipeline: {pipeline_name}")
        create_response = imagebuilder_client.create_image_pipeline(
            name=pipeline_name,
            description=f"Ephemeral pipeline for execution {execution_id}",
            imageRecipeArn=recipe_arn,
            infrastructureConfigurationArn=infrastructure_config_arn,
            distributionConfigurationArn=distribution_config_arn,
            status='ENABLED',
            tags={
                'Ephemeral': 'true',
                'ExecutionId': execution_id,
                'CreatedBy': 'ephemeral-orchestration'
            }
        )
        
        pipeline_arn = create_response['imagePipelineArn']
        logger.info(f"Created Image Builder pipeline: {pipeline_arn}")
        return pipeline_arn
        
    except ClientError as e:
        error_code = e.response.get('Error', {}).get('Code', '')
        error_message = e.response.get('Error', {}).get('Message', '')
        
        if error_code in ['ThrottlingException', 'ServiceException', 'ServiceUnavailableException']:
            logger.warning(f"Retryable error creating pipeline: {error_code}")
            raise RetryableException(f"Pipeline creation failed: {error_message}") from e
        elif error_code == 'InvalidParameterException':
            error_msg = f"Invalid pipeline parameters: {error_message}"
            logger.error(error_msg)
            raise ValueError(error_msg) from e
        elif error_code == 'ResourceAlreadyExistsException':
            error_msg = f"Pipeline {pipeline_name} already exists: {error_message}"
            logger.error(error_msg)
            raise ValueError(error_msg) from e
        elif error_code == 'ResourceNotFoundException':
            error_msg = f"Referenced resource not found (recipe, infrastructure, or distribution config): {error_message}"
            logger.error(error_msg)
            raise ValueError(error_msg) from e
        else:
            logger.error(f"Non-retryable error creating pipeline: {error_code}", exc_info=True)
            raise
