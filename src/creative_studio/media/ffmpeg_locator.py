"""Finding and validating FFmpeg and FFprobe.

Search order for each tool:

1. The path set by the user in Settings. If set but unusable, that is reported as an
   error — the locator does not silently fall back, because the user asked for it.
2. ``tools\\ffmpeg\\bin`` in the application folder (portable install).
3. The process ``PATH``.
4. On Windows, the *current* user and system ``PATH`` from the registry — picks up
   installs made after this process started (e.g. ``winget install``) without a restart.
5. Well-known install folders.

FFprobe is looked for next to the chosen FFmpeg first.
Every candidate is validated by running ``-version``.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import sys
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from creative_studio.errors import ExternalToolError
from creative_studio.media.process import ToolRunner, run_tool

log = logging.getLogger(__name__)

EXE_SUFFIX = ".exe" if sys.platform == "win32" else ""
_VERSION_RE = re.compile(r"^(ffmpeg|ffprobe) version (\S+)", re.MULTILINE)
_CONFIG_RE = re.compile(r"^\s*configuration:\s*(.*)$", re.MULTILINE)


@dataclass(frozen=True)
class ToolInfo:
    name: str            # "ffmpeg" or "ffprobe"
    path: Path
    version: str         # e.g. "9.1-full_build-www.gyan.dev"
    configuration: tuple[str, ...] = field(default=())

    @property
    def short_version(self) -> str:
        """Leading numeric part, e.g. "9.1" (or the full string if not numeric)."""
        match = re.match(r"n?(\d+(?:\.\d+)*)", self.version)
        return match.group(1) if match else self.version


@dataclass(frozen=True)
class FFmpegInfo:
    ffmpeg: ToolInfo
    ffprobe: ToolInfo


def parse_version_output(name: str, output: str) -> tuple[str, tuple[str, ...]]:
    """Return (version, configuration flags) from ``<tool> -version`` output."""
    match = _VERSION_RE.search(output)
    if not match or match.group(1) != name:
        raise ValueError(f"not {name} -version output")
    config = _CONFIG_RE.search(output)
    flags = tuple(config.group(1).split()) if config else ()
    return match.group(2), flags


def default_app_root() -> Path:
    """Folder containing the application (the repo root during development)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parents[3]


def registry_path_dirs() -> list[Path]:
    """User + system PATH as currently stored in the Windows registry."""
    if sys.platform != "win32":
        return []
    import winreg

    keys = (
        (winreg.HKEY_CURRENT_USER, r"Environment"),
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
    )
    dirs: list[Path] = []
    for hive, sub in keys:
        try:
            with winreg.OpenKey(hive, sub) as key:
                value, _ = winreg.QueryValueEx(key, "Path")
        except OSError:
            continue
        dirs += [Path(os.path.expandvars(p)) for p in str(value).split(";") if p.strip()]
    return dirs


def well_known_dirs() -> list[Path]:
    if sys.platform != "win32":
        return [Path("/usr/bin"), Path("/usr/local/bin"), Path("/opt/homebrew/bin")]
    local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    return [
        local / "Microsoft" / "WinGet" / "Links",
        program_files / "ffmpeg" / "bin",
        Path(r"C:\ffmpeg\bin"),
    ]


class FFmpegLocator:
    def __init__(
        self,
        *,
        app_root: Path | None = None,
        runner: ToolRunner = run_tool,
        path_lookup: Callable[[str], str | None] = shutil.which,
        extra_dirs: Callable[[], Iterable[Path]] | None = None,
    ) -> None:
        self.app_root = default_app_root() if app_root is None else app_root
        self._run = runner
        self._which = path_lookup
        self._extra_dirs = extra_dirs or (lambda: [*registry_path_dirs(), *well_known_dirs()])

    # ------------------------------------------------------------------ public
    def locate(self, ffmpeg_path: str | None = None, ffprobe_path: str | None = None) -> FFmpegInfo:
        """Find and validate both tools. Raises ExternalToolError with a user message."""
        ffmpeg = self._find("ffmpeg", ffmpeg_path, near=None)
        ffprobe = self._find("ffprobe", ffprobe_path, near=ffmpeg.path.parent)
        log.info("Using FFmpeg %s at %s; FFprobe at %s", ffmpeg.version, ffmpeg.path, ffprobe.path)
        return FFmpegInfo(ffmpeg, ffprobe)

    def validate(self, name: str, path: Path) -> ToolInfo:
        """Run ``<path> -version`` and confirm it really is ``name``."""
        if not path.is_file():
            raise ExternalToolError(f"{path} is not a file",
                                    user_message=f"{name} was not found at:\n{path}")
        result = self._run([path, "-hide_banner", "-version"], timeout=15)
        try:
            if not result.ok:
                raise ValueError(f"exit code {result.returncode}")
            version, config = parse_version_output(name, result.stdout)
        except ValueError as exc:
            raise ExternalToolError(
                f"{path} is not a working {name}: {exc}",
                user_message=f"The file is not a working {name} program:\n{path}",
            ) from exc
        return ToolInfo(name, path, version, config)

    # ----------------------------------------------------------------- private
    def _find(self, name: str, configured: str | None, near: Path | None) -> ToolInfo:
        if configured:
            return self.validate(name, Path(configured))

        tried: list[str] = []
        for candidate in self._candidates(name, near):
            try:
                return self.validate(name, candidate)
            except ExternalToolError as exc:
                tried.append(f"{candidate}: {exc}")
        log.info("%s not found. Tried:\n  %s", name, "\n  ".join(tried) or "(no candidates)")
        raise ExternalToolError(
            f"{name} not found",
            user_message=(
                f"{name} was not found. Install FFmpeg, or set its location in "
                "Tools → Settings."
            ),
        )

    def _candidates(self, name: str, near: Path | None) -> Iterator[Path]:
        exe = name + EXE_SUFFIX
        seen: set[str] = set()

        def unique(paths: Iterable[Path | str | None]) -> Iterator[Path]:
            for p in paths:
                if p is None:
                    continue
                key = os.path.normcase(os.path.abspath(p))
                if key not in seen:
                    seen.add(key)
                    yield Path(p)

        yield from unique([near / exe if near else None])
        yield from unique([self.app_root / "tools" / "ffmpeg" / "bin" / exe])
        yield from unique([self._which(name)])
        yield from unique(d / exe for d in self._extra_dirs() if (d / exe).is_file())
