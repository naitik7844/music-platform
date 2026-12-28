import sys
import time
from pathlib import Path

import pytest

from app.catalogue.evidence import CHANGES_NOTICE
from app.core.config import Settings
from app.worker.pipeline import (
    RENDITIONS,
    MediaProcessingError,
    TrackMetadata,
    _build_master_playlist,
    _clean_metadata,
    _download_comment,
    build_attribution_sidecar,
    compute_peaks,
    parse_ffmpeg_probe,
)
from app.worker.sandbox import (
    SandboxConfig,
    SandboxError,
    SandboxPolicyError,
    SandboxTimeout,
    build_child_env,
    build_sandbox_command,
    ensure_sandbox_policy,
    parse_sandbox_prefix,
    prefix_isolates_network,
    python_for_tests,
    run_sandboxed,
)

FFMPEG_STDERR_WAV = """Input #0, wav, from 'input/tone.wav':
  Duration: 00:00:04.00, bitrate: 128 kb/s
  Stream #0:0: Audio: pcm_s16le ([1][0][0][0] / 0x0001), 8000 Hz, mono, s16, 128 kb/s
At least one output file must be specified
"""

FFMPEG_STDERR_MP3 = """Input #0, mp3, from 'song.mp3':
  Metadata:
    title           : A Song
  Duration: 00:02:03.50, start: 0.025057, bitrate: 128 kb/s
  Stream #0:0: Audio: mp3, 44100 Hz, stereo, fltp, 128 kb/s
  Stream #0:1: Video: mjpeg (Baseline), yuvj420p, 640x640, 90k tbr, 90k tbn
"""

FFMPEG_STDERR_OGG = """Input #0, ogg, from 'tone.ogg':
  Duration: 00:00:30.25, start: 0.000000, bitrate: 112 kb/s
  Stream #0:0: Audio: vorbis, 48000 Hz, stereo, fltp, 112 kb/s
"""


def sandbox_config(
    tmp_path: Path, *, prefix: tuple[str, ...] = (), timeout: float = 15.0
) -> SandboxConfig:
    return SandboxConfig(
        ffmpeg_binary=python_for_tests(),
        timeout_seconds=timeout,
        prefix=prefix,
        workdir=tmp_path,
    )


# --------------------------------------------------------------------------- sandbox helpers


def test_parse_sandbox_prefix_handles_quotes_and_whitespace() -> None:
    assert parse_sandbox_prefix("") == ()
    assert parse_sandbox_prefix("   ") == ()
    assert parse_sandbox_prefix("bwrap --unshare-net --bind {workdir} {workdir} --") == (
        "bwrap",
        "--unshare-net",
        "--bind",
        "{workdir}",
        "{workdir}",
        "--",
    )
    assert parse_sandbox_prefix('tool --flag "two words"') == ("tool", "--flag", "two words")


@pytest.mark.parametrize(
    ("prefix", "expected"),
    [
        ((), False),
        (("bwrap", "--ro-bind", "/usr", "/usr"), False),
        (("bwrap", "--unshare-net", "{workdir}"), True),
        (("firejail", "--net=none", "{workdir}"), True),
    ],
)
def test_prefix_isolates_network_detection(prefix: tuple[str, ...], expected: bool) -> None:
    assert prefix_isolates_network(prefix) is expected


def test_production_requires_network_isolation_in_sandbox_prefix() -> None:
    with pytest.raises(SandboxPolicyError):
        ensure_sandbox_policy(Settings(environment="production", ffmpeg_sandbox_prefix=""))
    with pytest.raises(SandboxPolicyError):
        ensure_sandbox_policy(
            Settings(
                environment="production",
                ffmpeg_sandbox_prefix="bwrap --ro-bind /usr /usr --bind {workdir} {workdir} --",
            )
        )

    prefix = ensure_sandbox_policy(
        Settings(
            environment="production",
            ffmpeg_sandbox_prefix="bwrap --unshare-net --bind {workdir} {workdir} --",
        )
    )
    assert prefix_isolates_network(prefix)
    assert ensure_sandbox_policy(Settings(environment="development")) == ()


