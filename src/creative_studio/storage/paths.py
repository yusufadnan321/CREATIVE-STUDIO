"""Resolution of per-user application directories.

Default locations on Windows:

* settings: ``%APPDATA%\\CreativeStudio``
* logs:     ``%LOCALAPPDATA%\\CreativeStudio\\logs``
* cache:    ``%LOCALAPPDATA%\\CreativeStudio\\cache`` (user-overridable in settings)

Setting the environment variable ``CREATIVE_STUDIO_HOME`` places all of these under
one directory instead (used by tests and for a future portable mode).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from creative_studio import APP_ID
from creative_studio.errors import StorageError

HOME_ENV_VAR = "CREATIVE_STUDIO_HOME"


@dataclass(frozen=True)
class AppPaths:
    """Directories the application writes to. Never inside the source tree."""

    settings_dir: Path
    log_dir: Path
    cache_dir: Path

    @property
    def settings_file(self) -> Path:
        return self.settings_dir / "settings.json"

    @property
    def brands_dir(self) -> Path:
        """Brand profiles (brands.json) and copies of their logos."""
        return self.settings_dir / "brands"

    @property
    def styles_file(self) -> Path:
        """The user's saved text styles."""
        return self.settings_dir / "text_styles.json"

    @property
    def presets_file(self) -> Path:
        """The user's own export presets (built-in presets are part of the app)."""
        return self.settings_dir / "export_presets.json"

    @property
    def ai_providers_file(self) -> Path:
        """AI provider settings (never API keys — those are in the credential store)."""
        return self.settings_dir / "ai_providers.json"

    @property
    def ai_usage_file(self) -> Path:
        return self.settings_dir / "ai_usage.json"

    @classmethod
    def under(cls, root: Path) -> AppPaths:
        """All directories inside a single root folder."""
        root = Path(root)
        return cls(settings_dir=root / "settings", log_dir=root / "logs", cache_dir=root / "cache")

    @classmethod
    def default(cls, environ: dict[str, str] | None = None) -> AppPaths:
        env = os.environ if environ is None else environ
        override = env.get(HOME_ENV_VAR)
        if override:
            return cls.under(Path(override))

        home = Path.home()
        roaming = Path(env.get("APPDATA") or home / "AppData" / "Roaming")
        local = Path(env.get("LOCALAPPDATA") or home / "AppData" / "Local")
        return cls(
            settings_dir=roaming / APP_ID,
            log_dir=local / APP_ID / "logs",
            cache_dir=local / APP_ID / "cache",
        )

    def with_cache_dir(self, cache_dir: Path | None) -> AppPaths:
        """Return a copy using a user-selected cache directory, if one is set."""
        if not cache_dir:
            return self
        return AppPaths(self.settings_dir, self.log_dir, Path(cache_dir))

    def ensure(self) -> None:
        """Create all directories. Raises StorageError with a friendly message."""
        for directory in (self.settings_dir, self.log_dir, self.cache_dir):
            try:
                directory.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise StorageError(
                    f"Cannot create directory {directory}: {exc}",
                    user_message=f"Could not create the folder:\n{directory}",
                ) from exc
