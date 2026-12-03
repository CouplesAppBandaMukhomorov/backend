import asyncio
import json
import uuid

import httpx
import pytest
import respx

from app.models.calendar_event import CalendarEvent

CALENDAR_LIST_URL = "https://www.googleapis.com/calendar/v3/users/me/calendarList"
EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/cal-1/events"
CALENDAR_ID = "cal-1"
CALENDAR_PATH = "/api/v1/couple/calendar"
EVENTS_PATH = f"{CALENDAR_PATH}/events"
ALL_DAY = {"summary": "Anniversary", "start": {"date": "2025-06-01"}, "end": {"date": "2025-06-02"}}
TIMED = {
    "summary": "Dinner",
    "start": {"date_time": "2025-06-02T18:00:00", "time_zone": "Asia/Yekaterinburg"},
    "end": {"date_time": "2025-06-02T21:00:00", "time_zone": "Asia/Yekaterinburg"},
    "attendees": ["partner@example.com"],
    "reminders": {"use_default": False, "overrides": [{"method": "popup", "minutes": 15}]},
}
EVENT_WINDOW = {"time_min": "2025-06-01T22:00:00Z", "time_max": "2025-06-03T00:00:00Z"}


def calendar_list_response() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "items": [
                {
                    "id": CALENDAR_ID,
                    "summary": "Our calendar",
                    "timeZone": "Europe/Moscow",
                    "accessRole": "owner",
                    "primary": True,
                }
            ]
        },
    )


def event_payload(event_id: str = "evt-1", summary: str = "Dinner") -> dict:
    return {
        "id": event_id,
        "status": "confirmed",
        "summary": summary,
        "description": "Italian place",
        "location": "Main street 1",
        "start": {"dateTime": "2026-10-14T19:00:00+03:00", "timeZone": "Europe/Moscow"},
        "end": {"dateTime": "2026-10-14T21:00:00+03:00", "timeZone": "Europe/Moscow"},
        "htmlLink": "https://calendar.google.com/event?eid=evt-1",
        "updated": "2026-10-01T10:00:00.000Z",
    }


@pytest.fixture
def google_api():
    with respx.mock(assert_all_called=False) as router:
        yield router


async def link_calendar(client, make_couple, connect_google, google_api):
    tokens, headers, _ = await make_couple("owner@example.com")
    google_api.get(url__startswith=CALENDAR_LIST_URL).mock(return_value=calendar_list_response())
    google_headers = await connect_google(tokens)

    response = await client.put(
        "/api/v1/couple/calendar",
        json={"calendar_id": CALENDAR_ID},
        headers=google_headers,
    )
    assert response.status_code == 200, response.text
    return headers


async def test_link_and_unlink_calendar(client, make_couple, connect_google, google_api):
    headers = await link_calendar(client, make_couple, connect_google, google_api)

    link = await client.get("/api/v1/couple/calendar", headers=headers)
    assert link.status_code == 200
    assert link.json()["calendar_id"] == CALENDAR_ID

    unlinked = await client.delete("/api/v1/couple/calendar", headers=headers)
    assert unlinked.status_code == 204

    empty = await client.get("/api/v1/couple/calendar", headers=headers)
    assert empty.json() is None


async def test_link_calendar_rejects_unknown_id(client, make_couple, connect_google, google_api):
    tokens, _, _ = await make_couple("owner@example.com")
    google_api.get(url__startswith=CALENDAR_LIST_URL).mock(return_value=calendar_list_response())
    headers = await connect_google(tokens)

    response = await client.put(
        "/api/v1/couple/calendar",
        json={"calendar_id": "someone-elses-calendar"},
        headers=headers,
    )
    assert response.status_code == 400
    assert response.json()["code"] == "calendar_not_available"


async def test_link_calendar_rejects_read_only_calendar(client, make_couple, connect_google, google_api):
    tokens, _, _ = await make_couple("owner@example.com")
    google_api.get(url__startswith=CALENDAR_LIST_URL).mock(
        return_value=httpx.Response(
            200,
            json={"items": [{"id": CALENDAR_ID, "summary": "Holidays", "accessRole": "reader"}]},
        )
    )
    headers = await connect_google(tokens)

    response = await client.put(
        "/api/v1/couple/calendar",
        json={"calendar_id": CALENDAR_ID},
        headers=headers,
    )
    assert response.status_code == 400
    assert response.json()["code"] == "calendar_not_writable"


