import uuid

import httpx
import pytest
import respx
from sqlalchemy import select

from app.models.user import User
from app.models.user_consent import UserConsent
from app.services import auth_service
from tests.conftest import GOOGLE_CLIENT_ID, PASSWORD


async def assert_consent(session_factory, email):
    async with session_factory() as db:
        consent = (await db.scalars(select(UserConsent))).one()
        assert consent.user_id == await db.scalar(select(User.id).where(User.email == email))
        assert consent.consent_type == "personal_data"
        assert consent.document_version == "1.0"
        assert consent.accepted_at is not None


@pytest.mark.parametrize("fields", [
    {},
    {"personal_data_consent": True},
    {"document_version": "1.0"},
    {"personal_data_consent": False, "document_version": "1.0"},
    {"personal_data_consent": 1, "document_version": "1.0"},
    {"personal_data_consent": "true", "document_version": "1.0"},
    {"personal_data_consent": True, "document_version": "0.9"},
])
async def test_register_requires_consent(client, session_factory, fields):
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": "alice@example.com", "password": PASSWORD, "display_name": "Alice", **fields},
    )
    assert response.status_code == 422
    async with session_factory() as db:
        assert await db.scalar(select(User.id)) is None
        assert await db.scalar(select(UserConsent.id)) is None


@pytest.mark.parametrize("endpoint", ["register", "google"])
async def test_consent_integrity_error_rolls_back_registration(client, session_factory, monkeypatch, endpoint):
    async def verify_token(token):
        return {"sub": "google-123", "email": "alice@example.com"}

    def invalid_consent(**fields):
        fields["consent_type"] = None
        return UserConsent(**fields)

    monkeypatch.setattr(auth_service, "verify_id_token", verify_token)
    monkeypatch.setattr(auth_service, "UserConsent", invalid_consent)
    payload = {"personal_data_consent": True, "document_version": "1.0"}
    if endpoint == "register":
        payload.update(email="alice@example.com", password=PASSWORD, display_name="Alice")
    else:
        payload.update(id_token="fake-token")
    response = await client.post(f"/api/v1/auth/{endpoint}", json=payload)
    assert response.status_code == 500
    assert response.json()["code"] == "account_save_failed"
    async with session_factory() as db:
        assert await db.scalar(select(User.id)) is None
        assert await db.scalar(select(UserConsent.id)) is None


async def test_register_returns_tokens_and_profile(client, register, auth_headers, session_factory):
    tokens = await register("alice@example.com", display_name="Alice")

    assert tokens["token_type"] == "bearer"
    assert tokens["access_token"]
    assert tokens["refresh_token"]

    response = await client.get("/api/v1/users/me", headers=auth_headers(tokens))
    assert response.status_code == 200
    body = response.json()
    assert body["email"] == "alice@example.com"
    assert body["display_name"] == "Alice"
    await assert_consent(session_factory, "alice@example.com")


async def test_register_rejects_duplicate_email(client, register):
    await register("alice@example.com")

    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "alice@example.com", "password": PASSWORD, "display_name": "Other",
            "personal_data_consent": True, "document_version": "1.0",
        },
    )
    assert response.status_code == 409
    assert response.json()["code"] == "email_already_registered"


async def test_login_success_and_failure(client, register):
    await register("alice@example.com")

    ok = await client.post(
        "/api/v1/auth/login",
        json={"email": "alice@example.com", "password": PASSWORD},
    )
    assert ok.status_code == 200
    assert ok.json()["access_token"]

    bad = await client.post(
        "/api/v1/auth/login",
        json={"email": "alice@example.com", "password": "wrong-password"},
    )
    assert bad.status_code == 401
    assert bad.json()["code"] == "invalid_credentials"


async def test_refresh_issues_new_tokens(client, register):
    tokens = await register("alice@example.com")

    response = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert response.status_code == 200
    assert response.json()["access_token"]


async def test_refresh_rejects_access_token(client, register):
    tokens = await register("alice@example.com")

    response = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": tokens["access_token"]},
    )
    assert response.status_code == 401


async def test_me_requires_token(client):
    response = await client.get("/api/v1/users/me")
    assert response.status_code == 401
    assert response.json()["code"] == "missing_token"


