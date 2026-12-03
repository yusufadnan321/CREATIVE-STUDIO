"""Application exception hierarchy.

Conventions (see PROJECT_RULES.md §7):

* Every error the application raises deliberately derives from
  :class:`CreativeStudioError`.
* ``user_message`` is short, plain-language text that is safe to show in a dialog.
  It must never contain secrets.
* Technical detail goes into the normal exception message / ``__cause__`` and is
  written to the log, not shown to the user verbatim.
* Each layer raises the most specific subclass that fits; new subclasses are added
  here when a phase actually needs them.
"""

from __future__ import annotations


class CreativeStudioError(Exception):
    """Base class for all expected application errors."""

    default_user_message = "An unexpected problem occurred."

    def __init__(self, message: str = "", *, user_message: str | None = None) -> None:
        super().__init__(message or self.default_user_message)
        self.user_message = user_message or self.default_user_message


class ConfigurationError(CreativeStudioError):
    """Invalid or unusable application configuration."""

    default_user_message = "The application settings are invalid."


class StorageError(CreativeStudioError):
    """A file or directory used by the application could not be read or written."""

    default_user_message = "A file could not be read or written."


class ExternalToolError(CreativeStudioError):
    """An external program (e.g. FFmpeg) is missing or failed."""

    default_user_message = "A required external tool is missing or failed."


class ProjectError(CreativeStudioError):
    """A project could not be created, opened or saved."""

    default_user_message = "The project could not be opened or saved."


class MediaError(CreativeStudioError):
    """A media file could not be imported, inspected or processed."""

    default_user_message = "The media file could not be processed."


class OperationCancelled(CreativeStudioError):
    """A long-running operation was cancelled by the user or by shutdown."""

    default_user_message = "The operation was cancelled."


class EditError(CreativeStudioError):
    """A timeline edit is not possible (e.g. no project, unsupported media)."""

    default_user_message = "This edit is not possible."


class RenderError(CreativeStudioError):
    """A video could not be rendered (nothing to render, missing media, FFmpeg failed)."""

    default_user_message = "The video could not be rendered."
