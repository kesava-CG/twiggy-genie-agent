"""Server-side voice upload checks. Duration is measured from the audio bytes."""

from __future__ import annotations

import struct
from dataclasses import dataclass

_WAV_TYPES = frozenset({"audio/wav", "audio/x-wav", "audio/wave", "audio/vnd.wave"})
_WEBM_TYPES = frozenset({"audio/webm", "video/webm"})
_OGG_TYPES = frozenset({"audio/ogg", "audio/opus", "application/ogg"})
_MP3_TYPES = frozenset({"audio/mpeg", "audio/mp3", "audio/mpeg3", "audio/x-mpeg-3", "audio/x-mp3"})
_FLAC_TYPES = frozenset({"audio/flac", "audio/x-flac"})
_MP4_TYPES = frozenset({"audio/mp4", "audio/x-m4a", "audio/m4a", "audio/aac", "audio/x-aac"})
_GENERIC_TYPES = frozenset({"", "application/octet-stream"})
_EXTENSIONS = {
    ".wav": "wav",
    ".webm": "webm",
    ".ogg": "ogg",
    ".opus": "ogg",
    ".mp3": "mp3",
    ".flac": "flac",
    ".mp4": "mp4",
    ".m4a": "mp4",
    ".aac": "mp4",
}
_MIME_FORMATS = {
    **{item: "wav" for item in _WAV_TYPES},
    **{item: "webm" for item in _WEBM_TYPES},
    **{item: "ogg" for item in _OGG_TYPES},
    **{item: "mp3" for item in _MP3_TYPES},
    **{item: "flac" for item in _FLAC_TYPES},
    **{item: "mp4" for item in _MP4_TYPES},
}
_CONTENT_TYPES = {
    "wav": "audio/wav",
    "webm": "audio/webm",
    "ogg": "audio/ogg",
    "mp3": "audio/mpeg",
    "flac": "audio/flac",
    "mp4": "audio/mp4",
}


class AudioValidationError(ValueError):
    """The uploaded recording cannot be accepted."""


@dataclass(frozen=True)
class InspectedAudio:
    """Validated in-memory recording. The bytes are not written to disk."""

    data: bytes
    audio_format: str
    content_type: str
    filename: str
    duration_seconds: float


def inspect_audio(
    data: bytes,
    *,
    content_type: str | None,
    filename: str | None,
    max_audio_bytes: int,
    max_seconds: int,
) -> InspectedAudio:
    """Reject empty, oversized, unsupported, or overlong recordings."""
    if not data:
        raise AudioValidationError("Voice audio is empty")
    if len(data) > max_audio_bytes:
        raise AudioValidationError("Voice audio is too large")
    audio_format = _detect_format(data, content_type, filename)
    duration = audio_duration_seconds(data, audio_format)
    if duration <= 0:
        raise AudioValidationError("Voice audio duration could not be verified")
    if duration > max_seconds:
        raise AudioValidationError("Voice audio is too long")
    safe_name = (filename or f"clip.{audio_format}").strip() or f"clip.{audio_format}"
    return InspectedAudio(
        data=data,
        audio_format=audio_format,
        content_type=_CONTENT_TYPES[audio_format],
        filename=safe_name,
        duration_seconds=duration,
    )


def audio_duration_seconds(data: bytes, audio_format: str) -> float:
    """Return a server-measured duration, or raise when it cannot be verified."""
    parsers = {
        "wav": _wav_duration,
        "webm": _webm_duration,
        "ogg": _ogg_duration,
        "mp3": _mp3_duration,
        "flac": _flac_duration,
        "mp4": _mp4_duration,
    }
    parser = parsers.get(audio_format)
    if parser is None:
        raise AudioValidationError("Voice audio format is not supported")
    try:
        duration = parser(data)
    except AudioValidationError:
        raise
    except (struct.error, ValueError, IndexError, KeyError):
        raise AudioValidationError("Voice audio duration could not be verified") from None
    if duration is None or duration <= 0:
        raise AudioValidationError("Voice audio duration could not be verified")
    return duration


def _detect_format(data: bytes, content_type: str | None, filename: str | None) -> str:
    declared = _MIME_FORMATS.get(_normalized_type(content_type))
    sniffed = _sniff_format(data)
    extension = _extension_format(filename)
    if sniffed is None:
        raise AudioValidationError("Voice audio format is not supported")
    if declared is not None and declared != sniffed:
        raise AudioValidationError("Voice audio format is not supported")
    if declared is None and _normalized_type(content_type) not in _GENERIC_TYPES:
        raise AudioValidationError("Voice audio format is not supported")
    if extension is not None and extension != sniffed:
        raise AudioValidationError("Voice audio format is not supported")
    return sniffed


def _normalized_type(content_type: str | None) -> str:
    if not isinstance(content_type, str):
        return ""
    return content_type.split(";", 1)[0].strip().lower()


def _extension_format(filename: str | None) -> str | None:
    if not isinstance(filename, str) or "." not in filename:
        return None
    suffix = "." + filename.rsplit(".", 1)[-1].strip().lower()
    return _EXTENSIONS.get(suffix)


