"""Video encoder detection.

An encoder appearing in ``ffmpeg -encoders`` only means FFmpeg was *built* with it.
Whether it works depends on the GPU and driver, so each candidate is tested with a
short encode of a generated test pattern. Only encoders that pass are offered.
``libx264`` (CPU) is always preferred as the fallback because it works everywhere.

Results are cached on disk, keyed by FFmpeg path/version/size/mtime, because the test
encodes take a few seconds. The user can force re-detection.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from creative_studio.errors import ExternalToolError
from creative_studio.media.ffmpeg_locator import ToolInfo
from creative_studio.media.process import ToolRunner, run_tool

log = logging.getLogger(__name__)

CPU_H264 = "libx264"
HARDWARE_H264 = {
    "h264_nvenc": "NVIDIA NVENC",
    "h264_qsv": "Intel Quick Sync",
    "h264_amf": "AMD AMF",
}
CACHE_FILE_NAME = "encoder_capabilities.json"
CACHE_SCHEMA_VERSION = 1

_ENCODER_LINE = re.compile(r"^\s*([VAS])[A-Z.]{5}\s+(\S+)\s", re.MULTILINE)


def parse_encoder_list(output: str) -> dict[str, str]:
    """Parse ``ffmpeg -encoders`` into {encoder name: kind}, kind in V/A/S."""
    body = output.split("------", 1)[-1]
    return {m.group(2): m.group(1) for m in _ENCODER_LINE.finditer(body)}


@dataclass
class EncoderCapabilities:
    fingerprint: str
    listed: list[str] = field(default_factory=list)          # built-in video encoders of interest
    working_hardware: list[str] = field(default_factory=list)
    cpu_h264_works: bool = False
    failures: dict[str, str] = field(default_factory=dict)  # encoder -> short reason
    schema_version: int = CACHE_SCHEMA_VERSION

    @property
    def default_h264(self) -> str | None:
        """Encoder used when the user has not chosen one: CPU first for reliability."""
        if self.cpu_h264_works:
            return CPU_H264
        return self.working_hardware[0] if self.working_hardware else None

    def summary(self) -> str:
        hw = ", ".join(f"{HARDWARE_H264.get(e, e)} ({e})" for e in self.working_hardware)
        cpu = "libx264 (CPU) works" if self.cpu_h264_works else "libx264 (CPU) NOT working"
        return f"{cpu}; hardware: {hw or 'none available'}"


def ffmpeg_fingerprint(ffmpeg: ToolInfo) -> str:
    try:
        st = ffmpeg.path.stat()
        stamp = f"{st.st_size}:{int(st.st_mtime)}"
    except OSError:
        stamp = "?"
    return f"{os.path.normcase(str(ffmpeg.path))}|{ffmpeg.version}|{stamp}"


def build_test_encode_args(ffmpeg: Path, encoder: str) -> list[str | Path]:
    """One second of 256x256 test video encoded to the null muxer (writes no file)."""
    return [
        ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc2=size=256x256:rate=30:duration=1",
        "-pix_fmt", "yuv420p", "-c:v", encoder, "-f", "null", "-",
    ]


class EncoderDetector:
    def __init__(self, ffmpeg: ToolInfo, *, runner: ToolRunner = run_tool) -> None:
        self.ffmpeg = ffmpeg
        self._run = runner

    def detect(self, is_cancelled: Callable[[], bool] | None = None) -> EncoderCapabilities:
        listing = self._run([self.ffmpeg.path, "-hide_banner", "-encoders"], timeout=15,
                            is_cancelled=is_cancelled)
        if not listing.ok:
            raise ExternalToolError(f"ffmpeg -encoders failed: {listing.stderr_tail()}",
                                    user_message="FFmpeg could not list its encoders.")
        encoders = parse_encoder_list(listing.stdout)
        interesting = [e for e in (CPU_H264, *HARDWARE_H264) if encoders.get(e) == "V"]
        caps = EncoderCapabilities(fingerprint=ffmpeg_fingerprint(self.ffmpeg), listed=interesting)

        for encoder in interesting:
            ok, reason = self._test(encoder, is_cancelled)
            if ok:
                if encoder == CPU_H264:
                    caps.cpu_h264_works = True
                else:
                    caps.working_hardware.append(encoder)
            else:
                caps.failures[encoder] = reason
        for encoder in HARDWARE_H264:
            if encoder not in interesting:
                caps.failures[encoder] = "not built into this FFmpeg"

        log.info("Encoder detection: %s", caps.summary())
        for encoder, reason in caps.failures.items():
            log.info("  %s unavailable: %s", encoder, reason)
        return caps

    def _test(self, encoder: str, is_cancelled: Callable[[], bool] | None) -> tuple[bool, str]:
        try:
            result = self._run(build_test_encode_args(self.ffmpeg.path, encoder), timeout=30,
                               is_cancelled=is_cancelled)
        except ExternalToolError as exc:
            return False, str(exc)
        if result.ok:
            return True, ""
        return False, failure_reason(result.stderr) or f"exit code {result.returncode}"


_LOG_PREFIX = re.compile(r"^(\[[^\]]*\]\s*)+")


def failure_reason(stderr: str, max_lines: int = 2) -> str:
    """The first FFmpeg error lines carry the root cause (e.g. driver too old);
    the last lines are generic consequences. Strip ``[component @ 0x…]`` prefixes."""
    lines = [_LOG_PREFIX.sub("", ln).strip() for ln in stderr.splitlines()]
    return " ".join([ln for ln in lines if ln][:max_lines])[:300]


class EncoderCache:
    def __init__(self, cache_dir: Path) -> None:
        self.path = Path(cache_dir) / CACHE_FILE_NAME

    def load(self, fingerprint: str) -> EncoderCapabilities | None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            caps = EncoderCapabilities(**data)
        except (OSError, ValueError, TypeError):
            return None
        if caps.schema_version != CACHE_SCHEMA_VERSION or caps.fingerprint != fingerprint:
            return None
        return caps

    def save(self, caps: EncoderCapabilities) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(asdict(caps), indent=2), encoding="utf-8")
        except OSError as exc:  # cache is an optimisation; never fatal
            log.warning("Could not write encoder cache %s: %s", self.path, exc)