def test_build_command_never_uses_a_shell_and_substitutes_workdir(tmp_path: Path) -> None:
    plain = build_sandbox_command(
        SandboxConfig(ffmpeg_binary="ffmpeg", timeout_seconds=1, prefix=(), workdir=tmp_path),
        ["-i", "input; rm -rf /"],
    )
    assert plain == ["ffmpeg", "-i", "input; rm -rf /"]

    wrapped = build_sandbox_command(
        SandboxConfig(
            ffmpeg_binary="/usr/bin/ffmpeg",
            timeout_seconds=1,
            prefix=("bwrap", "--unshare-net", "--bind", "{workdir}", "{workdir}", "--"),
            workdir=tmp_path,
        ),
        ["-version"],
    )
    assert wrapped == [
        "bwrap",
        "--unshare-net",
        "--bind",
        str(tmp_path),
        str(tmp_path),
        "--",
        "/usr/bin/ffmpeg",
        "-version",
    ]


def test_prefix_without_workdir_placeholder_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(SandboxError) as excinfo:
        build_sandbox_command(
            SandboxConfig(
                ffmpeg_binary="ffmpeg",
                timeout_seconds=1,
                prefix=("bwrap", "--unshare-net", "--"),
                workdir=tmp_path,
            ),
            ["-version"],
        )
    assert excinfo.value.code == "invalid_sandbox_prefix"


def test_child_env_is_scrubbed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "AWS_SECRET_ACCESS_KEY",
        "DATABASE_URL",
        "REDIS_URL",
        "HTTPS_PROXY",
        "OPENVERSE_ACCESS_TOKEN",
        "CURATOR_API_TOKEN",
    ):
        monkeypatch.setenv(key, "must-not-leak")

    env = build_child_env(tmp_path)

    assert "AWS_SECRET_ACCESS_KEY" not in env
    assert "DATABASE_URL" not in env
    assert "REDIS_URL" not in env
    assert "HTTPS_PROXY" not in env
    assert "OPENVERSE_ACCESS_TOKEN" not in env
    assert "CURATOR_API_TOKEN" not in env
    assert env["HOME"] == str(tmp_path / "home")
    assert env["TMP"] == str(tmp_path / "tmp")
    assert env["TEMP"] == str(tmp_path / "tmp")
    assert env["TMPDIR"] == str(tmp_path / "tmp")
    assert env["LC_ALL"] == "C"
    assert "PATH" in env
    assert build_child_env(tmp_path, {"EXTRA": "1"})["EXTRA"] == "1"


# --------------------------------------------------------------------------- sandbox execution


@pytest.mark.anyio
async def test_run_sandboxed_returns_stdout_and_scrubbed_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "must-not-leak")
    script = (
        "import os, sys; print(os.environ.get('AWS_SECRET_ACCESS_KEY', '<missing>')); "
        "print(os.getcwd()); sys.stderr.write('diagnostic')"
    )
    result = await run_sandboxed(sandbox_config(tmp_path), ["-c", script])

    lines = result.stdout.splitlines()
    assert lines[0] == "<missing>"
    assert Path(lines[1]).resolve() == tmp_path.resolve()
    assert result.stderr == "diagnostic"
    assert result.returncode == 0
    assert (tmp_path / "tmp").is_dir()
    assert (tmp_path / "home").is_dir()


@pytest.mark.anyio
async def test_run_sandboxed_passes_arguments_without_shell_expansion(tmp_path: Path) -> None:
    result = await run_sandboxed(
        sandbox_config(tmp_path),
        ["-c", "import sys; print(sys.argv[1])", "hello; echo injected && whoami"],
    )
    assert result.stdout.strip() == "hello; echo injected && whoami"


