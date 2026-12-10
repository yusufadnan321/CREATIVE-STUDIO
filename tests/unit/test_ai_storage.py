"""AI settings storage, usage counter and the secure credential store (no plaintext fallback)."""

import json

import pytest

from creative_studio.ai.base import ProviderConfig, ProviderKind, UsageLimits
from creative_studio.errors import CredentialError
from creative_studio.storage.ai_config import AIConfig, AIConfigStore, TaskChoice, UsageStore
from creative_studio.storage.credentials import SERVICE, CredentialStore, MemoryKeyring


def test_limits_are_clamped_and_round_trip():
    limits = UsageLimits(max_output_tokens=1, max_input_chars=10**9, max_images=99, requests_per_day=-3,
                         tokens_per_day=-1, timeout_s=1)
    assert limits.max_output_tokens == 16 and limits.max_input_chars == 1_000_000 and limits.max_images == 20
    assert limits.requests_per_day == 0 and limits.tokens_per_day == 0 and limits.timeout_s == 5
    assert UsageLimits.from_dict(limits.to_dict()) == limits
    assert UsageLimits.from_dict("junk") == UsageLimits()


def test_provider_config_round_trip_and_validation():
    p = ProviderConfig("Mine", ProviderKind.ANTHROPIC, model="claude-opus-5-5", organization="o")
    again = ProviderConfig.from_dict(p.to_dict())
    assert again == p
    with pytest.raises(ValueError):
        ProviderConfig.from_dict({**p.to_dict(), "kind": "nope"})
    with pytest.raises(ValueError):
        ProviderConfig.from_dict({k: v for k, v in p.to_dict().items() if k != "id"})


def test_config_store_saves_no_key_and_tolerates_damage(tmp_path):
    path = tmp_path / "ai_providers.json"
    store = AIConfigStore(path)
    assert store.load().providers == []
    p = ProviderConfig("Mine", ProviderKind.OPENAI, model="gpt-x")
    store.save(AIConfig([p], p.id, {"titles": TaskChoice(p.id, "gpt-y")}))
    loaded = store.load()
    assert loaded.providers == [p] and loaded.default_provider == p.id
    assert loaded.task_choices["titles"] == TaskChoice(p.id, "gpt-y")
    text = path.read_text(encoding="utf-8")
    assert "key" not in json.loads(text)["providers"][0]
    data = json.loads(text)
    data["providers"].append({"kind": "bogus"})                      # one bad entry is skipped
    path.write_text(json.dumps(data), encoding="utf-8")
    assert [x.name for x in store.load().providers] == ["Mine"]
    path.write_text("{ broken", encoding="utf-8")
    assert store.load().providers == []


def test_usage_store_counts_per_day(tmp_path):
    usage = UsageStore(tmp_path / "ai_usage.json")
    assert usage.today("a") == (0, 0)
    usage.add("a", 100)
    usage.add("a", 50)
    usage.add("b", 7)
    assert usage.today("a") == (2, 150) and usage.today("b") == (1, 7)
    assert UsageStore(tmp_path / "ai_usage.json").today("a") == (2, 150)


def test_credentials_round_trip_in_secure_store():
    backend = MemoryKeyring()
    store = CredentialStore(backend)
    assert store.available and store.get("p1") is None and not store.has("p1")
    store.set("p1", "  sk-abc  ")
    assert backend.values[(SERVICE, "p1")] == "sk-abc" and store.get("p1") == "sk-abc" and store.has("p1")
    store.delete("p1")
    store.delete("p1")                                               # deleting twice is fine
    assert store.get("p1") is None
    with pytest.raises(CredentialError):
        store.set("p1", "   ")


def test_default_store_uses_the_patched_keyring(no_real_credential_store):
    CredentialStore().set("p", "sk-zzz")
    assert no_real_credential_store.values[(SERVICE, "p")] == "sk-zzz"


class PlaintextKeyring(MemoryKeyring):
    pass


class FailKeyring(MemoryKeyring):
    priority = 0


@pytest.mark.parametrize("backend", [PlaintextKeyring(), FailKeyring()])
def test_insecure_or_missing_backend_is_refused_without_fallback(backend, tmp_path, isolated_app_home):
    store = CredentialStore(backend)
    assert not store.available
    assert "plain files" in store.describe()
    with pytest.raises(CredentialError) as info:
        store.set("p", "sk-should-not-be-saved")
    assert "No secure credential store" in info.value.user_message
    assert backend.values == {}
    for f in list(tmp_path.rglob("*")) + list(isolated_app_home.rglob("*")):
        if f.is_file():
            assert b"sk-should-not-be-saved" not in f.read_bytes()


class BrokenKeyring(MemoryKeyring):
    def get_password(self, *a):
        raise OSError("vault locked")

    def set_password(self, *a):
        raise OSError("vault locked")

    def delete_password(self, *a):
        raise OSError("access denied")


def test_backend_errors_are_explained():
    store = CredentialStore(BrokenKeyring())
    for call in (lambda: store.get("p"), lambda: store.set("p", "k"), lambda: store.delete("p")):
        with pytest.raises(CredentialError) as info:
            call()
        assert "Credential Manager" in info.value.user_message
    assert store.has("p") is False
