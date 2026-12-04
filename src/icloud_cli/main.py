"""icloud-cli — Access iCloud services from Linux.

Main CLI entry point using Click with subcommand groups.
"""

from __future__ import annotations

import os
from pathlib import Path

import click

from icloud_cli import __version__
from icloud_cli.auth import AuthManager
from icloud_cli.config import Config
from icloud_cli.output import error, info, render, render_detail, success

# ─── Global context ──────────────────────────────────────────────────────────

class AppContext:
    """Shared application context passed through Click."""

    def __init__(self):
        self.config: Config | None = None
        self.auth: AuthManager | None = None
        self._format: str = "table"

    @property
    def format(self) -> str:
        return self._format

    @format.setter
    def format(self, value: str):
        self._format = value


pass_context = click.make_pass_decorator(AppContext, ensure=True)


# ─── Root CLI group ──────────────────────────────────────────────────────────

@click.group()
@click.option(
    "--format", "-f",
    type=click.Choice(["table", "json", "plain"], case_sensitive=False),
    default=None,
    help="Output format (overrides config).",
)
@click.option(
    "--config", "-c",
    type=click.Path(exists=False),
    default=None,
    help="Path to config file.",
)
@click.option("--verbose", "-v", is_flag=True, help="Enable verbose output.")
@click.version_option(version=__version__, prog_name="icloud-cli")
@pass_context
def cli(ctx: AppContext, format: str | None, config: str | None, verbose: bool):
    """☁️  icloud-cli — Access iCloud services from Linux.

    Manage your Calendar, Reminders, Notes, and Find My devices
    right from the terminal.
    """
    # Intentionally process-wide: dependency cookie/session writes inherit it.
    os.umask(0o077)
    config_path = Path(config) if config else None
    ctx.config = Config.load(config_path)
    ctx.config.ensure_dirs()

    if verbose:
        ctx.config.verbose = True

    ctx.format = format or ctx.config.default_format
    ctx.auth = AuthManager(ctx.config)


# ─── Auth commands ───────────────────────────────────────────────────────────

@cli.command()
@pass_context
def login(ctx: AppContext):
    """Log in to your iCloud account."""
    if ctx.auth.login():
        info("Use 'icloud-cli notes setup-imap' to enable Notes access.")


@cli.command()
@pass_context
def logout(ctx: AppContext):
    """Log out and clear stored credentials."""
    ctx.auth.logout()


@cli.command()
@pass_context
def status(ctx: AppContext):
    """Show authentication status."""
    data = ctx.auth.get_status()
    render_detail(data, format=ctx.format, title="Auth Status")


# ─── Calendar commands ───────────────────────────────────────────────────────

@cli.group()
def calendar():
    """📅 Manage iCloud Calendar events."""
    pass


@calendar.command("list")
@click.option("--from", "from_date", default=None, help="Start date (YYYY-MM-DD or 'today').")
@click.option("--to", "to_date", default=None, help="End date (YYYY-MM-DD or 'today').")
@pass_context
def calendar_list(ctx: AppContext, from_date: str | None, to_date: str | None):
    """List calendar events."""
    from icloud_cli.services.calendar import CalendarService

    service = CalendarService(ctx.auth.api, ctx.config)
    events = service.list_events(from_date, to_date)
    render(events, format=ctx.format, title="Calendar Events",
           columns=["title", "start", "end", "calendar", "location"])


@calendar.command("show")
@click.argument("event_id")
@click.option("--calendar", "calendar_name",
              help="Calendar name or ID (avoids date-limited discovery).")
@pass_context
def calendar_show(ctx: AppContext, event_id: str, calendar_name: str | None):
    """Show details of a specific event."""
    from icloud_cli.services.calendar import CalendarService

    service = CalendarService(ctx.auth.api, ctx.config)
    event = service.get_event(event_id, calendar_name=calendar_name)
    if event:
        render_detail(event, format=ctx.format, title="Event Details")
    else:
        error(f"Event '{event_id}' not found.")