async def test_calendar_requires_google_connection(client, make_couple):
    _, headers, _ = await make_couple("owner@example.com")

    response = await client.put(
        "/api/v1/couple/calendar",
        json={"calendar_id": CALENDAR_ID},
        headers=headers,
    )
    assert response.status_code == 409
    assert response.json()["code"] == "google_not_connected"


async def test_empty_calendar_without_google(client, make_couple):
    _, headers, _ = await make_couple("owner@example.com")

    response = await client.get(EVENTS_PATH, headers=headers, params=EVENT_WINDOW)
    assert response.status_code == 200
    assert response.json() == []


async def test_local_calendar_crud_and_pair_access(client, make_couple, register, auth_headers):
    _, owner, _ = await make_couple()
    _, outsider, _ = await make_couple("outsider@example.com")
    partner = auth_headers(await register("partner@example.com"))
    invitation = await client.post("/api/v1/invitations", headers=owner)
    joined = await client.post(f"/api/v1/invitations/{invitation.json()['code']}/accept", headers=partner)
    assert joined.status_code == 200, joined.text

    timed = await client.post(EVENTS_PATH, headers=owner, json=TIMED)
    all_day = await client.post(EVENTS_PATH, headers=partner, json=ALL_DAY)
    assert timed.status_code == all_day.status_code == 201
    assert all_day.json()["is_all_day"] is True
    assert timed.json()["start"]["date_time"] == "2025-06-02T18:00:00+05:00"
    assert timed.json()["attendees"] == TIMED["attendees"]
    assert timed.json()["html_link"] is None
    author_id = (await client.get("/api/v1/users/me", headers=owner)).json()["id"]
    assert timed.json()["created_by"] == author_id
    assert timed.json()["event_type"] == "shared"
    assert timed.json()["reminders"] == TIMED["reminders"]
    assert all_day.json()["reminders"]["use_default"] is True
    timed_path = f"{EVENTS_PATH}/{timed.json()['id']}"

    listed = await client.get(EVENTS_PATH, headers=partner, params=EVENT_WINDOW)
    assert [event["id"] for event in listed.json()] == [all_day.json()["id"], timed.json()["id"]]
    assert listed.json()[1]["created_by"] == author_id
    assert listed.json()[1]["reminders"] == TIMED["reminders"]
    exclude = await client.get(EVENTS_PATH, headers=partner, params={
        "time_min": "2025-06-02T00:00:00Z", "time_max": "2025-06-02T13:00:00Z",
    })
    assert exclude.json() == []
    other = await client.get(timed_path, headers=outsider)
    assert other.status_code == 404
    assert other.json()["code"] == "calendar_not_found"
    invalid = await client.patch(timed_path, headers=partner, json={"end": {"date": "2025-06-03"}})
    assert invalid.status_code == 400
    assert invalid.json()["code"] == "invalid_event_time"
    edited = await client.patch(timed_path, headers=partner, json={"location": "Home"})
    assert edited.status_code == 200, edited.text
    assert edited.json()["summary"] == TIMED["summary"]
    assert edited.json()["created_by"] == author_id
    assert edited.json()["reminders"] == TIMED["reminders"]
    for settings in ({"use_default": False, "overrides": []}, {"use_default": True}):
        edited = await client.patch(timed_path, headers=partner, json={"reminders": settings})
        assert edited.status_code == 200, edited.text
        read = await client.get(timed_path, headers=owner)
        expected = {"overrides": None, **settings}
        assert edited.json()["reminders"] == read.json()["reminders"] == expected
    assert (await client.delete(timed_path, headers=owner)).status_code == 204
    assert (await client.get(timed_path, headers=partner)).status_code == 404


