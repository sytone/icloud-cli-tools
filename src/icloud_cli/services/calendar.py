"""Calendar service for icloud-cli.

Provides CRUD operations for iCloud Calendar events via pyicloud.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
from typing import Any

from dateutil import parser as dateutil_parser
from pyicloud import PyiCloudService
from pyicloud.services.calendar import EventObject

from icloud_cli.config import Config


def _parse_date(date_str: str | None, default: datetime | None = None) -> datetime | None:
    """Parse a date string with natural language support."""
    if date_str is None:
        return default

    # Natural language shortcuts
    now = datetime.now()
    shortcuts = {
        "today": now.replace(hour=0, minute=0, second=0, microsecond=0),
        "tomorrow": (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0),
        "yesterday": (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0),
    }

    if date_str.lower() in shortcuts:
        return shortcuts[date_str.lower()]

    try:
        return dateutil_parser.parse(date_str)
    except (ValueError, TypeError, OverflowError):
        return default


def _format_datetime(dt: Any) -> str:
    """Format a datetime-like object for display."""
    if dt is None:
        return ""
    if isinstance(dt, str):
        try:
            dt = dateutil_parser.parse(dt)
        except (ValueError, TypeError):
            return dt
    if isinstance(dt, datetime):
        return dt.strftime("%Y-%m-%d %H:%M")
    if isinstance(dt, list) and len(dt) >= 4:
        # Calendar events come back as Apple's raw, packed-first list
        # (pyicloud's get_events passes the response through untransformed):
        #   [packed_str, year, month, day, hour, minute, tz_offset_minutes]
        # (Reminders use pyicloud's typed API and return datetimes, not lists,
        # so this function only ever sees the packed-first calendar shape.)
        try:
            parsed = datetime(
                dt[1],
                dt[2],
                dt[3],
                dt[4] if len(dt) > 4 else 0,
                dt[5] if len(dt) > 5 else 0,
            )
            return parsed.strftime("%Y-%m-%d %H:%M")
        except (IndexError, TypeError, ValueError):
            return str(dt)
    if isinstance(dt, (int, float)):
        # Unix timestamp in milliseconds
        try:
            return datetime.fromtimestamp(dt / 1000).strftime("%Y-%m-%d %H:%M")
        except (ValueError, OSError):
            return str(dt)
    return str(dt)


class CalendarService:
    """Manages iCloud Calendar events."""

    def __init__(self, api: PyiCloudService, config: Config):
        self.api = api
        self.config = config

    def list_events(
        self, from_date: str | None = None, to_date: str | None = None
    ) -> list[dict[str, Any]]:
        """List calendar events within a date range.

        Args:
            from_date: Start date string (default: today).
            to_date: End date string (default: 7 days from start).

        Returns:
            List of event dictionaries.
        """
        now = datetime.now()
        start = _parse_date(from_date, default=now.replace(hour=0, minute=0, second=0))
        end = _parse_date(to_date, default=start + timedelta(days=7))

        try:
            cal_name = {
                cal.get("guid"): cal.get("title", "") for cal in self.api.calendar.get_calendars()
            }
            events = self.api.calendar.get_events(from_dt=start, to_dt=end)
        except Exception as e:
            from icloud_cli.output import error

            error(f"Failed to fetch events: {e}")
            return []

        result = []
        for event in events:
            pguid = event.get("pGuid", "")
            result.append(
                {
                    "id": event.get("guid", ""),
                    "title": event.get("title", "Untitled"),
                    "start": _format_datetime(
                        event.get("startDate") or event.get("localStartDate")
                    ),
                    "end": _format_datetime(event.get("endDate") or event.get("localEndDate")),
                    "calendar": cal_name.get(pguid, pguid),
                    "location": event.get("location", ""),
                    "all_day": event.get("allDay", False),
                }
            )

        # Sort by start date
        result.sort(key=lambda x: x.get("start", ""))
        return result

    def _calendar_id(self, name: str, *, writable: bool = True) -> str:
        calendars = self.api.calendar.get_calendars()
        exact = [cal for cal in calendars if cal.get("guid") == name]
        matches = exact or [
            cal for cal in calendars if cal.get("title", "").casefold() == name.casefold()
        ]
        if len(matches) != 1 or not matches[0].get("guid"):
            raise ValueError(f"Calendar '{name}' not found or ambiguous; use its ID.")
        if writable and matches[0].get("readOnly"):
            raise ValueError("Calendar is read-only.")
        return matches[0]["guid"]

    def _event_calendar(
        self, event_id: str, calendar_name: str | None, *, writable: bool = True
    ) -> str:
        if calendar_name is not None:
            return self._calendar_id(calendar_name, writable=writable)
        now = datetime.now()
        events = self.api.calendar.get_events(
            from_dt=now - timedelta(days=365), to_dt=now + timedelta(days=365)
        )
        parents = {ev.get("pGuid") for ev in events if ev.get("guid") == event_id}
        if len(parents) != 1 or not next(iter(parents), None):
            raise ValueError(f"Event '{event_id}' not found or ambiguous; supply --calendar.")
        return parents.pop()

    def get_event(self, event_id: str, calendar_name: str | None = None) -> dict[str, Any] | None:
        """Fetch detail; without a calendar, discovery is limited to +/-365 days."""
        try:
            pguid = self._event_calendar(event_id, calendar_name, writable=False)
            event = self.api.calendar.get_event_detail(pguid, event_id, as_obj=False)
            if event.get("guid") != event_id or event.get("pGuid") != pguid:
                raise ValueError("Event detail identity does not match request.")
            return {
                "id": event["guid"],
                "title": event.get("title", "Untitled"),
                "start": _format_datetime(event.get("startDate")),
                "end": _format_datetime(event.get("endDate")),
                "calendar": pguid,
                "location": event.get("location", ""),
                "description": event.get("description", ""),
                "all_day": event.get("allDay", False),
                "url": event.get("url", ""),
            }
        except Exception as exc:
            from icloud_cli.output import error

            error(f"Failed to fetch event: {exc}")
            return None

    def update_event(
        self,
        event_id: str,
        *,
        title: str | None = None,
        start: str | None = None,
        end: str | None = None,
        location: str | None = None,
        description: str | None = None,
        url: str | None = None,
        all_day: bool | None = None,
        calendar_name: str | None = None,
    ) -> bool:
        """Edit a simple event, retaining its raw detail fields and etag.

        Calendar's add_event posts to the existing GUID as well as new GUIDs.
        Do not round-trip through EventObject's lossy detail conversion.
        """
        try:
            changes = {
                "title": title,
                "location": location,
                "description": description,
                "url": url,
                "allDay": all_day,
            }
            if all(value is None for value in changes.values()) and start is None and end is None:
                raise ValueError("No changes supplied.")
            if title is not None and not title.strip():
                raise ValueError("Title cannot be empty.")
            pguid = self._event_calendar(event_id, calendar_name)
            raw = deepcopy(self.api.calendar.get_event_detail(pguid, event_id, as_obj=False))
            if raw.get("guid") != event_id or raw.get("pGuid") != pguid or not raw.get("etag"):
                raise ValueError("Event detail is missing matching IDs or etag.")
            if any(
                raw.get(key)
                for key in (
                    "readOnly",
                    "recurrenceMaster",
                    "recurrenceException",
                    "recurrence",
                    "recurrenceRule",
                    "recurrenceRules",
                    "hasAttachments",
                    "attachments",
                    "invitees",
                    "alarms",
                )
            ):
                raise ValueError(
                    "Only writable, non-recurring events without related objects can be edited."
                )
            start_dt = _event_datetime(start if start is not None else raw.get("startDate"))
            end_dt = _event_datetime(end if end is not None else raw.get("endDate"))
            # Calendar dates are wall-clock times; timezone is carried in 'tz'.
            if start_dt.tzinfo is not None or end_dt.tzinfo is not None:
                raise ValueError(
                    "Use wall-clock datetimes without offsets; event timezone is preserved."
                )
            event = _CalendarWrite(
                pguid=pguid, guid=event_id, start_date=start_dt, end_date=end_dt, etag=raw["etag"]
            )
            raw.update({key: value for key, value in changes.items() if value is not None})
            for supplied, dt, date_key, local_key, is_start in (
                (start, start_dt, "startDate", "localStartDate", True),
                (end, end_dt, "endDate", "localEndDate", False),
            ):
                if supplied is not None:
                    raw[date_key] = event.dt_to_list(dt, is_start)
                    raw[local_key] = list(raw[date_key])
            if start is not None or end is not None:
                raw["duration"] = event.duration
            raw["lastModifiedDate"] = event.dt_to_list(datetime.now())
            event.payload = raw
            response = self.api.calendar.add_event(event)
            _check_calendar_response(response)
            # A successful HTTP response is not proof that Apple applied an edit.
            # Verify by fetching detail once; never retry an uncertain mutation.
            verified = self.api.calendar.get_event_detail(pguid, event_id, as_obj=False)
            expected = {key: value for key, value in changes.items() if value is not None}
            if start is not None:
                expected["startDate"] = raw["startDate"]
            if end is not None:
                expected["endDate"] = raw["endDate"]
            if (
                verified.get("guid") != event_id
                or verified.get("pGuid") != pguid
                or not verified.get("etag")
                or any(verified.get(key) != value for key, value in expected.items())
            ):
                raise RuntimeError(
                    "Calendar edit outcome is unknown: read-back did not confirm changes. "
                    "Inspect the event before retrying."
                )
            return True
        except Exception as exc:
            from icloud_cli.output import error

            error(f"Failed to update event: {exc}")
            return False

    def add_event(
        self,
        title: str,
        start: str,
        end: str,
        calendar_name: str | None = None,
        location: str | None = None,
        description: str | None = None,
    ) -> bool:
        """Add a new calendar event.

        Args:
            title: Event title.
            start: Start datetime string.
            end: End datetime string.
            calendar_name: Target calendar name (uses default if None).
            location: Event location.
            description: Event description/notes.

        Returns:
            True if event was created successfully.
        """
        start_dt = _parse_date(start)
        end_dt = _parse_date(end)

        if not start_dt or not end_dt:
            from icloud_cli.output import error

            error("Invalid date format. Use YYYY-MM-DD HH:MM or natural language.")
            return False

        try:
            calendars = self.api.calendar.get_calendars()
            selected = calendar_name if calendar_name is not None else self.config.default_calendar
            cal_guid = (
                self._calendar_id(selected) if calendar_name is not None or selected else None
            )
            if cal_guid is None and calendars:
                cal_guid = calendars[0].get("guid")
                if calendars[0].get("readOnly"):
                    raise ValueError("Default calendar is read-only.")
            if not cal_guid:
                raise ValueError("No calendars found.")
            if not title.strip():
                raise ValueError("Title cannot be empty.")

            if start_dt.tzinfo is not None or end_dt.tzinfo is not None:
                raise ValueError("Use wall-clock datetimes without offsets.")

            event_obj = _CalendarWrite(
                pguid=cal_guid,
                title=title,
                start_date=start_dt,
                end_date=end_dt,
                location=location or "",
            )
            event_obj.payload = event_obj.request_data["Event"]
            event_obj.payload["description"] = description or ""
            _check_calendar_response(self.api.calendar.add_event(event_obj))
            return True
        except Exception as e:
            from icloud_cli.output import error

            error(f"Failed to create event: {e}")
            return False

    def delete_event(self, event_id: str, calendar_name: str | None = None) -> bool:
        """Delete a calendar event by ID.

        Args:
            event_id: The event GUID.

        Returns:
            True if event was deleted successfully.
        """
        try:
            pguid = self._event_calendar(event_id, calendar_name)

            event_obj = self.api.calendar.get_event_detail(pguid, event_id, as_obj=True)
            _check_calendar_response(self.api.calendar.remove_event(event_obj))
            return True
        except Exception as e:
            from icloud_cli.output import error

            error(f"Failed to delete event: {e}")
            return False


def _event_datetime(value: Any) -> datetime:
    if value is None:
        raise ValueError("Missing event datetime.")
    if isinstance(value, list) and len(value) >= 6:
        return datetime(*map(int, value[1:6]))
    if isinstance(value, datetime):
        return value
    parsed = _parse_date(value)
    if parsed is None:
        raise ValueError("Invalid event datetime.")
    return parsed


def _check_calendar_response(response: Any) -> None:
    # pyicloud returns JSON without interpreting application-level errors.
    if isinstance(response, dict) and (response.get("error") or response.get("errorCode")):
        raise RuntimeError("Calendar backend reported an error.")


class _CalendarWrite(EventObject):
    """Use pyicloud's existing event POST route without dropping detail fields."""

    payload: dict[str, Any] | None = None

    @property
    def request_data(self) -> dict[str, Any]:
        if self.payload is None:
            return super().request_data
        return {
            "Event": deepcopy(self.payload),
            "Invitee": [],
            "Alarm": [],
            "ClientState": {"Collection": [{"guid": self.pguid, "ctag": None}]},
        }
