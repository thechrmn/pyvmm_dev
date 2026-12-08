import datetime as dt
import json
import math
import re
import av
import exiftool

from functools import partial
from pymediainfo import MediaInfo


HARDWARE = (
    "camera_manufacturer", 
    "camera_model", 
    "lens_focal_length", 
    "lens_focal_length_unit"
)

ACQUISITION = (
    "frame_rate", 
    "recording_duration", 
    "video_codec", 
    "video_resolution_width",
    "video_resolution_height", 
    "color_mode", 
    "total_frame_count", 
    "bit_depth",
    "recording_start_datetime", 
    "recording_end_datetime", 
    "video_container_format",
    "recording_software_name", 
    "recording_software_version", 
    "exposure_time", 
    "gain"
)

CODECS = {
    "avc": "h264", 
    "hevc": "h265", 
    "ffv1": "ffv1", 
    "av1": "av1", 
    "jpeg": "mjpeg",
    "mpeg-4 visual": "mpeg4", 
    "xvid": "mpeg4", 
    "rgb": "raw", 
    "yuv": "raw", 
    "grayscale": "raw"
}

CONTAINERS = (
    "mp4", 
    "mov", 
    "avi"
)

GAIN_CONTROL = {
    "0": "None", 
    "1": "Low gain up", 
    "2": "High gain up", 
    "3": "Low gain down", 
    "4": "High gain down"
}

START_TAGS = (
    "CreationDate", 
    "DateTimeOriginal", 
    "CreateDate", 
    "MediaCreateDate"
) 

SOFTWARE_TAGS = (
    "Software", 
    "Encoder", 
    "SoftwareVersion"
)

MAKE_TAGS = ("Make", "CameraManufacturer", "CameraMaker", "RecDeviceManufacturer")
MODEL_TAGS = ("Model", "CameraModel", "UniqueCameraModel", "PentaxModelID", "CanonModelID", "RecDeviceModelName")
EXPOSURE_TAGS = ("ExposureTime", "ShutterSpeedValue", "ShutterSpeed")
FOCAL_LENGTH_TAGS = ("FocalLength", "LensFocalLength")

EXIFTOOL_ARGS = [
    "-api", "QuickTimeUTC",
    *(f"-{tag}#" for tag in (*START_TAGS, *SOFTWARE_TAGS, "FileType", "MajorBrand", "Duration", *EXPOSURE_TAGS, *FOCAL_LENGTH_TAGS, "GainControl")),
    *(f"-{tag}" for tag in (*MAKE_TAGS, *MODEL_TAGS, "Gain")),
]


def _num(value) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None

def _date(value) -> dt.datetime | None:
    m = re.match(r"(\d{4}):(\d\d):(\d\d) (\d\d:\d\d:\d\d)(?:\.\d+)?(Z|[+-]\d\d:\d\d)?", str(value or ""))
    if not m or m[1] < "1971":
        return None
    try:
        d = dt.datetime.fromisoformat(f"{m[1]}-{m[2]}-{m[3]}T{m[4]}{m[5] or ''}")
    except ValueError:  
        return None
    return d if d.tzinfo else d.astimezone()  

def iso_duration(seconds: float) -> str:
    return f"PT{seconds:.3f}".rstrip("0").rstrip(".") + "S"

def _color_mode(color_space: str | None, chroma: str | None) -> str | None:
    cs, ch = (color_space or "").upper(), chroma or ""
    if cs == "Y" or ch == "4:0:0":
        return "grayscale"
    return "rgb" if cs or ch else None

def _container(file_type: str | None, major_brand: str | None) -> str | None:
    if str(major_brand or "").startswith("qt"):
        return "mov"
    if not file_type:
        return None
    return file_type.lower() if file_type.lower() in CONTAINERS else "other"

def _split_software(text: str) -> tuple[str | None, str | None]:
    m = re.fullmatch(r"(.*?)[\s_-]*v?(\d+(?:\.\d+)+.*)", text)
    return (m[1] or None, m[2]) if m else (text or None, None)

def _tag(meta: dict, *names: str, convert=None, exclude=()):
    for name in names:
        for key, value in meta.items():
            if key.rsplit(":", 1)[-1] != name or key in exclude or value in (None, ""):
                continue
            value = convert(value) if convert is not None else value
            if value is not None:
                return value
    return None


def _camera_text(value) -> str | None:
    if type(value) not in (str, int, float):
        return None
    return str(value).strip() or None


def _positive_num(value) -> float | None:
    number = _num(_camera_text(value))
    return number if number is not None and number > 0 else None

#pymediainfo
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

#pyav
def from_pyav(path: str) -> dict:
    with av.open(path) as container:
        stream = container.streams.video[0]
        fmt = stream.codec_context.format
        frames = stream.frames or sum(1 for p in container.demux(stream) if p.size)
        return {
            "total_frame_count": frames or None,
            "bit_depth": max(c.bits for c in fmt.components) if fmt else None,
        }

#pyexiftool
def exiftool_session() -> exiftool.ExifToolHelper:
    et = exiftool.ExifToolHelper(encoding="utf-8", common_args=["-G", "-charset", "filename=utf8"])
    et.set_json_loads(json.loads, parse_int=str, parse_float=str)
    return et

def from_pyexiftool(path: str, et: exiftool.ExifToolHelper) -> dict:
    meta = et.get_metadata(path, params=EXIFTOOL_ARGS)[0]
    start = _date(_tag(meta, *START_TAGS))
    duration = _num(_tag(meta, "Duration"))
    software, version = _split_software(str(_tag(meta, *SOFTWARE_TAGS) or "").strip())
    exposure = _tag(meta, *EXPOSURE_TAGS, convert=_positive_num)  
    focal = _tag(meta, *FOCAL_LENGTH_TAGS, convert=_positive_num)  
    gain = _tag(meta, "Gain", convert=_camera_text, exclude=("RIFF:Gain",))
    if gain in (None, "Out of range"):
        gain = _tag(meta, "GainControl", convert=lambda value: GAIN_CONTROL.get(_camera_text(value)))
    return {
        "recording_start_datetime": start.isoformat() if start else None,
        "recording_end_datetime": (start + dt.timedelta(seconds=duration)).isoformat() if start and duration else None,
        "video_container_format": _container(_tag(meta, "FileType"), _tag(meta, "MajorBrand")),
        "camera_manufacturer": _tag(meta, *MAKE_TAGS, convert=_camera_text),
        "camera_model": _tag(meta, *MODEL_TAGS, convert=_camera_text),
        "recording_software_name": software,
        "recording_software_version": version,
        "exposure_time": exposure,
        "gain": gain,
        "lens_focal_length": focal,
        "lens_focal_length_unit": "mm" if focal is not None else None,
    }


def extract(path: str, et: exiftool.ExifToolHelper) -> tuple[dict, dict]:
    readers = {"pymediainfo": from_pymediainfo, "pyav": from_pyav, "pyexiftool": partial(from_pyexiftool, et=et)}
    values, errors = {}, {}
    for library, read in readers.items():
        try:
            values.update({k: v for k, v in read(path).items() if v is not None})
        except Exception as e:  
            errors[library] = f"{type(e).__name__}: {e}"
    hardware = {k: values.pop(k) for k in HARDWARE if k in values}
    return {"hardware": hardware, "acquisition": values}, errors
