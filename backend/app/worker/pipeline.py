"""FFmpeg media pipeline: probe, HLS AAC ladder, waveform peaks, download copy, sidecar.

Every FFmpeg invocation goes through `app.worker.sandbox.run_sandboxed`; inputs and outputs are
files inside the per-job work directory.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from array import array
from dataclasses import dataclass
from pathlib import Path

from app.catalogue.evidence import CHANGES_NOTICE
from app.core.config import Settings
from app.worker.sandbox import SandboxConfig, SandboxError, parse_sandbox_prefix, run_sandboxed

HLS_SEGMENT_SECONDS = 4
DOWNLOAD_BITRATE_KBPS = 192
WAVEFORM_SAMPLE_RATE = 8000
WAVEFORM_BUCKETS = 240
METADATA_VALUE_LIMIT = 900

HLS_CONTENT_TYPE = "application/vnd.apple.mpegurl"
SEGMENT_CONTENT_TYPE = "video/mp2t"
DOWNLOAD_CONTENT_TYPE = "audio/mp4"
WAVEFORM_CONTENT_TYPE = "application/json"
SIDECAR_CONTENT_TYPE = "text/plain; charset=utf-8"

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_AUDIO_STREAM_RE = re.compile(r"Stream #\d+:\d+[^\n]*?: Audio: ([^\n]+)")
_SAMPLE_RATE_RE = re.compile(r"(\d+)\s*Hz")
_CHANNELS_RE = re.compile(r"(\d+)\s*channels")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")


class MediaProcessingError(Exception):
    """Permanent failure: the original cannot be turned into catalogue derivatives."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class Rendition:
    name: str
    bitrate_kbps: int
    bandwidth_bps: int
    playlist: str


RENDITIONS: tuple[Rendition, ...] = (
    Rendition(name="64k", bitrate_kbps=64, bandwidth_bps=64_000, playlist="64k/playlist.m3u8"),
    Rendition(name="128k", bitrate_kbps=128, bandwidth_bps=128_000, playlist="128k/playlist.m3u8"),
    Rendition(name="256k", bitrate_kbps=256, bandwidth_bps=256_000, playlist="256k/playlist.m3u8"),
)


@dataclass(frozen=True, slots=True)
class ProbeInfo:
    duration_seconds: float
    audio_codec: str
    sample_rate: int
    channels: int


@dataclass(frozen=True, slots=True)
class TrackMetadata:
    track_id: str
    title: str
    artist: str
    album: str
    creator: str
    creator_url: str | None
    licence_name: str
    licence_url: str
    attribution_text: str
    source_name: str
    source_url: str
    upstream_provider_name: str
    attribution_notice: str
    snapshot_sha256: str
    retrieved_at: str


@dataclass(frozen=True, slots=True)
class ProcessedFile:
    relpath: str
    content_type: str
    data: bytes
    sha256: str
    byte_size: int


@dataclass(frozen=True, slots=True)
class ProcessedMedia:
    probe: ProbeInfo
    duration_seconds: float
    waveform: dict[str, object]
    hls_files: list[ProcessedFile]
    waveform_file: ProcessedFile
    download_file: ProcessedFile
    sidecar_file: ProcessedFile


def parse_ffmpeg_probe(output: str) -> ProbeInfo:
    duration_match = _DURATION_RE.search(output)
    audio_match = _AUDIO_STREAM_RE.search(output)
    if duration_match is None or audio_match is None:
        raise MediaProcessingError(
            "unsupported_media", "The file could not be read as audio with an audio stream."
        )
    hours, minutes, seconds = duration_match.groups()
    duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    if duration <= 0:
        raise MediaProcessingError("unsupported_media", "The audio has zero duration.")
    stream = audio_match.group(1).strip()
    codec = stream.split(",", 1)[0].strip().split(" ", 1)[0].lower()
    sample_match = _SAMPLE_RATE_RE.search(stream)
    sample_rate = int(sample_match.group(1)) if sample_match else 44100
    channels = 2
    lowered = stream.lower()
    if "mono" in lowered:
        channels = 1
    elif "stereo" in lowered:
        channels = 2
    else:
        channels_match = _CHANNELS_RE.search(stream)
        if channels_match:
            channels = int(channels_match.group(1))
    return ProbeInfo(
        duration_seconds=duration,
        audio_codec=codec,
        sample_rate=sample_rate,
        channels=channels,
    )


async def probe_audio(config: SandboxConfig, input_path: Path) -> ProbeInfo:
    try:
        result = await run_sandboxed(
            config,
            ["-hide_banner", "-nostdin", "-i", str(input_path)],
            allow_exit_codes=(0, 1),
        )
    except SandboxError as exc:
        if exc.code == "ffmpeg_failed":
            # FFmpeg returns version-specific exit codes for unreadable files. A failed probe
            # means the original is not audio we can process, not a server-side failure.
            raise MediaProcessingError(
                "unsupported_media",
                "FFmpeg could not read the file as audio: " + exc.message,
            ) from exc
        raise
    return parse_ffmpeg_probe(f"{result.stderr}\n{result.stdout}")


