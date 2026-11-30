from creative_studio.app.exception_hook import user_message_for
from creative_studio.errors import ConfigurationError, CreativeStudioError, StorageError


def test_default_user_messages():
    assert StorageError().user_message == StorageError.default_user_message
    assert isinstance(ConfigurationError("x"), CreativeStudioError)


def test_custom_user_message_separate_from_technical_message():
    err = StorageError("errno 13 on C:\\x", user_message="Could not save.")
    assert str(err) == "errno 13 on C:\\x"
    assert err.user_message == "Could not save."


def test_unexpected_exceptions_get_generic_message():
    assert "log file" in user_message_for(ValueError("internal detail"))
    assert user_message_for(StorageError(user_message="Disk full.")) == "Disk full."
