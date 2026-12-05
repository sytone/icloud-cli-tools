"""Authentication management for icloud-cli.

Handles Apple ID login, 2FA verification, session caching,
and credential storage via OS keyring.
"""

from __future__ import annotations

from pathlib import Path

import click
import keyring
from pyicloud import PyiCloudService
from pyicloud.exceptions import (
    PyiCloudFailedLoginException,
)

from icloud_cli.config import Config
from icloud_cli.credentials import KEYRING_HELP, SecureKeyringError, configure_secure_keyring
from icloud_cli.output import error, info, success, warning
from icloud_cli.security import private_dir

KEYRING_SERVICE = "icloud-cli-tools"
KEYRING_IMAP_SERVICE = "icloud-cli-tools-imap"


class AuthManager:
    """Manages iCloud authentication, sessions, and credentials."""

    def __init__(self, config: Config):
        self.config = config
        self._keyring_configured = False
        self._api: PyiCloudService | None = None

    def _configure_keyring(self) -> None:
        if not self._keyring_configured:
            configure_secure_keyring(keyring)
            self._keyring_configured = True

    def _credential(self, operation: str, *args):
        """Use only the selected store; never retry through another backend."""
        self._configure_keyring()
        try:
            return getattr(keyring, operation)(*args)
        except keyring.errors.PasswordDeleteError:
            raise
        except Exception as exc:
            raise SecureKeyringError(KEYRING_HELP) from exc

    @property
    def api(self) -> PyiCloudService:
        """Get authenticated PyiCloudService instance."""
        if self._api is None:
            self._api = self._get_session()
        return self._api

    def login(self, *, no_store: bool = False) -> bool:
        """Interactive login flow with 2FA support.

        With no_store, never select, read, or write a keyring backend.
        Returns True if login was successful.
        """
        # Get Apple ID — always allow changing
        apple_id = self.config.apple_id
        if apple_id:
            apple_id = click.prompt("Apple ID (email)", default=apple_id)
        else:
            apple_id = click.prompt("Apple ID (email)")
        self.config.apple_id = apple_id
        self.config.save()

        # Get password from keyring or prompt
        password = None if no_store else self._credential(
            "get_password", KEYRING_SERVICE, apple_id
        )
        if not password:
            password = click.prompt("Password", hide_input=True)
            if not no_store and click.confirm("Save password to system keyring?", default=True):
                self._credential("set_password", KEYRING_SERVICE, apple_id, password)
                success("Password saved to keyring.")

        # Authenticate
        try:
            session_dir = Path(self.config.session_dir)
            private_dir(session_dir)

            self._api = PyiCloudService(
                apple_id=apple_id,
                password=password,
                cookie_directory=str(session_dir),
            )
            private_dir(session_dir)
        except PyiCloudFailedLoginException as exc:
            self._api = None
            if "-900007" in str(exc):
                error(
                    "Apple refused the initial sign-in challenge (code -900007), "
                    "before password verification or 2FA. The code's exact meaning "
                    "is undocumented; it does not establish a wrong password. "
                    "Avoid repeated retries. Check sign-in at https://www.icloud.com/ "
                    "and complete any account prompts, then retry once later. "
                    "No automatic retry was performed."
                )
            else:
                error(
                    "Apple sign-in failed. Check browser sign-in and any account prompts. "
                    "No automatic retry was performed."
                )
            return False
        except Exception:
            self._api = None
            # Exception text can include upstream response bodies or session data.
            error("Unable to connect or complete Apple sign-in. No automatic retry performed.")
            return False

        # Handle 2FA
        if self._api.requires_2fa:
            return self._handle_2fa()

        if self._api.requires_2sa:
            return self._handle_2sa()

        success(f"Logged in as {apple_id}")
        return True

    def _handle_2fa(self) -> bool:
        """Handle two-factor authentication (HSA2 trusted device or SMS code)."""
        info("Two-factor authentication required.")

        try:
            delivered = self._api.request_2fa_code()
        except Exception as e:
            error(f"Failed to trigger 2FA delivery: {e}")
            return False

        if not delivered:
            # Don't prompt for a code that never arrived. pyicloud identifies
            # hardware-key challenges explicitly; a false return with any
            # other method means Apple offered no supported delivery channel.
            if self._api.two_factor_delivery_method == "security_key":
                error(
                    "This 2FA challenge requires a hardware security key, "
                    "which icloud-cli does not support."
                )
            else:
                error(
                    "Apple did not offer a supported 2FA code-delivery channel. "
                    "Check that your account has a trusted device or phone number."
                )
            return False

        # Describe the channel we'll actually validate against. validate_2fa_code()
        # keys off two_factor_delivery_method, so the prompt must match it — telling
        # the user to enter the SMS code when we're verifying the trusted-device
        # code (or vice versa) is what made the old prompt misleading.
        method = self._api.two_factor_delivery_method
        notice = self._api.two_factor_delivery_notice

        if method == "sms":
            info("Apple sent a 6-digit verification code by SMS.")
            info("Enter the code from the text message.")
        else:
            info("Apple sent a 6-digit verification code to your trusted devices.")
            info("Enter the code shown in the trusted-device notification.")

        if notice:
            warning(notice)

        max_attempts = 3
        for attempt in range(max_attempts):
            code = click.prompt("Enter 2FA code")
            try:
                if self._api.validate_2fa_code(code):
                    break
            except Exception as e:
                error(f"2FA verification failed: {e}")
                return False

            remaining = max_attempts - attempt - 1
            if remaining <= 0:
                error("Invalid 2FA code.")
                return False
            warning(f"Invalid 2FA code. {remaining} attempt(s) remaining.")

        if not self._api.is_trusted_session:
            info("Trusting this session...")
            self._api.trust_session()

        success("2FA verification successful!")
        return True

    def _handle_2sa(self) -> bool:
        """Handle two-step authentication (SMS/phone-based)."""
        info("Two-step authentication required.")

        devices = self._api.trusted_devices
        if not devices:
            error("No trusted devices found.")
            return False

        # Show available devices
        for i, device in enumerate(devices):
            phone = device.get("phoneNumber", "Unknown")
            info(f"  {i + 1}. {phone}")

        device_idx = click.prompt("Choose device number", type=int, default=1) - 1
        if device_idx < 0 or device_idx >= len(devices):
            error("Invalid device number.")
            return False

        device = devices[device_idx]
        if not self._api.send_verification_code(device):
            error("Failed to send verification code.")
            return False

        code = click.prompt("Enter verification code")
        if not self._api.validate_verification_code(device, code):
            error("Invalid verification code.")
            return False

        success("2SA verification successful!")
        return True

    def logout(self, *, local_only: bool = False) -> None:
        """Clear local sessions; optionally skip inaccessible keyring entries."""
        # Remove keyring credentials
        apple_id = self.config.apple_id
        if apple_id and not local_only:
            try:
                self._credential("delete_password", KEYRING_SERVICE, apple_id)
                info("Removed password from keyring.")
            except keyring.errors.PasswordDeleteError:
                pass

            try:
                self._credential("delete_password", KEYRING_IMAP_SERVICE, apple_id)
                info("Removed IMAP password from keyring.")
            except keyring.errors.PasswordDeleteError:
                pass

        # Clear session cookies
        session_dir = Path(self.config.session_dir)
        if session_dir.exists() or session_dir.is_symlink():
            private_dir(session_dir)
            for f in session_dir.iterdir():
                f.unlink()
            info("Cleared session cookies.")

        self._api = None
        if local_only:
            warning("Local sessions cleared; any stored keyring passwords remain unchanged.")
        success("Logged out successfully.")

    def get_status(self, *, session_only: bool = False) -> dict:
        """Report local state; session_only never selects or accesses keyring."""
        if not session_only:
            self._configure_keyring()
        apple_id = self.config.apple_id
        has_password = False if session_only else bool(
            apple_id and self._credential("get_password", KEYRING_SERVICE, apple_id)
        )
        has_session = self._has_cached_session()

        return {
            "apple_id": apple_id or "(not set)",
            "password_stored": "Not checked" if session_only else ("Yes" if has_password else "No"),
            "session_cached": "Yes" if has_session else "No",
            "session_dir": self.config.session_dir,
        }

    def _get_session(self) -> PyiCloudService:
        """Restore shared Apple sessions before accessing the secure password store.

        Never prompt during service commands. pyicloud's authenticate=False is
        essential: omitting a password otherwise triggers its own keyring lookup.
        """
        refresh_help = (
            "Run 'icloud-cli login' or 'icloud-cli login --no-store' "
            "to refresh your shared Apple session."
        )
        apple_id = self.config.apple_id
        if not apple_id:
            raise click.ClickException(f"Not logged in. {refresh_help}")

        session_dir = Path(self.config.session_dir)
        if self._has_cached_session():
            try:
                api = PyiCloudService(
                    apple_id=apple_id,
                    cookie_directory=str(session_dir),
                    authenticate=False,
                )
                api.authenticate()
            except Exception:
                # Expired/unusable cache: only our explicitly selected secure
                # store may supply credentials, never pyicloud's implicit lookup.
                pass
            else:
                private_dir(session_dir)
                if api.requires_2fa or api.requires_2sa:
                    raise click.ClickException(f"Session requires verification. {refresh_help}")
                return api

        try:
            password = self._credential("get_password", KEYRING_SERVICE, apple_id)
        except SecureKeyringError as exc:
            raise click.ClickException(f"{exc.message} {refresh_help}") from exc
        if not password:
            raise click.ClickException(f"No usable session or stored password. {refresh_help}")

        private_dir(session_dir)
        try:
            api = PyiCloudService(
                apple_id=apple_id,
                password=password,
                cookie_directory=str(session_dir),
            )
        except Exception as exc:
            raise click.ClickException(
                f"Unable to authenticate with iCloud. {refresh_help}"
            ) from exc
        private_dir(session_dir)
        if api.requires_2fa or api.requires_2sa:
            raise click.ClickException(f"Session requires verification. {refresh_help}")
        return api

    def _has_cached_session(self) -> bool:
        """Check if a cached session exists."""
        session_dir = Path(self.config.session_dir)
        if not session_dir.exists():
            return False
        private_dir(session_dir)
        return any(session_dir.iterdir())
