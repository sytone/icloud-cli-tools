"""Temporary failures must not become empty successful snapshots."""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import click
import pytest
from click.testing import CliRunner
from pyicloud.common.cloudkit.client import CloudKitRateLimited
from pyicloud.exceptions import PyiCloudAPIResponseException

from icloud_cli.main import cli
from icloud_cli.services.reminders import RemindersService


def indexing_error():
    response = MagicMock()
    response.text = "private upstream response"
    response.json.return_value = {"serverErrorCode": "TRY_AGAIN_LATER", "retryAfter": 33}
    return PyiCloudAPIResponseException("Bad Request", 400, response)


@pytest.mark.parametrize("failure", [indexing_error(), CloudKitRateLimited("busy", retry_after=33)])
@pytest.mark.parametrize("stage", ["lists", "sync_cursor", "reminders", "iter_changes"])
def test_transient_failure_preserves_cache_no_fallback(mock_api, mock_config, failure, stage):
    service = RemindersService(mock_api, mock_config)
    service._write_sync_state("old", [])
    previous = service._state_file.read_bytes()
    mock_api.reminders.lists.return_value = [SimpleNamespace(id="list", title="Work")]
    mock_api.reminders.sync_cursor.return_value = "new"
    mock_api.reminders.iter_changes.return_value = []
    if stage == "reminders":
        with patch.object(service, "_load_sync_state", return_value=None):
            mock_api.reminders.reminders.side_effect = failure
            with pytest.raises(click.ClickException, match="33 seconds"):
                service.list_reminders()
    else:
        getattr(mock_api.reminders, stage).side_effect = failure
        with pytest.raises(click.ClickException, match="33 seconds"):
            service.list_reminders()
    assert service._state_file.read_bytes() == previous
    getattr(mock_api.reminders, stage).assert_called_once()
    if stage == "iter_changes":
        mock_api.reminders.reminders.assert_not_called()


def test_cli_failure_nonzero_not_empty(mock_api, mock_config):
    mock_api.reminders.lists.side_effect = indexing_error()
    with patch("icloud_cli.main.Config.load", return_value=mock_config), patch(
        "icloud_cli.main.AuthManager", return_value=SimpleNamespace(api=mock_api)
    ):
        result = CliRunner().invoke(cli, ["reminders", "list"])
    assert result.exit_code == 1
    assert "No results found" not in result.output
    assert "private upstream response" not in result.output
    assert "33 seconds" in " ".join(result.output.split())