@pytest.mark.anyio
async def test_run_sandboxed_nonzero_exit_raises_with_stderr_summary(tmp_path: Path) -> None:
    with pytest.raises(SandboxError) as excinfo:
        await run_sandboxed(
            sandbox_config(tmp_path),
            ["-c", "import sys; sys.stderr.write('first line\\nsecond line'); sys.exit(3)"],
        )
    assert excinfo.value.code == "ffmpeg_failed"
    assert "second line" in excinfo.value.message

    allowed = await run_sandboxed(
        sandbox_config(tmp_path),
        ["-c", "import sys; sys.stderr.write('Duration: 00:00:01.00'); sys.exit(1)"],
        allow_exit_codes=(0, 1),
    )
    assert allowed.returncode == 1
    assert "Duration" in allowed.stderr


@pytest.mark.anyio
async def test_run_sandboxed_kills_process_after_timeout(tmp_path: Path) -> None:
    started = time.monotonic()
    with pytest.raises(SandboxTimeout) as excinfo:
        await run_sandboxed(
            sandbox_config(tmp_path, timeout=0.4),
            ["-c", "import time; time.sleep(30)"],
        )
    elapsed = time.monotonic() - started

    assert excinfo.value.code == "ffmpeg_timeout"
    assert elapsed < 10
    assert "0.4" in excinfo.value.message


@pytest.mark.anyio
async def test_run_sandboxed_supports_a_sandbox_runner_prefix(tmp_path: Path) -> None:
    runner = (
        "import os, sys; print('prefix', sys.argv[1]); print('args', sys.argv[3]); "
        "print('cwd', os.getcwd()); sys.exit(0)"
    )
    config = SandboxConfig(
        ffmpeg_binary=python_for_tests(),
        timeout_seconds=15,
        prefix=(python_for_tests(), "-c", runner, "{workdir}"),
        workdir=tmp_path,
    )
    result = await run_sandboxed(
        config, ["--fake-ffmpeg-arg"], env_extra={"PYTHONIOENCODING": "utf-8"}
    )

    lines = result.stdout.splitlines()
    assert lines[0] == f"prefix {tmp_path}"
    assert lines[1] == "args --fake-ffmpeg-arg"
    assert Path(lines[2].removeprefix("cwd ")).resolve() == tmp_path.resolve()


@pytest.mark.anyio
async def test_run_sandboxed_reports_missing_ffmpeg(tmp_path: Path) -> None:
    config = SandboxConfig(
        ffmpeg_binary="ffmpeg-definitely-not-installed-xyz",
        timeout_seconds=5,
        prefix=(),
        workdir=tmp_path,
    )
    with pytest.raises(SandboxError) as excinfo:
        await run_sandboxed(config, ["-version"])
    assert excinfo.value.code == "ffmpeg_not_found"


def test_python_for_tests_is_current_interpreter() -> None:
    assert Path(python_for_tests()).exists()
    assert Path(sys.executable).exists()


# --------------------------------------------------------------------------- ffmpeg output parsing


def test_parse_ffmpeg_probe_reads_wav_mp3_and_ogg() -> None:
    wav = parse_ffmpeg_probe(FFMPEG_STDERR_WAV)
    assert wav.duration_seconds == 4.0
    assert wav.audio_codec == "pcm_s16le"
    assert wav.sample_rate == 8000
    assert wav.channels == 1

    mp3 = parse_ffmpeg_probe(FFMPEG_STDERR_MP3)
    assert mp3.duration_seconds == 123.5
    assert mp3.audio_codec == "mp3"
    assert mp3.sample_rate == 44100
    assert mp3.channels == 2

    ogg = parse_ffmpeg_probe(FFMPEG_STDERR_OGG)
    assert ogg.duration_seconds == 30.25
    assert ogg.audio_codec == "vorbis"
    assert ogg.sample_rate == 48000
    assert ogg.channels == 2


@pytest.mark.parametrize(
    "output",
    [
        "input.ogg: Invalid data found when processing input\n",
        "Input #0, wav:\n  Stream #0:0: Audio: pcm_s16le, 8000 Hz, mono\n",
        "Input #0, wav:\n  Duration: 00:00:00.00, bitrate: 128 kb/s\n"
        "  Stream #0:0: Audio: pcm_s16le, 8000 Hz, mono\n",
        "Input #0, wav:\n  Duration: 00:00:04.00\n  Stream #0:0: Video: mjpeg\n",
    ],
)
def test_parse_ffmpeg_probe_rejects_non_audio_output(output: str) -> None:
    with pytest.raises(MediaProcessingError) as excinfo:
        parse_ffmpeg_probe(output)
    assert excinfo.value.code == "unsupported_media"