async def test_link_exports_past_events_and_keeps_ids(client, make_couple, connect_google, google_api, session_factory):
    tokens, headers, _ = await make_couple()
    all_day = await client.post(EVENTS_PATH, headers=headers, json=ALL_DAY)
    timed = await client.post(EVENTS_PATH, headers=headers, json=TIMED)
    assert all_day.status_code == timed.status_code == 201
    day_id, timed_id = all_day.json()["id"], timed.json()["id"]
    async with session_factory() as session:
        legacy = await session.get(CalendarEvent, uuid.UUID(day_id))
        legacy.payload = {**legacy.payload, "reminders": {}}
        await session.commit()
    legacy_view = (await client.get(f"{EVENTS_PATH}/{day_id}", headers=headers)).json()
    assert legacy_view["reminders"] == {"use_default": False, "overrides": []}
    await connect_google(tokens)
    assert (await client.get(CALENDAR_PATH, headers=headers)).json() is None
    google_api.get(url__startswith=CALENDAR_LIST_URL).mock(return_value=calendar_list_response())
    exported: dict[str, dict] = {}

    def create(request):
        body = json.loads(request.content)
        exported[body["id"]] = body
        return httpx.Response(200, json=body)

    google_api.post(EVENTS_URL).mock(side_effect=create)
    link = await client.put(CALENDAR_PATH, headers=headers, json={"calendar_id": CALENDAR_ID})
    assert link.status_code == 200, link.text
    assert set(exported) == {day_id, timed_id}
    assert exported[day_id]["end"] == ALL_DAY["end"]
    assert exported[day_id]["reminders"] == {"useDefault": False, "overrides": []}
    assert exported[timed_id]["start"] == {
        "dateTime": "2025-06-02T18:00:00+05:00", "timeZone": "Asia/Yekaterinburg",
    }
    assert exported[timed_id]["attendees"] == [{"email": "partner@example.com"}]
    assert exported[timed_id]["reminders"]["overrides"] == TIMED["reminders"]["overrides"]

    google_api.get(f"{EVENTS_URL}/{timed_id}").mock(return_value=httpx.Response(200, json=exported[timed_id]))
    imported = (await client.get(f"{EVENTS_PATH}/{timed_id}", headers=headers)).json()
    assert imported["id"] == timed_id
    assert imported["created_by"] == timed.json()["created_by"]
    assert imported["reminders"] == TIMED["reminders"]
    revoked = google_api.post("https://oauth2.googleapis.com/revoke").mock(return_value=httpx.Response(200))
    assert (await client.delete("/api/v1/google/connection", headers=headers)).status_code == 204
    assert revoked.call_count == 2
    assert (await client.get(CALENDAR_PATH, headers=headers)).json() is None
    assert (await client.get(EVENTS_PATH, headers=headers, params=EVENT_WINDOW)).json() == []
    assert (await client.post(EVENTS_PATH, headers=headers, json=TIMED)).status_code == 201


