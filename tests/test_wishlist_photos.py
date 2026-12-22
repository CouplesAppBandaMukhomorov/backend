from io import BytesIO

import pytest
from botocore.exceptions import ClientError
from PIL import Image
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.services import image_service, wishlist_photo_service
from tests.test_wishlists import API, couple_headers, get_folders


class FakeS3:
    def __init__(self):
        self.objects = {}
        self.reject_put = False

    def put_object(self, *, Bucket, Key, Body, ContentType):
        assert Bucket == "photos" and ContentType == "image/webp"
        if self.reject_put:
            raise ClientError({"Error": {"Code": "AccessDenied", "Message": "Denied"}}, "PutObject")
        self.objects[Key] = Body

    def get_object(self, *, Bucket, Key):
        assert Bucket == "photos"
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "Missing"}}, "GetObject")
        return {"Body": BytesIO(self.objects[Key])}

    def delete_object(self, *, Bucket, Key):
        assert Bucket == "photos"
        self.objects.pop(Key, None)

    def close(self):
        pass


@pytest.fixture
def photo_storage(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "api_server_url", "http://testserver")
    monkeypatch.setattr(settings, "wishlist_photo_s3_bucket", "photos")
    monkeypatch.setattr(settings, "wishlist_photo_s3_access_key_id", "test-key")
    monkeypatch.setattr(settings, "wishlist_photo_s3_secret_access_key", "test-secret")
    storage = FakeS3()
    monkeypatch.setattr(image_service.boto3.session.Session, "client", lambda *args, **kwargs: storage)
    return storage


@pytest.fixture
def photo_file():
    with Image.new("RGB", (20, 10), "red") as image:
        output = BytesIO()
        image.save(output, "PNG")
    return {"file": ("sample.png", output.getvalue(), "image/png")}


async def test_photo_access_follows_folder_and_card_visibility(
    client, couple_headers, make_couple, photo_storage, photo_file
):
    owner, partner = couple_headers
    _, outsider, _ = await make_couple("outsider@example.com")
    response = await client.post(f"{API}/photos", headers=owner, files=photo_file)
    assert response.status_code == 201, response.text
    url = response.json()["photo_url"]
    assert url.startswith(f"http://testserver{API}/photos/")
    photo = await client.get(url, headers=owner)
    assert photo.status_code == 200
    assert photo.headers["content-type"] == "image/webp"
    assert photo.headers["cache-control"] == "private, no-store"
    with Image.open(BytesIO(photo.content)) as image:
        assert image.format == "WEBP" and image.size == (20, 10)
    assert (await client.get(url)).status_code == 401
    assert (await client.get(url, headers=partner)).status_code == 404
    assert (await client.get(url, headers=outsider)).status_code == 404
    response = await client.post(
        f"{API}/folders", headers=outsider, json={"title": "Foreign photo", "photo_url": url}
    )
    assert response.status_code == 404
    assert response.json()["code"] == "wishlist_photo_not_found"

    response = await client.post(
        f"{API}/folders", headers=owner, json={"title": "Идеи", "photo_url": url}
    )
    assert response.status_code == 201
    assert response.json()["photo_url"] == url
    folder_id = response.json()["id"]
    folder_path = f"{API}/folders/{folder_id}"
    assert (await client.get(url, headers=partner)).status_code == 200
    assert (await client.patch(folder_path, headers=owner, json={"is_private": True})).status_code == 200
    assert (await client.get(url, headers=partner)).status_code == 404

    response = await client.post(
        f"{API}/cards", headers=owner, json={"folder_id": folder_id, "title": "Идея", "photo_url": url}
    )
    assert response.status_code == 201, response.text
    assert response.json()["photo_url"] == url
    card_path = f"{API}/cards/{response.json()['id']}"
    shared = next(folder for folder in await get_folders(client, owner) if folder["preset"] == "goals")
    assert (await client.patch(card_path, headers=owner, json={"folder_id": shared["id"]})).status_code == 200
    assert (await client.get(url, headers=partner)).status_code == 200

    external = "https://example.com/image.jpg"
    response = await client.patch(card_path, headers=owner, json={"photo_url": external})
    assert response.status_code == 200
    assert response.json()["photo_url"] == external
    assert (await client.get(url, headers=partner)).status_code == 404
    assert (await client.patch(folder_path, headers=owner, json={"photo_url": None})).status_code == 200
    assert (await client.get(url, headers=owner)).status_code == 200
    assert (await client.get(url, headers=partner)).status_code == 404
    photo_storage.objects.clear()
    assert (await client.get(url, headers=owner)).json()["code"] == "wishlist_photo_not_found"


async def test_upload_rejects_bad_files_and_unavailable_storage(
    client, make_couple, register, auth_headers, photo_storage, photo_file, monkeypatch
):
    _, owner, _ = await make_couple()
    single = auth_headers(await register("single@example.com"))
    path = f"{API}/photos"
    assert (await client.post(path, files=photo_file)).status_code == 401
    assert (await client.post(path, headers=single, files=photo_file)).json()["code"] == "couple_not_found"
    assert (await client.post(path, headers=owner, json={})).status_code == 422
    assert (await client.post(path, headers=owner, files=[*photo_file.items()] * 2)).status_code == 400
    response = await client.post(path, headers=owner, files={"file": ("fake.png", b"invalid")})
    assert response.status_code == 400
    assert response.json()["code"] == "wishlist_photo_invalid"
    response = await client.post(
        path, headers=owner, files={"file": ("large.png", b"x" * (wishlist_photo_service.MAX_UPLOAD_BYTES + 1))}
    )
    assert response.status_code == 413
    assert response.json()["code"] == "wishlist_photo_too_large"
    photo_storage.reject_put = True
    response = await client.post(path, headers=owner, files=photo_file)
    assert response.status_code == 502
    assert response.json()["code"] == "wishlist_photo_storage_error"
    monkeypatch.setattr(get_settings(), "wishlist_photo_s3_bucket", "")
    response = await client.post(path, headers=owner, files=photo_file)
    assert response.status_code == 503
    assert response.json()["code"] == "wishlist_photo_storage_unconfigured"
    assert not photo_storage.objects


async def test_failed_metadata_commit_cleans_up_object(
    client, make_couple, photo_storage, photo_file, monkeypatch
):
    _, owner, _ = await make_couple()

    async def fail_commit(self):
        raise SQLAlchemyError("Could not commit test transaction")

    monkeypatch.setattr(AsyncSession, "commit", fail_commit)
    response = await client.post(f"{API}/photos", headers=owner, files=photo_file)
    assert response.status_code == 500
    assert response.json()["code"] == "wishlist_photo_save_failed"
    assert not photo_storage.objects
