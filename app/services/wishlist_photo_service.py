import uuid

from app.services import image_service
from app.services.image_service import MAX_UPLOAD_BYTES, MEDIA_TYPE


def photo_url_prefix() -> str | None:
    prefix = image_service.api_url("/couple/wishlists/photos/")
    return prefix if prefix and len(prefix) + 36 <= 2048 else None


def prepare_photo(data: bytes) -> bytes:
    return image_service.prepare_image(data, kind="wishlist_photo")


def photo_not_found():
    return image_service.image_not_found("wishlist_photo")


def storage_unconfigured():
    return image_service.storage_unconfigured("wishlist_photo")


def store_photo(photo_id: uuid.UUID, data: bytes) -> None:
    image_service.store_image(f"wishlists/{photo_id}.webp", data, kind="wishlist_photo")


def read_photo(photo_id: uuid.UUID) -> bytes:
    return image_service.read_image(f"wishlists/{photo_id}.webp", kind="wishlist_photo")


def discard_photo(photo_id: uuid.UUID) -> None:
    image_service.discard_image(f"wishlists/{photo_id}.webp", kind="wishlist_photo")