async def test_update_profile(client, register, auth_headers):
    tokens = await register("alice@example.com")

    response = await client.patch(
        "/api/v1/users/me",
        json={"display_name": "Alice Cooper"},
        headers=auth_headers(tokens),
    )
    assert response.status_code == 200
    assert response.json()["display_name"] == "Alice Cooper"


async def test_update_profile_rejects_null_display_name(client, register, auth_headers):
    tokens = await register("alice@example.com")

    response = await client.patch(
        "/api/v1/users/me",
        json={"display_name": None},
        headers=auth_headers(tokens),
    )
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


async def test_update_profile_allows_clearing_avatar(client, register, auth_headers):
    tokens = await register("alice@example.com")
    headers = auth_headers(tokens)

    filled = await client.patch(
        "/api/v1/users/me",
        json={"avatar_url": "https://example.com/avatar.png"},
        headers=headers,
    )
    assert filled.status_code == 200
    assert filled.json()["avatar_url"] == "https://example.com/avatar.png"

    cleared = await client.patch("/api/v1/users/me", json={"avatar_url": None}, headers=headers)
    assert cleared.status_code == 200
    assert cleared.json()["avatar_url"] is None


async def test_register_accepts_birthday(client, register, auth_headers):
    tokens = await register("alice@example.com", birthday="1997-05-12")

    response = await client.get("/api/v1/users/me", headers=auth_headers(tokens))
    assert response.status_code == 200
    assert response.json()["birthday"] == "1997-05-12"
    assert response.json()["questionnaire"]["custom_questions"] == []
    assert response.json()["couple_questionnaire"]["meeting_and_history"]["first_impression"] is None


async def test_update_profile_sets_and_clears_birthday(client, register, auth_headers):
    tokens = await register("alice@example.com")
    headers = auth_headers(tokens)

    filled = await client.patch(
        "/api/v1/users/me",
        json={"birthday": "1997-05-12"},
        headers=headers,
    )
    assert filled.status_code == 200
    assert filled.json()["birthday"] == "1997-05-12"

    cleared = await client.patch(
        "/api/v1/users/me",
        json={"birthday": None},
        headers=headers,
    )
    assert cleared.status_code == 200
    assert cleared.json()["birthday"] is None


async def test_update_profile_merges_self_questionnaire(client, register, auth_headers):
    tokens = await register("alice@example.com")
    headers = auth_headers(tokens)

    first = await client.patch(
        "/api/v1/users/me",
        json={
            "questionnaire": {
                "taste_and_preferences": {"favorite_food": "Паста"},
                "custom_questions": [
                    {"question": "Наша песня?", "answer": "«Yellow»"},
                ],
            }
        },
        headers=headers,
    )
    assert first.status_code == 200
    body = first.json()["questionnaire"]
    assert body["taste_and_preferences"]["favorite_food"] == "Паста"
    assert body["custom_questions"][0]["answer"] == "«Yellow»"

    second = await client.patch(
        "/api/v1/users/me",
        json={"questionnaire": {"taste_and_preferences": {"favorite_drink": "Флэт уайт"}}},
        headers=headers,
    )
    assert second.status_code == 200
    questionnaire = second.json()["questionnaire"]
    assert questionnaire["taste_and_preferences"]["favorite_food"] == "Паста"
    assert questionnaire["taste_and_preferences"]["favorite_drink"] == "Флэт уайт"
    assert len(questionnaire["custom_questions"]) == 1

    cleared = await client.patch(
        "/api/v1/users/me",
        json={"questionnaire": None},
        headers=headers,
    )
    assert cleared.status_code == 200
    assert cleared.json()["questionnaire"]["taste_and_preferences"]["favorite_food"] is None