def test_compute_peaks_normalises_pcm_and_handles_edge_cases() -> None:
    import struct

    pcm = struct.pack("<4h", 0, 16384, -32768, 100)
    assert compute_peaks(pcm, buckets=2) == [0.5, 1.0]
    assert compute_peaks(pcm, buckets=4) == [0.0, 0.5, 1.0, 0.0031]
    assert compute_peaks(b"", buckets=10) == []
    assert compute_peaks(pcm, buckets=0) == []
    # An odd byte at the end is ignored rather than crashing the worker.
    assert compute_peaks(pcm + b"\x01", buckets=2) == [0.5, 1.0]


def test_master_playlist_lists_every_rendition() -> None:
    playlist = _build_master_playlist()

    assert playlist.startswith("#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-INDEPENDENT-SEGMENTS\n")
    for rendition in RENDITIONS:
        assert (
            f'#EXT-X-STREAM-INF:BANDWIDTH={rendition.bandwidth_bps},CODECS="mp4a.40.2"' in playlist
        )
        assert f"\n{rendition.playlist}\n" in playlist
    assert [rendition.name for rendition in RENDITIONS] == ["64k", "128k", "256k"]


def sample_metadata() -> TrackMetadata:
    return TrackMetadata(
        track_id="00000000-0000-4000-8000-000000000001",
        title="Test Tone",
        artist="Test Composer",
        album="Test Album",
        creator="Test Composer",
        creator_url="https://commons.wikimedia.org/wiki/User:Test",
        licence_name="Creative Commons Attribution 4.0",
        licence_url="https://creativecommons.org/licenses/by/4.0/",
        attribution_text='"Test Tone" by Test Composer is licensed under CC BY 4.0.',
        source_name="Openverse",
        source_url="https://commons.wikimedia.org/wiki/File:Test_Tone.ogg",
        upstream_provider_name="Wikimedia Commons",
        attribution_notice="Made using Openverse. Not endorsed or certified by Openverse.",
        snapshot_sha256="a" * 64,
        retrieved_at="2026-12-28T12:00:00+00:00",
    )


def test_attribution_sidecar_carries_licence_attribution_and_changes() -> None:
    meta = sample_metadata()
    sidecar = build_attribution_sidecar(meta)

    for expected in (
        "Title: Test Tone",
        "Creator: Test Composer (https://commons.wikimedia.org/wiki/User:Test)",
        "Licence: Creative Commons Attribution 4.0",
        "Licence URL: https://creativecommons.org/licenses/by/4.0/",
        "Source: Openverse via Wikimedia Commons",
        "Source URL: https://commons.wikimedia.org/wiki/File:Test_Tone.ogg",
        f"Evidence snapshot SHA-256: {'a' * 64}",
        meta.attribution_text,
        CHANGES_NOTICE,
        meta.attribution_notice,
    ):
        assert expected in sidecar
    assert sidecar.endswith("\n")


def test_download_metadata_comment_embeds_attribution_licence_and_changes() -> None:
    meta = sample_metadata()
    comment = _download_comment(meta)

    assert meta.attribution_text in comment
    assert "Licence: Creative Commons Attribution 4.0" in comment
    assert "https://creativecommons.org/licenses/by/4.0/" in comment
    assert CHANGES_NOTICE in comment
    assert "Source: https://commons.wikimedia.org/wiki/File:Test_Tone.ogg" in comment


def test_clean_metadata_strips_control_characters_and_truncates() -> None:
    cleaned = _clean_metadata("Line\x00one\nLine\x1ftwo", limit=100)
    assert cleaned == "Line one Line two"
    assert len(_clean_metadata("x" * 2000)) == 900