@calendar.command("add")
@click.option("--title", "-t", required=True, help="Event title.")
@click.option("--start", "-s", required=True, help="Start datetime (YYYY-MM-DD HH:MM).")
@click.option("--end", "-e", required=True, help="End datetime (YYYY-MM-DD HH:MM).")
@click.option("--calendar", "-c", "calendar_name", default=None, help="Calendar name.")
@click.option("--location", "-l", default=None, help="Event location.")
@click.option("--notes", "-n", default=None, help="Event notes/description.")
@pass_context
def calendar_add(
    ctx: AppContext,
    title: str,
    start: str,
    end: str,
    calendar_name: str | None,
    location: str | None,
    notes: str | None,
):
    """Add a new calendar event."""
    from icloud_cli.services.calendar import CalendarService

    service = CalendarService(ctx.auth.api, ctx.config)
    result = service.add_event(
        title=title,
        start=start,
        end=end,
        calendar_name=calendar_name,
        location=location,
        description=notes,
    )
    if result:
        success(f"Event '{title}' created.")
    else:
        error("Failed to create event.")


@calendar.command("update")
@click.argument("event_id")
@click.option("--title", "-t", default=None)
@click.option("--start", "-s", default=None, help="New wall-clock start, without UTC offset.")
@click.option("--end", "-e", default=None, help="New wall-clock end, without UTC offset.")
@click.option("--calendar", "-c", "calendar_name", default=None,
              help="Existing calendar name or ID; not a move operation.")
@click.option("--location", "-l", default=None, help="Use an empty string to clear.")
@click.option("--notes", "-n", default=None, help="Use an empty string to clear.")
@click.option("--url", default=None, help="Use an empty string to clear.")
@click.option("--all-day/--timed", default=None, help="Change all-day status.")
@click.option("--experimental", is_flag=True,
              help="Opt in to the offline-tested, Apple-unverified Calendar update route.")
@pass_context
def calendar_update(
    ctx: AppContext, event_id: str, title: str | None, start: str | None,
    end: str | None, calendar_name: str | None, location: str | None,
    notes: str | None, url: str | None, all_day: bool | None, experimental: bool,
):
    """Edit a simple event; omitted fields stay unchanged (experimental)."""
    if not experimental:
        raise click.UsageError(
            "Calendar updates are not live-verified. Use --experimental only on test events."
        )
    from icloud_cli.services.calendar import CalendarService

    service = CalendarService(ctx.auth.api, ctx.config)
    if not service.update_event(
        event_id, title=title, start=start, end=end, calendar_name=calendar_name,
        location=location, description=notes, url=url, all_day=all_day,
    ):
        raise click.ClickException("Failed to update event.")
    success(f"Event '{event_id}' updated.")


calendar.add_command(calendar_update, "edit")


@calendar.command("delete")
@click.argument("event_id")
@click.option("--calendar", "calendar_name", help="Calendar name or ID.")
@pass_context
def calendar_delete(ctx: AppContext, event_id: str, calendar_name: str | None):
    """Delete a calendar event."""
    from icloud_cli.services.calendar import CalendarService

    service = CalendarService(ctx.auth.api, ctx.config)
    if service.delete_event(event_id, calendar_name=calendar_name):
        success(f"Event '{event_id}' deleted.")
    else:
        error(f"Failed to delete event '{event_id}'.")


# ─── Reminders commands ─────────────────────────────────────────────────────

@cli.group()
def reminders():
    """✅ Manage iCloud Reminders."""
    pass


@reminders.command("list")
@click.option("--list", "list_name", default=None, help="Filter by reminder list name.")
@click.option("--completed", is_flag=True, help="Include completed reminders.")
@pass_context
def reminders_list(ctx: AppContext, list_name: str | None, completed: bool):
    """List reminders."""
    from icloud_cli.services.reminders import RemindersService

    service = RemindersService(ctx.auth.api, ctx.config)
    items = service.list_reminders(list_name=list_name, show_completed=completed)
    render(items, format=ctx.format, title="Reminders",
           columns=["title", "list", "due_date", "priority", "completed"])