async def test_profile_reads_and_updates_split_taste_answers(client, make_couple, session_factory):
    _, headers, couple = await make_couple()
    user_id = uuid.UUID(couple["members"][0]["id"])
    legacy_answers = {
        "favorite_sweets": "Малина и тёмный шоколад",
        "favorite_color_smell_flowers": "Синий, сандал, пионы",
        "favorite_movies_series": "«Амели», «Офис»",
        "favorite_music": "Radiohead, «No Surprises»",
        "clothing_sizes": "Одежда M, обувь 38",
    }
    async with session_factory() as session:
        user = await session.get(User, user_id)
        user.questionnaire = {"taste_and_preferences": legacy_answers}
        await session.commit()

    response = await client.get("/api/v1/users/me", headers=headers)
    assert response.status_code == 200
    answers = response.json()["questionnaire"]["taste_and_preferences"]
    assert answers["favorite_sweets"] == legacy_answers["favorite_sweets"]
    assert answers["favorite_color"] == legacy_answers["favorite_color_smell_flowers"]
    assert answers["favorite_movies"] == legacy_answers["favorite_movies_series"]
    assert answers["favorite_singer_and_band"] == legacy_answers["favorite_music"]
    assert answers["shoe_size"] == legacy_answers["clothing_sizes"]

    patch = {
        "favorite_fruits_and_berries": "Персики и малина",
        "favorite_color": None,
        "favorite_smell": "Сандал",
        "favorite_flowers": "Пионы",
        "favorite_series": "«Офис»",
        "favorite_song": "«No Surprises»",
        "clothing_size": "M",
    }
    for field in patch.keys() - {"favorite_color"}:
        assert answers[field] is None

    updated = await client.patch(
        "/api/v1/users/me",
        json={"questionnaire": {"taste_and_preferences": patch}},
        headers=headers,
    )
    assert updated.status_code == 200
    expected = answers | patch
    assert updated.json()["questionnaire"]["taste_and_preferences"] == expected

    couple_response = await client.get("/api/v1/couples/me", headers=headers)
    assert couple_response.status_code == 200
    questionnaire = couple_response.json()["members"][0]["questionnaire"]
    assert questionnaire["taste_and_preferences"] == expected