def _output_relative(output_dir: Path, path: Path) -> str:
    return path.relative_to(output_dir).as_posix()


def _build_master_playlist() -> str:
    lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-INDEPENDENT-SEGMENTS"]
    for rendition in RENDITIONS:
        lines.append(f'#EXT-X-STREAM-INF:BANDWIDTH={rendition.bandwidth_bps},CODECS="mp4a.40.2"')
        lines.append(rendition.playlist)
    return "\n".join(lines) + "\n"


async def transcode_hls(
    config: SandboxConfig, input_path: Path, output_dir: Path, probe: ProbeInfo
) -> list[Path]:
    hls_root = output_dir / "hls"
    channels = "2" if probe.channels >= 2 else "1"
    sample_rate = probe.sample_rate if probe.sample_rate in (44100, 48000) else 44100
    generated: list[Path] = []
    for rendition in RENDITIONS:
        target_dir = hls_root / rendition.name
        target_dir.mkdir(parents=True, exist_ok=True)
        playlist = target_dir / "playlist.m3u8"
        args = [
            "-hide_banner",
            "-nostdin",
            "-y",
            "-i",
            str(input_path),
            "-vn",
            "-map",
            "0:a:0",
            "-c:a",
            "aac",
            "-b:a",
            f"{rendition.bitrate_kbps}k",
            "-ac",
            channels,
            "-ar",
            str(sample_rate),
            "-threads",
            "1",
            "-f",
            "hls",
            "-hls_time",
            str(HLS_SEGMENT_SECONDS),
            "-hls_playlist_type",
            "vod",
            "-hls_segment_type",
            "mpegts",
            "-hls_flags",
            "independent_segments",
            "-hls_list_size",
            "0",
            "-hls_segment_filename",
            str(target_dir / "segment_%05d.ts"),
            str(playlist),
        ]
        await run_sandboxed(config, args)
        segments = sorted(target_dir.glob("segment_*.ts"))
        if not playlist.is_file() or not segments:
            raise MediaProcessingError(
                "ffmpeg_output_missing",
                f"FFmpeg did not produce the {rendition.name} HLS rendition.",
            )
        generated.append(playlist)
        generated.extend(segments)

    master = hls_root / "master.m3u8"
    master.write_text(_build_master_playlist(), encoding="utf-8", newline="\n")
    return [master, *generated]


