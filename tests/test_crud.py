"""Offline CRUD regression tests, including the installed pyicloud serializers."""

from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from pyicloud.services.calendar import CalendarService as BackendCalendar
from pyicloud.services.reminders._writes import RemindersWriteAPI
from pyicloud.services.reminders.models.domain import Reminder

from icloud_cli.main import cli
from icloud_cli.services.calendar import CalendarService
from icloud_cli.services.reminders import RemindersService


@pytest.fixture
def event():
    return {
        "guid": "event-1",
        "pGuid": "cal-1",
        "etag": "etag-7",
        "title": "Old",
        "startDate": ["20250615", 2025, 6, 15, 10, 0, 600],
        "endDate": ["20250615", 2025, 6, 15, 11, 0, 780],
        "localStartDate": ["20250615", 2025, 6, 15, 10, 0, 600],
        "localEndDate": ["20250615", 2025, 6, 15, 11, 0, 780],
        "tz": "Europe/London",
        "description": "Keep notes",
        "url": "https://example.test",
        "location": "Office",
        "duration": 60,
        "allDay": False,
        "createdDate": ["20200101", 2020, 1, 1, 0, 0, 0],
        "unknownServerMetadata": {"retain": True},
    }


@pytest.fixture
def calendar_backend(mock_api, event):
    session = MagicMock()
    stored = {}

    def accept_write(url, **kwargs):
        stored.update(deepcopy(kwargs["json"]["Event"]))
        stored["etag"] = "etag-8"
        return SimpleNamespace(json=lambda: {"Event": [deepcopy(stored)]})

    session.post.side_effect = accept_write
    session.get.side_effect = lambda url, **kw: SimpleNamespace(
        json=lambda: (
            {"Event": [deepcopy(stored or event)]}
            if "/eventdetail/" in url
            else {"Collection": [{"guid": "cal-1", "title": "Personal", "ctag": "ctag-9"}]}
        )
    )
    session.post.return_value.json.return_value = {"Event": [event]}
    backend = BackendCalendar("https://offline.invalid", session, {"dsid": "fake"})
    mock_api.calendar = backend
    return session


def test_calendar_update_real_post_preserves_details(
    mock_api, mock_config, calendar_backend, event
):
    original = deepcopy(event)
    service = CalendarService(mock_api, mock_config)
    assert service.update_event("event-1", calendar_name="Personal", title="New")
    url = calendar_backend.post.call_args.args[0]
    payload = calendar_backend.post.call_args.kwargs["json"]
    assert url.endswith("/ca/events/cal-1/event-1")
    assert payload["ClientState"]["Collection"] == [{"guid": "cal-1", "ctag": "ctag-9"}]
    edited = payload["Event"]
    assert edited["title"] == "New"
    for key in original.keys() - {"title", "lastModifiedDate"}:
        assert edited[key] == original[key], key
    assert event == original


def test_calendar_dates_notes_and_false_values(mock_api, mock_config, calendar_backend):
    service = CalendarService(mock_api, mock_config)
    assert service.update_event(
        "event-1",
        calendar_name="cal-1",
        start="2025-06-15 09:30",
        description="",
        url="",
        location="",
        all_day=False,
    )
    event = calendar_backend.post.call_args.kwargs["json"]["Event"]
    assert event["startDate"] == ["20250615", 2025, 6, 15, 9, 30, 570]
    assert event["localStartDate"] == event["startDate"]
    assert event["duration"] == 90
    assert event["etag"] == "etag-7"
    assert event["description"] == event["url"] == event["location"] == ""
    assert event["allDay"] is False


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"title": " "},
        {"start": "garbage"},
        {"end": "2025-06-14"},
        {"start": "2025-06-15T10:00+01:00"},
    ],
)
def test_calendar_invalid_update_never_writes(mock_api, mock_config, calendar_backend, changes):
    assert not CalendarService(mock_api, mock_config).update_event(
        "event-1", calendar_name="Personal", **changes
    )
    calendar_backend.post.assert_not_called()


@pytest.mark.parametrize(
    "bad",
    [
        {"guid": "other"},
        {"pGuid": "other"},
        {"etag": ""},
        {"readOnly": True},
        {"recurrenceMaster": True},
        {"recurrenceException": True},
        {"recurrence": {"freq": "daily"}},
        {"hasAttachments": True},
        {"invitees": ["person"]},
        {"alarms": ["alarm"]},
    ],
)
def test_calendar_refuses_unsafe_roundtrip(mock_api, mock_config, calendar_backend, event, bad):
    event.update(bad)
    assert not CalendarService(mock_api, mock_config).update_event(
        "event-1", calendar_name="Personal", title="New"
    )
    calendar_backend.post.assert_not_called()


