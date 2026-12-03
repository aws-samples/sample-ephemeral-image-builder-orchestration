"""Reads and validates recipe files from S3."""
import json
import logging
import os
import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger()

s3_client = boto3.client('s3')


def retrieve_recipe_from_s3(bucket: str, key: str) -> dict:
    """Read a recipe file from S3, then parse and validate it.

    Args:
        bucket: Recipe bucket name.
        key: S3 key of the recipe file.

    Returns:
        dict: Parsed recipe file.

    Raises:
        ValueError: If the file or bucket doesn't exist, access is denied, the
            file isn't valid JSON, or a required field is missing.
        ClientError: For any other S3 error.
    """
    try:
        logger.info(f"Retrieving recipe from s3://{bucket}/{key}")
        response = s3_client.get_object(
            Bucket=bucket,
            Key=key,
            ExpectedBucketOwner=os.environ['EXPECTED_BUCKET_OWNER']
        )
        recipe_content = response['Body'].read().decode('utf-8')
        
        try:
            recipe = json.loads(recipe_content)
        except json.JSONDecodeError as e:
            error_msg = f"Invalid JSON in recipe file s3://{bucket}/{key}: {str(e)}"
            logger.error(error_msg)
            raise ValueError(error_msg) from e
        
        validate_recipe(recipe)
        
        return recipe
        
    except ClientError as e:
        error_code = e.response.get('Error', {}).get('Code', '')
        
        if error_code == 'NoSuchKey':
            error_msg = f"Recipe file not found: s3://{bucket}/{key}"
            logger.error(error_msg)
            raise ValueError(error_msg) from e
        elif error_code == 'AccessDenied':
            error_msg = f"Access denied to recipe file: s3://{bucket}/{key}"
            logger.error(error_msg)
            raise ValueError(error_msg) from e
        elif error_code == 'NoSuchBucket':
            error_msg = f"Recipe bucket does not exist: {bucket}"
            logger.error(error_msg)
            raise ValueError(error_msg) from e
        else:
            logger.error(f"S3 error retrieving recipe: {error_code}", exc_info=True)
            raise


def validate_recipe(recipe: dict) -> None:
    """Check that the recipe has every required field.

    Args:
        recipe: Parsed recipe file.

    Raises:
        ValueError: If name, version, description, parentImage, or components
            is missing.
    """
    required_fields = ['name', 'version', 'description', 'parentImage', 'components']
    for field in required_fields:
        if field not in recipe:
            raise ValueError(f"Recipe missing required field: {field}")
