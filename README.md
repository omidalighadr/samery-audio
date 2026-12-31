# Samery Audio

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

`inspect` does **not** decode the whole file or establish that it contains playable samples. `verify` and `compare` reject an empty decoded stream. None of these commands establishes a recording's original provenance or checks completeness against an external download manifest.

| Exit code | Meaning |
| --- | --- |
| 0 | Inspection or verification succeeded, or comparison found equivalent audio |
| 1 | Both inputs were decoded, but their samples or format properties differ |
| 2 | Verification failed, or command arguments were invalid |

Use `compare --verbose` to see both stream formats and PCM checksums in the text report.

`--json` prints successful reports and verification errors to stdout. Human-readable verification errors go to stderr. Argument-parsing errors use argparse's ordinary stderr output.

### Check format properties on one file

The current source on `main` can verify an expected sample rate, channel count
and bit depth together:

```sh
samery-audio verify export.flac --expect-sample-rate 48000 --expect-channels 2 --expect-bit-depth 24 --json
```

The CLI returns code 2 with the specific mismatch, such as
`channel_count_mismatch` or `bit_depth_mismatch`. The library exposes the same
checks through `expected_channels` and `expected_bit_depth` on `verify()`. Use
`--expect-layout stereo` to verify the channel arrangement as well. The
corresponding Python keyword is `expected_channel_layout`. Use the layout
reported by `inspect` as the expected value for an export.

### Check an export before deleting its source

Run `compare` while the source and export are both available. Keep the two
files stable while the decoder is running. Use the JSON result to record the
matching stream properties and decoded PCM digest for future reference.
A changed tag or container name can coexist with matching decoded samples.

### Inspect a candidate when you only need metadata

Use `samery-audio inspect candidate.flac --json` to check the first audio
stream's declared sample rate, channels and depth. Use `verify` to check
that it decodes completely and contains samples. Inspecting metadata can
help explain a format mismatch before repeating a lengthy comparison.

### Choose the intended stream before comparing

If a container has multiple audio streams, the first is used. Select the
intended stream in your source application and export it as a separate
lossless audio file before comparing, for example when a container has both
a main mix and a commentary track.

### Interpret a PCM digest mismatch

First check that the sample rates, channel order and bit depths agree.
If the formats agree but decoded PCM differs, check for processing such
as volume normalization, clipping, fading, trimming, or a lossy conversion
in the export workflow. The comparison reports differences in the resulting
audio and format properties.

### Use distinct exit codes in a batch check

After a comparison, exit 0 means the audio matches, exit 1 means a successful
comparison found differences, and exit 2 means verification could not complete.
Track failures separately from mismatches in a batch report. For example, a
missing decoder needs a different follow-up from a changed channel layout.

### Verify the codec in a shell script

The source on `main` supports `--expect-codec` with `verify`. The expected
name is compared with the codec reported by `inspect`, independent of case.
The equivalent Python keyword is `expected_codec`.

```sh
samery-audio verify export.flac --expect-codec flac --quiet
```

`--quiet` works with verification and comparison. It keeps their exit codes
and sends operational errors to standard error. Use `--json` when you need
the result fields.

### Save and reuse a PCM checksum

Record the `pcm_sha256` value from a successful JSON verification alongside
the file's sample rate, bit depth, and channel layout.

```sh
samery-audio verify source.flac --json
samery-audio verify archived.flac --expect-pcm-sha256 "$recorded_pcm_sha256" --json
```

Set `recorded_pcm_sha256` to the recorded 64-character value before running the
second command. The digest covers decoded samples. Add `--expect-sample-rate`
and `--expect-layout` when you also need to enforce those properties.

### Select an FFmpeg installation explicitly

Use executable paths when a shell, scheduler, or editor resolves a different
FFmpeg installation from the one you tested.

```sh
samery-audio verify export.flac --ffprobe /opt/homebrew/bin/ffprobe --ffmpeg /opt/homebrew/bin/ffmpeg
```

The example paths are from Homebrew on Apple Silicon. Use the paths on the
machine that runs the command.

### Verify an exact archived file and its audio samples

On `main`, record a PCM checksum in a text file and pass it directly when
verifying a later copy. The file should contain the 64 hexadecimal
characters of the PCM digest, optionally followed by a newline:

```sh
samery-audio verify archived.flac --expect-pcm-sha256-file pcm.sha256 --expect-codec flac
```

If the archive also records the original file size and SHA-256, check them
at the same time with `--expect-file-size BYTES` and
`--expect-file-sha256 HEX`. On `main`, `--expect-file-sha256-file PATH`
accepts a saved original-file digest containing 64 hexadecimal characters,
just like the PCM digest file. Both checks can be run together:

```sh
samery-audio verify archived.flac --expect-file-sha256-file archive.sha256 --expect-pcm-sha256-file pcm.sha256
```

The original-file digest covers container bytes and the PCM verification
covers decoded samples. A metadata edit may change the file digest while
leaving the PCM digest unchanged.

To compare recordings while requiring both files to use the same lossless
codec, use `samery-audio compare first.flac second.flac --require-same-codec --json`.
Ordinary comparison still permits lossless codec conversion.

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

### Record the original file bytes

On current source, `samery-audio digest local-file.flac` prints a
SHA-256 of the entire file without decoding it. Add `--json` for the
`file_sha256` field. This checksum changes if a tag or container
changes; a PCM checksum describes decoded audio samples instead.

To check a saved byte checksum, use
`samery-audio digest local-file.flac --expect "$FILE_SHA256" --json`.
A successful check confirms the file bytes match the expected digest.
Use `verify` to check the audio stream as well.

### Create and reuse a portable file receipt

For a local file you own, save the original-byte digest to a small
text receipt next to the file, then use that receipt to verify the archive:

```sh
samery-audio digest archive.flac > archive.sha256
samery-audio verify archive.flac --expect-file-sha256-file archive.sha256 --json
```

The verification command checks the complete original bytes and decodes
the audio. Keep the receipt with the archive so it can be checked later.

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