def test_calendar_detail_read_bypasses_discovery(mock_api, mock_config, calendar_backend):
    result = CalendarService(mock_api, mock_config).get_event("event-1", "cal-1")
    assert result["description"] == "Keep notes"
    assert result["url"] == "https://example.test"
    assert not any(url.args[0].endswith("/events") for url in calendar_backend.get.call_args_list)


def test_calendar_create_notes_real_post(mock_api, mock_config, calendar_backend):
    assert CalendarService(mock_api, mock_config).add_event(
        "New", "2025-06-15 10:00", "2025-06-15 11:00", description="Notes"
    )
    assert calendar_backend.post.call_args.kwargs["json"]["Event"]["description"] == "Notes"


@pytest.mark.parametrize("operation", ["add", "update", "delete"])
def test_unknown_calendar_no_fallback(mock_api, mock_config, operation):
    mock_api.calendar.get_calendars.return_value = [{"guid": "cal-1", "title": "Personal"}]
    service = CalendarService(mock_api, mock_config)
    if operation == "add":
        ok = service.add_event("Title", "2025-06-15", "2025-06-16", calendar_name="Typo")
    elif operation == "update":
        ok = service.update_event("event-1", calendar_name="Typo", title="New")
    else:
        ok = service.delete_event("event-1", calendar_name="Typo")
    assert not ok
    mock_api.calendar.add_event.assert_not_called()
    mock_api.calendar.remove_event.assert_not_called()


def test_duplicate_calendar_names_fail_closed(mock_api, mock_config):
    mock_api.calendar.get_calendars.return_value = [
        {"guid": "cal-1", "title": "Work"},
        {"guid": "cal-2", "title": "work"},
    ]
    service = CalendarService(mock_api, mock_config)
    assert not service.add_event("X", "2025-06-15", "2025-06-16", calendar_name="Work")
    assert service.add_event("X", "2025-06-15", "2025-06-16", calendar_name="cal-2")


def test_calendar_error_response_is_failure(mock_api, mock_config, calendar_backend):
    calendar_backend.post.side_effect = None
    calendar_backend.post.return_value.json.return_value = {"errorCode": "CONFLICT"}
    assert not CalendarService(mock_api, mock_config).update_event(
        "event-1", calendar_name="cal-1", title="New"
    )


@pytest.fixture
def reminder_backend(mock_api):
    reminder = Reminder(
        id="Reminder/ABC",
        list_id="List/LIST",
        title="Old",
        desc="Keep notes",
        server_title="Old",
        server_desc="Keep notes",
        record_change_tag="tag-7",
        due_date=datetime(2025, 6, 15, 10, tzinfo=timezone.utc),
        time_zone="Europe/London",
        priority=5,
        flagged=True,
        completed=True,
        completed_date=datetime(2025, 6, 14, tzinfo=timezone.utc),
        alarm_ids=["ALARM"],
        attachment_ids=["ATTACH"],
        recurrence_rule_ids=["RULE"],
        parent_reminder_id="Reminder/PARENT",
    )
    raw = MagicMock()
    raw.lookup.return_value = SimpleNamespace(records=[])
    raw.modify.return_value = SimpleNamespace(records=[])
    writer = RemindersWriteAPI(lambda: raw, MagicMock(), MagicMock())
    mock_api.reminders.get.return_value = reminder
    mock_api.reminders.update.side_effect = writer.update
    mock_api.reminders.lists.return_value = [SimpleNamespace(id="List/LIST", title="Work")]
    return reminder, raw


