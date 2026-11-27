"""read_1.py - read each bestmeta variable with its assigned library.

    pymediainfo : frame_rate, recording_duration, video_codec, video_resolution_width/height, color_mode
    pyav        : total_frame_count, bit_depth
    pyexiftool  : everything else (dates, container, camera, software, exposure, gain, focal length)

Unknown values are omitted (several schema slots do not accept null).
"""
import datetime as dt
import json
import math
import re
from functools import partial

import av
import exiftool
from pymediainfo import MediaInfo

HARDWARE = ("camera_manufacturer", "camera_model", "lens_focal_length", "lens_focal_length_unit")
ACQUISITION = ("frame_rate", "recording_duration", "video_codec", "video_resolution_width",
               "video_resolution_height", "color_mode", "total_frame_count", "bit_depth",
               "recording_start_datetime", "recording_end_datetime", "video_container_format",
               "recording_software_name", "recording_software_version", "exposure_time", "gain")
CODECS = {"avc": "h264", "hevc": "h265", "ffv1": "ffv1", "av1": "av1", "jpeg": "mjpeg",
          "mpeg-4 visual": "mpeg4", "xvid": "mpeg4", "rgb": "raw", "yuv": "raw", "grayscale": "raw"}
CONTAINERS = ("mp4", "mov", "avi")
GAIN_CONTROL = {"0": "None", "1": "Low gain up", "2": "High gain up", "3": "Low gain down", "4": "High gain down"}
START_TAGS = ("CreationDate", "DateTimeOriginal", "CreateDate", "MediaCreateDate")  # most reliable first
SOFTWARE_TAGS = ("Software", "Encoder", "SoftwareVersion")


# ------------------------------------------------------------------ value parsers
def _num(value) -> float | None:
    """Finite float or None ('undef', 'inf', missing) - one odd tag must not drop the whole reader."""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _date(value) -> dt.datetime | None:
    """'YYYY:MM:DD HH:MM:SS[tz]' -> aware datetime; None for missing, date-only or 0000/1904 placeholders."""
    m = re.match(r"(\d{4}):(\d\d):(\d\d) (\d\d:\d\d:\d\d)(?:\.\d+)?(Z|[+-]\d\d:\d\d)?", str(value or ""))
    if not m or m[1] < "1971":
        return None
    try:
        d = dt.datetime.fromisoformat(f"{m[1]}-{m[2]}-{m[3]}T{m[4]}{m[5] or ''}")
    except ValueError:  # impossible date such as month 13
        return None
    return d if d.tzinfo else d.astimezone()  # no zone (AVI etc.): local time, DST-correct for that date


def iso_duration(seconds: float) -> str:
    """4 -> 'PT4S', 3.003 -> 'PT3.003S' (millisecond precision, schema pattern)."""
    return f"PT{seconds:.3f}".rstrip("0").rstrip(".") + "S"


def _color_mode(color_space: str | None, chroma: str | None) -> str | None:
    cs, ch = (color_space or "").upper(), chroma or ""
    if cs == "Y" or ch == "4:0:0":
        return "grayscale"
    return "rgb" if cs or ch else None


def _container(file_type: str | None, major_brand: str | None) -> str | None:
    """ExifTool's FileType follows the extension for QuickTime files; the 'qt' brand reveals a renamed .mov."""
    if str(major_brand or "").startswith("qt"):
        return "mov"
    if not file_type:
        return None
    return file_type.lower() if file_type.lower() in CONTAINERS else "other"


def _split_software(text: str) -> tuple[str | None, str | None]:
    """'Lavf58.76.100' -> ('Lavf', '58.76.100'), 'Bonsai v2.8.1' -> ('Bonsai', '2.8.1'), '16.5' -> (None, '16.5')."""
    m = re.fullmatch(r"(.*?)[\s_-]*v?(\d+(?:\.\d+)+.*)", text)
    return (m[1] or None, m[2]) if m else (text or None, None)


