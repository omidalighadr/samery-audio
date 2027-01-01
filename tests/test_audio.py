"""Integration tests generate their own audio; no downloads or account required."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import math
import os
import shutil
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from samery_audio import core as pcm_verify
from samery_audio.cli import main as cli_main


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg and FFprobe required"
)
class PCMIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def wav(self, name="source.wav", *, bits=16, rate=44100, channels=2, changed=False):
        path = self.root / name
        frames = bytearray()
        for index in range(4096):
            for channel in range(channels):
                value = int(
                    math.sin(index * (0.031 + channel * 0.019)) * ((1 << (bits - 1)) - 1) * 0.7
                )
                if changed and index == 100 and channel == 0:
                    value += 1
                frames.extend(value.to_bytes(bits // 8, "little", signed=True))
        with wave.open(str(path), "wb") as output:
            output.setnchannels(channels)
            output.setsampwidth(bits // 8)
            output.setframerate(rate)
            output.writeframes(bytes(frames))
        return path

    def convert(self, source, name, *options):
        output = self.root / name
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-i",
                str(source),
                *options,
                str(output),
            ],
            check=True,
            capture_output=True,
        )
        return output

    def test_alac_to_flac_preserves_16_and_24_bit_mono_and_stereo(self):
        for bits in (16, 24):
            for rate in (44100, 48000):
                for channels in (1, 2):
                    with self.subTest(bits=bits, rate=rate, channels=channels):
                        wav = self.wav(bits=bits, rate=rate, channels=channels)
                        alac = self.convert(wav, "source.m4a", "-c:a", "alac")
                        flac = self.convert(alac, "candidate.flac", "-c:a", "flac")
                        report = pcm_verify.compare(alac, flac)
                        self.assertTrue(report.equivalent)
                        self.assertEqual(report.source.bit_depth, bits)
                        self.assertEqual(report.source_sha256, report.candidate_sha256)

    def test_verify_supported_files_without_reference(self):
        source = self.wav(bits=24)
        expected = pcm_verify.compare(source, source).source_sha256
        files = [
            source,
            self.convert(source, "verify.flac", "-c:a", "flac"),
            self.convert(source, "verify.m4a", "-c:a", "alac"),
            self.convert(source, "verify.aiff", "-c:a", "pcm_s24be"),
        ]
        for path in files:
            with self.subTest(container=path.suffix):
                report = pcm_verify.verify(path)
                self.assertEqual(report.pcm_sha256, expected)
                self.assertEqual(report.audio.bit_depth, 24)
                self.assertEqual(report.audio.sample_rate, 44100)

    def test_verify_cli_json_report(self):
        source = self.wav()
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = cli_main(["verify", str(source), "--json"])
        report = json.loads(output.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(report["audio"]["codec"], "pcm_s16le")
        self.assertEqual(report["pcm_sha256"], pcm_verify.verify(source).pcm_sha256)

    def test_verify_cli_expected_sample_rate(self):
        source = self.wav(rate=44100)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = cli_main(["verify", str(source), "--expect-sample-rate", "48000", "--json"])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(output.getvalue())["code"], "sample_rate_mismatch")
        self.assertEqual(
            pcm_verify.verify(source, expected_sample_rate=44100).audio.sample_rate, 44100
        )

    def test_verify_checks_channels_and_bit_depth_through_cli(self):
        fixture = str(self.wav(bits=16, channels=1))
        with contextlib.redirect_stdout(io.StringIO()):
            code = cli_main(
                ["verify", fixture, "--expect-channels", "1", "--expect-bit-depth", "16", "--json"]
            )
        self.assertEqual(code, 0)
        for flag, value, code in (
            ("--expect-channels", "2", "channel_count_mismatch"),
            ("--expect-bit-depth", "24", "bit_depth_mismatch"),
            ("--expect-bit-depth", "8", "invalid_expected_bit_depth"),
        ):
            with (
                self.subTest(flag=flag, value=value),
                contextlib.redirect_stdout(io.StringIO()) as output,
            ):
                status = cli_main(["verify", fixture, flag, value, "--json"])
                self.assertEqual(status, 2)
                self.assertEqual(json.loads(output.getvalue())["code"], code)

    def test_verify_can_require_the_channel_layout(self):
        fixture = str(self.wav(channels=2))
        for expected, status, code in (
            ("stereo", 0, None),
            ("mono", 2, "channel_layout_mismatch"),
            (" ", 2, "invalid_expected_channel_layout"),
        ):
            with (
                self.subTest(expected=expected),
                contextlib.redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(
                    cli_main(["verify", fixture, "--expect-layout", expected, "--json"]), status
                )
                payload = json.loads(output.getvalue())
                if code:
                    self.assertEqual(payload["code"], code)
                else:
                    self.assertEqual(payload["audio"]["channel_layout"], "stereo")

    def test_verify_can_require_the_codec(self):
        source = self.convert(self.wav(), "candidate.flac", "-c:a", "flac")
        for expected, status, code in (
            ("FLAC", 0, None),
            ("alac", 2, "codec_mismatch"),
            (" ", 2, "invalid_expected_codec"),
        ):
            with (
                self.subTest(expected=expected),
                contextlib.redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(
                    cli_main(["verify", str(source), "--expect-codec", expected, "--json"]), status
                )
                payload = json.loads(output.getvalue())
                if code:
                    self.assertEqual(payload["code"], code)
                else:
                    self.assertEqual(payload["audio"]["codec"], "flac")

    def test_quiet_compare_preserves_the_mismatch_exit_status(self):
        first = self.wav()
        changed = self.wav("changed.wav", changed=True)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = cli_main(["compare", str(first), str(changed), "--quiet"])
        self.assertEqual(code, 1)
        self.assertEqual(output.getvalue(), "")

    def test_probe_explains_a_file_without_an_audio_stream(self):
        source = self.wav()
        with patch.object(pcm_verify, "_run", return_value='{"streams": []}'):
            with self.assertRaises(pcm_verify.VerificationError) as error:
                pcm_verify.probe(source)
        self.assertEqual(error.exception.code, "invalid_metadata")
        self.assertIn("No audio stream", str(error.exception))

    def test_standalone_inspection_and_pcm_hash_reject_changed_file(self):
        source = self.wav()
        metadata = {
            "streams": [
                {
                    "codec_name": "pcm_s16le",
                    "sample_rate": "44100",
                    "channels": 2,
                    "bits_per_sample": 16,
                }
            ]
        }
        for function, output in (
            (pcm_verify.probe, json.dumps(metadata)),
            (pcm_verify.pcm_sha256, "SHA256=" + "a" * 64),
        ):
            with self.subTest(function=function.__name__):

                def change_input(*args, value=output, **kwargs):
                    source.write_bytes(source.read_bytes() + b"x")
                    return value

                with patch.object(pcm_verify, "_run", side_effect=change_input):
                    with self.assertRaises(pcm_verify.VerificationError) as error:
                        function(source)
                self.assertEqual(error.exception.code, "input_changed")

    def test_comparison_can_require_the_same_codec(self):
        original = self.wav()
        flac = self.convert(original, "candidate.flac", "-c:a", "flac")
        self.assertTrue(pcm_verify.compare(original, flac).equivalent)
        report = pcm_verify.compare(original, flac, require_same_codec=True)
        self.assertEqual(report.differences, ("codec",))
        self.assertEqual(report.source_sha256, report.candidate_sha256)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            result = cli_main(
                ["compare", str(original), str(flac), "--require-same-codec", "--json"]
            )
        self.assertEqual(result, 1)
        self.assertEqual(json.loads(out.getvalue())["differences"], ["codec"])

    def test_verify_can_require_file_size_before_decoding(self):
        source = self.wav()
        size = source.stat().st_size
        with patch.object(pcm_verify, "probe") as probe:
            with self.assertRaises(pcm_verify.VerificationError) as error:
                pcm_verify.verify(source, expected_file_size=size + 1)
            self.assertEqual(error.exception.code, "file_size_mismatch")
            probe.assert_not_called()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            result = cli_main(["verify", str(source), "--expect-file-size", str(size), "--json"])
        self.assertEqual(result, 0)
        self.assertIn("pcm_sha256", json.loads(out.getvalue()))

    def test_verify_can_require_a_file_digest_in_addition_to_pcm(self):
        source = self.wav()
        expected = hashlib.sha256(source.read_bytes()).hexdigest()
        result = pcm_verify.verify(source, expected_file_sha256=expected.upper())
        with contextlib.redirect_stdout(io.StringIO()) as out:
            status = cli_main(["verify", str(source), "--expect-file-sha256", expected, "--json"])
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(out.getvalue())["pcm_sha256"], result.pcm_sha256)
        with patch.object(pcm_verify, "probe") as probe:
            with self.assertRaises(pcm_verify.VerificationError) as error:
                pcm_verify.verify(source, expected_file_sha256="0" * 64)
            self.assertEqual(error.exception.code, "file_digest_mismatch")
            probe.assert_not_called()

    def test_verify_reads_a_recorded_pcm_digest_file(self):
        source = self.wav()
        expected = pcm_verify.verify(source).pcm_sha256
        path = self.root / "checksum.txt"
        path.write_text(expected + "\n", encoding="ascii")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = cli_main(
                ["verify", str(source), "--expect-pcm-sha256-file", str(path), "--json"]
            )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue())["pcm_sha256"], expected)
        path.write_bytes(b"\xff")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = cli_main(
                ["verify", str(source), "--expect-pcm-sha256-file", str(path), "--json"]
            )
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out.getvalue())["code"], "digest_file_error")
        self.assertNotIn(str(path), out.getvalue())

    def test_verify_reads_both_recorded_digest_files(self):
        source = self.wav()
        original = hashlib.sha256(source.read_bytes()).hexdigest()
        expected_pcm = pcm_verify.verify(source).pcm_sha256
        file_digest = self.root / "archive.sha256"
        pcm_digest = self.root / "pcm.sha256"
        file_digest.write_text(original.upper() + "\n", encoding="ascii")
        pcm_digest.write_text(expected_pcm + "\n", encoding="ascii")
        args = [
            "verify",
            str(source),
            "--expect-file-sha256-file",
            str(file_digest),
            "--expect-pcm-sha256-file",
            str(pcm_digest),
            "--json",
        ]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli_main(args), 0)
        self.assertEqual(json.loads(out.getvalue())["pcm_sha256"], expected_pcm)
        for value, expected_code in (
            ("0" * 64, "file_digest_mismatch"),
            ("wrong", "invalid_expected_file_digest"),
        ):
            file_digest.write_text(value, encoding="ascii")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli_main(args), 2)
            self.assertEqual(json.loads(out.getvalue())["code"], expected_code)
        file_digest.write_bytes(b"\xff")
        for bad_path in (file_digest, self.root / "missing.sha256", self.root):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(
                    cli_main(
                        [
                            "verify",
                            str(source),
                            "--expect-file-sha256-file",
                            str(bad_path),
                            "--json",
                        ]
                    ),
                    2,
                )
            self.assertEqual(json.loads(out.getvalue())["code"], "digest_file_error")
            self.assertNotIn(str(bad_path), out.getvalue())

    def test_file_digest_and_digest_file_options_are_mutually_exclusive(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            cli_main(
                [
                    "verify",
                    "unused.wav",
                    "--expect-file-sha256",
                    "0" * 64,
                    "--expect-file-sha256-file",
                    "unused.sha256",
                ]
            )
        self.assertEqual(error.exception.code, 2)

    def test_quiet_verify_keeps_errors_on_stderr(self):
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            code = cli_main(["verify", str(self.root / "missing.wav"), "--quiet"])
        self.assertEqual(code, 2)
        self.assertIn("file_not_found", errors.getvalue())

    def test_expected_layout_ignores_case_and_surrounding_spaces(self):
        source = self.wav()
        audio = pcm_verify.probe(source)
        result = pcm_verify.verify(
            source, expected_channel_layout=f" {audio.channel_layout.upper()} "
        )
        self.assertEqual(result.audio.channel_layout, audio.channel_layout)

    def test_verify_cli_human_report(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = cli_main(["verify", str(self.wav())])
        self.assertEqual(code, 0)
        self.assertIn("PASS:", output.getvalue())
        self.assertIn("PCM_S16LE", output.getvalue())
        self.assertIn("PCM SHA-256:", output.getvalue())
        self.assertIn("16-bit · 44100 Hz · stereo", output.getvalue())

    def test_verify_recorded_digest_accepts_lossless_copy_and_rejects_changed_samples(self):
        source = self.wav()
        expected = pcm_verify.verify(source).pcm_sha256
        flac = self.convert(source, "archived.flac", "-c:a", "flac")
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = cli_main(
                ["verify", str(flac), "--expect-pcm-sha256", expected.upper(), "--json"]
            )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["pcm_sha256"], expected)

        changed = self.wav(name="changed.wav", changed=True)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = cli_main(["verify", str(changed), "--expect-pcm-sha256", expected, "--json"])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(output.getvalue())["code"], "pcm_digest_mismatch")
        self.assertNotIn(expected, output.getvalue())

    def test_verify_cli_errors_are_structured(self):
        damaged = self.root / "damaged.wav"
        damaged.write_bytes(self.wav().read_bytes()[:-3])
        for path, expected in [
            (self.root / "missing.flac", "file_not_found"),
            (damaged, "decode_failed"),
        ]:
            with (
                self.subTest(expected=expected),
                contextlib.redirect_stdout(io.StringIO()) as output,
            ):
                code = cli_main(["verify", str(path), "--json"])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(output.getvalue())["code"], expected)
            self.assertNotIn(str(self.root), output.getvalue())

    def test_verify_rejects_input_changed_or_deleted_during_decode(self):
        for action, expected in [("modify", "input_changed"), ("delete", "file_access_error")]:
            source = self.wav()

            def change_input(*args, action=action, source=source, **kwargs):
                if action == "modify":
                    source.write_bytes(source.read_bytes() + b"changed")
                else:
                    source.unlink()
                return "1" * 64

            with (
                self.subTest(action=action),
                patch.object(pcm_verify, "pcm_sha256", side_effect=change_input),
            ):
                with self.assertRaises(pcm_verify.VerificationError) as error:
                    pcm_verify.verify(source)
            self.assertEqual(error.exception.code, expected)

    def test_verify_custom_executables_and_missing_decoder(self):
        source = self.wav()
        report = pcm_verify.verify(
            source, ffmpeg=shutil.which("ffmpeg"), ffprobe=shutil.which("ffprobe")
        )
        self.assertEqual(report.audio.channels, 2)
        with self.assertRaises(pcm_verify.VerificationError) as error:
            pcm_verify.verify(source, ffmpeg="this-decoder-does-not-exist")
        self.assertEqual(error.exception.code, "tool_not_found")
        self.assertEqual(error.exception.operation, "decode")

    def test_cli_custom_tools_work_without_path(self):
        source = self.wav()
        ffmpeg = shutil.which("ffmpeg")
        ffprobe = shutil.which("ffprobe")
        for command in ("inspect", "verify", "compare"):
            args = [command, str(source)]
            if command == "compare":
                args.append(str(source))
            args += ["--ffprobe", ffprobe, "--json"]
            if command != "inspect":
                args += ["--ffmpeg", ffmpeg]
            with (
                self.subTest(command=command),
                patch.dict(os.environ, {"PATH": ""}),
                contextlib.redirect_stdout(io.StringIO()) as output,
            ):
                code = cli_main(args)
            self.assertEqual(code, 0)
            report = json.loads(output.getvalue())
            if command == "inspect":
                self.assertEqual(report["sample_rate"], 44100)
            elif command == "verify":
                self.assertEqual(report["audio"]["sample_rate"], 44100)
            else:
                self.assertTrue(report["equivalent"])

    @unittest.skipIf(os.name == "nt", "Creating test symlinks requires Windows privileges")
    def test_cli_tool_paths_with_spaces_and_shell_punctuation(self):
        directory = self.root / "tools with spaces"
        directory.mkdir()
        # Semicolons are literal filename characters here, never shell syntax.
        ffmpeg = directory / "decode;literal"
        ffprobe = directory / "probe;literal"
        ffmpeg.symlink_to(shutil.which("ffmpeg"))
        ffprobe.symlink_to(shutil.which("ffprobe"))
        source = self.wav()
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = cli_main(
                [
                    "verify",
                    str(source),
                    "--ffmpeg",
                    str(ffmpeg),
                    "--ffprobe",
                    str(ffprobe),
                    "--json",
                ]
            )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["audio"]["channels"], 2)

    def test_cli_missing_selected_tools_report_operation_and_error_code(self):
        source = self.wav()
        missing = str(self.root / "missing tool")
        cases = [
            (["inspect", str(source), "--ffprobe", missing], "probe"),
            (["verify", str(source), "--ffprobe", missing], "probe"),
            (["verify", str(source), "--ffmpeg", missing], "decode"),
            (["compare", str(source), str(source), "--ffmpeg", missing], "decode"),
        ]
        for args, operation in cases:
            with self.subTest(args=args), contextlib.redirect_stdout(io.StringIO()) as output:
                code = cli_main([*args, "--json"])
            self.assertEqual(code, 2)
            report = json.loads(output.getvalue())
            self.assertEqual(report["code"], "tool_not_found")
            self.assertEqual(report["operation"], operation)
            self.assertNotIn(str(self.root), output.getvalue())

    def test_32_bit_pcm_is_preserved(self):
        source = self.wav(bits=32)
        candidate = self.wav("copy.wav", bits=32)
        report = pcm_verify.compare(source, candidate)
        self.assertTrue(report.equivalent)
        self.assertEqual(report.source.bit_depth, 32)

    def test_inspect_cli_json(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            result = cli_main(["inspect", str(self.wav()), "--json"])
        self.assertEqual(result, 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report["sample_rate"], 44100)
        self.assertEqual(report["channels"], 2)

    def test_one_changed_sample_is_detected(self):
        report = pcm_verify.compare(self.wav(), self.wav("changed.wav", changed=True))
        self.assertFalse(report.equivalent)
        self.assertEqual(report.differences, ("decoded_pcm",))

    def test_matching_samples_at_different_rates_are_not_equivalent(self):
        report = pcm_verify.compare(self.wav(), self.wav("rate.wav", rate=48000))
        self.assertEqual(report.source_sha256, report.candidate_sha256)
        self.assertEqual(report.differences, ("sample_rate",))

    def test_channel_count_change_is_detected(self):
        report = pcm_verify.compare(self.wav(), self.wav("mono.wav", channels=1))
        self.assertIn("channels", report.differences)

    def test_metadata_does_not_change_pcm_equivalence(self):
        source = self.convert(self.wav(), "source.flac", "-c:a", "flac")
        tagged = self.convert(
            source,
            "tagged.flac",
            "-c:a",
            "copy",
            "-metadata",
            "title=Different metadata",
        )
        self.assertTrue(pcm_verify.compare(source, tagged).equivalent)

    def test_lossy_source_is_rejected(self):
        source = self.wav()
        lossy = self.convert(source, "lossy.m4a", "-c:a", "aac")
        with self.assertRaises(pcm_verify.VerificationError):
            pcm_verify.compare(lossy, source)
        with self.assertRaises(pcm_verify.VerificationError) as error:
            pcm_verify.verify(lossy)
        self.assertEqual(error.exception.code, "unsupported_audio")

    def test_corrupt_input_is_rejected(self):
        invalid = self.root / "invalid.flac"
        invalid.write_bytes(b"not a valid audio file")
        with self.assertRaises(pcm_verify.VerificationError):
            pcm_verify.compare(self.wav(), invalid)

    def test_cli_json_and_exit_codes(self):
        source = self.wav()
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli_main(["compare", str(source), str(source), "--json"]), 0)
        self.assertTrue(json.loads(output.getvalue())["equivalent"])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(
                cli_main(
                    ["compare", str(source), str(self.wav("other.wav", changed=True)), "--json"]
                ),
                1,
            )
            self.assertEqual(
                cli_main(["compare", str(source), str(self.root / "missing.wav"), "--json"]),
                2,
            )

    def test_verbose_comparison_prints_both_digests_without_paths(self):
        source = self.wav()
        changed = self.wav("changed.wav", changed=True)
        candidate = self.convert(changed, "private candidate.flac", "-c:a", "flac")
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = cli_main(["compare", str(source), str(candidate), "--verbose"])
        report = output.getvalue()
        self.assertEqual(code, 1)
        self.assertIn("PCM_S16LE", report)
        self.assertIn("FLAC", report)
        self.assertIn("Source PCM SHA-256: " + pcm_verify.pcm_sha256(source), report)
        self.assertIn("Candidate PCM SHA-256: " + pcm_verify.pcm_sha256(candidate), report)
        self.assertNotIn(str(candidate), report)

    def test_input_changed_mid_verification_is_rejected(self):
        source = self.wav()

        def change_input(*args, **kwargs):
            source.write_bytes(source.read_bytes() + b"changed")
            return "0" * 64

        with patch.object(pcm_verify, "pcm_sha256", side_effect=change_input):
            with self.assertRaises(pcm_verify.VerificationError):
                pcm_verify.compare(source, source)

    @unittest.skipIf(os.name == "nt", "Windows reports creation time in st_ctime")
    def test_in_place_edit_remains_detectable_after_mtime_is_restored(self):
        source = self.wav()
        original = source.stat()

        def modify(*args, **kwargs):
            with source.open("r+b") as output:
                output.seek(-1, os.SEEK_END)
                previous = output.read(1)
                output.seek(-1, os.SEEK_END)
                output.write(bytes([previous[0] ^ 1]))
            os.utime(source, ns=(original.st_atime_ns, original.st_mtime_ns))
            return "0" * 64

        with patch.object(pcm_verify, "pcm_sha256", side_effect=modify):
            with self.assertRaises(pcm_verify.VerificationError) as error:
                pcm_verify.verify(source)
        self.assertEqual(error.exception.code, "input_changed")
        self.assertEqual(source.stat().st_mtime_ns, original.st_mtime_ns)

    def test_empty_wav_cannot_pass_verification(self):
        path = self.root / "empty.wav"
        with wave.open(str(path), "wb") as output:
            output.setnchannels(2)
            output.setsampwidth(2)
            output.setframerate(44100)
            output.writeframes(b"")
        with self.assertRaises(pcm_verify.VerificationError) as error:
            pcm_verify.compare(path, path)
        self.assertEqual(error.exception.code, "empty_audio")
        with self.assertRaises(pcm_verify.VerificationError) as error:
            pcm_verify.verify(path)
        self.assertEqual(error.exception.code, "empty_audio")
        # Inspection explicitly describes headers, rather than claiming full verification.
        self.assertEqual(pcm_verify.probe(path).sample_rate, 44100)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = cli_main(["compare", str(path), str(path), "--json"])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(output.getvalue())["code"], "empty_audio")

    def test_silence_with_samples_is_valid(self):
        source = self.root / "silence.wav"
        with wave.open(str(source), "wb") as output:
            output.setnchannels(2)
            output.setsampwidth(2)
            output.setframerate(44100)
            output.writeframes(b"\0" * 4096)
        candidate = self.convert(source, "silence.flac", "-c:a", "flac")
        self.assertTrue(pcm_verify.compare(source, candidate).equivalent)

    def test_only_first_audio_stream_is_compared(self):
        source = self.wav()
        other = self.wav("other.wav", changed=True)
        multiple = self.root / "multiple.mka"
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-i",
                str(source),
                "-i",
                str(other),
                "-map",
                "0:a",
                "-map",
                "1:a",
                "-c:a",
                "flac",
                str(multiple),
            ],
            check=True,
            capture_output=True,
        )
        self.assertTrue(pcm_verify.compare(source, multiple).equivalent)
        self.assertFalse(pcm_verify.compare(other, multiple).equivalent)

    def test_aiff_big_endian_preserves_samples(self):
        for bits in (16, 24, 32):
            with self.subTest(bits=bits):
                source = self.wav(bits=bits)
                aiff = self.convert(source, "candidate.aiff", "-c:a", f"pcm_s{bits}be")
                self.assertTrue(pcm_verify.compare(source, aiff).equivalent)

    def test_padding_16_to_24_bits_is_a_format_difference(self):
        source = self.wav()
        padded = self.convert(source, "padded.wav", "-c:a", "pcm_s24le")
        report = pcm_verify.compare(source, padded)
        self.assertEqual(report.source_sha256, report.candidate_sha256)
        self.assertEqual(report.differences, ("bit_depth",))

    def test_floating_point_and_8_bit_pcm_are_rejected(self):
        source = self.wav()
        for codec in ("pcm_f32le", "pcm_u8"):
            with self.subTest(codec=codec):
                unsupported = self.convert(source, "unsupported.wav", "-c:a", codec)
                with self.assertRaises(pcm_verify.VerificationError) as error:
                    pcm_verify.compare(source, unsupported)
                self.assertEqual(error.exception.code, "unsupported_audio")

    def test_six_channel_layout_and_channel_order(self):
        source = self.root / "surround.flac"
        signals = "|".join(f"0.1*sin(2*PI*{211 + channel * 97}*t)" for channel in range(6))
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"aevalsrc={signals}:s=48000:d=0.1:c=5.1",
                "-c:a",
                "flac",
                str(source),
            ],
            check=True,
            capture_output=True,
        )
        wav = self.convert(source, "surround.wav", "-c:a", "pcm_s24le")
        self.assertTrue(pcm_verify.compare(source, wav).equivalent)
        swapped = self.convert(
            source,
            "swapped.flac",
            "-af",
            "pan=5.1|c0=c1|c1=c0|c2=c2|c3=c3|c4=c4|c5=c5",
            "-c:a",
            "flac",
        )
        self.assertIn("decoded_pcm", pcm_verify.compare(source, swapped).differences)

    def test_two_minute_audio_conversion(self):
        source = self.root / "long.wav"
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=997:sample_rate=48000:duration=120",
                "-ac",
                "2",
                "-c:a",
                "pcm_s24le",
                str(source),
            ],
            check=True,
            capture_output=True,
        )
        candidate = self.convert(source, "long.flac", "-c:a", "flac")
        self.assertTrue(pcm_verify.compare(source, candidate).equivalent)

    def test_unicode_spaces_and_option_like_filename(self):
        source = self.wav("-آهنگ test.wav")
        candidate = self.convert(source, "صدای جدید.flac", "-c:a", "flac")
        self.assertTrue(pcm_verify.compare(source, candidate).equivalent)

    def test_deleted_input_raises_library_error(self):
        source = self.wav()
        candidate = self.wav("copy.wav")

        def remove_input(*args, **kwargs):
            source.unlink(missing_ok=True)
            return "1" * 64

        with patch.object(pcm_verify, "pcm_sha256", side_effect=remove_input):
            with self.assertRaises(pcm_verify.VerificationError) as error:
                pcm_verify.compare(source, candidate)
        self.assertEqual(error.exception.code, "file_access_error")

    def test_custom_executable_paths(self):
        source = self.wav()
        self.assertTrue(
            pcm_verify.compare(
                source, source, ffmpeg=shutil.which("ffmpeg"), ffprobe=shutil.which("ffprobe")
            ).equivalent
        )

    def test_truncated_pcm_is_rejected(self):
        source = self.wav()
        truncated = self.root / "truncated.wav"
        truncated.write_bytes(source.read_bytes()[:-3])
        with self.assertRaises(pcm_verify.VerificationError) as error:
            pcm_verify.compare(source, truncated)
        self.assertEqual(error.exception.code, "decode_failed")
        with self.assertRaises(pcm_verify.VerificationError) as error:
            pcm_verify.verify(truncated)
        self.assertEqual(error.exception.code, "decode_failed")

    def test_cli_human_error_does_not_include_private_path(self):
        with contextlib.redirect_stderr(io.StringIO()) as output:
            code = cli_main(["inspect", str(self.root / "private-name.wav")])
        self.assertEqual(code, 2)
        self.assertIn("file_not_found", output.getvalue())
        self.assertNotIn("private-name", output.getvalue())


class ProcessErrorTests(unittest.TestCase):
    def test_invalid_timeouts_do_not_launch_a_subprocess(self):
        for value in (0, -1, float("nan"), float("inf"), True, "30", 10**400):
            with self.subTest(timeout=value), patch("subprocess.run") as run:
                with self.assertRaises(pcm_verify.VerificationError):
                    pcm_verify._run(["ffmpeg"], value)
                run.assert_not_called()

    def test_probe_timeout_reports_the_operation_without_tool_arguments(self):
        error = subprocess.TimeoutExpired(["ffprobe", "private-path.wav"], 1)
        with patch("subprocess.run", side_effect=error):
            with self.assertRaises(pcm_verify.VerificationError) as failure:
                pcm_verify._run(["ffprobe"], 1, operation="probe")
        self.assertEqual(failure.exception.operation, "probe")
        self.assertNotIn("private-path.wav", str(failure.exception))

    def test_probe_and_decoder_do_not_inherit_the_callers_input(self):
        for operation in ("probe", "decode"):
            with (
                self.subTest(operation=operation),
                patch(
                    "subprocess.run", return_value=subprocess.CompletedProcess([], 0, "ok", "")
                ) as run,
            ):
                self.assertEqual(pcm_verify._run(["binary"], 1, operation=operation), "ok")
                self.assertEqual(run.call_args.kwargs["stdin"], subprocess.DEVNULL)

    def test_missing_binary_is_clear(self):
        with self.assertRaises(pcm_verify.VerificationError):
            pcm_verify._run(["this-executable-does-not-exist"], 1)

    def test_timeout_is_clear(self):
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("ffmpeg", 1)):
            with self.assertRaises(pcm_verify.VerificationError):
                pcm_verify._run(["ffmpeg"], 1)

    def test_decoder_error_does_not_expose_stderr(self):
        with patch(
            "subprocess.run",
            return_value=subprocess.CompletedProcess([], 1, "", "private filename"),
        ):
            with self.assertRaises(pcm_verify.VerificationError) as error:
                pcm_verify._run(["ffmpeg"], 1)
        self.assertNotIn("private filename", str(error.exception))

    def test_probe_and_decode_errors_are_distinct(self):
        for operation in ("probe", "decode"):
            with (
                self.subTest(operation=operation),
                patch(
                    "subprocess.run", return_value=subprocess.CompletedProcess([], 7, "", "private")
                ),
            ):
                with self.assertRaises(pcm_verify.VerificationError) as error:
                    pcm_verify._run(["binary"], 1, operation=operation)
                self.assertEqual(error.exception.code, f"{operation}_failed")
                self.assertEqual(error.exception.operation, operation)
                self.assertEqual(error.exception.returncode, 7)
                self.assertNotIn("private", str(error.exception))

    def test_execution_permission_error_is_normalized(self):
        with patch("subprocess.run", side_effect=PermissionError("private executable")):
            with self.assertRaises(pcm_verify.VerificationError) as error:
                pcm_verify._run(["binary"], 1)
        self.assertEqual(error.exception.code, "tool_execution_failed")

    def test_invalid_executable_name_is_reported_as_a_tool_error(self):
        with self.assertRaises(pcm_verify.VerificationError) as error:
            pcm_verify._run(["invalid" + chr(0) + "tool"], 1)
        self.assertEqual(error.exception.code, "tool_execution_failed")
        self.assertEqual(error.exception.operation, "decode")

    def test_invalid_metadata_is_normalized(self):
        invalid = [
            "bad json",
            "{}",
            '{"streams": []}',
            '{"streams": [null]}',
            '{"streams": [{"codec_name": []}]}',
            '{"streams": [{"codec_name": "", "sample_rate": 48000, "channels": 2}]}',
        ]
        with tempfile.NamedTemporaryFile() as source:
            for raw in invalid:
                with self.subTest(raw=raw), patch.object(pcm_verify, "_run", return_value=raw):
                    with self.assertRaises(pcm_verify.VerificationError) as error:
                        pcm_verify.probe(source.name)
                    self.assertEqual(error.exception.code, "invalid_metadata")

    def test_probe_rejects_nonintegral_metadata_without_truncating_values(self):
        stream = {
            "codec_name": "flac",
            "sample_rate": "48000",
            "channels": 2,
            "bits_per_raw_sample": "24",
        }
        with tempfile.NamedTemporaryFile() as source:
            for key, value in (
                ("channels", True),
                ("channels", 2.5),
                ("sample_rate", float("inf")),
            ):
                raw = json.dumps({"streams": [{**stream, key: value}]})
                with (
                    self.subTest(key=key, value=value),
                    patch.object(pcm_verify, "_run", return_value=raw),
                ):
                    with self.assertRaises(pcm_verify.VerificationError) as error:
                        pcm_verify.probe(source.name)
                    self.assertEqual(error.exception.code, "invalid_metadata")

    def test_probe_uses_declared_bits_when_raw_sample_depth_is_unavailable(self):
        stream = {
            "codec_name": "pcm_s24le",
            "sample_rate": "48000",
            "channels": 2,
            "bits_per_sample": 24,
        }
        with tempfile.NamedTemporaryFile() as source:
            for raw_bits, expected in ((None, 24), ("N/A", 24), ("0", 24), ("16", 16)):
                with self.subTest(raw_bits=raw_bits):
                    metadata = {"streams": [dict(stream, bits_per_raw_sample=raw_bits)]}
                    with patch.object(pcm_verify, "_run", return_value=json.dumps(metadata)):
                        self.assertEqual(pcm_verify.probe(source.name).bit_depth, expected)

    def test_probe_treats_unknown_stereo_layout_as_stereo(self):
        metadata = {
            "streams": [
                {
                    "codec_name": "flac",
                    "sample_rate": "48000",
                    "channels": 2,
                    "bits_per_raw_sample": "24",
                    "channel_layout": "unknown",
                }
            ]
        }
        with (
            tempfile.NamedTemporaryFile() as source,
            patch.object(pcm_verify, "_run", return_value=json.dumps(metadata)),
        ):
            self.assertEqual(pcm_verify.probe(source.name).channel_layout, "stereo")

    def test_probe_normalizes_padded_and_case_varied_channel_layouts(self):
        stream = {
            "codec_name": "flac",
            "sample_rate": "48000",
            "channels": 2,
            "bits_per_raw_sample": "24",
        }
        with tempfile.NamedTemporaryFile() as source:
            for label in (" Stereo ", " UNKNOWN ", " "):
                raw = json.dumps({"streams": [dict(stream, channel_layout=label)]})
                with self.subTest(label=label), patch.object(pcm_verify, "_run", return_value=raw):
                    self.assertEqual(pcm_verify.probe(source.name).channel_layout, "stereo")

    def test_multichannel_without_layout_is_rejected(self):
        metadata = {
            "streams": [
                {
                    "codec_name": "flac",
                    "sample_rate": "48000",
                    "channels": 6,
                    "bits_per_raw_sample": "24",
                }
            ]
        }
        with (
            tempfile.NamedTemporaryFile() as source,
            patch.object(pcm_verify, "_run", return_value=json.dumps(metadata)),
        ):
            with self.assertRaises(pcm_verify.VerificationError) as error:
                pcm_verify.probe(source.name)
        self.assertEqual(error.exception.code, "unknown_channel_layout")

    def test_missing_file_and_directory_have_distinct_codes(self):
        with tempfile.TemporaryDirectory() as directory:
            for path, code in [
                (Path(directory) / "missing", "file_not_found"),
                (Path(directory), "not_a_file"),
            ]:
                with self.subTest(code=code):
                    with self.assertRaises(pcm_verify.VerificationError) as error:
                        pcm_verify.probe(path)
                    self.assertEqual(error.exception.code, code)

    def test_file_permission_error_is_normalized(self):
        with patch.object(Path, "stat", side_effect=PermissionError("private input")):
            with self.assertRaises(pcm_verify.VerificationError) as error:
                pcm_verify.probe("input.wav")
        self.assertEqual(error.exception.code, "file_access_error")
        self.assertNotIn("private input", str(error.exception))

    def test_pcm_hash_rejects_timeout_before_file_access(self):
        with self.assertRaises(pcm_verify.VerificationError) as error:
            pcm_verify.pcm_sha256("absent.wav", timeout=0)
        self.assertEqual(error.exception.code, "invalid_timeout")

    def test_invalid_timeout_precedes_file_access(self):
        for function, args in [
            (pcm_verify.probe, ("missing.wav",)),
            (pcm_verify.verify, ("missing.wav",)),
            (pcm_verify.compare, ("missing.wav", "missing.wav")),
        ]:
            for timeout in (0, -1, float("nan"), float("inf")):
                with self.subTest(function=function.__name__, timeout=timeout):
                    with self.assertRaises(pcm_verify.VerificationError) as error:
                        function(*args, timeout=timeout)
                    self.assertEqual(error.exception.code, "invalid_timeout")

    def test_expected_channels_rejects_invalid_values_before_file_access(self):
        with self.assertRaises(pcm_verify.VerificationError) as error:
            pcm_verify.verify("absent.wav", expected_channels=0)
        self.assertEqual(error.exception.code, "invalid_expected_channels")

    def test_invalid_expected_pcm_digest_is_rejected_before_file_access(self):
        for digest in ("", "bad", "g" * 64, "a" * 65):
            with self.subTest(digest=digest), patch.object(pcm_verify, "_local_file") as local_file:
                with self.assertRaises(pcm_verify.VerificationError) as error:
                    pcm_verify.verify("missing.wav", expected_pcm_sha256=digest)
                self.assertEqual(error.exception.code, "invalid_expected_digest")
                local_file.assert_not_called()

    def test_version_command(self):
        from samery_audio import __version__

        with contextlib.redirect_stdout(io.StringIO()) as output:
            with self.assertRaises(SystemExit) as error:
                cli_main(["--version"])
        self.assertEqual(error.exception.code, 0)
        self.assertEqual(output.getvalue().strip(), f"samery-audio {__version__}")

    def test_platform_timeout_overflow_is_normalized(self):
        with patch("subprocess.run", side_effect=OverflowError("platform limit")):
            with self.assertRaises(pcm_verify.VerificationError) as error:
                pcm_verify._run(["ffprobe"], 1e100, operation="probe")
        self.assertEqual(error.exception.code, "invalid_timeout")
        self.assertEqual(error.exception.operation, "probe")

    def test_human_report_supports_an_ascii_output_stream(self):
        raw = io.BytesIO()
        output = io.TextIOWrapper(raw, encoding="ascii", write_through=True)
        info = pcm_verify.AudioInfo("flac", 44100, 2, 16, "stereo")
        with patch("samery_audio.cli.probe", return_value=info), contextlib.redirect_stdout(output):
            self.assertEqual(cli_main(["inspect", "fixture.flac"]), 0)
        self.assertIn(b"FLAC | 16-bit | 44100 Hz", raw.getvalue())

    def test_file_sha256_hashes_original_bytes_without_a_decoder(self):
        from samery_audio import file_sha256

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "fixture.bin"
            source.write_bytes(b"\x00" + bytes(range(256)))
            expected = hashlib.sha256(source.read_bytes()).hexdigest()
            with patch.object(pcm_verify, "_run") as run:
                self.assertEqual(file_sha256(source), expected)
                run.assert_not_called()
            with self.assertRaises(pcm_verify.VerificationError) as error:
                file_sha256(Path(directory))
            self.assertEqual(error.exception.code, "not_a_file")

    def test_file_digest_validates_the_opened_file_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "expected.bin"
            alternate = Path(directory) / "alternate.bin"
            source.write_bytes(b"first")
            alternate.write_bytes(b"other")
            with alternate.open("rb") as replacement:
                with patch("builtins.open", return_value=replacement):
                    with self.assertRaises(pcm_verify.VerificationError) as error:
                        pcm_verify.file_sha256(source)
            self.assertEqual(error.exception.code, "input_changed")

    @unittest.skipUnless(
        hasattr(os, "mkfifo") and hasattr(os, "O_NONBLOCK"), "POSIX FIFOs required"
    )
    def test_file_digest_rejects_fifo_substituted_at_open(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "fixture.bin"
            source.write_bytes(b"fixture")
            original_open = os.open

            def replace_with_fifo(path, flags):
                self.assertTrue(flags & os.O_NONBLOCK)
                source.unlink()
                os.mkfifo(source)
                return original_open(path, flags)

            with patch.object(pcm_verify.os, "open", side_effect=replace_with_fifo):
                with self.assertRaises(pcm_verify.VerificationError) as error:
                    pcm_verify.file_sha256(source)
            self.assertEqual(error.exception.code, "input_changed")

    def test_file_digest_allows_platform_specific_ctime_representation(self):
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "fixture.bin"
            source.write_bytes(b"fixture")
            initial = source.stat()
            handle_info = SimpleNamespace(
                st_mode=initial.st_mode,
                st_dev=initial.st_dev,
                st_ino=initial.st_ino,
                st_size=initial.st_size,
                st_mtime_ns=initial.st_mtime_ns,
                st_ctime_ns=initial.st_ctime_ns + 100,
            )
            # Path and handle may represent ctime differently while each
            # stays stable during the operation.
            with patch.object(pcm_verify.os, "fstat", return_value=handle_info):
                self.assertEqual(
                    pcm_verify.file_sha256(source), hashlib.sha256(b"fixture").hexdigest()
                )

    def test_digest_cli_returns_an_unambiguous_original_file_checksum(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "fixture.bin"
            source.write_bytes(b"example")
            expected = hashlib.sha256(b"example").hexdigest()
            for flags in ([], ["--json"]):
                with self.subTest(flags=flags), contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(cli_main(["digest", str(source), *flags]), 0)
                self.assertEqual(
                    json.loads(out.getvalue()) if flags else out.getvalue().strip(),
                    {"file_sha256": expected} if flags else expected,
                )

    def test_digest_cli_can_check_an_expected_original_checksum(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "fixture.bin"
            source.write_bytes(b"example")
            expected = hashlib.sha256(b"example").hexdigest()
            for value, code in (
                (expected.upper(), None),
                ("0" * 64, "file_digest_mismatch"),
                ("invalid", "invalid_expected_file_digest"),
            ):
                with self.subTest(value=value), contextlib.redirect_stdout(io.StringIO()) as out:
                    status = cli_main(["digest", str(source), "--expect", value, "--json"])
                report = json.loads(out.getvalue())
                self.assertEqual(status, 2 if code else 0)
                self.assertEqual(report.get("code"), code)

    def test_digest_cli_reads_a_recorded_checksum_without_decoder(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "fixture.bin"
            source.write_bytes(b"example")
            receipt = Path(directory) / "checksum.txt"
            receipt.write_text(hashlib.sha256(b"example").hexdigest() + "\n", encoding="ascii")
            with patch.object(pcm_verify, "_run") as run, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(
                    cli_main(["digest", str(source), "--expect-file", str(receipt)]), 0
                )
                run.assert_not_called()
            receipt.write_text("0" * 64, encoding="ascii")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(
                    cli_main(["digest", str(source), "--expect-file", str(receipt), "--json"]), 2
                )
            self.assertEqual(json.loads(out.getvalue())["code"], "file_digest_mismatch")

    def test_quiet_digest_preserves_validation_status_without_printing(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "fixture.bin"
            source.write_bytes(b"example")
            for expected, code in ((hashlib.sha256(b"example").hexdigest(), 0), ("0" * 64, 2)):
                with (
                    self.subTest(expected=expected),
                    contextlib.redirect_stdout(io.StringIO()) as out,
                    contextlib.redirect_stderr(io.StringIO()) as errors,
                ):
                    self.assertEqual(
                        cli_main(["digest", str(source), "--quiet", "--expect", expected]), code
                    )
                    self.assertEqual(out.getvalue(), "")
                    self.assertEqual(bool(errors.getvalue()), code != 0)

    @unittest.skipUnless(
        hasattr(os, "mkfifo") and hasattr(os, "O_NONBLOCK"), "POSIX FIFOs required"
    )
    def test_digest_receipt_rejects_fifo_substituted_during_open(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "fixture.bin"
            source.write_bytes(b"example")
            receipt = Path(directory) / "receipt.txt"
            receipt.write_text("0" * 64, encoding="ascii")
            original_open = os.open

            def substitute(path, flags):
                self.assertTrue(flags & os.O_NONBLOCK)
                receipt.unlink()
                os.mkfifo(receipt)
                return original_open(path, flags)

            with (
                patch.object(pcm_verify.os, "open", side_effect=substitute),
                contextlib.redirect_stdout(io.StringIO()) as out,
            ):
                self.assertEqual(
                    cli_main(["digest", str(source), "--expect-file", str(receipt), "--json"]), 2
                )
            self.assertEqual(json.loads(out.getvalue())["code"], "digest_file_error")


if __name__ == "__main__":
    unittest.main()
