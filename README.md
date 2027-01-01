# Samery Audio

[![Audio library tests](https://github.com/omidalighadr/samery-audio/actions/workflows/tests.yml/badge.svg)](https://github.com/omidalighadr/samery-audio/actions/workflows/tests.yml)

Inspect local lossless audio, verify that one file can be fully decoded, and check whether a conversion preserved its decoded samples and format properties. Available as a typed Python API and a command-line tool. Extracted from Samery's PCM verification tool.

For example, compare an ALAC source with a FLAC conversion before delivering it. The result describes decoded audio equivalence; it does not certify the recording's origin or detect every earlier lossy conversion.

## Install

Requires **Python 3.10+**, **FFmpeg** and **FFprobe**. There are no Python runtime dependencies.

Install FFmpeg with `brew install ffmpeg` on macOS, `sudo apt install ffmpeg` on Ubuntu, or `choco install ffmpeg` on Windows with Chocolatey. Restart your terminal if PATH changed. Confirm both programs are available:

```sh
ffmpeg -version
ffprobe -version
```

Install the library in a virtual environment (Git is required for this installation):

```sh
python -m venv .venv
# macOS / Linux
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install "git+https://github.com/omidalighadr/samery-audio.git"
samery-audio --version
```

From a local checkout, use `python -m pip install .`. This project is currently distributed through GitHub; `pip install samery-audio` from PyPI is not the documented installation route.

## Command line

```sh
samery-audio inspect "song.flac"
samery-audio verify "downloaded.flac" --json
samery-audio compare "original.m4a" "converted.flac" --json
samery-audio compare "original.m4a" "converted.flac" --timeout 600
python -m samery_audio inspect "song.flac" --json
```

To check an archived file against a previously recorded PCM digest:

```sh
samery-audio verify "archived.flac" --expect-pcm-sha256 "$PCM_SHA256" --json
```

Set `PCM_SHA256` to the 64-character `pcm_sha256` value from a trusted earlier
`verify --json` report. The digest covers decoded samples. Use `compare` if you
also need to check sample rate, bit depth and channel layout against a source file.
A digest mismatch returns exit code 2 and the error code `pcm_digest_mismatch`.
To check the sample rate too, add `--expect-sample-rate 44100` or pass
`expected_sample_rate=44100` in Python. A mismatch reports `sample_rate_mismatch`.

If FFmpeg is installed outside PATH, provide its executable paths directly:

```sh
samery-audio verify "song.flac" --ffmpeg "/path to tools/ffmpeg" --ffprobe "/path to tools/ffprobe"
samery-audio inspect "song.flac" --ffprobe "/path to tools/ffprobe"
```

On Windows, use the paths to `ffmpeg.exe` and `ffprobe.exe`. Quote paths containing spaces. Each option takes one executable path or name, not a shell command or a list of arguments. The selected tools run directly without a shell. Omitting the options preserves normal PATH lookup. Missing executables produce the existing `tool_not_found` error and exit code 2, including with `--json`.

Choose a command based on the question you need answered:

| Command | Purpose | Reference file needed? |
| --- | --- | --- |
| `inspect` | Read the first audio stream's metadata | No |
| `verify` | Fully decode the first audio stream; reject an empty stream or decoder-reported errors | No |
| `compare` | Decode both files and compare format properties and audio sample hashes | Yes |
| `digest` | Hash or check original file bytes without decoding | No |

`inspect` does **not** decode the whole file or establish that it contains playable samples. `verify` and `compare` reject an empty decoded stream. None of these commands establishes a recording's original provenance or checks completeness against an external download manifest.

| Exit code | Meaning |
| --- | --- |
| 0 | Inspection or verification succeeded, or comparison found equivalent audio |
| 1 | Both inputs were decoded, but their samples or format properties differ |
| 2 | Verification failed, or command arguments were invalid |

Use `compare --verbose` to see both stream formats and PCM checksums in the text report.

`--json` prints successful reports and verification errors to stdout. Human-readable verification errors go to stderr. Argument-parsing errors use argparse's ordinary stderr output.

### Format and integrity checks

```sh
samery-audio verify export.flac --expect-sample-rate 48000 --expect-channels 2 --expect-bit-depth 24 --expect-layout stereo --json
samery-audio verify export.flac --expect-codec flac --quiet
samery-audio compare first.flac second.flac --require-same-codec --json
```

The expected format flags check metadata and decoded samples. The corresponding Python keywords are `expected_sample_rate`, `expected_channels`, `expected_bit_depth`, `expected_channel_layout` and `expected_codec` on `verify()`. Ordinary comparison permits lossless codec conversion. `--quiet` preserves verification exit codes and sends operational errors to stderr.

### Archive verification

Record the PCM digest and stream properties from a successful JSON verification, then check an archived copy:

```sh
samery-audio verify source.flac --json
samery-audio verify archived.flac --expect-pcm-sha256 "$PCM_SHA256" --json
```

The recorded digest may also be stored in a UTF-8/ASCII text file containing 64 hexadecimal characters, optionally followed by a newline:

```sh
samery-audio verify archived.flac --expect-pcm-sha256-file pcm.sha256 --expect-codec flac
```

For exact file-byte integrity, record a separate receipt using the current source:

```sh
samery-audio digest archive.flac > archive.sha256
samery-audio verify archive.flac --expect-file-sha256-file archive.sha256 --expect-pcm-sha256-file pcm.sha256 --json
```

The original-file digest covers container bytes; the PCM digest covers decoded samples. Use `digest --json` to obtain the `file_sha256` field or `digest --expect "$FILE_SHA256" --json` to check a checksum without decoding. Use `digest --expect-file archive.sha256` to read a saved hexadecimal checksum directly. Add `--quiet` to use only the exit status while operational errors remain on stderr. The `verify` command also accepts `--expect-file-size BYTES` and `--expect-file-sha256 HEX`.

### Diagnose a comparison

- Use `inspect` to identify format differences before repeating a lengthy comparison.
- Select the intended audio stream in the source application when the container holds multiple streams.
- Keep source and candidate stable while verification runs. When decoded samples differ despite matching formats, check for normalization, clipping, fades, trimming, or a lossy conversion.
- Treat a successful mismatch (exit 1) separately from an operational failure (exit 2) in batch checks.

## Python API

```python
from samery_audio import VerificationError, compare, probe, verify

try:
    info = probe("original.m4a")
    print(info.codec, info.bit_depth, info.sample_rate, info.channels)

    checked = verify("downloaded.flac")
    print(checked.audio.codec, checked.pcm_sha256)

    report = compare("original.m4a", "converted.flac", timeout=120)
    if report.equivalent:
        print("Conversion preserved the audio samples and format properties.")
    else:
        print("Differences:", report.differences)
except VerificationError as error:
    print(error.code, str(error))
```

All three functions accept a custom `ffprobe` executable path. `verify` and `compare` also accept an `ffmpeg` executable path:

```python
report = compare(
    "original.m4a",
    "converted.flac",
    ffmpeg="/path/to/ffmpeg",
    ffprobe="/path/to/ffprobe",
    timeout=600,
)
```

The CLI digest check is also available as
`verify("archived.flac", expected_pcm_sha256=recorded_digest)`.

`timeout` must be finite and positive. It applies **separately to each subprocess**, not to the entire operation. `verify` invokes one probe and one decoder; `compare` invokes two of each. Total runtime can therefore approach twice or four times this value, respectively. The API is synchronous; in an async application, run it in a worker thread rather than blocking the event loop.

`AudioInfo`, `Verification` and `Comparison` are immutable dataclasses. `Verification` contains `audio` (an `AudioInfo`) and `pcm_sha256`. `Comparison.differences` can contain `sample_rate`, `channels`, `bit_depth`, `channel_layout` and `decoded_pcm`. All hashes describe signed 32-bit little-endian decoded PCM, not the original file bytes.

A successful `verify --json` report has this structure (the digest is abbreviated below):

```json
{
  "audio": {
    "codec": "flac",
    "sample_rate": 44100,
    "channels": 2,
    "bit_depth": 24,
    "channel_layout": "stereo"
  },
  "pcm_sha256": "<64 hexadecimal characters>"
}
```

### Inspect a file checksum without FFmpeg

The Python API can verify byte integrity in a process that has no FFmpeg
installation, using only the standard library:

```python
from samery_audio import file_sha256

actual = file_sha256("archive.flac")
print(actual)
```

This function reads a regular file in chunks and raises a
`VerificationError` on access failure or if the file changes while
being hashed. Use the full audio verification API when decoded sound
properties must also be checked.

## Error handling

All expected file, subprocess and verification failures raise `VerificationError`. Use `error.code`, rather than parsing the English message. `operation` is `probe`, `decode`, or `None`; `returncode` is set when a subprocess returns a failure status.

| Code | Action |
| --- | --- |
| `file_not_found`, `not_a_file`, `file_access_error` | Check that the input is an accessible, regular local file |
| `tool_not_found`, `tool_execution_failed` | Install FFmpeg/FFprobe or correct their executable paths and permissions |
| `timeout` | Increase the per-process timeout for longer files |
| `probe_failed`, `invalid_metadata` | Check that the file contains readable audio metadata |
| `decode_failed` | Check for damaged audio or an unavailable decoder |
| `unsupported_audio`, `unknown_channel_layout` | Use a supported integer lossless format with a known layout |
| `empty_audio` | No samples were decoded; a header alone cannot pass comparison |
| `input_changed` | Stop modifying the inputs and retry |
| `invalid_timeout`, `invalid_digest` | Correct the timeout or check the FFmpeg installation |
| `invalid_expected_digest` | Supply exactly 64 hexadecimal characters from an earlier PCM report |
| `invalid_expected_channel_layout` | Supply a layout name such as `stereo` |
| `channel_layout_mismatch` | Compare the expected layout with the layout reported by `inspect` |
| `pcm_digest_mismatch` | Verify the expected digest and check whether the audio samples have changed |
| `file_digest_mismatch`, `file_size_mismatch` | Check whether the original file bytes changed |
| `invalid_expected_file_digest`, `digest_file_error` | Check the expected hexadecimal digest or its readable text receipt |

Example JSON error:

```json
{
  "error": "No audio samples were decoded. The file may contain only a header.",
  "code": "empty_audio",
  "operation": "decode",
  "returncode": null
}
```

Messages and JSON fields omit input paths, metadata and decoder stderr. Python exception chaining retains the underlying cause for local debugging; a full traceback may therefore include local details.

## Verification contract and limits

- Only the **first audio stream** participates. Artwork, text tags, additional audio streams and video are excluded.
- Supports ALAC, FLAC and signed integer PCM (`pcm_s16le/be`, `pcm_s24le/be`, `pcm_s32le/be`) with 16, 24 or 32 bits per sample. WAV and AIFF PCM are covered by integration tests. Other containers depend on FFmpeg and are not separately guaranteed.
- Requires equal bit depth, sample rate, channel count, channel layout and decoded sample hashes. Padding 16-bit audio to 24-bit is a format difference even when its normalized samples match.
- FFmpeg is explicitly instructed to output `pcm_s32le`; no resampling or downmixing is requested. Its hash muxer computes SHA-256 incrementally, so Python does not collect the decoded audio in memory.
- AAC, MP3, floating-point PCM and unsupported bit depths are rejected. Multichannel inputs require a known layout. Silence contains samples and is valid; a stream with zero decoded samples is rejected.
- Input fingerprints are checked before and after verification or comparison to catch ordinary concurrent file changes. This is not a file-locking mechanism or a guarantee against deliberate concurrent replacement.
- Only local regular files are accepted, with FFmpeg restricted to `file` and `pipe` protocols. Decoder-reported failures are rejected. A successful comparison does not prove that both inputs are complete relative to an external album or download manifest.
- A FLAC made from an earlier MP3 can still be a valid lossless encoding of that decoded MP3. This library cannot establish original provenance or recover discarded audio information.

### Budget time for each audio subprocess

The timeout applies to each FFprobe or FFmpeg subprocess. A comparison probes
and decodes both files, so the complete verification can take longer than one
timeout interval. If a calling service has a total deadline, budget for all
subprocesses there.

## Development and checks

```sh
python -m pip install ".[dev]"
ruff check .
ruff format --check .
mypy
python -m unittest discover -s tests -v
python -m build
```

Tests generate audio locally without downloads or accounts. They cover ALAC/FLAC conversion, 16/24/32-bit PCM, big-endian AIFF, six-channel layout and channel order, changed samples, metadata changes, empty and truncated inputs, a two-minute recording, Unicode paths, errors and CLI reports. These cases do not establish performance for hour-long recordings.

CI checks formatting and types, builds both a source distribution and a wheel, and runs tests against an installed wheel on macOS, Linux and Windows with Python 3.10 and 3.13. Integration tests are skipped when FFmpeg is absent locally; CI requires both executables before running tests.

## License and references

[MIT](LICENSE). See [CHANGELOG.md](CHANGELOG.md) for version history and [CONTRIBUTING.md](CONTRIBUTING.md) for contributions.

- [FFmpeg hash muxer](https://ffmpeg.org/ffmpeg-formats.html#hash)
- [Python packaging guide](https://packaging.python.org/en/latest/guides/writing-pyproject-toml/)
