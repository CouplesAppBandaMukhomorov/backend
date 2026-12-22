from contextlib import closing, contextmanager
from io import BytesIO

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from PIL import Image, ImageOps
from pydantic import HttpUrl, ValidationError

from app.core.config import get_settings
from app.core.errors import ApiError, BadRequest, NotFound

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 16_000_000
FORMATS = ("JPEG", "PNG", "WEBP")
MEDIA_TYPE = "image/webp"
RESPONSE_HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}


def api_url(path: str) -> str | None:
    settings = get_settings()
    try:
        base = HttpUrl(settings.api_server_url)
    except ValidationError:
        return None
    if base.username or base.password or base.query is not None or base.fragment is not None:
        return None
    return f"{str(base).rstrip('/')}{settings.api_v1_prefix}{path}"


def prepare_image(data: bytes, *, kind: str, max_side: int | None = None) -> bytes:
    if len(data) > MAX_UPLOAD_BYTES:
        raise ApiError("Image exceeds 5 MiB", code=f"{kind}_too_large", status_code=413)
    try:
        with Image.open(BytesIO(data), formats=FORMATS) as image:
            if image.width * image.height > MAX_PIXELS or getattr(image, "is_animated", False):
                raise ValueError("Image dimensions or frame count exceed the limit")
            with ImageOps.exif_transpose(image).convert("RGBA") as clean:
                clean.info.clear()
                if max_side is not None:
                    clean.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
                output = BytesIO()
                clean.save(output, "WEBP", quality=85)
                return output.getvalue()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise BadRequest("Invalid or unsupported image", code=f"{kind}_invalid") from exc


def image_not_found(kind: str) -> NotFound:
    return NotFound(f"{kind.replace('_', ' ').capitalize()} not found", code=f"{kind}_not_found")


def storage_unconfigured(kind: str) -> ApiError:
    return ApiError(
        f"{kind.replace('_', ' ').capitalize()} storage is not configured",
        code=f"{kind}_storage_unconfigured",
        status_code=503,
    )


@contextmanager
def image_storage(kind: str):
    settings = get_settings()
    if not (
        settings.wishlist_photo_s3_bucket
        and settings.wishlist_photo_s3_access_key_id
        and settings.wishlist_photo_s3_secret_access_key
    ):
        raise storage_unconfigured(kind)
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
            raise image_not_found(kind) from exc
        raise ApiError(
            f"{kind.replace('_', ' ').capitalize()} storage request failed",
            code=f"{kind}_storage_error",
            status_code=502,
        ) from exc


def store_image(key: str, data: bytes, *, kind: str) -> None:
    with image_storage(kind) as (client, bucket):
        client.put_object(Bucket=bucket, Key=key, Body=data, ContentType=MEDIA_TYPE)


def read_image(key: str, *, kind: str) -> bytes:
    with image_storage(kind) as (client, bucket):
        response = client.get_object(Bucket=bucket, Key=key)
        with closing(response["Body"]) as body:
            return body.read()


def discard_image(key: str, *, kind: str) -> None:
    with image_storage(kind) as (client, bucket):
        client.delete_object(Bucket=bucket, Key=key)
