"""Unified Apple authentication regressions; no real credentials or network."""

from __future__ import annotations

import os
from unittest.mock import patch

import click
import pytest
from click.testing import CliRunner
from pyicloud import PyiCloudService
from pyicloud.exceptions import PyiCloudFailedLoginException

from icloud_cli.auth import KEYRING_SERVICE, AuthManager
from icloud_cli.credentials import SecureKeyringError
from icloud_cli.main import cli


@pytest.fixture(autouse=True)
def restore_umask():
    previous = os.umask(0o077)
    yield
    os.umask(previous)


@pytest.fixture
def auth(mock_config):
    return AuthManager(mock_config)


def cache(config):
    from pathlib import Path

    (Path(config.session_dir) / "fake.session").write_text("fake token")


@pytest.mark.parametrize("mfa", [None, "requires_2fa", "requires_2sa"])
def test_no_store_login_never_touches_keyring(auth, mock_api, mfa):
    if mfa:
        setattr(mock_api, mfa, True)
    with patch("icloud_cli.auth.keyring") as store, patch(
        "icloud_cli.auth.configure_secure_keyring"
    ) as configure, patch("icloud_cli.auth.click.prompt", side_effect=[
        "test@icloud.com", "hidden-password"
    ]) as prompt, patch("icloud_cli.auth.click.confirm") as confirm, patch(
        "icloud_cli.auth.PyiCloudService", return_value=mock_api
    ) as factory, patch.object(auth, "_handle_2fa", return_value=True), patch.object(
        auth, "_handle_2sa", return_value=True
    ):
        assert auth.login(no_store=True)
    assert store.mock_calls == []
    configure.assert_not_called()
    confirm.assert_not_called()
    assert prompt.call_args_list[1].kwargs == {"hide_input": True}
    assert factory.call_args.kwargs["password"] == "hidden-password"
    assert factory.call_args.kwargs["cookie_directory"] == auth.config.session_dir


def test_cli_no_store_skips_startup_keyring(mock_config, mock_api):
    with patch("icloud_cli.main.Config.load", return_value=mock_config), patch(
        "icloud_cli.auth.keyring"
    ) as store, patch("icloud_cli.auth.configure_secure_keyring") as configure, patch(
        "icloud_cli.auth.PyiCloudService", return_value=mock_api
    ):
        result = CliRunner().invoke(cli, ["login", "--no-store"], input="\nhidden-password\n")
    assert result.exit_code == 0, result.output
    assert "hidden-password" not in result.output
    assert "Save password" not in result.output
    assert store.mock_calls == []
    configure.assert_not_called()


@pytest.mark.parametrize("saved", [None, "stored-password"])
def test_normal_login_uses_only_selected_secure_store(auth, mock_api, saved):
    with patch("icloud_cli.auth.configure_secure_keyring") as configure, patch(
        "icloud_cli.auth.keyring"
    ) as store, patch("icloud_cli.auth.click.prompt", side_effect=[
        "test@icloud.com", "new-password"
    ]), patch("icloud_cli.auth.click.confirm", return_value=True), patch(
        "icloud_cli.auth.PyiCloudService", return_value=mock_api
    ) as factory:
        store.get_password.return_value = saved
        assert auth.login()
    configure.assert_called_once_with(store)
    store.get_password.assert_called_once_with(KEYRING_SERVICE, "test@icloud.com")
    if saved:
        store.set_password.assert_not_called()
    else:
        store.set_password.assert_called_once_with(
            KEYRING_SERVICE, "test@icloud.com", "new-password"
        )
    assert factory.call_args.kwargs["password"] == (saved or "new-password")


def test_cached_session_restore_without_explicit_or_implicit_keyring(auth, mock_api):
    cache(auth.config)
    with patch("icloud_cli.auth.keyring") as store, patch(
        "icloud_cli.auth.configure_secure_keyring"
    ) as configure, patch("icloud_cli.auth.PyiCloudService", return_value=mock_api) as factory:
        assert auth.api is mock_api
        assert auth.api is mock_api
    assert store.mock_calls == []
    configure.assert_not_called()
    factory.assert_called_once_with(
        apple_id=auth.config.apple_id,
        cookie_directory=auth.config.session_dir,
        authenticate=False,
    )
    mock_api.authenticate.assert_called_once_with()


