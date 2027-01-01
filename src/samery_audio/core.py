"""Compare decoded integer PCM in local lossless audio files using FFmpeg."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

SUPPORTED_CODECS = {
    "alac",
    "flac",
    "pcm_s16le",
    "pcm_s16be",
    "pcm_s24le",
    "pcm_s24be",
    "pcm_s32le",
    "pcm_s32be",
}


class VerificationError(Exception):
    """Verification failed; ``code`` is suitable for programmatic handling.

    Messages and structured fields omit input paths, tags and decoder stderr.
    Python exception chaining retains the original cause for local debugging.
    """

    def __init__(
        self,
        message: str,
        *,
        code: str = "verification_failed",
        operation: str | None = None,
        returncode: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.operation = operation
        self.returncode = returncode


@dataclass(frozen=True)
class AudioInfo:
    codec: str
    sample_rate: int
    channels: int
    bit_depth: int
    channel_layout: str


@dataclass(frozen=True)
class Comparison:
    equivalent: bool
    source: AudioInfo
    candidate: AudioInfo
    source_sha256: str
    candidate_sha256: str
    differences: tuple[str, ...]


@dataclass(frozen=True)
class Verification:
    """Properties and PCM digest of one successfully decoded, nonempty stream."""

    audio: AudioInfo
    pcm_sha256: str


def _validate_timeout(timeout: float) -> None:
    if isinstance(timeout, int | float) and not isinstance(timeout, bool) and timeout > 0:
        try:
            if math.isfinite(timeout):
                return
        except OverflowError:
            pass
    raise VerificationError("Timeout must be finite and positive.", code="invalid_timeout")


def _run(command: list[str], timeout: float, *, operation: str = "decode") -> str:
    _validate_timeout(timeout)
    tool = "FFprobe" if operation == "probe" else "FFmpeg"
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise VerificationError(
            f"{tool} was not found. Install FFmpeg and FFprobe or set the executable path.",
            code="tool_not_found",
            operation=operation,
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise VerificationError(
            f"{tool} exceeded the timeout. Increase timeout for longer files.",
            code="timeout",
            operation=operation,
        ) from exc
    except OverflowError as exc:
        raise VerificationError(
            "Timeout exceeds the platform limit.", code="invalid_timeout", operation=operation
        ) from exc
    except (OSError, ValueError) as exc:
        raise VerificationError(
            f"{tool} could not start. Check the executable path and permissions.",
            code="tool_execution_failed",
            operation=operation,
        ) from exc
    if result.returncode:
        # Decoder stderr may contain paths or metadata; do not echo it by default.
        raise VerificationError(
            (
                "FFprobe could not read the audio metadata. Check the input format and file access."
                if operation == "probe"
                else "FFmpeg could not decode the audio. Check for corruption or an unsupported decoder."
            ),
            code=f"{operation}_failed",
            operation=operation,
            returncode=result.returncode,
        )
    return result.stdout


def _local_file(value: str | Path) -> Path:
    try:
        path = Path(value).expanduser().resolve()
        info = path.stat()
    except FileNotFoundError as exc:
        raise VerificationError(
            "Input file does not exist. Check the local file path.", code="file_not_found"
        ) from exc
    except (OSError, RuntimeError, ValueError) as exc:
        raise VerificationError(
            "Input file cannot be accessed. Check its path and permissions.",
            code="file_access_error",
        ) from exc
    if not stat.S_ISREG(info.st_mode):
        raise VerificationError("Input must be a regular local file.", code="not_a_file")
    return path


def _metadata_int(value: object) -> int:
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r"-?[0-9]+", value):
        return int(value)
    raise ValueError("Expected integer audio metadata")


def probe(path: str | Path, *, ffprobe: str = "ffprobe", timeout: float = 300) -> AudioInfo:
    """Inspect first-stream metadata; this does not decode or validate all samples."""
    _validate_timeout(timeout)
    path = _local_file(path)
    initial = _fingerprint(path)
    raw = _run(
        [
            ffprobe,
            "-v",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-select_streams",
            "a:0",
            "-show_streams",
            "-of",
            "json",
            str(path),
        ],
        timeout,
        operation="probe",
    )
    try:
        streams = json.loads(raw)["streams"]
        if streams == []:
            raise VerificationError(
                "No audio stream was found in the input.", code="invalid_metadata"
            )
        stream = streams[0]
        codec = stream["codec_name"]
        if not isinstance(codec, str) or not codec.strip():
            raise ValueError("Invalid codec name")
        rate = _metadata_int(stream["sample_rate"])
        channels = _metadata_int(stream["channels"])
        raw_bits = stream.get("bits_per_raw_sample")
        if raw_bits in (None, "", "N/A", 0, "0"):
            raw_bits = stream.get("bits_per_sample") or 0
        bits = _metadata_int(raw_bits)
        raw_layout = stream.get("channel_layout")
        if raw_layout is not None and not isinstance(raw_layout, str):
            raise ValueError("Invalid channel layout")
        layout = (raw_layout or "").strip().casefold() or "unknown"
    except (KeyError, IndexError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise VerificationError(
            "Audio stream metadata is missing or invalid.", code="invalid_metadata"
        ) from exc
    if codec not in SUPPORTED_CODECS or bits not in (16, 24, 32) or rate <= 0 or channels <= 0:
        raise VerificationError(
            "Supported inputs are lossless integer ALAC, FLAC or PCM with 16, 24 or 32 bits.",
            code="unsupported_audio",
        )
    if layout == "unknown" and channels in (1, 2):
        layout = "mono" if channels == 1 else "stereo"
    if channels > 2 and layout == "unknown":
        raise VerificationError(
            "Multichannel audio requires an explicit channel layout.",
            code="unknown_channel_layout",
        )
    if initial != _fingerprint(path):
        raise VerificationError("The input changed during inspection.", code="input_changed")
    return AudioInfo(codec, rate, channels, bits, layout)


def pcm_sha256(path: str | Path, *, ffmpeg: str = "ffmpeg", timeout: float = 300) -> str:
    """Hash signed 32-bit little-endian decoded PCM, without resampling or downmixing.

    FFmpeg's hash muxer computes the digest incrementally, so Python does not
    accumulate decoded audio in memory. Call probe() first to validate the codec.
    """
    _validate_timeout(timeout)
    path = _local_file(path)
    initial = _fingerprint(path)
    raw = _run(
        [
            ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-err_detect",
            "explode",
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-vn",
            "-sn",
            "-dn",
            "-c:a",
            "pcm_s32le",
            "-f",
            "hash",
            "-hash",
            "sha256",
            "-",
        ],
        timeout,
    )
    match = re.fullmatch(r"SHA256=([0-9a-fA-F]{64})\s*", raw)
    if not match:
        raise VerificationError("Unexpected FFmpeg digest output.", code="invalid_digest")
    digest = match[1].lower()
    # SHA-256 of zero bytes: a valid header alone must not pass audio verification.
    if digest == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855":
        raise VerificationError(
            "No audio samples were decoded. The file may contain only a header.",
            code="empty_audio",
            operation="decode",
        )
    if initial != _fingerprint(path):
        raise VerificationError("The input changed while decoding.", code="input_changed")
    return digest


def _fingerprint(path: Path) -> tuple[int, int, int, int, int]:
    try:
        info = path.stat()
    except OSError as exc:
        raise VerificationError(
            "An input became inaccessible during verification. Retry with stable files.",
            code="file_access_error",
        ) from exc
    return _stat_fingerprint(info)


def _stat_fingerprint(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _open_nonblocking(path: str, flags: int) -> int:
    # On POSIX, a regular path can be replaced by a FIFO after the initial stat.
    # Open without waiting for a writer, then validate the actual descriptor.
    return os.open(path, flags | getattr(os, "O_NONBLOCK", 0))


def file_sha256(path: str | Path) -> str:
    """Hash the original bytes of a stable regular local file."""
    path = _local_file(path)
    initial = _fingerprint(path)
    digest = hashlib.sha256()
    try:
        with open(path, "rb", opener=_open_nonblocking) as source:
            # Check the descriptor itself: a path can be replaced between stat
            # and open, including by a file with the same length.
            handle_info = os.fstat(source.fileno())
            if not stat.S_ISREG(handle_info.st_mode):
                raise VerificationError("The input changed while opening.", code="input_changed")
            opened = _stat_fingerprint(handle_info)
            # Windows can report different ctime values for stat and fstat.
            # Compare identity, size and mtime across the two sources, then
            # compare each complete fingerprint with its own later snapshot.
            if opened[:4] != initial[:4]:
                raise VerificationError("The input changed while opening.", code="input_changed")
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
            if _stat_fingerprint(os.fstat(source.fileno())) != opened:
                raise VerificationError("The input changed while hashing.", code="input_changed")
    except OSError as exc:
        raise VerificationError(
            "Could not read the file for hashing.", code="file_access_error"
        ) from exc
    if initial != _fingerprint(path):
        raise VerificationError("The input changed while hashing.", code="input_changed")
    return digest.hexdigest()


def verify(
    path: str | Path,
    *,
    ffmpeg: str = "ffmpeg",
    ffprobe: str = "ffprobe",
    timeout: float = 300,
    expected_pcm_sha256: str | None = None,
    expected_sample_rate: int | None = None,
    expected_channels: int | None = None,
    expected_bit_depth: int | None = None,
    expected_channel_layout: str | None = None,
    expected_codec: str | None = None,
    expected_file_size: int | None = None,
    expected_file_sha256: str | None = None,
) -> Verification:
    """Decode one supported, nonempty audio stream without a reference file.

    When supplied, expected_pcm_sha256 and expected_sample_rate must match the file.
    An expected channel count, bit depth, channel layout, or codec can also be supplied.
    This checks decodability and optionally sample integrity. It cannot establish provenance.
    The timeout applies separately to the probe and decoder subprocesses.
    """
    _validate_timeout(timeout)
    if expected_pcm_sha256 is not None and (
        not isinstance(expected_pcm_sha256, str)
        or re.fullmatch(r"[0-9a-fA-F]{64}", expected_pcm_sha256) is None
    ):
        raise VerificationError(
            "The expected PCM SHA-256 must contain exactly 64 hexadecimal characters.",
            code="invalid_expected_digest",
        )
    if expected_sample_rate is not None and (
        type(expected_sample_rate) is not int or expected_sample_rate <= 0
    ):
        raise VerificationError(
            "The expected sample rate must be a positive integer in Hz.",
            code="invalid_expected_sample_rate",
        )
    if expected_channels is not None and (
        type(expected_channels) is not int or expected_channels <= 0
    ):
        raise VerificationError(
            "The expected channel count must be a positive integer.",
            code="invalid_expected_channels",
        )
    if expected_bit_depth is not None and (
        type(expected_bit_depth) is not int or expected_bit_depth not in (16, 24, 32)
    ):
        raise VerificationError(
            "The expected bit depth must be 16, 24 or 32.",
            code="invalid_expected_bit_depth",
        )
    if expected_channel_layout is not None and (
        not isinstance(expected_channel_layout, str) or not expected_channel_layout.strip()
    ):
        raise VerificationError(
            "The expected channel layout must be a nonempty string.",
            code="invalid_expected_channel_layout",
        )
    if expected_codec is not None and (
        not isinstance(expected_codec, str) or not expected_codec.strip()
    ):
        raise VerificationError(
            "The expected codec must be a nonempty string.",
            code="invalid_expected_codec",
        )
    if expected_file_size is not None and (
        type(expected_file_size) is not int or expected_file_size <= 0
    ):
        raise VerificationError(
            "The expected file size must be a positive number of bytes.",
            code="invalid_expected_file_size",
        )
    if expected_file_sha256 is not None and (
        not isinstance(expected_file_sha256, str)
        or re.fullmatch(r"[a-fA-F0-9]{64}", expected_file_sha256) is None
    ):
        raise VerificationError(
            "The expected file SHA-256 must contain exactly 64 hexadecimal characters.",
            code="invalid_expected_file_digest",
        )
    path = _local_file(path)
    initial = _fingerprint(path)
    if expected_file_size is not None and initial[2] != expected_file_size:
        raise VerificationError(
            f"File has {initial[2]} bytes; expected {expected_file_size}.",
            code="file_size_mismatch",
        )
    if expected_file_sha256 is not None:
        digest = file_sha256(path)
        if initial != _fingerprint(path):
            raise VerificationError("The input changed while hashing.", code="input_changed")
        if digest != expected_file_sha256.lower():
            raise VerificationError(
                "File bytes do not match the expected SHA-256.", code="file_digest_mismatch"
            )
    audio = probe(path, ffprobe=ffprobe, timeout=timeout)
    if expected_sample_rate is not None and audio.sample_rate != expected_sample_rate:
        raise VerificationError(
            f"Sample rate is {audio.sample_rate} Hz; expected {expected_sample_rate} Hz.",
            code="sample_rate_mismatch",
        )
    if expected_channels is not None and audio.channels != expected_channels:
        raise VerificationError(
            f"Audio has {audio.channels} channel(s); expected {expected_channels}.",
            code="channel_count_mismatch",
        )
    if expected_bit_depth is not None and audio.bit_depth != expected_bit_depth:
        raise VerificationError(
            f"Audio is {audio.bit_depth}-bit; expected {expected_bit_depth}-bit.",
            code="bit_depth_mismatch",
        )
    if (
        expected_channel_layout is not None
        and audio.channel_layout.casefold() != expected_channel_layout.strip().casefold()
    ):
        raise VerificationError(
            f"Audio channel layout is {audio.channel_layout}.",
            code="channel_layout_mismatch",
        )
    if expected_codec is not None and audio.codec != expected_codec.strip().lower():
        raise VerificationError(
            f"Audio codec is {audio.codec}.",
            code="codec_mismatch",
        )
    digest = pcm_sha256(path, ffmpeg=ffmpeg, timeout=timeout)
    if initial != _fingerprint(path):
        raise VerificationError(
            "An input changed during verification; retry with stable files.",
            code="input_changed",
        )
    if expected_pcm_sha256 is not None and digest != expected_pcm_sha256.lower():
        raise VerificationError(
            "The decoded PCM does not match the expected SHA-256.",
            code="pcm_digest_mismatch",
        )
    return Verification(audio, digest)


def compare(
    source: str | Path,
    candidate: str | Path,
    *,
    ffmpeg: str = "ffmpeg",
    ffprobe: str = "ffprobe",
    timeout: float = 300,
    require_same_codec: bool = False,
) -> Comparison:
    """Require matching format properties AND identical decoded audio samples."""
    _validate_timeout(timeout)
    source, candidate = _local_file(source), _local_file(candidate)

    initial = _fingerprint(source), _fingerprint(candidate)
    first = probe(source, ffprobe=ffprobe, timeout=timeout)
    second = probe(candidate, ffprobe=ffprobe, timeout=timeout)
    differences = [
        field
        for field in ("sample_rate", "channels", "bit_depth", "channel_layout")
        if getattr(first, field) != getattr(second, field)
    ]
    if require_same_codec and first.codec != second.codec:
        differences.append("codec")
    first_hash = pcm_sha256(source, ffmpeg=ffmpeg, timeout=timeout)
    second_hash = pcm_sha256(candidate, ffmpeg=ffmpeg, timeout=timeout)
    if initial != (_fingerprint(source), _fingerprint(candidate)):
        raise VerificationError(
            "An input changed during verification; retry with stable files.",
            code="input_changed",
        )
    if first_hash != second_hash:
        differences.append("decoded_pcm")
    return Comparison(not differences, first, second, first_hash, second_hash, tuple(differences))