def _sniff_format(data: bytes) -> str | None:
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        return "wav"
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm"
    if data.startswith(b"OggS"):
        return "ogg"
    if data.startswith(b"fLaC"):
        return "flac"
    if data.startswith(b"ID3") or _looks_like_mp3_frame(data):
        return "mp3"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        return "mp4"
    return None


def _looks_like_mp3_frame(data: bytes) -> bool:
    return len(data) >= 2 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0


def _wav_duration(data: bytes) -> float:
    if len(data) < 44 or data[8:12] != b"WAVE":
        raise AudioValidationError("Voice audio duration could not be verified")
    offset = 12
    byte_rate = None
    data_size = None
    while offset + 8 <= len(data):
        chunk_id = data[offset : offset + 4]
        chunk_size = struct.unpack_from("<I", data, offset + 4)[0]
        start = offset + 8
        end = start + chunk_size
        if end > len(data):
            raise AudioValidationError("Voice audio duration could not be verified")
        if chunk_id == b"fmt " and chunk_size >= 16:
            byte_rate = struct.unpack_from("<I", data, start + 8)[0]
        elif chunk_id == b"data":
            data_size = chunk_size
            break
        offset = end + (chunk_size % 2)
    if not byte_rate or data_size is None:
        raise AudioValidationError("Voice audio duration could not be verified")
    return data_size / byte_rate


def _webm_duration(data: bytes) -> float:
    elements = list(_ebml_elements(data, 0, len(data)))
    segment = next((item for item in elements if item[0] == 0x18538067), None)
    if segment is None:
        raise AudioValidationError("Voice audio duration could not be verified")
    _sid, start, end = segment
    timecode_scale = 1_000_000
    duration_units = None
    last_timecode = None
    for element_id, child_start, child_end in _ebml_elements(data, start, end):
        if element_id == 0x1549A966:
            for info_id, info_start, info_end in _ebml_elements(data, child_start, child_end):
                payload = data[info_start:info_end]
                if info_id == 0x2AD7B1 and payload:
                    timecode_scale = int.from_bytes(payload, "big")
                elif info_id == 0x4489 and len(payload) in {4, 8}:
                    duration_units = struct.unpack(">f" if len(payload) == 4 else ">d", payload)[0]
        elif element_id == 0x1F43B675:
            cluster_time = _cluster_end_timecode(data, child_start, child_end)
            if cluster_time is not None:
                last_timecode = cluster_time if last_timecode is None else max(last_timecode, cluster_time)
    if duration_units is not None:
        return float(duration_units) * timecode_scale / 1_000_000_000
    if last_timecode is not None:
        return float(last_timecode) * timecode_scale / 1_000_000_000
    raise AudioValidationError("Voice audio duration could not be verified")


def _cluster_end_timecode(data: bytes, start: int, end: int) -> int | None:
    cluster_time = 0
    last = None
    for element_id, child_start, child_end in _ebml_elements(data, start, end):
        payload = data[child_start:child_end]
        if element_id == 0xE7 and payload:
            cluster_time = int.from_bytes(payload, "big")
            last = cluster_time
        elif element_id == 0xA3 and len(payload) >= 4:
            relative = struct.unpack_from(">h", payload, 1)[0]
            last = cluster_time + relative
    return last


def _ebml_elements(data: bytes, start: int, end: int):
    offset = start
    while offset < end:
        element_id, id_size = _ebml_id(data, offset)
        size, size_len, unknown = _ebml_size(data, offset + id_size)
        header = id_size + size_len
        payload_start = offset + header
        if unknown:
            payload_end = end
        else:
            payload_end = payload_start + size
        if payload_end > end or payload_start > end:
            raise AudioValidationError("Voice audio duration could not be verified")
        yield element_id, payload_start, payload_end
        if unknown:
            break
        offset = payload_end


def _ebml_id(data: bytes, offset: int) -> tuple[int, int]:
    if offset >= len(data):
        raise AudioValidationError("Voice audio duration could not be verified")
    first = data[offset]
    length = 1
    mask = 0x80
    while length <= 4 and first & mask == 0:
        length += 1
        mask >>= 1
    if length > 4 or offset + length > len(data):
        raise AudioValidationError("Voice audio duration could not be verified")
    return int.from_bytes(data[offset : offset + length], "big"), length


def _ebml_size(data: bytes, offset: int) -> tuple[int, int, bool]:
    if offset >= len(data):
        raise AudioValidationError("Voice audio duration could not be verified")
    first = data[offset]
    length = 1
    mask = 0x80
    while length <= 8 and first & mask == 0:
        length += 1
        mask >>= 1
    if length > 8 or offset + length > len(data):
        raise AudioValidationError("Voice audio duration could not be verified")
    value = first & (mask - 1)
    for index in range(1, length):
        value = (value << 8) | data[offset + index]
    unknown = value == (1 << (7 * length)) - 1
    return value, length, unknown