def test_reminder_update_real_cloudkit_payload(mock_api, mock_config, reminder_backend):
    reminder, raw = reminder_backend
    old = reminder.model_dump()
    service = RemindersService(mock_api, mock_config)
    assert service.update_reminder("Reminder/ABC", priority=0, flagged=False)
    record = raw.modify.call_args.kwargs["operations"][0].record.model_dump(mode="json")
    assert record["recordName"] == "Reminder/ABC"
    assert record["recordChangeTag"] == "tag-7"
    assert record["fields"]["Priority"]["value"] == 0
    assert record["fields"]["Flagged"]["value"] == 0
    assert record["fields"]["TimeZone"]["value"] == "Europe/London"
    assert record["fields"]["Completed"]["value"] == 1
    assert record["fields"]["CompletionDate"]["value"] == int(
        old["completed_date"].timestamp() * 1000
    )
    assert record["fields"]["ParentReminder"]["value"]["recordName"] == "Reminder/PARENT"
    assert "TitleDocument" not in record["fields"]
    assert "NotesDocument" not in record["fields"]
    for key in (
        "id",
        "list_id",
        "due_date",
        "desc",
        "title",
        "alarm_ids",
        "attachment_ids",
        "recurrence_rule_ids",
        "record_change_tag",
    ):
        assert getattr(reminder, key) == old[key]


def test_reminder_uncomplete_clears_timestamp(mock_api, mock_config, reminder_backend):
    reminder, raw = reminder_backend
    assert RemindersService(mock_api, mock_config).uncomplete_reminder("Reminder/ABC")
    fields = raw.modify.call_args.kwargs["operations"][0].record.model_dump(mode="json")["fields"]
    assert fields["Completed"]["value"] == 0
    assert fields["CompletionDate"]["value"] is None
    assert not reminder.completed
    assert reminder.completed_date is None


@pytest.mark.parametrize(
    "due,all_day,hour", [("2025-07-04", True, 12), ("2025-07-04 09:30", False, 9)]
)
def test_reminder_update_due(mock_api, mock_config, reminder_backend, due, all_day, hour):
    reminder, raw = reminder_backend
    assert RemindersService(mock_api, mock_config).update_reminder("Reminder/ABC", due_date=due)
    assert reminder.all_day is all_day
    assert reminder.due_date.hour == hour
    assert reminder.time_zone == (None if all_day else "UTC")
    assert raw.modify.call_args.kwargs["operations"][0].record.model_dump(mode="json")["fields"][
        "AllDay"
    ]["value"] == int(all_day)


def test_reminder_clear_due_and_text(mock_api, mock_config, reminder_backend):
    reminder, raw = reminder_backend
    assert RemindersService(mock_api, mock_config).update_reminder(
        "Reminder/ABC", description="", title="New", clear_due=True
    )
    fields = raw.modify.call_args.kwargs["operations"][0].record.model_dump(mode="json")["fields"]
    assert fields["DueDate"]["value"] is None
    assert fields["TimeZone"]["value"] is None
    assert fields["AllDay"]["value"] == 0
    from pyicloud.services.reminders._protocol import _decode_crdt_document

    assert _decode_crdt_document(fields["TitleDocument"]["value"]) == "New"
    assert _decode_crdt_document(fields["NotesDocument"]["value"]) == ""
    assert reminder.desc == ""


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"title": " "},
        {"priority": 2},
        {"due_date": "bad"},
        {"due_date": "2025-06-15", "clear_due": True},
    ],
)
def test_reminder_invalid_update_no_write(mock_api, mock_config, reminder_backend, kwargs):
    _, raw = reminder_backend
    assert not RemindersService(mock_api, mock_config).update_reminder("Reminder/ABC", **kwargs)
    raw.modify.assert_not_called()


def test_reminder_backend_failure_propagates(mock_api, mock_config, reminder_backend):
    _, raw = reminder_backend
    raw.modify.side_effect = RuntimeError("conflict")
    assert not RemindersService(mock_api, mock_config).update_reminder("Reminder/ABC", title="New")


def test_reminder_read_by_id_and_deleted(mock_api, mock_config, reminder_backend):
    reminder, _ = reminder_backend
    service = RemindersService(mock_api, mock_config)
    result = service.get_reminder("Reminder/ABC")
    assert result["id"] == "Reminder/ABC"
    assert result["list"] == "Work"
    assert result["description"] == "Keep notes"
    assert result["completed"]
    mock_api.reminders.get.assert_called_once_with("Reminder/ABC")
    reminder.deleted = True
    assert service.get_reminder("Reminder/ABC") is None
    assert not service.update_reminder("Reminder/ABC", title="New")


@pytest.mark.parametrize("selected", ["Typo", "Work"])
def test_reminder_missing_ambiguous_list_no_fallback(mock_api, mock_config, selected):
    mock_api.reminders.lists.return_value = [
        SimpleNamespace(id="List/1", title="Work"),
        SimpleNamespace(id="List/2", title="work"),
    ]
    assert not RemindersService(mock_api, mock_config).add_reminder("New", list_name=selected)
    mock_api.reminders.create.assert_not_called()


