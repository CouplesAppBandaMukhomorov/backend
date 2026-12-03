from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dateutil.rrule import rrulestr
from dateutil.tz import datetime_exists

from app.core.errors import BadRequest
from app.models.calendar_event import CalendarEvent
from app.schemas.calendar import EventRecurrence

MAX_OCCURRENCES = 5000


def rule(value: EventRecurrence, start: dict, zone: ZoneInfo) -> list[str]:
    parts = [f"FREQ={value.frequency.upper()}", f"INTERVAL={value.interval}"]
    if value.count is not None:
        parts.append(f"COUNT={value.count}")
    if value.until is not None:
        if start.get("timeZone"):
            try:
                zone = ZoneInfo(start["timeZone"])
            except ZoneInfoNotFoundError:
                pass
        if value.until < moment(start, zone).date():
            raise BadRequest(
                "Recurrence ends before the first event", code="invalid_recurrence"
            )
        if "date" in start:
            until = value.until.strftime("%Y%m%d")
        else:
            local_end = datetime.combine(value.until, time(23, 59, 59), zone)
            until = local_end.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
        parts.append(f"UNTIL={until}")
    return ["RRULE:" + ";".join(parts)]


def moment(value: dict, zone: ZoneInfo) -> datetime:
    if "date" in value:
        return datetime.combine(date.fromisoformat(value["date"]), time(), zone)
    return datetime.fromisoformat(value["dateTime"]).astimezone(zone)


def occurrence_key(start: dict) -> str:
    if "date" in start:
        return date.fromisoformat(start["date"]).strftime("%Y%m%d")
    return (
        datetime.fromisoformat(start["dateTime"])
        .astimezone(UTC)
        .strftime("%Y%m%dT%H%M%SZ")
    )


def occurrence_id(event: CalendarEvent, key: str) -> str:
    return f"{event.id.hex}_{key}"


def original_time(key: str) -> str:
    if len(key) == 8:
        return datetime.strptime(key, "%Y%m%d").date().isoformat()
    return datetime.strptime(key, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC).isoformat()


def times_for_occurrence(body: dict, start: datetime, duration: timedelta) -> dict:
    if "date" in body["start"]:
        return {
            "start": {"date": start.date().isoformat()},
            "end": {"date": (start + duration).date().isoformat()},
        }
    return {
        "start": {**body["start"], "dateTime": start.isoformat()},
        "end": {
            **body["end"],
            "dateTime": (start.astimezone(UTC) + duration)
            .astimezone(start.tzinfo)
            .isoformat(),
        },
    }


def original_occurrences(
    body: dict,
    default_zone: ZoneInfo,
    minimum: datetime,
    maximum: datetime,
) -> Iterator[tuple[str, dict]]:
    zone = ZoneInfo(body["start"].get("timeZone", default_zone.key))
    starts = moment(body["start"], zone)
    ends = moment(body["end"], zone)
    all_day = "date" in body["start"]
    if all_day:
        duration = ends - starts
        anchor = starts.replace(tzinfo=None)
        lower = minimum.astimezone(zone).replace(tzinfo=None) - duration
        upper = maximum.astimezone(zone).replace(tzinfo=None)
    else:
        duration = ends.astimezone(UTC) - starts.astimezone(UTC)
        anchor = starts
        lower = minimum - duration
        upper = maximum
    parts = body["recurrence"][0].split(";")
    count_part = next((part for part in parts if part.startswith("COUNT=")), None)
    if count_part is not None and not all_day:
        parts.remove(count_part)
        remaining = int(count_part.partition("=")[2])
        candidates = iter(rrulestr(";".join(parts), dtstart=anchor))
    else:
        remaining = None
        candidates = rrulestr(";".join(parts), dtstart=anchor).xafter(lower, inc=True)
    emitted = 0
    for interval_start in candidates:
        if interval_start >= upper or remaining == 0 or emitted == MAX_OCCURRENCES:
            break
        if not all_day and not datetime_exists(interval_start):
            continue
        if remaining is not None:
            remaining -= 1
        if interval_start < lower:
            continue
        times = times_for_occurrence(body, interval_start, duration)
        yield occurrence_key(times["start"]), times
        emitted += 1


def instances(
    event: CalendarEvent,
    zone: ZoneInfo,
    minimum: datetime,
    maximum: datetime,
    *,
    upcoming: bool = False,
) -> Iterator[dict]:
    body = event.payload
    if not body:
        return
    if not body.get("recurrence"):
        if (
            moment(body["start"], zone) < maximum
            and moment(body["end"], zone) > minimum
        ):
            yield {**body, "id": event.id.hex}
        return

    exceptions = event.exceptions or {}
    for key, times in original_occurrences(body, zone, minimum, maximum):
        occurs = (
            moment(times["start"], zone) >= minimum
            if upcoming
            else moment(times["end"], zone) > minimum
        )
        if key not in exceptions and occurs:
            yield {
                **body,
                **times,
                "id": occurrence_id(event, key),
                "recurringEventId": event.id.hex,
            }
            if upcoming:
                break
    for key, exception in exceptions.items():
        if exception is None:
            continue
        if (
            moment(exception["start"], zone) < maximum
            and moment(exception["end"], zone) > minimum
        ):
            yield {
                **body,
                **exception,
                "id": occurrence_id(event, key),
                "recurringEventId": event.id.hex,
            }


def get_occurrence(event: CalendarEvent, key: str, zone: ZoneInfo) -> dict | None:
    if key in (event.exceptions or {}):
        exception = event.exceptions[key]
        return {**event.payload, **exception} if exception is not None else None
    if not event.payload.get("recurrence"):
        return None
    try:
        original = original_time(key)
    except ValueError:
        return None
    start = datetime.fromisoformat(original)
    if start.tzinfo is None:
        start = start.replace(tzinfo=zone)
    for occurrence, times in original_occurrences(
        event.payload, zone, start, start + timedelta(seconds=1)
    ):
        if occurrence == key:
            return {**event.payload, **times}
    return None
