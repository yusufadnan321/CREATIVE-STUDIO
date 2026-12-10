"""Optional: a real Windows Credential Manager round trip.

Writes and then deletes one dummy entry (service "CreativeStudio AI test"). Skipped
unless CREATIVE_STUDIO_TEST_REAL_KEYRING=1, because it touches the user's credential store.
"""

import os
import uuid

import pytest

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("CREATIVE_STUDIO_TEST_REAL_KEYRING") != "1",
                                 reason="set CREATIVE_STUDIO_TEST_REAL_KEYRING=1 to use the real credential store")]


def test_real_credential_manager_round_trip(monkeypatch):
    import keyring
    from keyring.backends.Windows import WinVaultKeyring

    from creative_studio.storage.credentials import CredentialStore
    store = CredentialStore(WinVaultKeyring(), service="CreativeStudio AI test")
    pid, value = uuid.uuid4().hex, "dummy-" + uuid.uuid4().hex
    assert store.available and "Windows Credential Manager" in store.describe()
    try:
        store.set(pid, value)
        assert store.get(pid) == value
    finally:
        store.delete(pid)
    assert store.get(pid) is None
    assert keyring                                        # imported for the backend module