def test_configured_defaults_fail_closed(mock_api, mock_config):
    mock_config.default_calendar = "Missing"
    mock_config.default_reminder_list = "Missing"
    mock_api.calendar.get_calendars.return_value = [{"guid": "c", "title": "Other"}]
    mock_api.reminders.lists.return_value = [SimpleNamespace(id="l", title="Other")]
    assert not CalendarService(mock_api, mock_config).add_event("X", "2025-06-15", "2025-06-16")
    assert not RemindersService(mock_api, mock_config).add_reminder("X")
    mock_api.calendar.add_event.assert_not_called()
    mock_api.reminders.create.assert_not_called()


@pytest.fixture
def offline_cli(mock_api, mock_config):
    with (
        patch("icloud_cli.main.Config.load", return_value=mock_config),
        patch("icloud_cli.main.AuthManager", return_value=SimpleNamespace(api=mock_api)),
    ):
        yield


@pytest.mark.parametrize("command", ["update", "edit"])
def test_calendar_cli_wiring(runner, offline_cli, command):
    with patch("icloud_cli.services.calendar.CalendarService") as cls:
        result = runner.invoke(
            cli,
            [
                "calendar",
                command,
                "event-1",
                "--experimental",
                "--title",
                "New",
                "--notes",
                "",
                "--timed",
                "--calendar",
                "cal-1",
            ],
        )
    assert result.exit_code == 0, result.output
    cls.return_value.update_event.assert_called_once_with(
        "event-1",
        title="New",
        start=None,
        end=None,
        calendar_name="cal-1",
        location=None,
        description="",
        url=None,
        all_day=False,
    )


@pytest.mark.parametrize("command", ["update", "edit"])
def test_reminder_cli_wiring(runner, offline_cli, command):
    with patch("icloud_cli.services.reminders.RemindersService") as cls:
        result = runner.invoke(
            cli,
            [
                "reminders",
                command,
                "Reminder/ABC",
                "--description",
                "",
                "--priority",
                "0",
                "--unflagged",
                "--incomplete",
                "--clear-due",
            ],
        )
    assert result.exit_code == 0, result.output
    cls.return_value.update_reminder.assert_called_once_with(
        "Reminder/ABC",
        title=None,
        description="",
        due_date=None,
        clear_due=True,
        priority=0,
        flagged=False,
        completed=False,
    )


def test_reminder_cli_conflict(runner, offline_cli):
    with patch("icloud_cli.services.reminders.RemindersService") as cls:
        result = runner.invoke(
            cli, ["reminders", "update", "r", "--due", "2025-06-15", "--clear-due"]
        )
    assert result.exit_code == 2
    cls.assert_not_called()


def test_reminder_cli_uncomplete_and_show(runner, offline_cli):
    with patch("icloud_cli.services.reminders.RemindersService") as cls:
        cls.return_value.get_reminder.return_value = {"id": "Reminder/ABC", "title": "New"}
        result = runner.invoke(cli, ["reminders", "uncomplete", "Reminder/ABC"])
        assert result.exit_code == 0, result.output
        cls.return_value.uncomplete_reminder.assert_called_once_with("Reminder/ABC")
        result = runner.invoke(cli, ["--format", "json", "reminders", "show", "Reminder/ABC"])
        assert result.exit_code == 0, result.output
        assert '"id": "Reminder/ABC"' in result.output


@pytest.mark.parametrize("group", ["calendar", "reminders"])
def test_update_cli_failure_nonzero(runner, offline_cli, group):
    with patch(
        f"icloud_cli.services.{group if group == 'reminders' else 'calendar'}."
        f"{'RemindersService' if group == 'reminders' else 'CalendarService'}"
    ) as cls:
        service = cls.return_value
        service.update_event.return_value = False
        service.update_reminder.return_value = False
        args = [group, "update", "id", "--title", "New"]
        if group == "calendar":
            args.append("--experimental")
        result = runner.invoke(cli, args)
    assert result.exit_code == 1
    assert "updated." not in result.output


