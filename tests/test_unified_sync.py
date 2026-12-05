"""Unified authentication applies to background sync and config too."""
from unittest.mock import MagicMock, patch

from icloud_cli.config import Config
from icloud_cli.daemon import sync_all


def test_sync_never_uses_legacy_imap(mock_config, capsys):
    auth = MagicMock()
    with patch("icloud_cli.services.calendar.CalendarService") as calendar, patch(
        "icloud_cli.services.reminders.RemindersService"
    ) as reminders, patch("icloud_cli.services.findmy.FindMyService") as findmy, patch(
        "icloud_cli.services.notes.NotesService"
    ) as notes:
        calendar.return_value.list_events.return_value = []
        reminders.return_value.list_reminders.return_value = []
        findmy.return_value.list_devices.return_value = []
        sync_all(auth, mock_config)
    auth.get_imap_credentials.assert_not_called()
    notes.assert_not_called()
    calendar.assert_called_once_with(auth.api, mock_config)
    reminders.assert_called_once_with(auth.api, mock_config)
    findmy.assert_called_once_with(auth.api)
    assert "unsupported with unified login" in capsys.readouterr().out


def test_legacy_imap_config_is_ignored_and_not_resaved(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[notes]\nimap_password_in_keyring = true\n')
    config = Config.load(path)
    config.save()
    assert "imap" not in path.read_text()
    assert "[notes]" not in path.read_text()
