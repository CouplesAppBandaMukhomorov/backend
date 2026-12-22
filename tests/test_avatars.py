import asyncio
from io import BytesIO

import pytest
from PIL import Image
from sqlalchemy import update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.base import utcnow
from app.models.invitation import Invitation
from app.services.image_service import MAX_UPLOAD_BYTES
from tests.test_wishlist_photos import photo_file, photo_storage

ME = "/api/v1/users/me"
UPLOAD = f"{ME}/avatar"
INVITATIONS = "/api/v1/invitations"


async def test_upload_and_replace_avatar_without_couple(client, register, auth_headers, photo_storage, photo_file):
    headers = auth_headers(await register("single@example.com"))
    assert (await client.post(UPLOAD, files=photo_file)).status_code == 401
    with Image.new("RGB", (800, 400), "red") as image:
        original = BytesIO()
        exif = Image.Exif()
        exif[270] = "Private caption"
        image.save(original, "JPEG", exif=exif)

    upload = await client.post(UPLOAD, headers=headers, files={"file": ("avatar.jpg", original.getvalue())})
    assert upload.status_code == 201, upload.text
    url = upload.json()["avatar_url"]
    profile = (await client.get(ME, headers=headers)).json()
    user_id = profile["id"]
    assert profile["avatar_url"] == url
    avatar_id = url.rsplit("/", 1)[-1]
    assert set(photo_storage.objects) == {f"avatars/{user_id}/{avatar_id}.webp"}

    assert (await client.get(url)).status_code == 401
    photo = await client.get(url, headers=headers)
    assert photo.status_code == 200
    assert photo.headers["content-type"] == "image/webp"
    assert photo.headers["cache-control"] == "private, no-store"
    with Image.open(BytesIO(photo.content)) as image:
        assert image.format == "WEBP"
        assert image.size == (512, 256)
        assert not image.getexif()

    unchanged = await client.patch(ME, headers=headers, json={"avatar_url": url})
    assert unchanged.json()["avatar_url"] == url
    assert (await client.get(url, headers=headers)).status_code == 200

    replacement = await client.post(UPLOAD, headers=headers, files=photo_file)
    replacement_url = replacement.json()["avatar_url"]
    assert replacement_url != url
    assert (await client.get(url, headers=headers)).status_code == 404
    assert len(photo_storage.objects) == 1

    external_url = "https://example.com/avatar.png"
    external = await client.patch(ME, headers=headers, json={"avatar_url": external_url})
    assert external.json()["avatar_url"] == external_url
    assert (await client.get(replacement_url, headers=headers)).status_code == 404
    assert not photo_storage.objects

    assert (await client.post(UPLOAD, headers=headers, files=photo_file)).status_code == 201
    cleared = await client.patch(ME, headers=headers, json={"avatar_url": None})
    assert cleared.json()["avatar_url"] is None
    assert not photo_storage.objects


@pytest.mark.parametrize("end_invitation", ["accept", "cancel", "expire"])
async def test_avatar_access_follows_current_partner_and_invitation(
    client, make_couple, register, auth_headers, session_factory, photo_storage, photo_file, end_invitation
):
    _, owner, couple = await make_couple()
    recipient = auth_headers(await register("recipient@example.com"))
    url = (await client.post(UPLOAD, headers=owner, files=photo_file)).json()["avatar_url"]
    code = (await client.post(INVITATIONS, headers=owner)).json()["code"]
    invitation_path = f"{INVITATIONS}/{code}"
    preview = await client.get(invitation_path, headers=recipient)
    invitation_url = preview.json()["inviter"]["avatar_url"]
    assert "/invitations/" in invitation_url
    assert (await client.get(url, headers=recipient)).status_code == 404
    assert (await client.get(invitation_url)).status_code == 401
    assert (await client.get(invitation_url, headers=recipient)).status_code == 200
    wrong_code_url = invitation_url.replace(f"/{code}/", "/BADCODE1/")
    assert (await client.get(wrong_code_url, headers=recipient)).json()["code"] == "avatar_not_found"

    # Replacing an upload revokes its invitation URL while the code remains active.
    url = (await client.post(UPLOAD, headers=owner, files=photo_file)).json()["avatar_url"]
    assert (await client.get(invitation_url, headers=recipient)).status_code == 404
    preview = await client.get(invitation_path, headers=recipient)
    invitation_url = preview.json()["inviter"]["avatar_url"]
    assert (await client.get(invitation_url, headers=recipient)).status_code == 200

    if end_invitation == "accept":
        accepted = await client.post(f"{invitation_path}/accept", headers=recipient)
        assert accepted.status_code == 200
        member = next(
            member for member in accepted.json()["couple"]["members"]
            if member["id"] == couple["members"][0]["id"]
        )
        assert member["avatar_url"] == url
        assert (await client.get(url, headers=recipient)).status_code == 200
        assert (await client.delete("/api/v1/couples/me", headers=recipient)).status_code == 204
    elif end_invitation == "cancel":
        assert (await client.delete(invitation_path, headers=owner)).status_code == 204
    else:
        async with session_factory() as db:
            await db.execute(update(Invitation).where(Invitation.code == code).values(expires_at=utcnow()))
            await db.commit()

    assert (await client.get(invitation_url, headers=recipient)).status_code == 404
    assert (await client.get(url, headers=recipient)).status_code == 404
    assert (await client.get(url, headers=owner)).status_code == 200
    assert (await client.get(invitation_path, headers=recipient)).json()["inviter"]["avatar_url"] is None