async def test_update_profile_updates_couple_questionnaire(
    client, make_couple, register, auth_headers, session_factory
):
    _, headers, couple = await make_couple("alice@example.com")
    async with session_factory() as session:
        user = await session.get(User, uuid.UUID(couple["members"][0]["id"]))
        user.legacy_couple_questionnaire = {"first_impression": "Показался очень спокойным"}
        await session.commit()

    me = await client.get("/api/v1/users/me", headers=headers)
    assert me.json()["couple_questionnaire_version"] is None
    assert me.json()["couple_questionnaire"]["meeting_and_history"]["first_impression"] is None
    assert me.json()["legacy_couple_questionnaire"]["meeting_and_history"]["first_impression"] == (
        "Показался очень спокойным"
    )

    solo = await client.patch(
        "/api/v1/users/me",
        headers=headers,
        json={
            "couple_questionnaire_version": "a" * 64,
            "couple_questionnaire": {"first_impression": "Черновик"},
        },
    )
    assert solo.status_code == 409
    assert solo.json()["code"] == "couple_partner_required"
    invited = await client.post("/api/v1/invitations", headers=headers)
    partner = auth_headers(await register("partner@example.com"))
    accepted = await client.post(
        f"/api/v1/invitations/{invited.json()['code']}/accept", headers=partner
    )
    assert accepted.status_code == 200
    accepted_couple = accepted.json()["couple"]
    version = accepted_couple["couple_questionnaire_version"]
    owner = accepted_couple["members"][0]
    assert owner["couple_questionnaire"]["meeting_and_history"]["first_impression"] is None
    assert "legacy_couple_questionnaire" not in owner
    active = await client.get("/api/v1/users/me", headers=headers)
    assert active.json()["couple_questionnaire_version"] == version

    ideal_evening = "Ужин дома\nНастольные игры"
    response = await client.patch(
        "/api/v1/users/me",
        json={
            "couple_questionnaire_version": version,
            "couple_questionnaire": {
                "what_i_consider_care_in_couple": "Готовить друг другу завтрак",
                "romance_and_intimacy": {"my_ideal_evening": ideal_evening},
            }
        },
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["couple_questionnaire_version"] == version
    couple_questionnaire = response.json()["couple_questionnaire"]
    assert couple_questionnaire["meeting_and_history"]["first_impression"] is None
    assert couple_questionnaire["romance_and_intimacy"] == {
        "my_ideal_evening": ideal_evening,
        "what_i_consider_care_in_couple": "Готовить друг другу завтрак",
    }

    cleared = await client.patch(
        "/api/v1/users/me",
        json={"couple_questionnaire_version": version, "couple_questionnaire": None},
        headers=headers,
    )
    assert cleared.status_code == 200
    assert cleared.json()["couple_questionnaire"]["romance_and_intimacy"]["my_ideal_evening"] is None
    assert cleared.json()["legacy_couple_questionnaire"] == me.json()["legacy_couple_questionnaire"]


@pytest.mark.parametrize("answers", [None, {"first_impression": "Привет"}])
@pytest.mark.parametrize("version", [{}, {"couple_questionnaire_version": None}])
async def test_profile_requires_version_for_couple_answers(
    client, register, auth_headers, answers, version
):
    headers = auth_headers(await register("alice@example.com"))
    response = await client.patch(
        "/api/v1/users/me", headers=headers, json={"couple_questionnaire": answers, **version}
    )
    assert response.status_code == 422
    assert "couple_questionnaire_version is required" in response.json()["errors"][0]["msg"]


async def test_profile_rejects_couple_answer_in_wrong_section(client, register, auth_headers):
    headers = auth_headers(await register("alice@example.com"))
    response = await client.patch(
        "/api/v1/users/me",
        headers=headers,
        json={"couple_questionnaire": {"being_a_couple": {"first_impression": "Привет"}}},
    )
    assert response.status_code == 422
    assert response.json()["errors"][0]["loc"] == [
        "body", "couple_questionnaire", "being_a_couple", "first_impression"
    ]


async def test_google_login_creates_user(client, session_factory):
    with respx.mock(assert_all_called=False) as router:
        router.get("https://oauth2.googleapis.com/tokeninfo").mock(
            return_value=httpx.Response(
                200,
                json={
                    "aud": GOOGLE_CLIENT_ID,
                    "sub": "google-sub-123",
                    "email": "bob@example.com",
                    "email_verified": "true",
                    "name": "Bob",
                },
            )
        )
        url = "/api/v1/auth/google"
        token = {"id_token": "fake-id-token"}
        for fields in ({}, {"personal_data_consent": False, "document_version": "1.0"}):
            rejected = await client.post(url, json={**token, **fields})
            assert rejected.status_code == 409
            assert rejected.json()["code"] == "personal_data_consent_required"
        async with session_factory() as db:
            assert await db.scalar(select(User.id)) is None
        response = await client.post(
            url, json={**token, "personal_data_consent": True, "document_version": "1.0"},
        )
        assert (await client.post(url, json=token)).status_code == 200
        await assert_consent(session_factory, "bob@example.com")

    assert response.status_code == 200, response.text
    assert response.json()["access_token"]


async def test_google_login_rejects_unverified_email(client):
    with respx.mock(assert_all_called=False) as router:
        router.get("https://oauth2.googleapis.com/tokeninfo").mock(
            return_value=httpx.Response(
                200,
                json={
                    "aud": GOOGLE_CLIENT_ID,
                    "sub": "google-sub-123",
                    "email": "bob@example.com",
                    "email_verified": "false",
                },
            )
        )
        response = await client.post("/api/v1/auth/google", json={"id_token": "fake-id-token"})

    assert response.status_code == 400
    assert response.json()["code"] == "google_email_not_verified"


async def test_google_login_rejects_foreign_audience(client):
    with respx.mock(assert_all_called=False) as router:
        router.get("https://oauth2.googleapis.com/tokeninfo").mock(
            return_value=httpx.Response(
                200,
                json={
                    "aud": "some-other-application",
                    "sub": "google-sub-999",
                    "email": "attacker@example.com",
                    "email_verified": "true",
                },
            )
        )
        response = await client.post("/api/v1/auth/google", json={"id_token": "foreign-token"})

    assert response.status_code == 400
    assert response.json()["code"] == "invalid_google_token"


@pytest.mark.parametrize("token", ["", "not-a-jwt"])
async def test_me_rejects_invalid_token(client, token):
    response = await client.get(
        "/api/v1/users/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 401