async def test_retry_export_after_partial_failure(client, make_couple, connect_google, google_api):
    tokens, headers, _ = await make_couple()
    events = []
    for payload in (ALL_DAY, TIMED, {**ALL_DAY, "summary": "Third event"}):
        response = await client.post(EVENTS_PATH, headers=headers, json=payload)
        assert response.status_code == 201, response.text
        events.append(response.json())
    edited_id, deleted_id, remaining_id = [event["id"] for event in events]
    await connect_google(tokens)
    google_api.get(url__startswith=CALENDAR_LIST_URL).mock(return_value=calendar_list_response())
    exported: dict[str, dict] = {}
    fail = True

    def create(request):
        body = json.loads(request.content)
        event_id = body["id"]
        if fail and event_id == remaining_id:
            return httpx.Response(503, json={"error": {"message": "Try again"}})
        if event_id in exported:
            return httpx.Response(409, json={"error": {"message": "Already exists"}})
        exported[event_id] = body
        return httpx.Response(200, json=body)

    google_api.post(EVENTS_URL).mock(side_effect=create)
    failed = await client.put(CALENDAR_PATH, headers=headers, json={"calendar_id": CALENDAR_ID})
    assert failed.status_code == 502, failed.text
    assert (await client.get(CALENDAR_PATH, headers=headers)).json() is None
    assert set(exported) == {edited_id, deleted_id}
    edited = await client.patch(f"{EVENTS_PATH}/{edited_id}", headers=headers, json={"summary": "Updated"})
    assert edited.status_code == 200, edited.text
    assert (await client.delete(f"{EVENTS_PATH}/{deleted_id}", headers=headers)).status_code == 204
    assert (await client.get(f"{EVENTS_PATH}/{remaining_id}", headers=headers)).status_code == 200

    google_api.get(f"{EVENTS_URL}/{edited_id}").mock(return_value=httpx.Response(200, json=exported[edited_id]))

    def replace(request):
        exported[edited_id] = json.loads(request.content)
        return httpx.Response(200, json=exported[edited_id])

    def remove(_request):
        del exported[deleted_id]
        return httpx.Response(204)

    google_api.put(f"{EVENTS_URL}/{edited_id}").mock(side_effect=replace)
    google_api.delete(f"{EVENTS_URL}/{deleted_id}").mock(side_effect=remove)
    filtered = google_api.get(url__regex=rf"{EVENTS_URL}\?privateExtendedProperty=.*").mock(
        side_effect=lambda _request: httpx.Response(200, json={"items": list(exported.values())}),
    )
    fail = False
    retried = await client.put(CALENDAR_PATH, headers=headers, json={"calendar_id": CALENDAR_ID})
    assert retried.status_code == 200, retried.text
    assert filtered.called
    assert set(exported) == {edited_id, remaining_id}
    assert exported[edited_id]["summary"] == "Updated"
    assert (await client.delete(CALENDAR_PATH, headers=headers)).status_code == 204
    assert (await client.get(EVENTS_PATH, headers=headers, params=EVENT_WINDOW)).json() == []


@pytest.mark.parametrize("invalid_fields", [
    {"attendees": ["not-an-email"]},
    {"reminders": {"use_default": False, "overrides": [{"method": "sms", "minutes": 15}]}},
    {"reminders": {"use_default": True, "overrides": [{"method": "popup", "minutes": 15}]}},
    {"reminders": {"overrides": [{"method": "popup", "minutes": 40321}]}},
    {"event_type": "shared", "ownership": "personal"},
])
async def test_local_event_rejects_fields_that_google_cannot_import(client, make_couple, invalid_fields):
    _, headers, _ = await make_couple()
    response = await client.post(EVENTS_PATH, headers=headers, json={**TIMED, **invalid_fields})
    assert response.status_code == 422, response.text
    valid = await client.post(EVENTS_PATH, headers=headers, json=TIMED)
    assert valid.status_code == 201, valid.text
    updated = await client.patch(f"{EVENTS_PATH}/{valid.json()['id']}", headers=headers, json=invalid_fields)
    assert updated.status_code == 422, updated.text


async def test_invalid_saved_event_reports_its_id_before_export(
    client, make_couple, session_factory, connect_google, google_api,
):
    tokens, headers, _ = await make_couple()
    created = await client.post(EVENTS_PATH, headers=headers, json=TIMED)
    event_id = created.json()["id"]
    async with session_factory() as db:
        event = await db.get(CalendarEvent, uuid.UUID(event_id))
        event.payload = {**event.payload, "attendees": [{"email": "not-an-email"}]}
        await db.commit()
    await connect_google(tokens)
    google_api.get(url__startswith=CALENDAR_LIST_URL).mock(return_value=calendar_list_response())
    insert = google_api.post(EVENTS_URL).respond(json={})

    invalid = await client.put(CALENDAR_PATH, headers=headers, json={"calendar_id": CALENDAR_ID})
    assert invalid.status_code == 400, invalid.text
    assert invalid.json()["code"] == "calendar_event_invalid"
    assert event_id in invalid.json()["detail"]
    assert not insert.called

    repaired = await client.patch(f"{EVENTS_PATH}/{event_id}", headers=headers, json={"attendees": []})
    assert repaired.status_code == 200, repaired.text
    assert (await client.put(CALENDAR_PATH, headers=headers, json={"calendar_id": CALENDAR_ID})).status_code == 200
    assert insert.call_count == 1


