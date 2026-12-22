import uuid
from contextlib import closing, contextmanager
from io import BytesIO

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from PIL import Image, ImageOps
from pydantic import ValidationError

from app.core.config import get_settings
from app.core.errors import ApiError, BadRequest, NotFound
from app.schemas.wishlist import HTTP_URL

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 16_000_000
FORMATS = ("JPEG", "PNG", "WEBP")
MEDIA_TYPE = "image/webp"


def photo_url_prefix() -> str | None:
    settings = get_settings()
    try:
        base = HTTP_URL.validate_python(settings.api_server_url)
    except ValidationError:
        return None
    if base.username or base.password or base.query is not None or base.fragment is not None:
        return None
    prefix = f"{str(base).rstrip('/')}{settings.api_v1_prefix}/couple/wishlists/photos/"
    return prefix if len(prefix) + 36 <= 2048 else None


def prepare_photo(data: bytes) -> bytes:
    if len(data) > MAX_UPLOAD_BYTES:
        raise ApiError("Image exceeds 5 MiB", code="wishlist_photo_too_large", status_code=413)
    try:
        with Image.open(BytesIO(data), formats=FORMATS) as image:
            if image.width * image.height > MAX_PIXELS or getattr(image, "is_animated", False):
                raise ValueError("Image dimensions or frame count exceed the limit")
            with ImageOps.exif_transpose(image).convert("RGBA") as clean:
                clean.info.clear()
                output = BytesIO()
                clean.save(output, "WEBP", quality=85)
                return output.getvalue()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise BadRequest("Invalid or unsupported image", code="wishlist_photo_invalid") from exc


def photo_not_found() -> NotFound:
    return NotFound("Wishlist photo not found", code="wishlist_photo_not_found")


def storage_unconfigured() -> ApiError:
    return ApiError(
        "Wishlist photo storage is not configured",
        code="wishlist_photo_storage_unconfigured",
        status_code=503,
    )


@contextmanager
def photo_storage():
    settings = get_settings()
    if not (
        settings.wishlist_photo_s3_bucket
        and settings.wishlist_photo_s3_access_key_id
        and settings.wishlist_photo_s3_secret_access_key
    ):
        raise storage_unconfigured()
    try:
        with closing(boto3.session.Session().client(
            "s3",
            endpoint_url=settings.wishlist_photo_s3_endpoint or None,
            region_name=settings.wishlist_photo_s3_region,
            aws_access_key_id=settings.wishlist_photo_s3_access_key_id,
            aws_secret_access_key=settings.wishlist_photo_s3_secret_access_key,
            config=Config(
                s3={"addressing_style": "path"},
                connect_timeout=3,
                read_timeout=10,
                retries={"mode": "standard", "total_max_attempts": 2},
            ),
        )) as client:
            yield client, settings.wishlist_photo_s3_bucket
    except (BotoCoreError, ClientError, OSError, ValueError) as exc:
        if isinstance(exc, ClientError) and exc.response["Error"]["Code"] == "NoSuchKey":
            raise photo_not_found() from exc
        raise ApiError(
            "Wishlist photo storage request failed",
            code="wishlist_photo_storage_error",
            status_code=502,
        ) from exc


def store_photo(photo_id: uuid.UUID, data: bytes) -> None:
    with photo_storage() as (client, bucket):
        client.put_object(
            Bucket=bucket, Key=f"wishlists/{photo_id}.webp", Body=data, ContentType=MEDIA_TYPE
        )


def read_photo(photo_id: uuid.UUID) -> bytes:
    with photo_storage() as (client, bucket):
        response = client.get_object(Bucket=bucket, Key=f"wishlists/{photo_id}.webp")
        with closing(response["Body"]) as body:
            return body.read()


def discard_photo(photo_id: uuid.UUID) -> None:
    with photo_storage() as (client, bucket):
        client.delete_object(Bucket=bucket, Key=f"wishlists/{photo_id}.webp")