def compute_peaks(pcm_bytes: bytes, *, buckets: int = WAVEFORM_BUCKETS) -> list[float]:
    """Downsample signed 16-bit little-endian mono PCM into normalised per-bucket peak values."""
    samples = array("h")
    usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
    samples.frombytes(pcm_bytes[:usable])
    if sys.byteorder == "big":
        samples.byteswap()
    total = len(samples)
    if total == 0 or buckets <= 0:
        return []
    bucket_size = max(1, -(-total // buckets))
    peaks: list[float] = []
    for start in range(0, total, bucket_size):
        chunk = samples[start : start + bucket_size]
        peak = max(abs(value) for value in chunk) / 32768.0
        peaks.append(round(min(1.0, peak), 4))
    return peaks


async def generate_waveform(
    config: SandboxConfig, input_path: Path, output_dir: Path
) -> dict[str, object]:
    pcm_path = output_dir / "pcm.raw"
    args = [
        "-hide_banner",
        "-nostdin",
        "-y",
        "-i",
        str(input_path),
        "-vn",
        "-map",
        "0:a:0",
        "-ac",
        "1",
        "-ar",
        str(WAVEFORM_SAMPLE_RATE),
        "-f",
        "s16le",
        "-acodec",
        "pcm_s16le",
        str(pcm_path),
    ]
    await run_sandboxed(config, args)
    try:
        pcm = pcm_path.read_bytes()
    finally:
        pcm_path.unlink(missing_ok=True)
    peaks = compute_peaks(pcm, buckets=WAVEFORM_BUCKETS)
    if not peaks:
        raise MediaProcessingError("empty_audio", "The audio contained no samples.")
    sample_count = len(pcm) // 2
    duration = sample_count / WAVEFORM_SAMPLE_RATE
    waveform: dict[str, object] = {
        "version": 1,
        "sample_rate": WAVEFORM_SAMPLE_RATE,
        "channels": 1,
        "duration_seconds": round(duration, 3),
        "buckets": len(peaks),
        "peaks": peaks,
    }
    waveform_path = output_dir / "waveform.json"
    waveform_path.write_text(
        json.dumps(waveform, separators=(",", ":")), encoding="utf-8", newline="\n"
    )
    return waveform


def _clean_metadata(value: str, *, limit: int = METADATA_VALUE_LIMIT) -> str:
    return _CONTROL_RE.sub(" ", value).strip()[:limit]


def _download_comment(meta: TrackMetadata) -> str:
    return _clean_metadata(
        f"{meta.attribution_text} | Licence: {meta.licence_name} ({meta.licence_url}) | "
        f"{CHANGES_NOTICE} | Source: {meta.source_url}"
    )


async def generate_download(
    config: SandboxConfig, input_path: Path, output_dir: Path, meta: TrackMetadata
) -> Path:
    download_path = output_dir / "download.m4a"
    args = [
        "-hide_banner",
        "-nostdin",
        "-y",
        "-i",
        str(input_path),
        "-vn",
        "-map",
        "0:a:0",
        "-c:a",
        "aac",
        "-b:a",
        f"{DOWNLOAD_BITRATE_KBPS}k",
        "-ac",
        "2",
        "-ar",
        "44100",
        "-threads",
        "1",
        "-movflags",
        "+faststart",
        "-metadata",
        f"title={_clean_metadata(meta.title)}",
        "-metadata",
        f"artist={_clean_metadata(meta.creator)}",
        "-metadata",
        f"album={_clean_metadata(meta.album)}",
        "-metadata",
        f"copyright={_clean_metadata(f'{meta.licence_name} ({meta.licence_url})')}",
        "-metadata",
        f"comment={_download_comment(meta)}",
        "-metadata",
        f"description={_clean_metadata(meta.attribution_text)}",
        "-metadata",
        f"publisher={_clean_metadata(meta.source_name)}",
        "-f",
        "ipod",
        str(download_path),
    ]
    await run_sandboxed(config, args)
    if not download_path.is_file() or download_path.stat().st_size == 0:
        raise MediaProcessingError(
            "ffmpeg_output_missing", "FFmpeg did not produce a download copy."
        )
    return download_path


def build_attribution_sidecar(meta: TrackMetadata) -> str:
    creator = meta.creator + (f" ({meta.creator_url})" if meta.creator_url else "")
    lines = [
        "ATTRIBUTION AND LICENCE",
        "=======================",
        f"Title: {meta.title}",
        f"Creator: {creator}",
        f"Album / release: {meta.album}",
        f"Licence: {meta.licence_name}",
        f"Licence URL: {meta.licence_url}",
        f"Source: {meta.source_name} via {meta.upstream_provider_name}",
        f"Source URL: {meta.source_url}",
        f"Retrieved: {meta.retrieved_at}",
        f"Evidence snapshot SHA-256: {meta.snapshot_sha256}",
        "",
        "Attribution",
        "-----------",
        meta.attribution_text,
        "",
        "Changes",
        "-------",
        CHANGES_NOTICE,
        "",
        "Provider notice",
        "---------------",
        meta.attribution_notice,
        "",
    ]
    return "\n".join(lines)


def _file(relpath: str, content_type: str, data: bytes) -> ProcessedFile:
    return ProcessedFile(
        relpath=relpath,
        content_type=content_type,
        data=data,
        sha256=hashlib.sha256(data).hexdigest(),
        byte_size=len(data),
    )


async def process_media(
    settings: Settings, workdir: Path, input_path: Path, meta: TrackMetadata
) -> ProcessedMedia:
    """Run the full derivative pipeline for one original file inside `workdir`."""
    output_dir = workdir / "output"
    output_dir.mkdir(parents=True, exist_ok=True)
    config = SandboxConfig(
        ffmpeg_binary=settings.ffmpeg_binary,
        timeout_seconds=float(settings.ffmpeg_timeout_seconds),
        prefix=parse_sandbox_prefix(settings.ffmpeg_sandbox_prefix),
        workdir=workdir,
    )

    probe = await probe_audio(config, input_path)
    if probe.duration_seconds > settings.max_audio_duration_seconds:
        raise MediaProcessingError(
            "media_too_long",
            f"Duration {probe.duration_seconds:.1f}s exceeds the "
            f"{settings.max_audio_duration_seconds}s limit.",
        )

    hls_paths = await transcode_hls(config, input_path, output_dir, probe)
    hls_files: list[ProcessedFile] = []
    for path in hls_paths:
        relpath = _output_relative(output_dir, path)
        content_type = HLS_CONTENT_TYPE if path.suffix == ".m3u8" else SEGMENT_CONTENT_TYPE
        hls_files.append(_file(relpath, content_type, path.read_bytes()))

    waveform = await generate_waveform(config, input_path, output_dir)
    waveform_file = _file(
        "waveform.json",
        WAVEFORM_CONTENT_TYPE,
        (output_dir / "waveform.json").read_bytes(),
    )

    download_path = await generate_download(config, input_path, output_dir, meta)
    download_file = _file("download.m4a", DOWNLOAD_CONTENT_TYPE, download_path.read_bytes())

    sidecar_data = build_attribution_sidecar(meta).encode("utf-8")
    (output_dir / "ATTRIBUTION.txt").write_bytes(sidecar_data)
    sidecar_file = _file("ATTRIBUTION.txt", SIDECAR_CONTENT_TYPE, sidecar_data)

    return ProcessedMedia(
        probe=probe,
        duration_seconds=probe.duration_seconds,
        waveform=waveform,
        hls_files=hls_files,
        waveform_file=waveform_file,
        download_file=download_file,
        sidecar_file=sidecar_file,
    )
