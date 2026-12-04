import asyncio
import base64
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import pytest_asyncio
import respx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1, generate_private_key
from sqlalchemy import select

from app.core.config import get_settings
from app.db.base import utcnow
from app.models.buildin import Activity, DeliveryJob
from app.services import date_service, delivery_service, reminder_service
from tests.test_calendar import (
    CALENDAR_ID,
    CALENDAR_LIST_URL,
    EVENTS_URL,
    calendar_list_response,
)

API = "/api/v1"
EVENTS = f"{API}/couple/calendar/events"
WISHLISTS = f"{API}/couple/wishlists"


@pytest_asyncio.fixture
async def two(client, make_couple, register, auth_headers):
    tokens, owner, pair = await make_couple()
    partner = auth_headers(await register("partner@example.com", birthday="1995-08-03"))
    invitation = await client.post(f"{API}/invitations", headers=owner)
    joined = await client.post(
        f"{API}/invitations/{invitation.json()['code']}/accept", headers=partner
    )
    assert joined.status_code == 200, joined.text
    return tokens, owner, partner, pair


def times(start=None):
    start = start or utcnow() + timedelta(days=2)
    return {
        "start": {"date_time": start.isoformat()},
        "end": {"date_time": (start + timedelta(hours=2)).isoformat()},
    }


