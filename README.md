# ☁️ icloud-cli-tools

> Access iCloud **Calendar**, **Reminders**, and **Find My** from Linux with one Apple login. **Notes is unsupported** with unified authentication.

[![CI](https://github.com/alan13367/icloud-cli-tools/actions/workflows/ci.yml/badge.svg)](https://github.com/alan13367/icloud-cli-tools/actions)
[![PyPI](https://img.shields.io/pypi/v/icloud-cli-tools.svg)](https://pypi.org/project/icloud-cli-tools/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9+-green.svg)](https://python.org)

## Features

- 📅 **Calendar** — List, read, create, edit, and delete events (simple-event edits)
- ✅ **Reminders** — List, read, create, edit, complete/reopen, and delete reminders
- 📝 **Notes** — Unsupported with unified Apple authentication; CLI IMAP access is disabled
- 📍 **Find My** — Locate devices, play sounds, activate Lost Mode
- 🔄 **Background Sync** — Daemon with systemd integration for periodic caching
- 🔐 **Secure Auth** — 2FA support, OS keyring for credentials, session caching
- 🎨 **Beautiful Output** — Rich tables, JSON, and plain text formats

## Installation

```bash
# This fork's changes are not published to PyPI. Install from source below.
```

Or install from source:

```bash
# Clone the repo
git clone --branch feature/calendar-reminders-crud https://github.com/sytone/icloud-cli-tools.git
cd icloud-cli-tools

# Set up a virtual environment (recommended, required on modern Debian/Ubuntu)
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

> **Tip:** To use `icloud-cli` without activating the venv every time, add an alias:
> ```bash
> echo 'alias icloud-cli="~/icloud-cli-tools/.venv/bin/icloud-cli"' >> ~/.bashrc
> source ~/.bashrc
> ```

## Quick Start

```bash
# 1. Login to your iCloud account
icloud-cli login

# 2. Use the shared Apple session
icloud-cli calendar list
icloud-cli reminders list
icloud-cli findmy list
```

## Usage

### Authentication

```bash
icloud-cli login          # Interactive login with 2FA and secure OS keyring
icloud-cli login --no-store # SSH/headless: hidden password prompt, no keyring access
icloud-cli logout         # Clear all stored credentials
icloud-cli status         # Check auth status
```

Calendar, Reminders, and Find My share the same Apple ID session directory;
there are no separate service credentials. Normal login reads an existing password
from the explicitly selected secure OS keyring, or prompts and offers to save it.

For SSH hosts without an unlocked desktop keyring, use `login --no-store`. This
prompts for your real Apple ID password with hidden input and performs normal 2FA,
but does **not select, read, or write any keyring backend**. It does not delete a
previously stored password. It still saves sensitive Apple session/cookie files:
on POSIX the CLI uses owner-only `0700` directories and `0600` files, not encryption.
Protect the account, disks, and backups holding those files.

Service commands first authenticate using an existing cached session without
reading keyring (including avoiding pyicloud's implicit password lookup). If it
is expired or unusable, they may renew using the secure stored password. They
never ask for a password or verification code themselves. Without usable stored
credentials, or when Apple requires verification, explicitly rerun `login` or
`login --no-store`. **No-store mode provides no unattended password renewal**;
SSH/background operation lasts only as long as Apple accepts the cached session.
For SSH use `status --session-only` to inspect local session presence without
keyring or network access (this does not verify live validity). Use
`logout --local-only` to remove cached sessions without keyring access; any
previously saved keyring passwords and data caches remain unchanged. Default
`status` and `logout` still access the secure keyring.

### Calendar

```bash
icloud-cli calendar list                    # Events for next 7 days
icloud-cli calendar list --from today --to tomorrow
icloud-cli calendar show <event-id> --calendar "Personal"
icloud-cli calendar add -t "Meeting" -s "2025-06-15 10:00" -e "2025-06-15 11:00"
icloud-cli calendar update <event-id> --experimental --calendar "Personal" --title "Revised meeting"
icloud-cli calendar edit <event-id> --experimental --start "2025-06-15 10:30" --end "2025-06-15 11:30"
icloud-cli calendar update <event-id> --experimental --notes "Agenda" --location "" --url "https://example.com"
icloud-cli calendar delete <event-id> --calendar "Personal"
```

Calendar edits support title, start/end, location, notes, URL, and
`--all-day`/`--timed`. Omitted fields are preserved; an empty string clears
location/notes/URL. Dates are wall-clock times in the event's existing timezone;
UTC offsets in create/edit inputs are rejected rather than silently discarded.
End must be after start. For all-day events use midnight boundaries with an
exclusive next-day end; toggling all-day does not adjust the dates for you.

`update` and `edit` are aliases. `--calendar` on show/edit/delete identifies the
**existing** calendar (name or ID), not a destination for a move. Without it,
event-ID discovery searches only the previous/next 365 days. Supply a calendar
to access older/future events directly. Edits require matching IDs and an etag,
preserve fetched detail fields, and use pyicloud's existing event POST route
with the original GUID/etag and a refreshed calendar ctag. There is no public
Calendar update method in the inspected pyicloud; this adapter is **offline
payload-tested, not verified against Apple**. The CLI requires explicit
`--experimental` opt-in for every Calendar update; test only on disposable events.
After each update the adapter fetches the event once and checks its identity and
requested fields before reporting success. An unconfirmed update is uncertain:
inspect the event before retrying, as the write may already have happened. This
read-back is not atomic concurrency protection. Server-side concurrency remains
a private-protocol uncertainty: an etag in the body does not prove conflict rejection.

For safety, editing read-only events, recurrence masters/exceptions, or events
with alarms, invitees, or attachments is refused. Recurrence, attendees,
attachments, alarm editing, calendar moves and timezone changes are not exposed.
Calendar creation now sends notes instead of silently dropping them.

### Reminders

```bash
icloud-cli reminders list                   # All active reminders
icloud-cli reminders list --list "Shopping" --completed
icloud-cli reminders add -t "Buy milk" -d "2025-06-15" -l "Shopping"   # bare date -> all-day reminder
icloud-cli reminders add -t "Standup" -d "2025-06-15 09:30"            # date + time -> timed reminder
icloud-cli reminders show <reminder-id>       # Fresh read, including completed items
icloud-cli reminders update <reminder-id> --title "Buy oat milk" --priority 1 --flagged
icloud-cli reminders edit <reminder-id> --due "2025-06-16" --description ""
icloud-cli reminders update <reminder-id> --clear-due --unflagged
icloud-cli reminders complete <reminder-id>
icloud-cli reminders uncomplete <reminder-id> # Clear completion and its timestamp
icloud-cli reminders delete <reminder-id>
```

Reminder `update`/`edit` supports title, description, due date, priority
(`0` none, `1` high, `5` medium, `9` low), `--flagged`/`--unflagged`, and
`--completed`/`--incomplete`. Omitted fields stay unchanged; `--description ""`
clears notes. `--clear-due` removes the due date and is mutually exclusive with
`--due`. Bare dates are all-day, anchored at noon; timed inputs without an offset
are treated as **UTC** by pyicloud, not local time. Replacing a due date resets
its stored timezone to UTC (or removes it for an all-day date); unrelated edits
preserve the existing timezone. Explicit offsets represent an instant, stored
with UTC as the timezone. Updates fetch the current typed reminder and preserve
its ID, list ID, change tag and related-object IDs. The backend preserves
unchanged text documents and refuses unreadable text rather than overwriting it.
List moves and editing recurrence/attachments/alarms are not exposed. Linked
records are left untouched; completing a recurring reminder is not claimed to
implement the Apple app's next-occurrence behavior. Reminder deletion uses the
backend's soft-delete operation.

For both services, explicit or configured default list/calendar names must
resolve uniquely (case-insensitive); IDs can disambiguate duplicates. Missing
or ambiguous targets fail instead of writing to another collection. Creation
uses the configured default, or the first available collection only when no
default/explicit target is set. Updates never implicitly move items.
These paths are covered by mocked tests only; no Apple login/live writes were
used to validate them. Review and test against your own account before relying
on private-API mutations, particularly after upgrading pyicloud.

### Notes

**Notes is not implemented with unified Apple authentication.** The retained
`notes list`, `show`, `add`, `search`, and legacy `setup-imap` commands all fail
with an explicit unsupported error before authentication, password prompts, or
network access. CLI IMAP access is disabled; do not generate a service-specific
password for this CLI. Logout still removes legacy IMAP keyring credentials when
the secure store is accessible. Existing Notes backend code is not a supported
CLI authentication path and does not establish unified Notes support.

### Find My

```bash
icloud-cli findmy list                      # All devices with status
icloud-cli findmy locate "iPhone"           # GPS coordinates + Maps link
icloud-cli findmy play-sound "iPhone"       # Ring your device
icloud-cli findmy lost-mode "iPhone" -p "+1234567890" -m "Please return"
```

### Sync & Daemon

```bash
icloud-cli sync                # One-shot sync to local cache
icloud-cli daemon start        # Start background sync (every 15 min)
icloud-cli daemon stop         # Stop daemon
icloud-cli daemon status       # Check daemon status
```

#### Systemd Integration (Linux)

```bash
# Install the service
cp systemd/icloud-cli-sync.service ~/.config/systemd/user/
systemctl --user enable icloud-cli-sync
systemctl --user start icloud-cli-sync
```

### Output Formats

```bash
icloud-cli -f table calendar list   # Rich formatted table (default)
icloud-cli -f json calendar list    # Machine-readable JSON
icloud-cli -f plain calendar list   # Tab-separated for scripting
```

## Configuration

Config file: `~/.config/icloud-cli/config.toml`

```toml
[general]
default_format = "table"
verbose = false

[auth]
apple_id = "your@icloud.com"

[sync]
sync_interval_minutes = 15

[calendar]
default_calendar = "Personal"

[reminders]
default_reminder_list = "Reminders"
```

## Development

```bash
# Install with dev dependencies
pip install -e ".[dev]"

# Run tests
pytest tests/ -v

# Lint
ruff check src/ tests/
```

## ⚠️ Disclaimer

This project uses **unofficial/private iCloud web APIs** via the
[pyicloud](https://github.com/picklepete/pyicloud) library. Apple may change
these APIs at any time without notice, which could break functionality. This
tool is not affiliated with or endorsed by Apple Inc.

## License

[MIT](LICENSE)

## Security and local state

- **Web API login uses your real Apple ID password and Apple's 2FA**, not an
  app-specific password. Calendar, Reminders, and Find My use that same login.
  Notes CLI access is unsupported and never requests another password.
- When a credential operation needs keyring, storage is explicitly restricted to the
  built-in `keyring` Secret Service backend on Linux, macOS Keychain, or Windows
  Credential Manager. Backend discovery, `PYTHON_KEYRING_BACKEND`, keyring config
  overrides, third-party plugins (including `keyrings.alt`), and chained fallback
  stores are deliberately not used. Selection checks availability only; it does
  not read passwords. Selection is skipped for `login --no-store` and successful
  cached-session restoration. Credential commands can subsequently access the selected
  system store and may trigger its unlock prompt.
- **Credential storage fails closed** if the secure store is missing, unavailable,
  or locked: it never silently switches to plaintext storage. SSH users can
  explicitly choose `login --no-store` and use the cached Apple session instead. On Linux, install
  SecretStorage and run/unlock a Secret Service such as GNOME Keyring in the
  same user's D-Bus session. Services and cron jobs that need password-based
  renewal require access to that unlocked user store too. On macOS unlock Keychain; on Windows ensure Credential Manager
  is available. Commands that do not need credentials can still run without a
  working store. No plaintext workaround is supported.
- On POSIX systems the CLI sets a process-wide `umask 077`, including for
  dependency-created session/cookie files. Dedicated app configuration, session,
  and cache directories are restricted to `0700`; existing config, session, and
  cache files are tightened to `0600`, and app-written files are created with
  `0600`. Custom session/cache directories must be dedicated to this app: their
  contents are recursively hardened. A custom `--config` file is hardened but
  its existing parent directory is not, because it may hold unrelated files.
  Existing XDG/home ancestors are not chmod'ed. Sensitive paths containing
  symlinks, hard-linked files, or special files are rejected. Use real directories
  instead of symlinks for these paths.
- These modes are not encryption. On Windows, POSIX modes do not provide the
  same protection: use private user-profile directories with appropriate Windows
  ACLs. Protect backups and local disks. Path checks reduce link hazards but do
  not guarantee safety against concurrent path replacement by another process
  running as your user or against a hostile/shared parent directory.
- **Logout is not a cache wipe.** It removes stored passwords and session cookies
  when the keyring is accessible, but retains configuration and synced data
  (including reminder state, calendar/Notes metadata and device locations).
  Stop any running sync process and remove the configured cache directory
  separately if you need to remove those residual records. Logout cannot revoke
  copies in backups, securely erase disk blocks, or remotely revoke Apple's
  sessions/app-specific passwords.
- These hardening changes are maintained in the
  [sytone fork](https://github.com/sytone/icloud-cli-tools). A PyPI or upstream
  reinstall may not include local patches. Keep your patched checkout/virtualenv,
  review diffs when updating, and rerun the regression suite after dependency or
  upstream upgrades; do not assume local changes survive replacement installs.
