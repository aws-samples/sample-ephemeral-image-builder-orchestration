"""Creates the ephemeral Image Builder components, recipe, and pipeline for one execution."""
import logging
import os
import boto3
from botocore.exceptions import ClientError
from aws_xray_sdk.core import patch_all

patch_all()

from recipe_service import retrieve_recipe_from_s3
from component_service import create_components_from_recipe
from pipeline_service import create_imagebuilder_recipe, create_imagebuilder_pipeline

logger = logging.getLogger()
logger.setLevel(os.environ.get('LOG_LEVEL', 'INFO'))

s3_client = boto3.client('s3')
imagebuilder_client = boto3.client('imagebuilder')


def lambda_handler(event, context):
    """Create the components, image recipe, and image pipeline for a recipe file.

    Args:
        event: Step Functions input with recipeBucket, recipeKey, pipelineName,
            infrastructureConfigurationArn, distributionConfigurationArn, and
            executionId.
        context: Lambda context object.

    Returns:
        dict: pipelineArn, recipeArn, and componentArns.

    Raises:
        ValueError: If a required input field is missing, or the recipe or a
            component is missing or invalid.
        RetryableException: If a transient Image Builder error persists after 3
            attempts.
        ClientError: For any other S3 or Image Builder error.
    """
    logger.info(
        "Create Pipeline Lambda invoked: executionId=%s recipeKey=%s",
        event.get('executionId'), event.get('recipeKey')
    )
    
    try:
        recipe_bucket = event['recipeBucket']
        recipe_key = event['recipeKey']
        pipeline_name = event['pipelineName']
        infrastructure_config_arn = event['infrastructureConfigurationArn']
        distribution_config_arn = event['distributionConfigurationArn']
        execution_id = event['executionId']
    except KeyError as e:
        error_msg = f"Missing required input parameter: {str(e)}"
        logger.error(error_msg)
        raise ValueError(error_msg)
    
    logger.info(f"Creating pipeline: {pipeline_name} from recipe: s3://{recipe_bucket}/{recipe_key}")
    
    try:
        recipe = retrieve_recipe_from_s3(recipe_bucket, recipe_key)
        logger.info(f"Retrieved recipe: {recipe['name']} version {recipe['version']}")
    except Exception as e:
        error_msg = f"Failed to retrieve recipe: {str(e)}"
        logger.error(error_msg, exc_info=True)
        raise
    
    try:
        component_arns = create_components_from_recipe(
            recipe_bucket=recipe_bucket,
            recipe=recipe,
            execution_id=execution_id
        )
        logger.info(f"Created {len(component_arns)} components")
    except Exception as e:
        error_msg = f"Failed to create components: {str(e)}"
        logger.error(error_msg, exc_info=True)
        raise
    
    try:
        recipe_arn = create_imagebuilder_recipe(
            recipe=recipe,
            component_arns=component_arns,
            execution_id=execution_id
        )
        logger.info(f"Created recipe: {recipe_arn}")
    except Exception as e:
        error_msg = f"Failed to create Image Builder recipe: {str(e)}"
        logger.error(error_msg, exc_info=True)
        raise
    
    try:
        pipeline_arn = create_imagebuilder_pipeline(
            pipeline_name=pipeline_name,
            recipe_arn=recipe_arn,
            infrastructure_config_arn=infrastructure_config_arn,
            distribution_config_arn=distribution_config_arn,
            execution_id=execution_id
        )
        logger.info(f"Created pipeline: {pipeline_arn}")
    except Exception as e:
        error_msg = f"Failed to create Image Builder pipeline: {str(e)}"
        logger.error(error_msg, exc_info=True)
        raise
    
    result = {
        'pipelineArn': pipeline_arn,
        'recipeArn': recipe_arn,
        'componentArns': component_arns
    }
    
    logger.info("Pipeline creation completed: pipelineArn=%s", pipeline_arn)
    return result
