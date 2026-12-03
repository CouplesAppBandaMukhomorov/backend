import httpx

from app.core.config import get_settings
from app.core.errors import GoogleApiError

MAX_PAGES = 20
EXPORT_PROPERTY = "couplesLocalExport"
SCOPE_PROPERTY = "couplesScope"


class _DuplicateEvent(Exception):
    pass


class GoogleCalendarClient:
    def __init__(self, access_token: str) -> None:
        self._client = httpx.AsyncClient(
            base_url=get_settings().google_calendar_api_base,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=20,
        )

    async def __aenter__(self) -> "GoogleCalendarClient":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self._client.aclose()

    async def _request(
        self, method: str, url: str, *, conflict_is_duplicate: bool = False,
        ignore_missing: bool = False, **kwargs: object,
    ) -> dict:
        try:
            response = await self._client.request(method, url, **kwargs)
        except httpx.RequestError as exc:
            raise GoogleApiError("Could not reach Google Calendar") from exc
        if response.status_code == 204:
            return {}
        if conflict_is_duplicate and response.status_code == 409:
            raise _DuplicateEvent
        if ignore_missing and response.status_code in (404, 410):
            return {}
        if response.status_code >= 400:
            raise self._build_error(response)
        return response.json()

    @staticmethod
    def _build_error(response: httpx.Response) -> GoogleApiError:
        try:
            payload = response.json()
            message = payload.get("error", {}).get("message") or response.text
        except ValueError:
            message = response.text
        if response.status_code == 404:
            return GoogleApiError(message, code="calendar_not_found", status_code=404)
        if response.status_code in (401, 403):
            return GoogleApiError(message, code="google_access_denied", status_code=403)
        return GoogleApiError(message, code="google_api_error")

    async def list_calendars(self) -> list[dict]:
        data = await self._request(
            "GET",
            "/users/me/calendarList",
            params={"minAccessRole": "writer", "maxResults": 250},
        )
        return data.get("items", [])

    async def get_calendar(self, calendar_id: str) -> dict:
        return await self._request("GET", f"/calendars/{calendar_id}")

    async def list_events(
        self, calendar_id: str, time_min: str, time_max: str | None, *, search: str | None = None,
    ) -> list[dict]:
        events: list[dict] = []
        page_token: str | None = None
        for _ in range(MAX_PAGES):
            params: dict[str, str] = {
                "timeMin": time_min,
                "singleEvents": "true",
                "orderBy": "startTime",
                "maxResults": "250",
            }
            if time_max:
                params["timeMax"] = time_max
            if search:
                params["q"] = search
            if page_token:
                params["pageToken"] = page_token
            data = await self._request("GET", f"/calendars/{calendar_id}/events", params=params)
            events.extend(data.get("items", []))
            page_token = data.get("nextPageToken")
            if not page_token:
                break
        return events

    async def get_event(self, calendar_id: str, event_id: str) -> dict:
        return await self._request("GET", f"/calendars/{calendar_id}/events/{event_id}")

    async def create_event(self, calendar_id: str, payload: dict) -> dict:
        return await self._request("POST", f"/calendars/{calendar_id}/events", json=payload)

    async def export_event(
        self, calendar_id: str, event_id: str, payload: dict, export_id: str, legacy_marker: str,
    ) -> None:
        events_url = f"/calendars/{calendar_id}/events"
        body = {
            **payload,
            "id": event_id,
            "extendedProperties": {"private": {
                **(payload.get("extendedProperties") or {}).get("private", {}),
                EXPORT_PROPERTY: export_id,
                SCOPE_PROPERTY: legacy_marker,
            }},
        }
        try:
            await self._request("POST", events_url, json=body, conflict_is_duplicate=True)
        except _DuplicateEvent:
            existing = await self.get_event(calendar_id, event_id)
            properties = (existing.get("extendedProperties") or {}).get("private", {})
            scope = properties.get(SCOPE_PROPERTY)
            same_couple = (
                scope == legacy_marker
                if scope is not None
                else properties.get(EXPORT_PROPERTY) in (export_id, legacy_marker)
            )
            if not same_couple:
                raise GoogleApiError("Google event ID is already in use")
            await self._request("PUT", f"{events_url}/{event_id}", json=body)

    async def remove_exported_events(
        self, calendar_id: str, export_id: str, event_ids: set[str] | None = None,
    ) -> None:
        url = f"/calendars/{calendar_id}/events"
        params = {"privateExtendedProperty": f"{EXPORT_PROPERTY}={export_id}"}
        matching_ids: set[str] = set()
        while True:
            page = await self._request("GET", url, params=params)
            for item in page.get("items", []):
                properties = (item.get("extendedProperties") or {}).get("private", {})
                if properties.get(EXPORT_PROPERTY) == export_id and (event_ids is None or item["id"] in event_ids):
                    matching_ids.add(item["id"])
            page_token = page.get("nextPageToken")
            if not page_token:
                break
            params["pageToken"] = page_token
        for event_id in matching_ids:
            await self._request("DELETE", f"{url}/{event_id}", ignore_missing=True)

    async def update_event(self, calendar_id: str, event_id: str, payload: dict) -> dict:
        return await self._request("PATCH", f"/calendars/{calendar_id}/events/{event_id}", json=payload)

    async def delete_event(self, calendar_id: str, event_id: str) -> None:
        await self._request("DELETE", f"/calendars/{calendar_id}/events/{event_id}")


    async def get_occurrence(self, calendar_id: str, event_id: str, original: str) -> dict:
        data = await self._request(
            "GET", f"/calendars/{calendar_id}/events/{event_id}/instances",
            params={"originalStart": original, "showDeleted": "true"},
        )
        items = data.get("items", [])
        if not items:
            raise GoogleApiError("Google recurring instance was not found", code="google_instance_missing")
        return items[0]

    async def update_occurrence(
        self, calendar_id: str, event_id: str, original: str, patch: dict | None,
    ) -> None:
        instance = await self.get_occurrence(calendar_id, event_id, original)
        if patch is None:
            if instance.get("status") != "cancelled":
                await self.update_event(calendar_id, instance["id"], {"status": "cancelled"})
        else:
            await self.update_event(calendar_id, instance["id"], patch)

    async def delete_managed_event(self, calendar_id: str, event_id: str) -> None:
        await self._request("DELETE", f"/calendars/{calendar_id}/events/{event_id}", ignore_missing=True)
