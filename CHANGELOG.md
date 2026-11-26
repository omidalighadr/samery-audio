# Changelog

## Unreleased

- Verify an archived file against a previously recorded PCM SHA-256 through
  `verify(expected_pcm_sha256=...)` or the CLI's `--expect-pcm-sha256` option.
- Report malformed expected digests and sample mismatches with distinct error codes.

## 0.2.1

- Allow custom FFprobe executables in all CLI commands through `--ffprobe`.
- Allow custom FFmpeg executables in `verify` and `compare` through `--ffmpeg`.
- Support installations outside PATH and executable paths containing spaces without invoking a shell.
- Keep structured error reports and exit code 2 when a selected executable is unavailable.

## 0.2.0

- Add `verify(path)` and `samery-audio verify` to decode one supported audio stream without a reference file.
- Return immutable audio properties and the decoded PCM SHA-256 digest, with JSON output from the CLI.
- Reject empty streams and decoder-reported corruption, and check that the input stayed stable while being verified.
- Reuse the existing comparison fingerprint checks without changing comparison reports or exit codes.
- Document the difference between inspecting metadata, verifying decodability and comparing two recordings.

## 0.1.1

- Reject decoded streams with zero audio samples during comparison.
- Add structured verification error codes, operation and process return status, with actionable messages that omit paths and decoder stderr.
- Normalize inaccessible files and executable launch errors into `VerificationError`.
- Validate timeouts consistently before file access in public API functions.
- Add AIFF, multichannel, two-minute audio, truncated input, Unicode path and error regression tests.
- Include Python typing metadata, a single version source and CLI `--version`.
- Add code formatting, lint and strict type checks; test built wheels in CI.
- Clarify metadata-only inspection, verification limits, timeout semantics and troubleshooting.
- Add the MIT license.

## 0.1.0

- Initial Python API and CLI for inspecting local lossless audio and comparing decoded PCM and format properties.
