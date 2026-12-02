import uuid
from datetime import date, timedelta

import pytest

from app.models.couple import Couple


async def test_create_couple_and_read_it(client, make_couple, auth_headers):
    tokens, headers, couple = await make_couple("owner@example.com")

    assert len(couple["members"]) == 1
    assert couple["members"][0]["role"] == "creator"
    assert couple["my_role"] == "creator"
    assert couple["wedding_date"] is None
    assert couple["calendar"] is None

    response = await client.get("/api/v1/couples/me", headers=headers)
    assert response.status_code == 200
    assert response.json()["id"] == couple["id"]
    assert response.json()["my_role"] == "creator"


async def test_create_couple_accepts_wedding_date(client, register, auth_headers):
    tokens = await register("owner@example.com")

    response = await client.post(
        "/api/v1/couples",
        json={
            "title": "Us",
            "together_since": "2024-02-14",
            "wedding_date": "2026-08-15",
        },
        headers=auth_headers(tokens),
    )
    assert response.status_code == 201
    assert response.json()["wedding_date"] == "2026-08-15"
    assert response.json()["my_role"] == "creator"


async def test_create_couple_requires_title_and_together_since(client, register, auth_headers):
    tokens = await register("owner@example.com")
    headers = auth_headers(tokens)

    response = await client.post("/api/v1/couples", json={}, headers=headers)
    assert response.status_code == 422

    response = await client.post(
        "/api/v1/couples",
        json={"title": "Us"},
        headers=headers,
    )
    assert response.status_code == 422

    response = await client.post(
        "/api/v1/couples",
        json={"together_since": "2024-02-14"},
        headers=headers,
    )
    assert response.status_code == 422

    response = await client.post(
        "/api/v1/couples",
        json={"title": "   ", "together_since": "2024-02-14"},
        headers=headers,
    )
    assert response.status_code == 422


async def test_create_couple_trims_title(client, register, auth_headers):
    tokens = await register("owner@example.com")

    response = await client.post(
        "/api/v1/couples",
        json={"title": "  Us  ", "together_since": "2024-02-14"},
        headers=auth_headers(tokens),
    )
    assert response.status_code == 201
    assert response.json()["title"] == "Us"


async def test_user_cannot_create_two_couples(client, make_couple, auth_headers):
    _, headers, _ = await make_couple("owner@example.com")

    response = await client.post(
        "/api/v1/couples",
        json={"title": "Us", "together_since": "2024-02-14"},
        headers=headers,
    )
    assert response.status_code == 409
    assert response.json()["code"] == "already_in_couple"


async def test_couple_requires_membership(client, register, auth_headers):
    tokens = await register("lonely@example.com")

    response = await client.get("/api/v1/couples/me", headers=auth_headers(tokens))
    assert response.status_code == 404
    assert response.json()["code"] == "couple_not_found"