async def test_switch_after_failed_export_cleans_only_copies_of_that_export(
    client, make_couple, connect_google, google_api,
):
    tokens, headers, _ = await make_couple()
    first = await client.post(EVENTS_PATH, headers=headers, json=ALL_DAY)
    second = await client.post(EVENTS_PATH, headers=headers, json=TIMED)
    assert first.status_code == second.status_code == 201
    first_id, second_id = first.json()["id"], second.json()["id"]
    await connect_google(tokens)
    calendars = calendar_list_response().json()
    calendars["items"].append({"id": "cal-2", "accessRole": "writer"})
    google_api.get(url__startswith=CALENDAR_LIST_URL).respond(json=calendars)
    copied = {}

    def create_first(request):
        event = json.loads(request.content)
        if event["id"] == second_id:
            return httpx.Response(503, json={"error": {"message": "Try again"}})
        copied.update(event)
        return httpx.Response(200, json=event)

    google_api.post(EVENTS_URL).mock(side_effect=create_first)
    failed = await client.put(CALENDAR_PATH, headers=headers, json={"calendar_id": CALENDAR_ID})
    assert failed.status_code == 502, failed.text
    assert copied["id"] == first_id
    assert (await client.delete(f"{EVENTS_PATH}/{first_id}", headers=headers)).status_code == 204

    previous = google_api.get(url__regex=rf"{EVENTS_URL}\?privateExtendedProperty=.*")
    previous.respond(403, json={"error": {"message": "Permission denied"}})
    target_url = EVENTS_URL.replace(CALENDAR_ID, "cal-2")
    new_insert = google_api.post(target_url).respond(json={})
    new_list = google_api.get(url__regex=rf"{target_url}\?privateExtendedProperty=.*").respond(json={"items": []})
    blocked = await client.put(CALENDAR_PATH, headers=headers, json={"calendar_id": "cal-2"})
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "calendar_export_cleanup_failed"
    assert not new_insert.called
    assert (await client.get(f"{EVENTS_PATH}/{second_id}", headers=headers)).status_code == 200

    unrelated = {"id": "other", "extendedProperties": {"private": {"couplesLocalExport": "different"}}}
    previous.respond(json={"items": [copied, unrelated]})
    removed = google_api.delete(f"{EVENTS_URL}/{first_id}").respond(204)
    switched = await client.put(CALENDAR_PATH, headers=headers, json={"calendar_id": "cal-2"})
    assert switched.status_code == 200, switched.text
    assert removed.call_count == 1
    assert new_insert.call_count == 1
    assert json.loads(new_insert.calls.last.request.content)["id"] == second_id
    assert previous.calls.last.request.url.params["privateExtendedProperty"].endswith(
        copied["extendedProperties"]["private"]["couplesLocalExport"]
    )
    assert new_list.called


async def test_events_are_readable_during_export(client, make_couple, connect_google, google_api, test_engine):
    if test_engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL row locks and separate connections")
    tokens, headers, _ = await make_couple()
    created = await client.post(EVENTS_PATH, headers=headers, json=TIMED)
    assert created.status_code == 201, created.text
    event_id = created.json()["id"]
    await connect_google(tokens)
    google_api.get(url__startswith=CALENDAR_LIST_URL).mock(return_value=calendar_list_response())
    started, release = asyncio.Event(), asyncio.Event()

    async def blocked_insert(request):
        started.set()
        await release.wait()
        return httpx.Response(200, json=json.loads(request.content))

    google_api.post(EVENTS_URL).mock(side_effect=blocked_insert)
    export = asyncio.create_task(client.put(CALENDAR_PATH, headers=headers, json={"calendar_id": CALENDAR_ID}))
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        listed, single = await asyncio.wait_for(asyncio.gather(
            client.get(EVENTS_PATH, headers=headers, params=EVENT_WINDOW),
            client.get(f"{EVENTS_PATH}/{event_id}", headers=headers),
        ), timeout=3)
        assert [event["id"] for event in listed.json()] == [event_id]
        assert single.json()["id"] == event_id
        assert not export.done()
    finally:
        release.set()
        linked = await asyncio.wait_for(export, timeout=5)
    assert linked.status_code == 200, linked.text