async def folder(client, headers, *, private=False, wishlist=False):
    response = await client.post(
        f"{WISHLISTS}/folders",
        headers=headers,
        json={
            "title": "Ideas",
            "is_private": private,
            "is_wishlist": wishlist,
            "allows_activities": not wishlist,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def card(client, headers, folder_id, title="Local trek"):
    response = await client.post(
        f"{WISHLISTS}/cards",
        headers=headers,
        json={
            "folder_id": folder_id,
            "title": title,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def date(client, headers, card_id, **kwargs):
    response = await client.post(
        f"{WISHLISTS}/cards/{card_id}/schedule",
        headers=headers,
        json={
            "summary": "Public date",
            **times(),
            **kwargs,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_two_members_schedule_agree_complete_and_archive(
    client, two, monkeypatch
):
    _, owner, partner, _ = two
    shared = await folder(client, owner)
    original = await card(client, {**owner, "Idempotency-Key": "card-1"}, shared)
    assert (
        await card(client, {**owner, "Idempotency-Key": "card-1"}, shared) == original
    )
    replacement = await card(client, owner, shared, "Evening walk")
    schedule = {"summary": "Public date", **times()}
    create_url = f"{WISHLISTS}/cards/{original}/schedule"
    create_headers = {**owner, "Idempotency-Key": "date-1"}
    first = await client.post(create_url, headers=create_headers, json=schedule)
    assert first.status_code == 201, first.text
    assert first.json()["event_type"] == "shared"
    assert first.json()["created_by"] == first.json()["agreement"]["author_id"]
    event_id = first.json()["id"]
    assert (
        await client.post(create_url, headers=create_headers, json=schedule)
    ).json()["id"] == event_id
    event_url = f"{EVENTS}/{event_id}"
    partner_view = await client.get(event_url, headers=partner)
    assert partner_view.json()["card_id"] == original
    assert (await client.get(f"{WISHLISTS}/cards/{original}", headers=partner)).json()[
        "event_ids"
    ] == [event_id]
    assert (
        await client.post(event_url + "/complete", headers=partner)
    ).status_code == 409

    inbox = await client.get(
        f"{API}/notifications", headers=partner, params={"limit": 1}
    )
    first_item = inbox.json()["items"][0]
    assert first_item["kind"] == "date_created"
    assert first_item["read_at"] is None
    read_url = f"{API}/notifications/{first_item['id']}/read"
    assert (await client.put(read_url, headers=owner)).status_code == 404
    marked = await client.put(read_url, headers=partner)
    assert marked.json()["read_at"]
    assert (await client.put(read_url, headers=partner)).json()[
        "read_at"
    ] == marked.json()["read_at"]
    second_page = await client.get(
        f"{API}/notifications",
        headers=partner,
        params={
            "limit": 10,
            "cursor": inbox.json()["next_cursor"],
        },
    )
    assert [row["kind"] for row in second_page.json()["items"]] == [
        "idea_created",
        "idea_created",
    ]

    new_time = utcnow() + timedelta(days=3)
    proposal = {
        "action": "propose",
        "version": 1,
        "card_id": replacement,
        "comment": "Лучше вечером",
        **times(new_time),
    }
    proposed = await client.post(
        event_url + "/agreement", headers=partner, json=proposal
    )
    assert proposed.status_code == 200, proposed.text
    assert proposed.json()["agreement"]["status"] == "proposed"
    assert proposed.json()["card_id"] == original
    owner_alert = await client.get(f"{API}/notifications", headers=owner)
    assert owner_alert.json()["items"][0]["kind"] == "date_propose"
    accept_headers = {**owner, "Idempotency-Key": "accept-1"}
    accepted = await client.post(
        event_url + "/agreement",
        headers=accept_headers,
        json={"action": "accept", "version": 2},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["agreement"]["status"] == "confirmed"
    assert accepted.json()["card_id"] == replacement
    assert (
        await client.post(
            event_url + "/agreement",
            headers=accept_headers,
            json={
                "action": "accept",
                "version": 2,
            },
        )
    ).json()["agreement"]["version"] == 3
    assert (await client.get(EVENTS, headers=owner, params={"upcoming": True})).json()[
        0
    ]["id"] == event_id
    comment = await client.post(
        event_url + "/agreement",
        headers=partner,
        json={
            "action": "comment",
            "version": 3,
            "comment": "Договорились",
        },
    )
    assert comment.json()["agreement"]["version"] == 4
    replayed = await client.post(
        event_url + "/agreement",
        headers=accept_headers,
        json={
            "action": "accept",
            "version": 2,
        },
    )
    assert replayed.json()["agreement"]["version"] == 3

    monkeypatch.setattr(date_service, "utcnow", lambda: new_time + timedelta(hours=3))
    assert (
        await client.post(event_url + "/complete", headers=partner)
    ).status_code == 204
    assert (
        await client.post(event_url + "/complete", headers=owner)
    ).status_code == 204
    archive = await client.get(
        f"{WISHLISTS}/cards", headers=owner, params={"archived": True}
    )
    assert [item["id"] for item in archive.json()] == [replacement]
    assert archive.json()[0]["event_ids"] == [event_id]
    memory = {
        "rating": 5,
        "review": "Нам понравилось",
        "photo_url": "https://example.com/photo.jpg",
    }
    saved = await client.put(event_url + "/memories/me", headers=owner, json=memory)
    assert saved.status_code == 200, saved.text
    assert (await client.get(event_url + "/memories", headers=partner)).json()[0][
        "review"
    ] == memory["review"]
    assert (
        await client.put(
            event_url + "/memories/me",
            headers=partner,
            json={"rating": 4, "review": "Отлично"},
        )
    ).status_code == 200
    assert len((await client.get(event_url + "/memories", headers=owner)).json()) == 2

    assert (
        await client.delete(f"{WISHLISTS}/cards/{replacement}", headers=owner)
    ).status_code == 204
    assert (await client.get(event_url, headers=owner)).json()["card_id"] is None
    assert len((await client.get(event_url + "/memories", headers=owner)).json()) == 2
    assert (
        await client.delete(event_url, headers=owner, params={"version": 4})
    ).status_code == 204
    assert (
        await client.get(event_url + "/memories", headers=partner)
    ).status_code == 404


async def test_private_wishlist_outsider_search_and_departure(client, two, make_couple):
    _, owner, partner, _ = two
    _, outsider, _ = await make_couple("outsider@example.com")
    private = await folder(client, owner, private=True)
    secret = await card(client, owner, private, "Hidden comet")
    wishlist = await folder(client, owner, wishlist=True)
    gift = await card(client, owner, wishlist, "Wishlist comet")
    planned = await client.patch(
        f"{WISHLISTS}/cards/{gift}", headers=partner, json={"status": "planned"}
    )
    assert planned.status_code == 200, planned.text
    assert (await client.get(f"{WISHLISTS}/cards/{gift}", headers=owner)).json()[
        "status"
    ] == "active"
    forbidden = await client.post(
        EVENTS,
        headers=owner,
        json={
            "card_id": gift,
            "summary": "Wishlist",
            **times(),
        },
    )
    assert forbidden.status_code == 400
    assert forbidden.json()["code"] == "card_not_schedulable"

    event = await date(client, owner, secret, summary="Public comet")
    url = f"{EVENTS}/{event['id']}"
    response = await client.get(url, headers=partner)
    assert response.status_code == 200
    assert response.json()["card_id"] is None
    assert "Hidden comet" not in response.text and secret not in response.text
    assert (await client.get(url, headers=outsider)).status_code == 404
    assert (
        await client.post(
            EVENTS,
            headers=outsider,
            json={
                "card_id": secret,
                "summary": "Guess",
                **times(),
            },
        )
    ).status_code == 404

    note = await client.post(
        f"{API}/couple/notes", headers=owner, json={"content": "Note about a comet"}
    )
    assert note.status_code == 201, note.text
    results = (
        await client.get(f"{API}/search", headers=partner, params={"q": "comet"})
    ).json()
    assert {(item["type"], item["id"]) for item in results} == {
        ("card", gift),
        ("event", event["id"]),
        ("note", note.json()["id"]),
    }
    assert (
        await client.get(f"{API}/search", headers=outsider, params={"q": "comet"})
    ).json() == []
    feed = (await client.get(f"{API}/activity", headers=partner)).json()["items"]
    assert secret not in {item["object_id"] for item in feed}
    assert (
        await client.delete(f"{API}/couples/me", headers=partner)
    ).status_code == 204
    assert (await client.get(url, headers=partner)).status_code == 404
    assert (await client.get(url, headers=owner)).json()["agreement"][
        "status"
    ] == "closed"
    assert (await client.get(f"{API}/notifications", headers=partner)).json()[
        "items"
    ] == []


async def test_postgres_concurrent_agreement_and_replays(client, two, test_engine):
    if test_engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL row locks and separate transactions")
    _, owner, partner, _ = two
    idea = await card(client, owner, await folder(client, owner))
    payload = {"kind": "date", "card_id": idea, "summary": "Race", **times()}
    requests = await asyncio.gather(
        *[
            client.post(
                EVENTS, headers={**owner, "Idempotency-Key": "once"}, json=payload
            )
            for _ in range(2)
        ]
    )
    assert [response.status_code for response in requests] == [201, 201]
    ids = {response.json()["id"] for response in requests}
    assert len(ids) == 1
    url = f"{EVENTS}/{ids.pop()}/agreement"
    replies = await asyncio.gather(
        client.post(url, headers=partner, json={"action": "confirm", "version": 1}),
        client.post(url, headers=partner, json={"action": "decline", "version": 1}),
    )
    assert sorted(response.status_code for response in replies) == [200, 409]
    assert [
        response.json()["code"] for response in replies if response.status_code == 409
    ] == ["date_version_conflict"]
    owner_activity = (await client.get(f"{API}/notifications", headers=owner)).json()[
        "items"
    ]
    assert len(owner_activity) == 1


async def test_local_recurrence_occurrence_edits_ownership_and_dst(client, two):
    _, owner, partner, pair = two
    partner_id = (await client.get(f"{API}/users/me", headers=partner)).json()["id"]
    series = await client.post(
        EVENTS,
        headers=owner,
        json={
            "summary": "Weekly run",
            "event_type": "personal",
            "owner_id": partner_id,
            "start": {"date_time": "2027-03-21T09:00:00", "time_zone": "Europe/Berlin"},
            "end": {"date_time": "2027-03-21T10:00:00", "time_zone": "Europe/Berlin"},
            "recurrence": {"frequency": "weekly", "count": 3},
        },
    )
    assert series.status_code == 201, series.text
    series_id = series.json()["id"]
    assert series.json()["event_type"] == series.json()["ownership"] == "personal"
    assert series.json()["color_id"] == "4"
    assert series.json()["created_by"] == pair["members"][0]["id"]
    assert series.json()["recurrence"] == ["RRULE:FREQ=WEEKLY;INTERVAL=1;COUNT=3"]
    window = {"time_min": "2027-03-19T00:00:00Z", "time_max": "2027-04-10T00:00:00Z"}
    items = (await client.get(EVENTS, headers=partner, params=window)).json()
    runs = [item for item in items if item["recurring_event_id"] == series.json()["id"]]
    assert {item["created_by"] for item in runs} == {series.json()["created_by"]}
    assert [item["start"]["date_time"] for item in runs] == [
        "2027-03-21T09:00:00+01:00",
        "2027-03-28T09:00:00+02:00",
        "2027-04-04T09:00:00+02:00",
    ]
    moved = await client.patch(
        f"{EVENTS}/{runs[1]['id']}",
        headers=partner,
        json={
            "start": {"date_time": "2027-03-30T12:00:00+02:00"},
            "end": {"date_time": "2027-03-30T13:00:00+02:00"},
        },
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["id"] == runs[1]["id"]
    assert (
        await client.delete(f"{EVENTS}/{runs[0]['id']}", headers=owner)
    ).status_code == 204
    update = await client.patch(
        f"{EVENTS}/{runs[2]['id']}",
        headers=owner,
        params={"scope": "series"},
        json={
            "summary": "New title",
            "color_id": "7",
        },
    )
    assert update.status_code == 200, update.text
    items = (await client.get(EVENTS, headers=partner, params=window)).json()
    runs = [item for item in items if item["recurring_event_id"] == series.json()["id"]]
    assert [item["start"]["date_time"] for item in runs] == [
        "2027-03-30T12:00:00+02:00",
        "2027-04-04T09:00:00+02:00",
    ]
    assert {item["color_id"] for item in runs} == {"7"}
    assert {item["summary"] for item in runs} == {"New title"}

    shortened = await client.patch(
        f"{EVENTS}/{series_id}", headers=owner,
        json={"recurrence": {"frequency": "weekly", "until": "2027-03-28"}},
    )
    assert shortened.status_code == 200, shortened.text
    assert shortened.json()["recurrence"] == ["RRULE:FREQ=WEEKLY;INTERVAL=1;UNTIL=20270328T215959Z"]
    items = (await client.get(EVENTS, headers=partner, params=window)).json()
    assert [item["start"]["date_time"] for item in items if item["recurring_event_id"] == series_id] == [
        "2027-03-21T09:00:00+01:00", "2027-03-28T09:00:00+02:00",
    ]
    stopped = await client.patch(f"{EVENTS}/{series_id}", headers=owner, json={"recurrence": None})
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["recurrence"] is None
    items = (await client.get(EVENTS, headers=partner, params=window)).json()
    assert not any(item["recurring_event_id"] == series_id for item in items)
    assert any(item["id"] == series_id for item in items)


async def test_important_dates_and_reminders_repeat_without_duplicates(
    client, two, session_factory
):
    _, owner, partner, _ = two
    await client.patch(
        f"{API}/users/me", headers=owner, json={"birthday": "1994-12-10"}
    )
    await client.patch(
        f"{API}/couples/me",
        headers=owner,
        json={"wedding_date": "2026-12-14", "timezone": "UTC"},
    )
    window = {"time_min": "2026-12-09T00:00:00Z", "time_max": "2026-12-15T00:00:00Z"}
    events = (await client.get(EVENTS, headers=partner, params=window)).json()
    birthday = next(item for item in events if "День рождения" in item["summary"])
    assert birthday["kind"] == "important_date"
    assert birthday["ownership"] == "personal"
    assert (
        next(item for item in events if "свадьбы" in item["summary"])["ownership"]
        == "couple"
    )

    async with session_factory() as db:
        now = datetime(2026, 12, 3, 0, 0, 30, tzinfo=UTC)
        await reminder_service.scan_due(db, now)
        await reminder_service.scan_due(db, now + timedelta(minutes=2))
    alerts = (await client.get(f"{API}/notifications", headers=partner)).json()["items"]
    assert [item["object_id"] for item in alerts] == [birthday["id"]]
    assert (
        await client.get(f"{EVENTS}/{birthday['id']}", headers=partner)
    ).status_code == 200
    assert (
        await client.patch(
            f"{API}/users/me", headers=owner, json={"birthday": "1994-12-11"}
        )
    ).status_code == 200
    assert (await client.get(f"{API}/notifications", headers=partner)).json()[
        "items"
    ] == []
    updated = (await client.get(EVENTS, headers=partner, params=window)).json()
    moved = next(item for item in updated if "День рождения" in item["summary"])
    assert moved["recurring_event_id"] == birthday["recurring_event_id"]
    assert moved["start"]["date"] == "2026-12-11"

    start = datetime(2026, 12, 6, 10, tzinfo=UTC)
    created = await client.post(
        EVENTS, headers=owner, json={"summary": "Reminder sample", **times(start)}
    )
    assert created.status_code == 201, created.text
    async with session_factory() as db:
        await reminder_service.scan_due(db, start)
        await reminder_service.scan_due(db, start + timedelta(minutes=1))
        rows = list(
            await db.scalars(
                select(Activity).where(Activity.object_id == created.json()["id"])
            )
        )
    assert len(rows) == 6
    assert {row.context["offset"] for row in rows} == {0, 60, 1440}
    assert (
        await client.delete(f"{EVENTS}/{created.json()['id']}", headers=owner)
    ).status_code == 204
    alerts = (await client.get(f"{API}/notifications", headers=partner)).json()["items"]
    assert created.json()["id"] not in {item["object_id"] for item in alerts}


async def test_google_calendar_preserves_date_and_series_exceptions(
    client, two, connect_google, session_factory
):
    tokens, owner, partner, _ = two
    shared = await folder(client, owner)
    idea = await card(client, owner, shared)
    date_event = await date(client, owner, idea)
    path = f"{EVENTS}/{date_event['id']}"
    response = await client.post(
        path + "/agreement", headers=partner, json={"action": "confirm", "version": 1}
    )
    assert response.status_code == 200, response.text

    series_start = datetime(2027, 2, 1, 15, tzinfo=UTC)
    series_response = await client.post(
        EVENTS,
        headers=owner,
        json={
            "summary": "Series",
            **times(series_start),
            "recurrence": {"frequency": "daily", "count": 3},
        },
    )
    assert series_response.status_code == 201, series_response.text
    series = series_response.json()
    occurrence = f"{series['id']}_20270202T150000Z"
    assert (
        await client.delete(f"{EVENTS}/{occurrence}", headers=owner)
    ).status_code == 204

    await connect_google(tokens)
    exported = {}
    with respx.mock(assert_all_called=False) as google:
        google.get(url__startswith=CALENDAR_LIST_URL).mock(
            return_value=calendar_list_response()
        )

        def insert(request):
            body = json.loads(request.content)
            if body["id"] in exported:
                return httpx.Response(409, json={})
            exported[body["id"]] = body
            if body.get("summary") == "Created with Google":
                # Google may create the event even when the response is lost.
                return httpx.Response(
                    503, json={"error": {"message": "Temporary failure"}}
                )
            return httpx.Response(200, json=body)

        google.post(EVENTS_URL).mock(side_effect=insert)
        google.get(f"{EVENTS_URL}/{series['id']}/instances").mock(
            return_value=httpx.Response(
                200,
                json={"items": [{"id": occurrence, "status": "confirmed"}]},
            )
        )
        cancelled = google.patch(f"{EVENTS_URL}/{occurrence}").mock(
            return_value=httpx.Response(200, json={})
        )
        linked = await client.put(
            f"{API}/couple/calendar", headers=owner, json={"calendar_id": CALENDAR_ID}
        )
        assert linked.status_code == 200, linked.text
        assert cancelled.called
        assert "recurrence" in exported[series["id"]]
        assert "card_id" not in exported[date_event["id"]]
        google.get(f"{EVENTS_URL}/{date_event['id']}").mock(
            return_value=httpx.Response(
                200,
                json=exported[date_event["id"]],
            )
        )
        linked_date = await client.get(path, headers=partner)
        assert linked_date.json()["card_id"] == idea
        assert linked_date.json()["agreement"]["status"] == "confirmed"

        new_date = await date(client, owner, idea, summary="Created with Google")
        remote_date = f"{EVENTS_URL}/{new_date['id']}"
        google.get(remote_date).mock(
            side_effect=lambda _: httpx.Response(200, json=exported[new_date["id"]]),
        )
        repaired = google.put(remote_date).mock(
            return_value=httpx.Response(200, json={})
        )
        async with session_factory() as db:
            await delivery_service.deliver_batch(db)
            failed = await db.scalar(
                select(DeliveryJob).where(
                    DeliveryJob.kind == "google_event",
                    DeliveryJob.done_at.is_(None),
                )
            )
            assert failed.attempts == 1
            failed.due_at = utcnow() - timedelta(seconds=1)
            await db.commit()
            assert await delivery_service.deliver_batch(db) == 1
            assert await delivery_service.deliver_batch(db) == 0
        assert repaired.call_count == 1
        assert new_date["id"] in exported
        assert (
            await client.delete(f"{API}/couple/calendar", headers=owner)
        ).status_code == 204
        assert (await client.get(path, headers=partner)).json()["agreement"][
            "status"
        ] == "confirmed"


def browser_keys():
    encoded = (
        generate_private_key(SECP256R1())
        .public_key()
        .public_bytes(
            serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint,
        )
    )
    return {
        "p256dh": base64.urlsafe_b64encode(encoded).decode().rstrip("="),
        "auth": base64.urlsafe_b64encode(b"0123456789abcdef").decode().rstrip("="),
    }


async def test_push_delivery_retries_and_respects_privacy(
    client, two, session_factory, monkeypatch
):
    _, owner, partner, _ = two
    settings = get_settings()
    monkeypatch.setattr(settings, "web_push_vapid_private_key", "test-key")
    monkeypatch.setattr(settings, "web_push_vapid_subject", "mailto:test@example.com")
    subscriptions = f"{API}/notifications/push-subscriptions"
    payload = {
        "endpoint": "https://fcm.googleapis.com/fcm/send/sub",
        "keys": browser_keys(),
    }
    registered = await client.post(subscriptions, headers=partner, json=payload)
    assert registered.status_code == 200, registered.text
    assert (
        await client.post(subscriptions, headers=partner, json=payload)
    ).json() == registered.json()
    assert (
        await client.post(
            subscriptions,
            headers=partner,
            json={
                **payload,
                "endpoint": "https://127.0.0.1/push",
            },
        )
    ).status_code == 400
    await card(client, owner, await folder(client, owner, private=True))
    await card(client, owner, await folder(client, owner))

    calls = []

    def send(subscription, activity):
        calls.append(activity.id)
        if len(calls) == 1:
            raise OSError("Temporary failure")

    monkeypatch.setattr(delivery_service, "send_push", send)
    async with session_factory() as db:
        assert await delivery_service.deliver_batch(db) == 0
        job = await db.scalar(select(DeliveryJob).where(DeliveryJob.kind == "push"))
        assert job.attempts == 1
        job.due_at = utcnow() - timedelta(seconds=1)
        await db.commit()
        assert await delivery_service.deliver_batch(db) == 1
        assert await delivery_service.deliver_batch(db) == 0
    assert len(calls) == 2 and len(set(calls)) == 1
    assert (
        len((await client.get(f"{API}/notifications", headers=partner)).json()["items"])
        == 1
    )
    url = f"{subscriptions}/{registered.json()['id']}"
    assert (await client.delete(url, headers=owner)).status_code == 404
    assert (await client.delete(url, headers=partner)).status_code == 204
    assert (await client.delete(url, headers=partner)).status_code == 204


async def test_email_change_password_and_existing_google_identity(
    client, two, session_factory, monkeypatch
):
    _, owner, _, _ = two
    settings = get_settings()
    monkeypatch.setattr(settings, "smtp_host", "mail.example.test")
    monkeypatch.setattr(settings, "smtp_from", "support@example.test")
    sent = []
    monkeypatch.setattr(
        delivery_service,
        "send_email",
        lambda address, token, _: sent.append((address, token)),
    )

    def claims(subject, email):
        return httpx.Response(
            200,
            json={
                "aud": settings.google_client_id,
                "sub": subject,
                "email": email,
                "email_verified": True,
            },
        )

    login = f"{API}/auth/google"
    request = f"{API}/users/me/email/change"
    confirm = f"{API}/users/me/email/confirm"
    with respx.mock(assert_all_called=False) as google:
        token_info = google.get("https://oauth2.googleapis.com/tokeninfo").mock(
            return_value=claims("account-a", "owner@example.com"),
        )
        assert (await client.post(login, json={"id_token": "a"})).status_code == 409
        linked = await client.post(
            login, json={"id_token": "a", "current_password": "supersecret"}
        )
        assert linked.status_code == 200, linked.text
        current = (await client.get(f"{API}/users/me", headers=owner)).json()
        requested = await client.post(
            request,
            headers=owner,
            json={"email": "new@example.com", "google_id_token": "a"},
        )
        assert requested.status_code == 202, requested.text
        assert (
            await client.post(
                request,
                headers=owner,
                json={
                    "email": "new@example.com",
                    "current_password": "supersecret",
                },
            )
        ).status_code == 202
        async with session_factory() as db:
            assert await delivery_service.deliver_batch(db) == 1
            assert await delivery_service.deliver_batch(db) == 0
        assert len(sent) == 1
        assert (
            await client.post(confirm, headers=owner, json={"token": sent[0][1]})
        ).status_code == 204
        assert (
            await client.post(confirm, headers=owner, json={"token": sent[0][1]})
        ).status_code == 204
        assert (
            await client.post(
                f"{API}/auth/login",
                json={"email": "new@example.com", "password": "supersecret"},
            )
        ).status_code == 200
        assert (
            await client.post(
                f"{API}/auth/login",
                json={"email": "owner@example.com", "password": "supersecret"},
            )
        ).status_code == 401
        via_google = await client.post(login, json={"id_token": "a"})
        profile = await client.get(
            f"{API}/users/me",
            headers={
                "Authorization": f"Bearer {via_google.json()['access_token']}",
            },
        )
        assert profile.json()["id"] == current["id"]
        assert profile.json()["email"] == "new@example.com"
        token_info.mock(return_value=claims("wrong-subject", "new@example.com"))
        assert (await client.post(login, json={"id_token": "wrong"})).status_code == 409
        assert (
            await client.post(
                request,
                headers=owner,
                json={
                    "email": "attacker@example.com",
                    "google_id_token": "wrong",
                },
            )
        ).status_code == 403


async def test_recurrence_skips_nonexistent_time_without_counting_it(client, two):
    _, owner, _, _ = two
    payload = {
        "summary": "DST gap",
        "start": {"date_time": "2027-03-27T02:30:00", "time_zone": "Europe/Berlin"},
        "end": {"date_time": "2027-03-27T03:30:00", "time_zone": "Europe/Berlin"},
        "recurrence": {"frequency": "daily", "count": 3},
    }
    created = await client.post(EVENTS, headers=owner, json=payload)
    assert created.status_code == 201, created.text
    listed = await client.get(
        EVENTS,
        headers=owner,
        params={
            "time_min": "2027-03-26T00:00:00Z",
            "time_max": "2027-04-04T00:00:00Z",
        },
    )
    assert [
        row["start"]["date_time"]
        for row in listed.json()
        if row["recurring_event_id"] == created.json()["id"]
    ] == [
        "2027-03-27T02:30:00+01:00",
        "2027-03-29T02:30:00+02:00",
        "2027-03-30T02:30:00+02:00",
    ]


async def test_google_reschedule_invalidates_agreement_and_hides_other_pairs(
    client,
    two,
    connect_google,
    make_couple,
):
    tokens, owner, partner, _ = two
    other_tokens, outsider, _ = await make_couple("outsider@example.com")
    idea = await card(client, owner, await folder(client, owner))
    event = await date(client, owner, idea)
    path = f"{EVENTS}/{event['id']}"
    await connect_google(tokens)
    await connect_google(other_tokens)
    managed = {}

    def insert(request):
        payload = json.loads(request.content)
        managed.update(payload)
        return httpx.Response(200, json=payload)

    with respx.mock(assert_all_called=False) as google:
        google.get(url__startswith=CALENDAR_LIST_URL).mock(
            return_value=calendar_list_response()
        )
        google.post(EVENTS_URL).mock(side_effect=insert)
        for headers in (owner, outsider):
            response = await client.put(
                f"{API}/couple/calendar",
                headers=headers,
                json={"calendar_id": CALENDAR_ID},
            )
            assert response.status_code == 200, response.text
        managed["start"]["dateTime"] = (utcnow() + timedelta(days=4)).isoformat()
        managed["end"]["dateTime"] = (utcnow() + timedelta(days=4, hours=2)).isoformat()
        single = google.get(f"{EVENTS_URL}/{event['id']}").mock(
            return_value=httpx.Response(200, json=managed)
        )
        google.get(url__regex=rf"{EVENTS_URL}\?.*").mock(
            return_value=httpx.Response(200, json={"items": [managed]})
        )
        assert (await client.get(path, headers=outsider)).status_code == 404
        assert not single.called
        assert event["id"] not in [
            row["id"] for row in (await client.get(EVENTS, headers=outsider)).json()
        ]
        assert (
            await client.get(
                f"{API}/search", headers=outsider, params={"q": "Public date"}
            )
        ).json() == []
        conflict = await client.post(
            path + "/agreement",
            headers=partner,
            json={"action": "confirm", "version": 1},
        )
        assert conflict.status_code == 409, conflict.text
        assert conflict.json()["code"] == "date_version_conflict"
        current = await client.get(path, headers=partner)
        assert current.json()["agreement"]["version"] == 2
        assert current.json()["card_id"] == idea
        confirmed = await client.post(
            path + "/agreement",
            headers=partner,
            json={"action": "confirm", "version": 2},
        )
        assert confirmed.status_code == 200, confirmed.text


async def test_postgres_concurrent_email_confirmation_keeps_unique_profile(
    client,
    two,
    session_factory,
    monkeypatch,
    test_engine,
):
    if test_engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL row locks and separate transactions")
    _, owner, partner, _ = two
    settings = get_settings()
    monkeypatch.setattr(settings, "smtp_host", "mail.example.test")
    monkeypatch.setattr(settings, "smtp_from", "support@example.test")
    tokens = []
    monkeypatch.setattr(
        delivery_service, "send_email", lambda address, token, _: tokens.append(token)
    )
    for headers in (owner, partner):
        response = await client.post(
            f"{API}/users/me/email/change",
            headers=headers,
            json={
                "email": "same@example.com",
                "current_password": "supersecret",
            },
        )
        assert response.status_code == 202, response.text
    async with session_factory() as db:
        assert await delivery_service.deliver_batch(db) == 2
    responses = await asyncio.gather(
        *[
            client.post(
                f"{API}/users/me/email/confirm", headers=headers, json={"token": token}
            )
            for headers, token in zip((owner, partner), tokens)
        ]
    )
    assert sorted(response.status_code for response in responses) == [204, 409]
    profiles = [
        (await client.get(f"{API}/users/me", headers=headers)).json()
        for headers in (owner, partner)
    ]
    assert len({profile["id"] for profile in profiles}) == 2
    assert [profile["email"] for profile in profiles].count("same@example.com") == 1


async def test_move_occurrence_from_distant_series_gets_reminder(
    client, two, session_factory
):
    _, owner, _, _ = two
    now = utcnow().replace(microsecond=0)
    anchor = now + timedelta(days=40)
    event = await client.post(
        EVENTS,
        headers=owner,
        json={
            "summary": "Series",
            **times(anchor),
            "recurrence": {"frequency": "weekly"},
        },
    )
    occurrence = event.json()["id"] + "_" + anchor.strftime("%Y%m%dT%H%M%SZ")
    moved = await client.patch(f"{EVENTS}/{occurrence}", headers=owner, json=times(now))
    assert moved.status_code == 200, moved.text
    async with session_factory() as db:
        await reminder_service.scan_due(db, now + timedelta(seconds=1))
        alerts = list(
            await db.scalars(select(Activity).where(Activity.object_id == occurrence))
        )
    assert alerts, (
        "The moved occurrence is in the reminder interval, but no reminder was created"
    )


@pytest.mark.parametrize("initial_status", ["pending", "proposed", "confirmed"])
async def test_partner_patch_updates_and_confirms_date(client, two, initial_status):
    _, owner, partner, _ = two
    shared = await folder(client, owner)
    original = await card(client, owner, shared)
    replacement = await card(client, owner, shared, "Evening walk")
    planned = await date(client, owner, original)
    path = f"{EVENTS}/{planned['id']}"
    version = planned["agreement"]["version"]
    if initial_status != "pending":
        reply = {"action": "confirm", "version": version}
        if initial_status == "proposed":
            reply = {
                "action": "propose",
                "version": version,
                "card_id": original,
                **times(utcnow() + timedelta(days=3)),
            }
        response = await client.post(path + "/agreement", headers=partner, json=reply)
        assert response.status_code == 200, response.text
        assert response.json()["agreement"]["status"] == initial_status
        version = response.json()["agreement"]["version"]

    start = utcnow().replace(microsecond=0) + timedelta(days=4)
    changes = {"version": version, "card_id": replacement, **times(start)}
    response = await client.patch(path, headers=partner, json=changes)
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["card_id"] == replacement
    assert datetime.fromisoformat(updated["start"]["date_time"]) == start
    assert datetime.fromisoformat(updated["end"]["date_time"]) == start + timedelta(hours=2)
    assert updated["agreement"]["status"] == "confirmed"
    assert updated["agreement"]["version"] == version + 1
    for field in ("proposed_start", "proposed_end", "proposed_card_id"):
        assert updated["agreement"][field] is None

    stale = await client.patch(path, headers=partner, json=changes)
    assert stale.status_code == 409, stale.text
    assert stale.json()["code"] == "date_version_conflict"
    owner_view = await client.get(path, headers=owner)
    assert owner_view.status_code == 200, owner_view.text
    assert owner_view.json() == updated
    alerts = await client.get(f"{API}/notifications", headers=owner)
    assert alerts.json()["items"][0]["kind"] == "date_confirm"


async def test_partner_patch_cannot_confirm_finished_time_or_declined_date(client, two):
    _, owner, partner, _ = two
    planned = await date(client, owner, await card(client, owner, await folder(client, owner)))
    path = f"{EVENTS}/{planned['id']}"
    response = await client.patch(
        path, headers=partner, json={"version": 1, **times(utcnow() - timedelta(days=1))}
    )
    assert response.status_code == 400, response.text
    assert response.json()["code"] == "invalid_date_event"
    declined = await client.post(
        path + "/agreement", headers=partner, json={"action": "decline", "version": 1}
    )
    assert declined.status_code == 200, declined.text
    assert declined.json()["start"] == planned["start"]
    response = await client.patch(path, headers=partner, json={"version": 2, **times()})
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "date_transition_conflict"


async def test_partner_cannot_propose_or_accept_already_finished_date(
    client, two, monkeypatch
):
    _, owner, partner, _ = two
    idea = await card(client, owner, await folder(client, owner))
    planned = await date(client, owner, idea)
    response = await client.post(
        f"{EVENTS}/{planned['id']}/agreement",
        headers=partner,
        json={
            "action": "propose",
            "version": 1,
            **times(utcnow() - timedelta(days=1)),
        },
    )
    assert response.status_code == 400, response.text
    assert response.json()["code"] == "invalid_date_event"

    proposed_start = utcnow() + timedelta(hours=1)
    reply_url = f"{EVENTS}/{planned['id']}/agreement"
    response = await client.post(
        reply_url,
        headers=partner,
        json={
            "action": "propose",
            "version": 1,
            **times(proposed_start),
        },
    )
    assert response.status_code == 200, response.text
    monkeypatch.setattr(
        date_service, "utcnow", lambda: proposed_start + timedelta(hours=3)
    )
    response = await client.post(
        reply_url, headers=owner, json={"action": "accept", "version": 2}
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "date_transition_conflict"
    event = (await client.get(f"{EVENTS}/{planned['id']}", headers=owner)).json()
    assert event["agreement"]["status"] == "proposed"
    assert event["agreement"]["version"] == 2


@pytest.mark.parametrize("foreign_copy", [False, True])
async def test_switch_a_b_a_preserves_managed_event(
    client, two, connect_google, foreign_copy
):
    tokens, owner, _, _ = two
    idea = await card(client, owner, await folder(client, owner))
    planned = await date(client, owner, idea)
    await connect_google(tokens)
    exported = {}
    destinations = {"cal-1": EVENTS_URL, "cal-2": EVENTS_URL.replace("cal-1", "cal-2")}
    with respx.mock(assert_all_called=False) as google:
        google.get(url__startswith=CALENDAR_LIST_URL).mock(
            return_value=httpx.Response(
                200,
                json={
                    "items": [
                        {"id": name, "accessRole": "owner"} for name in destinations
                    ],
                },
            )
        )

        def insert(request):
            body = json.loads(request.content)
            key = (str(request.url), body["id"])
            if key in exported:
                return httpx.Response(409, json={})
            exported[key] = body
            return httpx.Response(200, json=body)

        for name, url in destinations.items():
            google.post(url).mock(side_effect=insert)
            google.get(f"{url}/{planned['id']}").mock(
                side_effect=lambda _, url=url: httpx.Response(
                    200, json=exported[(url, planned["id"])]
                ),
            )
            google.put(f"{url}/{planned['id']}").mock(
                return_value=httpx.Response(200, json={})
            )
        calendar_url = f"{API}/couple/calendar"
        for name in destinations:
            response = await client.put(
                calendar_url, headers=owner, json={"calendar_id": name}
            )
            assert response.status_code == 200, response.text
        if foreign_copy:
            properties = exported[(EVENTS_URL, planned["id"])]["extendedProperties"][
                "private"
            ]
            properties["couplesScope"] = "other-couple"
        response = await client.put(
            calendar_url, headers=owner, json={"calendar_id": "cal-1"}
        )
        assert response.status_code == (502 if foreign_copy else 200), response.text
        assert google.calls[-1].request.method == ("GET" if foreign_copy else "PUT")


async def test_search_does_not_link_to_google_deleted_date(client, two, connect_google):
    tokens, owner, _, _ = two
    idea = await card(client, owner, await folder(client, owner))
    planned = await date(client, owner, idea, summary="Lost Google date")
    await connect_google(tokens)
    with respx.mock(assert_all_called=False) as google:
        google.get(url__startswith=CALENDAR_LIST_URL).mock(
            return_value=httpx.Response(
                200,
                json={"items": [{"id": "cal-1", "accessRole": "owner"}]},
            )
        )
        google.post(EVENTS_URL).mock(return_value=httpx.Response(200, json={}))
        response = await client.put(
            f"{API}/couple/calendar", headers=owner, json={"calendar_id": "cal-1"}
        )
        assert response.status_code == 200, response.text
        google.get(f"{EVENTS_URL}/{planned['id']}").mock(
            return_value=httpx.Response(404, json={})
        )
        google.get(url__startswith=f"{EVENTS_URL}?").mock(
            return_value=httpx.Response(200, json={"items": []})
        )
        event = await client.get(f"{EVENTS}/{planned['id']}", headers=owner)
        assert event.status_code == 404
        result = await client.get(
            f"{API}/search", headers=owner, params={"q": "Lost Google date"}
        )
        assert result.status_code == 200, result.text
        assert planned["id"] not in [item["id"] for item in result.json()]


async def test_relink_exports_date_edited_while_offline(client, two, connect_google):
    tokens, owner, _, _ = two
    idea = await card(client, owner, await folder(client, owner))
    planned = await date(client, owner, idea)
    await connect_google(tokens)
    exported = {}

    def write(request):
        exported.update(json.loads(request.content))
        return httpx.Response(200, json=exported)

    with respx.mock(assert_all_called=False) as google:
        google.get(url__startswith=CALENDAR_LIST_URL).mock(
            return_value=httpx.Response(
                200,
                json={
                    "items": [{"id": "cal-1", "accessRole": "owner"}],
                },
            )
        )
        google.post(EVENTS_URL).mock(
            side_effect=lambda request: (
                httpx.Response(409, json={}) if exported else write(request)
            )
        )
        google.put(f"{EVENTS_URL}/{planned['id']}").mock(side_effect=write)
        google.patch(f"{EVENTS_URL}/{planned['id']}").mock(side_effect=write)
        google.get(f"{EVENTS_URL}/{planned['id']}").mock(
            side_effect=lambda _: httpx.Response(200, json=exported),
        )
        calendar = f"{API}/couple/calendar"
        request = {"calendar_id": "cal-1"}
        assert (
            await client.put(calendar, headers=owner, json=request)
        ).status_code == 200
        assert (await client.delete(calendar, headers=owner)).status_code == 204
        path = f"{EVENTS}/{planned['id']}"
        edited = await client.patch(
            path,
            headers=owner,
            json={"summary": "New title while offline", "version": 1},
        )
        assert edited.status_code == 200, edited.text
        assert (
            await client.put(calendar, headers=owner, json=request)
        ).status_code == 200
        result = await client.get(path, headers=owner)
        assert result.json()["summary"] == "New title while offline"