def _tag(meta: dict, *names: str):
    """First non-empty value of the first tag name present, whatever its group ('Group:Name')."""
    for name in names:
        for key, value in meta.items():
            if key.split(":")[-1] == name and value not in (None, ""):
                return value
    return None


# ------------------------------------------------------------------ one reader per library
def from_pymediainfo(path: str) -> dict:
    video = next((t for t in MediaInfo.parse(path).tracks if t.track_type == "Video"), None)
    if video is None:
        raise ValueError("no video track")
    ms = _num(video.duration)
    return {
        "frame_rate": _num(video.frame_rate),
        "recording_duration": iso_duration(ms / 1000) if ms else None,
        "video_codec": CODECS.get(video.format.lower(), "other") if video.format else None,
        "video_resolution_width": video.width,
        "video_resolution_height": video.height,
        "color_mode": _color_mode(video.color_space, video.chroma_subsampling),
    }


def from_pyav(path: str) -> dict:
    with av.open(path) as container:
        stream = container.streams.video[0]
        fmt = stream.codec_context.format
        # header frame count; fragmented MP4 etc. have none -> count packets (skipping the empty flush packet)
        frames = stream.frames or sum(1 for p in container.demux(stream) if p.size)
        return {
            "total_frame_count": frames or None,
            "bit_depth": max(c.bits for c in fmt.components) if fmt else None,
        }


def exiftool_session() -> exiftool.ExifToolHelper:
    """ExifTool that
    - talks UTF-8, so any filename works (Windows' default code page cannot encode e.g. CJK paths), and
    - keeps JSON numbers as text: Model '5000' stays a string, version '2.10' is not cut to 2.1."""
    et = exiftool.ExifToolHelper(encoding="utf-8", common_args=["-G", "-n", "-charset", "filename=utf8"])
    et.set_json_loads(json.loads, parse_int=str, parse_float=str)
    return et


def from_pyexiftool(path: str, et: exiftool.ExifToolHelper) -> dict:
    meta = et.get_metadata(path, params=["-api", "QuickTimeUTC"])[0]  # QuickTime UTC -> local time with offset
    start = _date(_tag(meta, *START_TAGS))
    duration = _num(_tag(meta, "Duration"))
    software, version = _split_software(str(_tag(meta, *SOFTWARE_TAGS) or "").strip())
    focal = _num(_tag(meta, "FocalLength"))  # ExifTool -n reports mm
    return {
        "recording_start_datetime": start.isoformat() if start else None,
        "recording_end_datetime": (start + dt.timedelta(seconds=duration)).isoformat() if start and duration else None,
        "video_container_format": _container(_tag(meta, "FileType"), _tag(meta, "MajorBrand")),
        "camera_manufacturer": _tag(meta, "Make"),
        "camera_model": _tag(meta, "Model"),
        "recording_software_name": software,
        "recording_software_version": version,
        "exposure_time": _num(_tag(meta, "ExposureTime")),  # seconds
        "gain": _tag(meta, "Gain") or GAIN_CONTROL.get(_tag(meta, "GainControl")),
        "lens_focal_length": focal,
        "lens_focal_length_unit": "mm" if focal is not None else None,
    }


# ------------------------------------------------------------------ orchestration
def extract(path: str, et: exiftool.ExifToolHelper) -> tuple[dict, dict]:
    """Returns ({'hardware': ..., 'acquisition': ...}, {library: error})."""
    readers = {"pymediainfo": from_pymediainfo, "pyav": from_pyav,
               "pyexiftool": partial(from_pyexiftool, et=et)}
    values, errors = {}, {}
    for library, read in readers.items():
        try:
            values.update({k: v for k, v in read(path).items() if v is not None})
        except Exception as e:  # one failing library must not lose the others
            errors[library] = f"{type(e).__name__}: {e}"
    hardware = {k: values.pop(k) for k in HARDWARE if k in values}
    return {"hardware": hardware, "acquisition": values}, errors