def test_reminder_change_tag_refreshed_from_ack(mock_api, mock_config, reminder_backend):
    from pyicloud.common.cloudkit import CKRecord

    reminder, raw = reminder_backend
    raw.modify.return_value = SimpleNamespace(
        records=[
            CKRecord(
                recordName="Reminder/ABC", recordType="Reminder", fields={}, recordChangeTag="tag-8"
            )
        ]
    )
    assert RemindersService(mock_api, mock_config).update_reminder("Reminder/ABC", flagged=False)
    sent = raw.modify.call_args.kwargs["operations"][0].record
    assert sent.recordChangeTag == "tag-7"
    assert reminder.record_change_tag == "tag-8"


def test_reminder_per_record_conflict_fails(mock_api, mock_config, reminder_backend):
    from pyicloud.common.cloudkit import CKErrorItem

    reminder, raw = reminder_backend
    raw.modify.return_value = SimpleNamespace(
        records=[
            CKErrorItem(recordName="Reminder/ABC", serverErrorCode="CONFLICT", reason="stale tag")
        ]
    )
    assert not RemindersService(mock_api, mock_config).update_reminder(
        "Reminder/ABC", flagged=False
    )
    assert reminder.record_change_tag == "tag-7"


def test_reminder_unreadable_text_never_written(mock_api, mock_config, reminder_backend):
    reminder, raw = reminder_backend
    reminder.undecodable_text_fields = ("NotesDocument",)
    assert not RemindersService(mock_api, mock_config).update_reminder("Reminder/ABC", title="New")
    raw.modify.assert_not_called()


def test_reminder_missing_read_and_update(mock_api, mock_config):
    mock_api.reminders.get.side_effect = LookupError("not found")
    service = RemindersService(mock_api, mock_config)
    assert service.get_reminder("missing") is None
    assert not service.update_reminder("missing", title="New")
    mock_api.reminders.update.assert_not_called()


def test_reminder_complete_idempotent_timestamp(mock_api, mock_config, reminder_backend):
    reminder, _ = reminder_backend
    previous_date = reminder.completed_date
    service = RemindersService(mock_api, mock_config)
    assert service.complete_reminder("Reminder/ABC")
    assert reminder.completed_date == previous_date
    assert service.uncomplete_reminder("Reminder/ABC")
    assert service.complete_reminder("Reminder/ABC")
    assert reminder.completed
    assert reminder.completed_date is not None
    assert reminder.completed_date != previous_date


def test_calendar_can_show_readonly_but_not_edit(mock_api, mock_config, calendar_backend, event):
    event["readOnly"] = True
    service = CalendarService(mock_api, mock_config)
    assert service.get_event("event-1", "cal-1") is not None
    assert not service.update_event("event-1", calendar_name="cal-1", title="New")
    calendar_backend.post.assert_not_called()


def test_reminder_explicit_id_resolves_duplicate_titles(mock_api, mock_config):
    mock_api.reminders.lists.return_value = [
        SimpleNamespace(id="List/1", title="Work"),
        SimpleNamespace(id="List/2", title="work"),
    ]
    assert RemindersService(mock_api, mock_config).add_reminder("New", list_name="List/2")
    assert mock_api.reminders.create.call_args.kwargs["list_id"] == "List/2"


@pytest.mark.parametrize("command", ["update", "edit"])
def test_calendar_cli_requires_explicit_experimental_opt_in(runner, offline_cli, command):
    with patch("icloud_cli.services.calendar.CalendarService") as cls:
        result = runner.invoke(cli, ["calendar", command, "event-1", "--title", "New"])
    assert result.exit_code == 2
    assert "--experimental" in result.output
    cls.assert_not_called()


@pytest.mark.parametrize("response", [None, {}, {"Event": []}])
def test_calendar_update_unapplied_response_is_not_success(
    mock_api, mock_config, calendar_backend, response, capsys
):
    calendar_backend.post.side_effect = None
    calendar_backend.post.return_value.json.return_value = response
    assert not CalendarService(mock_api, mock_config).update_event(
        "event-1", calendar_name="cal-1", title="New"
    )
    calendar_backend.post.assert_called_once()
    assert "outcome is unknown" in capsys.readouterr().err


def test_calendar_update_readback_error_never_retries(mock_api, mock_config, event):
    mock_api.calendar.get_calendars.return_value = [{"guid": "cal-1", "title": "Personal"}]
    mock_api.calendar.get_event_detail.side_effect = [deepcopy(event), RuntimeError("offline")]
    mock_api.calendar.add_event.return_value = {}
    assert not CalendarService(mock_api, mock_config).update_event(
        "event-1", calendar_name="cal-1", title="New"
    )
    mock_api.calendar.add_event.assert_called_once()