def _ogg_duration(data: bytes) -> float:
    offset = 0
    granule = None
    sample_rate = None
    while offset + 27 <= len(data):
        if data[offset : offset + 4] != b"OggS":
            raise AudioValidationError("Voice audio duration could not be verified")
        page_granule = struct.unpack_from("<Q", data, offset + 6)[0]
        segments = data[offset + 26]
        table_end = offset + 27 + segments
        if table_end > len(data):
            raise AudioValidationError("Voice audio duration could not be verified")
        body_size = sum(data[offset + 27 : table_end])
        body_start = table_end
        body_end = body_start + body_size
        if body_end > len(data):
            raise AudioValidationError("Voice audio duration could not be verified")
        body = data[body_start:body_end]
        if sample_rate is None:
            if body.startswith(b"OpusHead") and len(body) >= 12:
                sample_rate = 48000
            elif body.startswith(b"\x01vorbis") and len(body) >= 16:
                sample_rate = struct.unpack_from("<I", body, 12)[0]
        if page_granule != 0xFFFFFFFFFFFFFFFF:
            granule = page_granule
        offset = body_end
    if granule is None or not sample_rate:
        raise AudioValidationError("Voice audio duration could not be verified")
    return granule / sample_rate


def _flac_duration(data: bytes) -> float:
    if len(data) < 42 or not data.startswith(b"fLaC"):
        raise AudioValidationError("Voice audio duration could not be verified")
    header = data[4]
    block_size = int.from_bytes(data[5:8], "big")
    if header & 0x7F != 0 or block_size < 34 or 8 + block_size > len(data):
        raise AudioValidationError("Voice audio duration could not be verified")
    packed = int.from_bytes(data[18:26], "big")
    sample_rate = packed >> 44
    total_samples = packed & ((1 << 36) - 1)
    if sample_rate <= 0 or total_samples <= 0:
        raise AudioValidationError("Voice audio duration could not be verified")
    return total_samples / sample_rate


def _mp3_duration(data: bytes) -> float:
    offset = 0
    if data.startswith(b"ID3") and len(data) >= 10:
        size = (
            ((data[6] & 0x7F) << 21)
            | ((data[7] & 0x7F) << 14)
            | ((data[8] & 0x7F) << 7)
            | (data[9] & 0x7F)
        )
        offset = 10 + size
    duration = 0.0
    frames = 0
    while offset + 4 <= len(data):
        header = struct.unpack_from(">I", data, offset)[0]
        parsed = _mp3_frame(header)
        if parsed is None:
            if frames:
                break
            offset += 1
            continue
        frame_length, frame_duration = parsed
        if frame_length <= 0 or offset + frame_length > len(data):
            break
        duration += frame_duration
        frames += 1
        offset += frame_length
    if frames == 0:
        raise AudioValidationError("Voice audio duration could not be verified")
    return duration


def _mp3_frame(header: int) -> tuple[int, float] | None:
    if (header >> 21) & 0x7FF != 0x7FF:
        return None
    version_id = (header >> 19) & 0x3
    layer_id = (header >> 17) & 0x3
    bitrate_id = (header >> 12) & 0xF
    sample_id = (header >> 10) & 0x3
    padding = (header >> 9) & 0x1
    if version_id == 1 or layer_id != 1 or bitrate_id in {0, 15} or sample_id == 3:
        return None
    mpeg1 = version_id == 3
    bitrates = (
        [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320]
        if mpeg1
        else [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160]
    )
    rates = {
        3: [44100, 48000, 32000],
        2: [22050, 24000, 16000],
        0: [11025, 12000, 8000],
    }
    sample_rate = rates[version_id][sample_id]
    bitrate = bitrates[bitrate_id] * 1000
    samples = 1152 if mpeg1 else 576
    frame_length = int((samples // 8 * bitrate) / sample_rate) + padding
    return frame_length, samples / sample_rate


def _mp4_duration(data: bytes) -> float:
    duration = _mp4_mvhd_duration(data, 0, len(data))
    if duration is None:
        raise AudioValidationError("Voice audio duration could not be verified")
    return duration


def _mp4_mvhd_duration(data: bytes, start: int, end: int) -> float | None:
    offset = start
    while offset + 8 <= end:
        size = struct.unpack_from(">I", data, offset)[0]
        box_type = data[offset + 4 : offset + 8]
        header = 8
        if size == 1:
            if offset + 16 > end:
                return None
            size = struct.unpack_from(">Q", data, offset + 8)[0]
            header = 16
        elif size == 0:
            size = end - offset
        if size < header or offset + size > end:
            return None
        payload_start = offset + header
        payload_end = offset + size
        if box_type in {b"moov", b"trak", b"mdia"}:
            nested = _mp4_mvhd_duration(data, payload_start, payload_end)
            if nested is not None:
                return nested
        elif box_type == b"mvhd" and payload_end - payload_start >= 20:
            version = data[payload_start]
            if version == 1 and payload_end - payload_start >= 32:
                timescale = struct.unpack_from(">I", data, payload_start + 20)[0]
                duration = struct.unpack_from(">Q", data, payload_start + 24)[0]
            else:
                timescale = struct.unpack_from(">I", data, payload_start + 12)[0]
                duration = struct.unpack_from(">I", data, payload_start + 16)[0]
            if timescale:
                return duration / timescale
        offset += size
    return None