async def test_list_create_update_delete_event(
    client, make_couple, connect_google, google_api, register, auth_headers,
):
    headers = await link_calendar(client, make_couple, connect_google, google_api)

    google_api.get(url__regex=rf"{EVENTS_URL}\?.*").mock(
        return_value=httpx.Response(200, json={"items": [event_payload()]})
    )

    listed = await client.get(
        "/api/v1/couple/calendar/events",
        headers=headers,
        params={"time_min": "2026-10-01T00:00:00+00:00", "time_max": "2026-11-01T00:00:00+00:00"},
    )
    assert listed.status_code == 200, listed.text
    events = listed.json()
    assert len(events) == 1
    assert events[0]["summary"] == "Dinner"
    assert events[0]["is_all_day"] is False
    assert events[0]["attendees"] is None
    assert events[0]["created_by"] is None

    saved = event_payload("evt-new", "Picnic")

    def save_event(request: httpx.Request) -> httpx.Response:
        saved.update(json.loads(request.content))
        return httpx.Response(200, json=saved)

    google_api.post(url__regex=rf"{EVENTS_URL}$").mock(side_effect=save_event)
    created = await client.post(
        "/api/v1/couple/calendar/events",
        headers=headers,
        json={
            "summary": "Picnic",
            "start": {"date_time": "2026-10-14T19:00:00+03:00", "time_zone": "Europe/Moscow"},
            "end": {"date_time": "2026-10-14T21:00:00+03:00", "time_zone": "Europe/Moscow"},
            "reminders": TIMED["reminders"],
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["id"] == "evt-new"
    assert created.json()["summary"] == "Picnic"
    author_id = (await client.get("/api/v1/users/me", headers=headers)).json()["id"]
    assert created.json()["created_by"] == author_id
    assert created.json()["reminders"] == TIMED["reminders"]

    google_api.get(f"{EVENTS_URL}/evt-new").mock(side_effect=lambda _: httpx.Response(200, json=saved))
    single = await client.get(f"{EVENTS_PATH}/evt-new", headers=headers)
    assert single.status_code == 200
    assert single.json()["created_by"] == author_id
    assert single.json()["reminders"] == TIMED["reminders"]

    google_api.patch(f"{EVENTS_URL}/evt-new").mock(side_effect=save_event)
    disabled = {"use_default": False, "overrides": []}
    updated = await client.patch(
        f"{EVENTS_PATH}/evt-new",
        headers=headers,
        json={"summary": "Dinner updated", "reminders": disabled},
    )
    assert updated.status_code == 200
    assert updated.json()["summary"] == "Dinner updated"
    assert updated.json()["created_by"] == author_id
    assert updated.json()["reminders"] == disabled
    assert (await client.get(f"{EVENTS_PATH}/evt-new", headers=headers)).json()["reminders"] == disabled

    partner = auth_headers(await register("partner@example.com"))
    invitation = await client.post("/api/v1/invitations", headers=headers)
    joined = await client.post(f"/api/v1/invitations/{invitation.json()['code']}/accept", headers=partner)
    assert joined.status_code == 200
    for editor in (headers, partner):
        personal = await client.patch(f"{EVENTS_PATH}/evt-new", headers=editor, json={"event_type": "personal"})
        assert personal.status_code == 200, personal.text
        assert personal.json()["owner_id"] == personal.json()["created_by"] == author_id

    google_api.delete(f"{EVENTS_URL}/evt-new").mock(return_value=httpx.Response(204))
    deleted = await client.delete(f"{EVENTS_PATH}/evt-new", headers=headers)
    assert deleted.status_code == 204


async def test_all_day_event_is_flagged(client, make_couple, connect_google, google_api):
    headers = await link_calendar(client, make_couple, connect_google, google_api)

    google_api.get(url__regex=rf"{EVENTS_URL}\?.*").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "evt-anniversary",
                        "status": "confirmed",
                        "summary": "Anniversary",
                        "start": {"date": "2026-06-01"},
                        "end": {"date": "2026-06-02"},
                    }
                ]
            },
        )
    )

    response = await client.get("/api/v1/couple/calendar/events", headers=headers)
    assert response.status_code == 200
    event = response.json()[0]
    assert event["is_all_day"] is True
    assert event["start"]["date"] == "2026-06-01"


