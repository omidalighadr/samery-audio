"""Command-line access to local lossless audio verification."""

import argparse
import json
import os
import re
import stat
import sys
from dataclasses import asdict
from pathlib import Path

from . import (
    AudioInfo,
    Comparison,
    Verification,
    VerificationError,
    __version__,
    compare,
    file_sha256,
    probe,
    verify,
)
from .core import _open_nonblocking


def read_digest_file(path: Path | None, inline: str | None, label: str) -> str | None:
    if path is None:
        return inline
    try:
        if not path.is_file():
            raise OSError("Expected a regular digest file")
        with open(path, encoding="ascii", opener=_open_nonblocking) as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise OSError("Expected a regular digest file")
            return source.read().strip()
    except (OSError, UnicodeError, ValueError) as exc:
        raise VerificationError(
            f"Could not read the expected {label} digest file.", code="digest_file_error"
        ) from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=f"samery-audio {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    digest_command = commands.add_parser("digest", help="Hash the exact bytes of a local file")
    digest_command.add_argument("source", type=Path)
    digest_display = digest_command.add_mutually_exclusive_group()
    digest_display.add_argument("--json", action="store_true", help="Print a JSON digest report")
    digest_display.add_argument(
        "--quiet", action="store_true", help="Report the result via the exit code"
    )
    expected_digest = digest_command.add_mutually_exclusive_group()
    expected_digest.add_argument("--expect", metavar="HEX", help="Require a matching file checksum")
    expected_digest.add_argument(
        "--expect-file", type=Path, metavar="PATH", help="Read a recorded file checksum"
    )
    inspect = commands.add_parser("inspect", help="Read audio stream properties")
    inspect.add_argument("source", type=Path)
    verification = commands.add_parser("verify", help="Fully decode one file without a reference")
    verification.add_argument("source", type=Path)
    pcm_digest = verification.add_mutually_exclusive_group()
    pcm_digest.add_argument(
        "--expect-pcm-sha256",
        metavar="HEX",
        help="Require the decoded PCM SHA-256 to match a recorded digest",
    )
    pcm_digest.add_argument(
        "--expect-pcm-sha256-file",
        type=Path,
        metavar="PATH",
        help="Read the expected PCM digest from a text file",
    )
    verification.add_argument(
        "--expect-sample-rate",
        type=int,
        metavar="HZ",
        help="Require a particular sample rate in Hz",
    )
    verification.add_argument("--expect-channels", type=int, help="Require a channel count")
    verification.add_argument("--expect-bit-depth", type=int, help="Require 16, 24 or 32 bits")
    verification.add_argument(
        "--expect-layout", metavar="LAYOUT", help="Require a layout such as stereo"
    )
    verification.add_argument(
        "--expect-codec", metavar="CODEC", help="Require a codec such as flac"
    )
    verification.add_argument(
        "--expect-file-size", type=int, metavar="BYTES", help="Require an exact file size in bytes"
    )
    file_digest = verification.add_mutually_exclusive_group()
    file_digest.add_argument(
        "--expect-file-sha256",
        metavar="HEX",
        help="Require a SHA-256 digest of the original file bytes",
    )
    file_digest.add_argument(
        "--expect-file-sha256-file",
        type=Path,
        metavar="PATH",
        help="Read the expected original file digest from a text file",
    )
    comparison = commands.add_parser("compare", help="Compare decoded PCM and format properties")
    comparison.add_argument("source", type=Path)
    comparison.add_argument("candidate", type=Path)
    comparison.add_argument(
        "--require-same-codec",
        action="store_true",
        help="Require matching audio codecs as well as PCM",
    )
    comparison.add_argument(
        "--verbose", action="store_true", help="Show both PCM checksums and stream formats"
    )
    for command in (inspect, verification, comparison):
        display = command.add_mutually_exclusive_group()
        display.add_argument("--json", action="store_true", help="Print a JSON report")
        if command is not inspect:
            display.add_argument(
                "--quiet", action="store_true", help="Report the result via the exit code"
            )
        command.add_argument("--timeout", type=float, default=300, help="Seconds per subprocess")
        command.add_argument(
            "--ffprobe",
            default="ffprobe",
            metavar="EXECUTABLE",
            help="FFprobe executable name or path (default: ffprobe on PATH)",
        )
    for command in (verification, comparison):
        command.add_argument(
            "--ffmpeg",
            default="ffmpeg",
            metavar="EXECUTABLE",
            help="FFmpeg executable name or path (default: ffmpeg on PATH)",
        )
    args = parser.parse_args(argv)
    result: AudioInfo | Verification | Comparison
    try:
        if args.command == "digest":
            expected = read_digest_file(args.expect_file, args.expect, "original file")
            if expected is not None and not re.fullmatch(r"[a-fA-F0-9]{64}", expected):
                raise VerificationError(
                    "Expected 64 hexadecimal characters.", code="invalid_expected_file_digest"
                )
            checksum = file_sha256(args.source)
            if expected is not None and checksum != expected.lower():
                raise VerificationError(
                    "File bytes do not match the expected SHA-256.", code="file_digest_mismatch"
                )
            if not args.quiet:
                print(json.dumps({"file_sha256": checksum}) if args.json else checksum)
            return 0
        if args.command == "inspect":
            result = probe(args.source, ffprobe=args.ffprobe, timeout=args.timeout)
            code = 0
        elif args.command == "verify":
            expected_pcm = read_digest_file(
                args.expect_pcm_sha256_file, args.expect_pcm_sha256, "PCM"
            )
            expected_file = read_digest_file(
                args.expect_file_sha256_file, args.expect_file_sha256, "original file"
            )
            result = verify(
                args.source,
                ffmpeg=args.ffmpeg,
                ffprobe=args.ffprobe,
                timeout=args.timeout,
                expected_pcm_sha256=expected_pcm,
                expected_sample_rate=args.expect_sample_rate,
                expected_channels=args.expect_channels,
                expected_bit_depth=args.expect_bit_depth,
                expected_channel_layout=args.expect_layout,
                expected_codec=args.expect_codec,
                expected_file_size=args.expect_file_size,
                expected_file_sha256=expected_file,
            )
            code = 0
        else:
            result = compare(
                args.source,
                args.candidate,
                ffmpeg=args.ffmpeg,
                ffprobe=args.ffprobe,
                timeout=args.timeout,
                require_same_codec=args.require_same_codec,
            )
            code = 0 if result.equivalent else 1
    except VerificationError as error:
        if args.json:
            print(
                json.dumps(
                    {
                        "error": str(error),
                        "code": error.code,
                        "operation": error.operation,
                        "returncode": error.returncode,
                    }
                )
            )
        else:
            print(f"{error.code}: {error}", file=sys.stderr)
        return 2
    if getattr(args, "quiet", False):
        return code
    report = asdict(result)
    separator = " · "
    if sys.stdout.encoding:
        try:
            separator.encode(sys.stdout.encoding)
        except UnicodeEncodeError:
            separator = " | "
    if args.json:
        print(json.dumps(report, indent=2))
    elif isinstance(result, AudioInfo):
        print(
            f"{result.codec.upper()}{separator}{result.bit_depth}-bit{separator}{result.sample_rate} Hz{separator}{result.channels} channel(s)"
        )
    elif isinstance(result, Verification):
        print("PASS: first audio stream decoded successfully and contains samples.")
        info = result.audio
        print(
            f"{info.codec.upper()}{separator}{info.bit_depth}-bit{separator}{info.sample_rate} Hz{separator}{info.channel_layout}"
        )
        print(f"PCM SHA-256: {result.pcm_sha256}")
    else:
        print(
            "PASS: matching decoded PCM and format properties."
            if result.equivalent
            else "FAIL: differences in " + ", ".join(result.differences)
        )
        if args.verbose:
            for label, info, digest in (
                ("Source", result.source, result.source_sha256),
                ("Candidate", result.candidate, result.candidate_sha256),
            ):
                print(
                    f"{label}: {info.sample_rate} Hz{separator}{info.bit_depth}-bit{separator}"
                    f"{info.channel_layout}{separator}{info.codec.upper()}"
                )
                print(f"{label} PCM SHA-256: {digest}")
    return code
