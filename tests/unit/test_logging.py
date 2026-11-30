import logging

import pytest

from creative_studio.app.logging_setup import (
    LOG_FILE_NAME,
    REDACTED,
    redact,
    register_secret,
    setup_logging,
    unregister_secret,
)


@pytest.mark.parametrize(
    "text",
    [
        "key is sk-abcdefghijklmnop1234567890",
        "google AIzaSyA1234567890abcdefghijklmnopqrstuv",
        "Authorization: Bearer abc.def.ghijklmnopqrstu",
    ],
)
def test_known_key_patterns_are_redacted(text):
    out = redact(text)
    assert REDACTED in out
    assert "abcdefghijklmnop1234567890" not in out
    assert "1234567890abcdefghijklmnopqrstuv" not in out
    assert "ghijklmnopqrstu" not in out


def test_assignment_style_secret_keeps_name():
    assert redact("api_key=hunter2hunter2") == f"api_key={REDACTED}"
    assert redact('password: "s3cr3tvalue"') == f'password: "{REDACTED}"'


def test_registered_secret_is_redacted_exactly():
    register_secret("plainvalue-xyz")
    try:
        assert redact("connecting with plainvalue-xyz now") == f"connecting with {REDACTED} now"
    finally:
        unregister_secret("plainvalue-xyz")
    assert redact("plainvalue-xyz") == "plainvalue-xyz"


def test_ordinary_text_unchanged():
    text = r"Rendering D:\videos\my clip.mp4 at 1080x1920, 30 fps"
    assert redact(text) == text


def test_file_log_written_and_redacted_including_tracebacks(app_paths):
    log_file = setup_logging(app_paths.log_dir, "DEBUG", console=False)
    assert log_file == app_paths.log_dir / LOG_FILE_NAME
    logger = logging.getLogger("creative_studio.test")
    secret = "sk-ABCDEFGHIJKLMNOPQRSTUVWX"
    logger.info("using %s", secret)
    try:
        raise RuntimeError(f"failed with {secret}")
    except RuntimeError:
        logger.exception("boom")
    for h in logging.getLogger().handlers:
        h.flush()
    content = log_file.read_text(encoding="utf-8")
    assert "using" in content and "boom" in content and "RuntimeError" in content
    assert secret not in content


def test_setup_logging_is_idempotent(app_paths):
    setup_logging(app_paths.log_dir, console=False)
    setup_logging(app_paths.log_dir, console=False)
    marked = [h for h in logging.getLogger().handlers if getattr(h, "_creative_studio_handler", False)]
    assert len(marked) == 1