async def test_create_event_validates_time_shape(client, make_couple, connect_google, google_api):
    headers = await link_calendar(client, make_couple, connect_google, google_api)

    response = await client.post(
        "/api/v1/couple/calendar/events",
        headers=headers,
        json={
            "summary": "Broken",
            "start": {"date": "2026-10-14", "date_time": "2026-10-14T19:00:00+03:00"},
            "end": {"date_time": "2026-10-14T21:00:00+03:00"},
        },
    )
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


async def test_rejects_unknown_time_zone_by_falling_back(client, make_couple, connect_google, google_api):
    headers = await link_calendar(client, make_couple, connect_google, google_api)

    captured: dict = {}

    def capture(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(200, json=event_payload("evt-tz"))

    google_api.post(url__regex=rf"{EVENTS_URL}$").mock(side_effect=capture)

    response = await client.post(
        "/api/v1/couple/calendar/events",
        headers=headers,
        json={
            "summary": "Timezone check",
            "start": {"date_time": "2026-10-14T19:00:00", "time_zone": "Not/AZone"},
            "end": {"date_time": "2026-10-14T21:00:00", "time_zone": "Not/AZone"},
        },
    )
    assert response.status_code == 201, response.text
    assert captured["start"]["timeZone"] == "UTC"
    assert captured["start"]["dateTime"].endswith("+00:00")


async def test_google_calendars_endpoint_lists_calendars(
    client, make_couple, connect_google, google_api
):
    tokens, _, _ = await make_couple("owner@example.com")
    google_api.get(url__startswith=CALENDAR_LIST_URL).mock(return_value=calendar_list_response())
    headers = await connect_google(tokens)

    response = await client.get("/api/v1/google/calendars", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json() == [
        {
            "id": CALENDAR_ID,
            "summary": "Our calendar",
            "description": None,
            "timezone": "Europe/Moscow",
            "access_role": "owner",
            "primary": True,
        }
    ]


async def test_leaving_owner_unlinks_calendar(client, make_couple, connect_google, google_api, register):
    tokens, owner_headers, _ = await make_couple("owner@example.com")
    google_api.get(url__startswith=CALENDAR_LIST_URL).mock(return_value=calendar_list_response())
    owner_headers = await connect_google(tokens)

    linked = await client.put(
        "/api/v1/couple/calendar",
        json={"calendar_id": CALENDAR_ID},
        headers=owner_headers,
    )
    assert linked.status_code == 200, linked.text

    partner_tokens = await register("partner@example.com")
    partner_headers = {"Authorization": f"Bearer {partner_tokens['access_token']}"}
    invitation = await client.post("/api/v1/invitations", headers=owner_headers)
    await client.post(
        f"/api/v1/invitations/{invitation.json()['code']}/accept",
        headers=partner_headers,
    )

    left = await client.delete("/api/v1/couples/me", headers=owner_headers)
    assert left.status_code == 204

    remaining = await client.get("/api/v1/couple/calendar", headers=partner_headers)
    assert remaining.status_code == 200
    assert remaining.json() is None

    events = await client.get(EVENTS_PATH, headers=partner_headers, params=EVENT_WINDOW)
    assert events.status_code == 200
    assert events.json() == []


async def test_connection_status_without_google(client, register, auth_headers):
    tokens = await register("alone@example.com")

    response = await client.get("/api/v1/google/connection", headers=auth_headers(tokens))
    assert response.status_code == 200
    assert response.json()["connected"] is False


async def test_connect_returns_authorization_url(client, register, auth_headers):
    tokens = await register("alone@example.com")

    response = await client.get("/api/v1/google/connect", headers=auth_headers(tokens))
    assert response.status_code == 200
    url = response.json()["authorization_url"]
    assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert "calendar.events" in url
    assert "access_type=offline" in url