@pytest.mark.parametrize("commit_reached_database", [False, True])
async def test_failed_upload_preserves_the_committed_avatar(
    client, register, auth_headers, photo_storage, photo_file, monkeypatch, commit_reached_database
):
    headers = auth_headers(await register("single@example.com"))
    old_url = (await client.post(UPLOAD, headers=headers, files=photo_file)).json()["avatar_url"]
    assert (await client.post(UPLOAD, headers=headers, json={})).status_code == 422
    assert (await client.post(UPLOAD, headers=headers, files=list(photo_file.items()) * 2)).status_code == 400
    invalid = await client.post(UPLOAD, headers=headers, files={"file": ("fake.webp", b"invalid")})
    assert invalid.json()["code"] == "avatar_invalid"
    too_large = await client.post(
        UPLOAD, headers=headers, files={"file": ("large.png", b"x" * (MAX_UPLOAD_BYTES + 1))}
    )
    assert too_large.status_code == 413
    with monkeypatch.context() as patch:
        patch.setattr(photo_storage, "reject_put", True)
        assert (await client.post(UPLOAD, headers=headers, files=photo_file)).status_code == 502
    with monkeypatch.context() as patch:
        patch.setattr(get_settings(), "wishlist_photo_s3_bucket", "")
        assert (await client.post(UPLOAD, headers=headers, files=photo_file)).status_code == 503

    commit = AsyncSession.commit

    async def fail_commit(self):
        if commit_reached_database:
            await commit(self)
        raise SQLAlchemyError("Could not commit test transaction")

    monkeypatch.setattr(AsyncSession, "commit", fail_commit)
    rejected = await client.post(UPLOAD, headers=headers, files=photo_file)
    assert rejected.status_code == 500
    assert rejected.json()["code"] == "avatar_save_failed"
    assert len(photo_storage.objects) == 1
    active_url = (await client.get(ME, headers=headers)).json()["avatar_url"]
    assert (active_url != old_url) == commit_reached_database
    assert (await client.get(active_url, headers=headers)).status_code == 200


async def test_concurrent_uploads_leave_only_current_avatar(
    client, register, auth_headers, photo_storage, photo_file, test_engine
):
    if test_engine.dialect.name != "postgresql":
        pytest.skip("This test requires PostgreSQL row locks")

    headers = auth_headers(await register("single@example.com"))
    uploads = await asyncio.gather(
        client.post(UPLOAD, headers=headers, files=photo_file),
        client.post(UPLOAD, headers=headers, files=photo_file),
    )
    assert all(upload.status_code == 201 for upload in uploads)
    urls = {upload.json()["avatar_url"] for upload in uploads}
    assert len(urls) == 2
    active_url = (await client.get(ME, headers=headers)).json()["avatar_url"]
    assert active_url in urls
    assert (await client.get(active_url, headers=headers)).status_code == 200
    urls.remove(active_url)
    assert (await client.get(urls.pop(), headers=headers)).status_code == 404
    assert len(photo_storage.objects) == 1