@reminders.command("show")
@click.argument("reminder_id")
@pass_context
def reminders_show(ctx: AppContext, reminder_id: str):
    """Fetch one reminder by ID (including completed reminders)."""
    from icloud_cli.services.reminders import RemindersService

    service = RemindersService(ctx.auth.api, ctx.config)
    item = service.get_reminder(reminder_id)
    if item is None:
        raise click.ClickException("Reminder unavailable.")
    render_detail(item, format=ctx.format, title="Reminder")


@reminders.command("update")
@click.argument("reminder_id")
@click.option("--title", "-t", default=None)
@click.option("--description", default=None, help="Use an empty string to clear.")
@click.option("--due", "-d", default=None, help="Date or datetime (naive times are UTC).")
@click.option("--clear-due", is_flag=True, help="Remove the due date.")
@click.option("--priority", type=click.Choice(["0", "1", "5", "9"]), default=None,
              help="0 none, 1 high, 5 medium, 9 low.")
@click.option("--flagged/--unflagged", default=None)
@click.option("--completed/--incomplete", default=None)
@pass_context
def reminders_update(
    ctx: AppContext, reminder_id: str, title: str | None, description: str | None,
    due: str | None, clear_due: bool, priority: str | None,
    flagged: bool | None, completed: bool | None,
):
    """Edit reminder fields; omitted fields stay unchanged."""
    if due is not None and clear_due:
        raise click.UsageError("--due and --clear-due are mutually exclusive.")
    from icloud_cli.services.reminders import RemindersService

    service = RemindersService(ctx.auth.api, ctx.config)
    if not service.update_reminder(
        reminder_id, title=title, description=description, due_date=due,
        clear_due=clear_due, priority=int(priority) if priority is not None else None,
        flagged=flagged, completed=completed,
    ):
        raise click.ClickException("Failed to update reminder.")
    success(f"Reminder '{reminder_id}' updated.")


reminders.add_command(reminders_update, "edit")


@reminders.command("uncomplete")
@click.argument("reminder_id")
@pass_context
def reminders_uncomplete(ctx: AppContext, reminder_id: str):
    """Reopen a completed reminder."""
    from icloud_cli.services.reminders import RemindersService

    service = RemindersService(ctx.auth.api, ctx.config)
    if not service.uncomplete_reminder(reminder_id):
        raise click.ClickException("Failed to reopen reminder.")
    success(f"Reminder '{reminder_id}' reopened.")


@reminders.command("add")
@click.option("--title", "-t", required=True, help="Reminder title.")
@click.option(
    "--due",
    "-d",
    default=None,
    help="Due date. A bare date (YYYY-MM-DD) creates an all-day reminder; "
    "add a time (YYYY-MM-DD HH:MM) for a timed reminder.",
)
@click.option("--list", "-l", "list_name", default=None, help="Reminder list name.")
@click.option("--description", default=None, help="Reminder description.")
@pass_context
def reminders_add(
    ctx: AppContext, title: str, due: str | None, list_name: str | None, description: str | None
):
    """Add a new reminder."""
    from icloud_cli.services.reminders import RemindersService

    service = RemindersService(ctx.auth.api, ctx.config)
    result = service.add_reminder(
        title=title, due_date=due,
        list_name=list_name, description=description,
    )
    if result:
        success(f"Reminder '{title}' created.")
    else:
        error("Failed to create reminder.")


@reminders.group("lists")
def reminders_lists():
    """Manage reminder lists."""
    pass


@reminders_lists.command("list")
@pass_context
def reminders_lists_list(ctx: AppContext):
    """List reminder lists."""
    from icloud_cli.services.reminders import RemindersService

    service = RemindersService(ctx.auth.api, ctx.config)
    items = service.list_reminder_lists()
    render(items, format=ctx.format, title="Reminder Lists",
           columns=["title", "count", "color", "id"])