def test_dependency_constructor_does_not_lookup_password_with_authenticate_false(tmp_path):
    # Exercise the real installed constructor, but prevent all authentication/network.
    with patch("pyicloud.base.get_password_from_keyring") as lookup, patch.object(
        PyiCloudService, "authenticate"
    ) as authenticate:
        service = PyiCloudService(
            apple_id="fake@example.test", cookie_directory=str(tmp_path), authenticate=False
        )
    lookup.assert_not_called()
    authenticate.assert_not_called()
    assert service._password_raw is None
    with patch("pyicloud.base.get_password_from_keyring") as lookup, patch.object(
        service, "_try_reuse_cached_session", return_value=True
    ) as reuse, patch.object(service, "_update_state"):
        service.authenticate()
    reuse.assert_called_once()
    lookup.assert_not_called()


@pytest.mark.parametrize("mfa", ["requires_2fa", "requires_2sa"])
def test_cached_mfa_rejected_without_prompt_or_keyring(auth, mock_api, mfa):
    cache(auth.config)
    setattr(mock_api, mfa, True)
    with patch("icloud_cli.auth.PyiCloudService", return_value=mock_api), patch(
        "icloud_cli.auth.click.prompt"
    ) as prompt, patch("icloud_cli.auth.keyring") as store, pytest.raises(
        click.ClickException, match="login --no-store"
    ):
        _ = auth.api
    prompt.assert_not_called()
    assert store.mock_calls == []


@pytest.mark.parametrize("cached", [True, False])
@pytest.mark.parametrize("unavailable", [True, False])
def test_missing_or_expired_session_requires_explicit_login(auth, cached, unavailable):
    if cached:
        cache(auth.config)
    with patch("icloud_cli.auth.PyiCloudService", side_effect=PyiCloudFailedLoginException(
        "expired"
    )) as factory, patch.object(auth, "_credential") as credential, patch(
        "icloud_cli.auth.click.prompt"
    ) as prompt:
        if unavailable:
            credential.side_effect = SecureKeyringError("Secure system keyring unavailable.")
        else:
            credential.return_value = None
        with pytest.raises(click.ClickException, match="login --no-store"):
            _ = auth.api
    assert factory.call_count == int(cached)
    prompt.assert_not_called()
    credential.assert_called_once_with("get_password", KEYRING_SERVICE, auth.config.apple_id)


def test_expired_session_falls_back_to_secure_password(auth, mock_api):
    cache(auth.config)
    with patch("icloud_cli.auth.PyiCloudService", side_effect=[
        PyiCloudFailedLoginException("expired"), mock_api
    ]) as factory, patch.object(auth, "_credential", return_value="stored"):
        assert auth.api is mock_api
    assert factory.call_args_list[0].kwargs["authenticate"] is False
    assert factory.call_args_list[1].kwargs["password"] == "stored"


@pytest.mark.parametrize("mfa", ["requires_2fa", "requires_2sa"])
def test_password_restoration_does_not_prompt_for_mfa(auth, mock_api, mfa):
    setattr(mock_api, mfa, True)
    with patch.object(auth, "_credential", return_value="stored"), patch(
        "icloud_cli.auth.PyiCloudService", return_value=mock_api
    ), patch("icloud_cli.auth.click.prompt") as prompt, pytest.raises(
        click.ClickException, match="login --no-store"
    ):
        _ = auth.api
    prompt.assert_not_called()


@pytest.mark.parametrize("no_store", [True, False])
def test_login_false_is_cli_failure(mock_config, no_store):
    with patch("icloud_cli.main.Config.load", return_value=mock_config), patch(
        "icloud_cli.auth.AuthManager.login", return_value=False
    ) as login:
        result = CliRunner().invoke(cli, ["login"] + (["--no-store"] if no_store else []))
    assert result.exit_code == 1
    login.assert_called_once_with(no_store=no_store)