async def test_together_since_drives_days_together(client, make_couple, auth_headers):
    _, headers, _ = await make_couple("owner@example.com")
    together_since = date.today() - timedelta(days=365)

    response = await client.patch(
        "/api/v1/couples/me",
        json={"together_since": together_since.isoformat(), "title": "Us", "timezone": "Europe/Moscow"},
        headers=headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["days_together"] == 365
    assert body["title"] == "Us"
    assert body["timezone"] == "Europe/Moscow"


async def test_wedding_date_can_be_set_and_cleared(client, make_couple, auth_headers):
    _, headers, _ = await make_couple("owner@example.com")

    response = await client.patch(
        "/api/v1/couples/me",
        json={"wedding_date": "2026-08-15"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["wedding_date"] == "2026-08-15"

    response = await client.patch(
        "/api/v1/couples/me",
        json={"wedding_date": None},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["wedding_date"] is None


async def test_update_rejects_null_required_fields(client, make_couple, auth_headers):
    _, headers, _ = await make_couple("owner@example.com")

    for field in ("title", "together_since"):
        response = await client.patch(
            "/api/v1/couples/me",
            json={field: None},
            headers=headers,
        )
        assert response.status_code == 422, field


async def test_couple_questionnaire_is_merged_and_cleared(client, make_couple, session_factory):
    _, headers, couple = await make_couple("owner@example.com")
    async with session_factory() as session:
        stored_couple = await session.get(Couple, uuid.UUID(couple["id"]))
        stored_couple.questionnaire = {
            "how_we_met": "Познакомились на выставке",
            "nicknames": "Кот и Пингвин",
            "stop_signal": "Пауза",
        }
        await session.commit()

    read = await client.get("/api/v1/couples/me", headers=headers)
    assert read.status_code == 200
    assert read.json()["questionnaire"]["meeting_and_history"]["how_we_met"] == (
        "Познакомились на выставке"
    )

    first = await client.patch(
        "/api/v1/couples/me",
        json={
            "questionnaire": {
                "nicknames": "Плоский вариант",
                "meeting_and_history": {"nicknames": "Кот и Лиса"},
                "being_a_couple": {"definition_of_being_a_couple": "Команда"},
                "custom_questions": [
                    {"question": "Наша песня?", "answer": "«Yellow»"},
                ],
            }
        },
        headers=headers,
    )
    assert first.status_code == 200
    questionnaire = first.json()["questionnaire"]
    assert questionnaire["meeting_and_history"] == {
        "how_we_met": "Познакомились на выставке",
        "nicknames": "Кот и Лиса",
        "turning_point": None,
    }
    assert questionnaire["communication_and_conflicts"]["stop_signal"] == "Пауза"
    assert questionnaire["being_a_couple"]["definition_of_being_a_couple"] == "Команда"
    assert questionnaire["custom_questions"][0]["answer"] == "«Yellow»"

    second = await client.patch(
        "/api/v1/couples/me",
        json={"questionnaire": {"traditions": "Пятничный ужин вместе", "nicknames": None}},
        headers=headers,
    )
    assert second.status_code == 200
    questionnaire = second.json()["questionnaire"]
    assert questionnaire["meeting_and_history"]["how_we_met"] == "Познакомились на выставке"
    assert questionnaire["meeting_and_history"]["nicknames"] is None
    assert questionnaire["romance_and_intimacy"]["traditions"] == "Пятничный ужин вместе"
    assert questionnaire["custom_questions"][0]["answer"] == "«Yellow»"

    cleared = await client.patch(
        "/api/v1/couples/me",
        json={"questionnaire": None},
        headers=headers,
    )
    assert cleared.status_code == 200
    assert cleared.json()["questionnaire"]["meeting_and_history"]["how_we_met"] is None
    assert cleared.json()["questionnaire"]["custom_questions"] == []


@pytest.mark.parametrize(
    "questionnaire",
    [
        {"meeting_history": {"how_we_met": "У друзей"}},
        {"romance_and_intimacy": {"how_we_met": "У друзей"}},
        {"custom_questions": [{"question": "Наша песня?", "answer": "Yellow", "note": "С датой"}]},
    ],
)
async def test_couple_questionnaire_rejects_unknown_fields(client, make_couple, questionnaire):
    _, headers, _ = await make_couple()
    response = await client.patch(
        "/api/v1/couples/me", json={"questionnaire": questionnaire}, headers=headers
    )
    assert response.status_code == 422
    assert response.json()["errors"][0]["type"] == "extra_forbidden"


@pytest.mark.parametrize(
    ("path", "misspelled_field", "answers"),
    [
        ("/api/v1/couples/me", "questionaire", {"how_we_met": "У друзей"}),
        ("/api/v1/users/me", "couple_questionaire", {"first_impression": "Привет"}),
    ],
)
async def test_profile_and_couple_updates_reject_misspelled_fields(
    client, make_couple, path, misspelled_field, answers
):
    _, headers, _ = await make_couple()
    response = await client.patch(path, json={misspelled_field: answers}, headers=headers)
    assert response.status_code == 422
    error = response.json()["errors"][0]
    assert error["loc"] == ["body", misspelled_field]
    assert error["type"] == "extra_forbidden"


async def test_leave_couple_dissolves_it(client, make_couple, auth_headers):
    _, headers, _ = await make_couple("owner@example.com")

    response = await client.delete("/api/v1/couples/me", headers=headers)
    assert response.status_code == 204

    check = await client.get("/api/v1/couples/me", headers=headers)
    assert check.status_code == 404


async def test_update_couple_rejects_null_timezone(client, make_couple, auth_headers):
    _, headers, _ = await make_couple("owner@example.com")

    response = await client.patch(
        "/api/v1/couples/me",
        json={"timezone": None},
        headers=headers,
    )
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