@reminders_lists.command("create")
@click.argument("name")
@click.option("--color", default="blue", help="List color.")
@pass_context
def reminders_lists_create(ctx: AppContext, name: str, color: str):
    """Create a reminder list."""
    from icloud_cli.services.reminders import RemindersService

    service = RemindersService(ctx.auth.api, ctx.config)
    list_id = service.create_list(name, color=color)
    if list_id:
        success(f"Reminder list '{name}' created.")
    else:
        error(f"Failed to create reminder list '{name}'.")


@reminders.group("sections")
def reminders_sections():
    """Manage reminder list sections."""
    pass


@reminders_sections.command("create")
@click.argument("list_name")
@click.argument("section_name")
@pass_context
def reminders_sections_create(ctx: AppContext, list_name: str, section_name: str):
    """Create a section in a reminder list."""
    from icloud_cli.services.reminders import RemindersService

    service = RemindersService(ctx.auth.api, ctx.config)
    section_id = service.create_section(list_name=list_name, section_name=section_name)
    if section_id:
        success(f"Reminder section '{section_name}' created.")
    else:
        error(f"Failed to create reminder section '{section_name}'.")


@reminders.command("complete")
@click.argument("reminder_id")
@pass_context
def reminders_complete(ctx: AppContext, reminder_id: str):
    """Mark a reminder as completed."""
    from icloud_cli.services.reminders import RemindersService

    service = RemindersService(ctx.auth.api, ctx.config)
    if service.complete_reminder(reminder_id):
        success(f"Reminder '{reminder_id}' marked as completed.")
    else:
        error(f"Failed to complete reminder '{reminder_id}'.")


@reminders.command("delete")
@click.argument("reminder_id")
@pass_context
def reminders_delete(ctx: AppContext, reminder_id: str):
    """Delete a reminder."""
    from icloud_cli.services.reminders import RemindersService

    service = RemindersService(ctx.auth.api, ctx.config)
    if service.delete_reminder(reminder_id):
        success(f"Reminder '{reminder_id}' deleted.")
    else:
        error(f"Failed to delete reminder '{reminder_id}'.")


# ─── Notes commands ──────────────────────────────────────────────────────────

@cli.group()
def notes():
    """📝 Manage iCloud Notes."""
    pass


@notes.command("setup-imap")
@pass_context
def notes_setup_imap(ctx: AppContext):
    """Set up app-specific password for Notes access."""
    ctx.auth.setup_imap_password()


@notes.command("list")
@click.option("--folder", "-f", default=None, help="Filter by folder name.")
@pass_context
def notes_list(ctx: AppContext, folder: str | None):
    """List notes."""
    from icloud_cli.services.notes import NotesService

    credentials = ctx.auth.get_imap_credentials()
    if not credentials:
        error("Notes not configured. Run 'icloud-cli notes setup-imap' first.")
        return

    service = NotesService(*credentials)
    items = service.list_notes(folder=folder)
    render(items, format=ctx.format, title="Notes",
           columns=["id", "subject", "date", "folder"])


@notes.command("show")
@click.argument("note_id")
@pass_context
def notes_show(ctx: AppContext, note_id: str):
    """Show a note's content."""
    from icloud_cli.services.notes import NotesService

    credentials = ctx.auth.get_imap_credentials()
    if not credentials:
        error("Notes not configured. Run 'icloud-cli notes setup-imap' first.")
        return

    service = NotesService(*credentials)
    note = service.get_note(note_id)
    if note:
        render_detail(note, format=ctx.format, title="Note")
    else:
        error(f"Note '{note_id}' not found.")


@notes.command("add")
@click.option("--title", "-t", required=True, help="Note title.")
@click.option("--body", "-b", required=True, help="Note body text.")
@click.option("--folder", "-f", default=None, help="Target folder.")
@pass_context
def notes_add(ctx: AppContext, title: str, body: str, folder: str | None):
    """Create a new note."""
    from icloud_cli.services.notes import NotesService

    credentials = ctx.auth.get_imap_credentials()
    if not credentials:
        error("Notes not configured. Run 'icloud-cli notes setup-imap' first.")
        return

    service = NotesService(*credentials)
    if service.add_note(title=title, body=body, folder=folder):
        success(f"Note '{title}' created.")
    else:
        error("Failed to create note.")


