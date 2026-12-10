"""API keys in the operating system's credential store (Windows Credential Manager).

Uses the ``keyring`` library. Keys are stored under the service name
``CreativeStudio AI`` with the provider id as the user name, and are never written
to settings files, project files or logs. If no secure backend is available, a
:class:`CredentialError` explains the problem — there is **no** plaintext fallback.
"""

from __future__ import annotations

import logging

from creative_studio.app.logging_setup import register_secret
from creative_studio.errors import CredentialError

log = logging.getLogger(__name__)

SERVICE = "CreativeStudio AI"
INSECURE_BACKENDS = ("fail", "null", "plaintext", "PlaintextKeyring", "chainer")


class CredentialStore:
    def __init__(self, backend=None, service: str = SERVICE) -> None:
        """``backend``: a keyring backend object (tests pass an in-memory one)."""
        self._backend = backend
        self._service = service

    def _keyring(self):
        if self._backend is not None:
            return self._backend
        try:
            import keyring
        except ImportError as exc:
            raise CredentialError("keyring not installed", user_message=(
                "Secure key storage is not available: the 'keyring' package is not installed "
                "(pip install -r requirements.txt). API keys are not saved anywhere else.")) from exc
        return keyring.get_keyring()

    def describe(self) -> str:
        """A short description of where keys are kept, or why it is unavailable."""
        try:
            backend = self._checked()
        except CredentialError as exc:
            return exc.user_message
        name = type(backend).__name__
        if "WinVault" in name:
            return "API keys are stored in Windows Credential Manager."
        return f"API keys are stored in the system credential store ({name})."

    def _checked(self):
        backend = self._keyring()
        name = f"{type(backend).__module__}.{type(backend).__name__}"
        priority = getattr(backend, "priority", 1)
        try:
            priority = float(priority)
        except (TypeError, ValueError):
            priority = 1.0
        if priority <= 0 or any(word.lower() in name.lower() for word in INSECURE_BACKENDS):
            raise CredentialError(f"insecure or missing keyring backend {name}", user_message=(
                "No secure credential store is available on this computer (Windows Credential Manager could "
                "not be used). API keys cannot be saved, and the app does not store them in plain files. "
                "You can still use the editor; AI features need a working credential store."))
        return backend

    @property
    def available(self) -> bool:
        try:
            self._checked()
            return True
        except CredentialError:
            return False

    def get(self, provider_id: str) -> str | None:
        backend = self._checked()
        try:
            value = backend.get_password(self._service, provider_id)
        except Exception as exc:
            log.warning("Reading an API key failed: %s", type(exc).__name__)
            raise CredentialError(f"read failed: {type(exc).__name__}", user_message=(
                "The API key could not be read from Windows Credential Manager. Try again, or enter the key "
                "again in AI Providers.")) from None
        if value:
            register_secret(value)
        return value or None

    def has(self, provider_id: str) -> bool:
        try:
            return self.get(provider_id) is not None
        except CredentialError:
            return False

    def set(self, provider_id: str, key: str) -> None:
        key = key.strip()
        if not key:
            raise CredentialError("empty key", user_message="The API key is empty.")
        register_secret(key)
        backend = self._checked()
        try:
            backend.set_password(self._service, provider_id, key)
        except Exception as exc:
            log.warning("Saving an API key failed: %s", type(exc).__name__)
            raise CredentialError(f"write failed: {type(exc).__name__}", user_message=(
                "The API key could not be saved in Windows Credential Manager, so it was not saved at all. "
                "Nothing was written to any file.")) from None
        log.info("API key saved in the credential store for provider %s", provider_id)

    def delete(self, provider_id: str) -> None:
        backend = self._checked()
        try:
            backend.delete_password(self._service, provider_id)
        except Exception as exc:          # not found is fine
            if "not found" not in str(exc).lower() and type(exc).__name__ != "PasswordDeleteError":
                log.warning("Deleting an API key failed: %s", type(exc).__name__)
                raise CredentialError("delete failed", user_message=(
                    "The API key could not be removed from Windows Credential Manager. You can remove it "
                    "there yourself (entry \u201cCreativeStudio AI\u201d).")) from None


class MemoryKeyring:
    """An in-memory backend for tests (never used by the app)."""

    priority = 1

    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service, user):
        return self.values.get((service, user))

    def set_password(self, service, user, value):
        self.values[(service, user)] = value

    def delete_password(self, service, user):
        if (service, user) not in self.values:
            raise KeyError("not found")
        del self.values[(service, user)]