@pytest.mark.parametrize("args", [
    ["setup-imap"], ["list"], ["show", "id"],
    ["add", "--title", "note", "--body", "body"], ["search", "keyword"],
])
def test_all_notes_commands_fail_without_auth_password_or_network(mock_config, args):
    with patch("icloud_cli.main.Config.load", return_value=mock_config), patch(
        "icloud_cli.auth.PyiCloudService"
    ) as apple, patch("icloud_cli.services.notes.imaplib.IMAP4_SSL") as imap, patch(
        "icloud_cli.services.notes.NotesService"
    ) as notes, patch("icloud_cli.auth.keyring") as store, patch(
        "icloud_cli.auth.configure_secure_keyring"
    ) as configure, patch("icloud_cli.auth.click.prompt") as prompt:
        result = CliRunner().invoke(cli, ["notes", *args])
    assert result.exit_code == 1, result.output
    assert "unsupported with unified Apple authentication" in result.output
    assert isinstance(result.exception, SystemExit)
    apple.assert_not_called()
    imap.assert_not_called()
    notes.assert_not_called()
    prompt.assert_not_called()
    configure.assert_not_called()
    assert store.mock_calls == []


@pytest.mark.parametrize("group,service", [
    ("calendar", "CalendarService"), ("reminders", "RemindersService"),
    ("findmy", "FindMyService"),
])
def test_services_share_cached_apple_session(mock_config, mock_api, group, service):
    cache(mock_config)
    with patch("icloud_cli.main.Config.load", return_value=mock_config), patch(
        "icloud_cli.auth.PyiCloudService", return_value=mock_api
    ) as factory, patch(f"icloud_cli.services.{group}.{service}") as adapter, patch(
        "icloud_cli.auth.keyring"
    ) as store:
        adapter.return_value.list_events.return_value = []
        adapter.return_value.list_reminders.return_value = []
        adapter.return_value.list_devices.return_value = []
        result = CliRunner().invoke(cli, [group, "list"])
    assert result.exit_code == 0, result.output
    assert adapter.call_args.args[0] is mock_api
    assert factory.call_args.kwargs["cookie_directory"] == mock_config.session_dir
    assert factory.call_args.kwargs["authenticate"] is False
    assert store.mock_calls == []


def test_lazy_secure_store_failure_is_actionable_and_redacts_backend_details(auth):
    import keyring

    from icloud_cli.credentials import UnavailableKeyring

    backend = UnavailableKeyring()
    previous = keyring.core._keyring_backend
    try:
        with patch(
            "icloud_cli.credentials.select_secure_backend", return_value=backend
        ), patch.object(
            backend, "get_password", side_effect=RuntimeError("sensitive backend details")
        ) as read, pytest.raises(SecureKeyringError, match="unlock") as failure:
            auth._credential("get_password", KEYRING_SERVICE, auth.config.apple_id)
        read.assert_called_once()
        assert "sensitive backend details" not in str(failure.value)
    finally:
        keyring.core._keyring_backend = previous


@pytest.mark.parametrize("command", [["status", "--session-only"], ["logout", "--local-only"]])
def test_ssh_status_and_logout_never_access_keyring(mock_config, command):
    from pathlib import Path

    cache(mock_config)
    with patch("icloud_cli.main.Config.load", return_value=mock_config), patch(
        "icloud_cli.auth.configure_secure_keyring"
    ) as configure, patch("icloud_cli.auth.keyring") as store, patch(
        "icloud_cli.auth.PyiCloudService"
    ) as apple:
        result = CliRunner().invoke(cli, command)
    assert result.exit_code == 0, result.output
    configure.assert_not_called()
    assert store.mock_calls == []
    apple.assert_not_called()
    if command[0] == "status":
        assert "Not checked" in result.output
        assert (Path(mock_config.session_dir) / "fake.session").exists()
    else:
        assert not list(Path(mock_config.session_dir).iterdir())
        assert "passwords remain unchanged" in result.output


@pytest.mark.parametrize("failure", [
    PyiCloudFailedLoginException("SRP init refused -900007 sensitive-response-token"),
    PyiCloudFailedLoginException("sensitive-response-token"),
    RuntimeError("sensitive-response-token"),
])
def test_login_refusal_redacted_and_not_retried(auth, failure, capsys):
    with patch("icloud_cli.auth.click.prompt", side_effect=[
        "fake@example.test", "fake-password"
    ]), patch("icloud_cli.auth.PyiCloudService", side_effect=failure) as factory:
        assert not auth.login(no_store=True)
    factory.assert_called_once()
    output = " ".join(capsys.readouterr().err.split())
    assert "sensitive-response-token" not in output
    assert "automatic retry" in output
    assert auth._api is None
    if "-900007" in str(failure):
        assert "before password verification" in output
        assert "undocumented" in output