@notes.command("search")
@click.argument("query")
@pass_context
def notes_search(ctx: AppContext, query: str):
    """Search notes by keyword."""
    from icloud_cli.services.notes import NotesService

    credentials = ctx.auth.get_imap_credentials()
    if not credentials:
        error("Notes not configured. Run 'icloud-cli notes setup-imap' first.")
        return

    service = NotesService(*credentials)
    items = service.search_notes(query)
    render(items, format=ctx.format, title=f"Search: '{query}'",
           columns=["id", "subject", "date", "folder"])


# ─── Find My commands ────────────────────────────────────────────────────────

@cli.group()
def findmy():
    """📍 Find My devices."""
    pass


@findmy.command("list")
@pass_context
def findmy_list(ctx: AppContext):
    """List all devices."""
    from icloud_cli.services.findmy import FindMyService

    service = FindMyService(ctx.auth.api)
    devices = service.list_devices()
    render(devices, format=ctx.format, title="Find My Devices",
           columns=["name", "model", "battery", "status", "location"])


@findmy.command("locate")
@click.argument("device_name")
@pass_context
def findmy_locate(ctx: AppContext, device_name: str):
    """Get detailed location of a device."""
    from icloud_cli.services.findmy import FindMyService

    service = FindMyService(ctx.auth.api)
    location = service.locate_device(device_name)
    if location:
        render_detail(location, format=ctx.format, title=f"Location: {device_name}")
    else:
        error(f"Device '{device_name}' not found or location unavailable.")


@findmy.command("play-sound")
@click.argument("device_name")
@pass_context
def findmy_play_sound(ctx: AppContext, device_name: str):
    """Play a sound on a device."""
    from icloud_cli.services.findmy import FindMyService

    service = FindMyService(ctx.auth.api)
    if service.play_sound(device_name):
        success(f"Playing sound on '{device_name}'...")
    else:
        error(f"Device '{device_name}' not found.")


@findmy.command("lost-mode")
@click.argument("device_name")
@click.option("--phone", "-p", required=True, help="Contact phone number.")
@click.option("--message", "-m", default="This device has been lost.", help="Lock screen message.")
@pass_context
def findmy_lost_mode(ctx: AppContext, device_name: str, phone: str, message: str):
    """Activate Lost Mode on a device."""
    from icloud_cli.services.findmy import FindMyService

    service = FindMyService(ctx.auth.api)
    if service.lost_mode(device_name, phone=phone, message=message):
        success(f"Lost Mode activated on '{device_name}'.")
    else:
        error(f"Failed to activate Lost Mode on '{device_name}'.")


# ─── Sync / Daemon commands ─────────────────────────────────────────────────

@cli.command()
@pass_context
def sync(ctx: AppContext):
    """Run a one-shot sync of all services to local cache."""
    from icloud_cli.daemon import sync_all

    sync_all(ctx.auth, ctx.config)


@cli.group()
def daemon():
    """🔄 Background sync daemon."""
    pass


@daemon.command("start")
@pass_context
def daemon_start(ctx: AppContext):
    """Start the background sync daemon."""
    from icloud_cli.daemon import start_daemon

    start_daemon(ctx.auth, ctx.config)


@daemon.command("stop")
@pass_context
def daemon_stop(ctx: AppContext):
    """Stop the background sync daemon."""
    from icloud_cli.daemon import stop_daemon

    stop_daemon(ctx.config)


@daemon.command("status")
@pass_context
def daemon_status(ctx: AppContext):
    """Show daemon status."""
    from icloud_cli.daemon import get_daemon_status

    data = get_daemon_status(ctx.config)
    render_detail(data, format=ctx.format, title="Daemon Status")


# ─── Entry point ─────────────────────────────────────────────────────────────

def main():
    """Entry point wrapper."""
    cli()


if __name__ == "__main__":
    main()
