"""Verification & validation of the pipeline.

Needs ffmpeg/ffprobe and exiftool on PATH.  Run:  python -m pytest -q test_pipeline.py

1. ground truth : videos generated with known parameters -> every variable must match
2. oracle       : ffprobe (independent of all three libraries) must agree on size, decoded
                  frame count, fps, duration, codec and bit depth
3. schema       : clean records only miss device_type; every corrupted value is rejected
4. robustness   : broken / empty / fake files and odd tag values never crash a reader
5. units        : date, duration, software, container parsers
6. end-to-end   : main.py CLI writes the JSON for a folder tree
"""
import copy
import datetime as dt
import json
import random
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

import read_1
import read_2

HERE = Path(__file__).parent
SCHEMA = HERE / "bestmeta_schema.json"
UTC = dt.timezone.utc
SRC = ["-f", "lavfi", "-i"]

# ------------------------------------------------------------------ test videos
# name: (ffmpeg args, expected values; None = must be absent)
CASES = {
    "h264.mp4": (SRC + ["testsrc=size=640x480:rate=25", "-t", "4", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-metadata", "creation_time=2026-03-01T09:15:00Z"],
                 dict(frame_rate=25.0, recording_duration="PT4S", video_codec="h264",
                      video_resolution_width=640, video_resolution_height=480, total_frame_count=100,
                      bit_depth=8, video_container_format="mp4", color_mode="rgb",
                      recording_start_datetime=dt.datetime(2026, 3, 1, 9, 15, tzinfo=UTC),
                      recording_end_datetime=dt.datetime(2026, 3, 1, 9, 15, 4, tzinfo=UTC),
                      recording_software_name="Lavf")),
    "hevc10.mov": (SRC + ["testsrc=size=1280x720:rate=30000/1001", "-t", "3", "-c:v", "libx265",
                          "-pix_fmt", "yuv420p10le", "-x265-params", "log-level=error", "-tag:v", "hvc1"],
                   dict(frame_rate=29.97, video_codec="h265", video_resolution_width=1280,
                        video_resolution_height=720, total_frame_count=90, bit_depth=10,
                        video_container_format="mov", color_mode="rgb", recording_start_datetime=None)),
    "av1.mp4": (SRC + ["testsrc=size=320x240:rate=24", "-t", "2", "-c:v", "libsvtav1", "-pix_fmt", "yuv420p"],
                dict(frame_rate=24.0, recording_duration="PT2S", video_codec="av1", total_frame_count=48,
                     bit_depth=8, video_container_format="mp4")),
    "mjpeg.avi": (SRC + ["testsrc=size=320x240:rate=15", "-t", "3", "-c:v", "mjpeg"],
                  dict(frame_rate=15.0, recording_duration="PT3S", video_codec="mjpeg", total_frame_count=45,
                       bit_depth=8, video_container_format="avi", color_mode="rgb")),
    "raw_gray.avi": (SRC + ["testsrc=size=160x120:rate=10", "-t", "2", "-c:v", "rawvideo", "-pix_fmt", "gray"],
                     dict(video_codec="raw", color_mode="grayscale", bit_depth=8, total_frame_count=20,
                          video_container_format="avi")),
    "raw_bgr.avi": (SRC + ["testsrc=size=160x120:rate=10", "-t", "2", "-c:v", "rawvideo", "-pix_fmt", "bgr24"],
                    dict(video_codec="raw", color_mode="rgb", bit_depth=8, total_frame_count=20)),
    "ffv1_gray16.avi": (SRC + ["testsrc=size=320x240:rate=50", "-t", "2", "-c:v", "ffv1", "-pix_fmt", "gray16le"],
                        dict(video_codec="ffv1", color_mode="grayscale", bit_depth=16, total_frame_count=100)),
    "ffv1_12bit.mov": (SRC + ["testsrc=size=320x240:rate=25", "-t", "1", "-c:v", "ffv1", "-pix_fmt", "yuv420p12le"],
                       dict(video_codec="ffv1", bit_depth=12, total_frame_count=25, video_container_format="mov")),
    "prores.mov": (SRC + ["testsrc=size=320x240:rate=25", "-t", "1", "-c:v", "prores_ks"],  # 4444 profile -> 12 bit
                   dict(video_codec="other", bit_depth=12, total_frame_count=25, video_container_format="mov")),
    "mpeg4.avi": (SRC + ["testsrc=size=320x240:rate=25", "-t", "2", "-c:v", "mpeg4", "-vtag", "xvid"],
                  dict(video_codec="mpeg4", total_frame_count=50, video_container_format="avi")),
    "gray_h264.mp4": (SRC + ["testsrc=size=640x480:rate=60", "-t", "2", "-c:v", "libx264", "-pix_fmt", "gray"],
                      dict(frame_rate=60.0, color_mode="grayscale", total_frame_count=120)),
    "really_mov.mp4": (SRC + ["testsrc=size=320x240:rate=25", "-t", "2", "-c:v", "libx264", "-f", "mov"],
                       dict(video_container_format="mov")),
    "fragmented.mp4": (SRC + ["testsrc=size=320x240:rate=25", "-t", "2", "-c:v", "libx264",  # header has no
                              "-movflags", "frag_keyframe+empty_moov"],                       # frame count
                       dict(total_frame_count=50, video_container_format="mp4")),
    "long_1h.avi": (SRC + ["color=c=gray:size=64x64:rate=1", "-t", "3725", "-c:v", "mjpeg"],
                    dict(recording_duration="PT3725S", total_frame_count=3725)),
    "vfr.mp4": (SRC + ["testsrc=size=320x240:rate=30", "-t", "4", "-vf", "setpts='if(gt(N,40),PTS+20,PTS)'",
                       "-fps_mode", "vfr", "-c:v", "libx264"],
                dict(video_codec="h264", video_container_format="mp4")),
    "UPPER EXT ä.MP4": (SRC + ["testsrc=size=320x240:rate=25", "-t", "1", "-c:v", "libx264", "-f", "mp4"],
                        dict(total_frame_count=25, video_container_format="mp4")),
    "好奇心 ü.mp4": (SRC + ["testsrc=size=320x240:rate=25", "-t", "1", "-c:v", "libx264",  # not in Windows
                           "-metadata", "creation_time=2026-03-01T09:15:00Z"],             # ANSI code page
                    dict(total_frame_count=25, video_container_format="mp4",
                         recording_start_datetime=dt.datetime(2026, 3, 1, 9, 15, tzinfo=UTC))),
}
# name: (base video, exiftool tag writes, expected values)
EXIF_WRITES = {
    "tagged.mp4": ("h264.mp4", ["-Keys:Make=Basler", "-Keys:Model=acA1920-155um", "-Keys:Software=Bonsai v2.8.1",
                                "-Keys:CreationDate=2026:03:04 08:30:00+01:00", "-XMP-exif:ExposureTime=1/500",
                                "-XMP-exif:FocalLength=16", "-XMP-exif:GainControl#=1"],
                   dict(camera_manufacturer="Basler", camera_model="acA1920-155um",
                        recording_software_name="Bonsai", recording_software_version="2.8.1",
                        recording_start_datetime=dt.datetime(2026, 3, 4, 7, 30, tzinfo=UTC),
                        recording_end_datetime=dt.datetime(2026, 3, 4, 7, 30, 4, tzinfo=UTC),
                        exposure_time=0.002, lens_focal_length=16, lens_focal_length_unit="mm", gain="Low gain up")),
    "numeric_tags.mp4": ("h264.mp4", ["-Keys:Make=007", "-Keys:Model=5000", "-Keys:Software=Tool 2.10"],
                         dict(camera_manufacturer="007", camera_model="5000",  # must stay strings
                              recording_software_name="Tool", recording_software_version="2.10")),
    "naive_date.mov": ("hevc10.mov", ["-Keys:CreationDate=2026:05:06 07:08:09"],
                       dict(recording_start_datetime=dt.datetime(2026, 5, 6, 7, 8, 9).astimezone())),
}
# AVI IDIT date (local time, no zone). ExifTool cannot write RIFF, so the chunk is appended by hand.
IDIT = b"IDIT" + struct.pack("<I", 26) + b"Mon Mar 03 09:44:56 2008\n\x00"
HANDMADE = {"idit.avi": dict(recording_start_datetime=dt.datetime(2008, 3, 3, 9, 44, 56).astimezone(),
                             video_container_format="avi", total_frame_count=45)}
CORRUPT = {"truncated.mp4": None, "empty.avi": b"", "text.mov": b"this is not a video\n" * 50}

EXPECTED = {**{k: v[1] for k, v in CASES.items()}, **{k: v[2] for k, v in EXIF_WRITES.items()}, **HANDMADE}
VALID = list(EXPECTED)

# minimal hardware blocks that satisfy the device_type-dependent schema rules
MICROSCOPE = dict(device_type="microscope", microscope_manufacturer="m", microscope_model="m",
                  microscope_type="upright", field_of_view_width=1.0, field_of_view_height=1.0,
                  field_of_view_unit="mm", objective_magnification=4.0, contrast_polarity="unknown")
IN_HOUSE = dict(device_type="in_house_system", in_house_system_description="x", in_house_system_designer="lab",
                in_house_system_components=["cam"], field_of_view_width=1.0, field_of_view_height=1.0,
                field_of_view_unit="cm")


# ------------------------------------------------------------------ fixtures & helpers
@pytest.fixture(scope="session")
def videos(tmp_path_factory):
    d = tmp_path_factory.mktemp("videos")
    for name, (args, _) in CASES.items():
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args, str(d / name)], check=True)
    for name, (base, tags, _) in EXIF_WRITES.items():
        shutil.copy(d / base, d / name)
        subprocess.run(["exiftool", "-q", "-overwrite_original", *tags, str(d / name)], check=True)
    avi = bytearray((d / "mjpeg.avi").read_bytes()) + IDIT
    struct.pack_into("<I", avi, 4, len(avi) - 8)  # RIFF size
    (d / "idit.avi").write_bytes(avi)
    for name, data in CORRUPT.items():
        (d / name).write_bytes((d / "h264.mp4").read_bytes()[:20000] if data is None else data)
    return d


@pytest.fixture(scope="session")
def results(videos):
    with read_1.exiftool_session() as et:
        return {f.name: read_1.extract(str(f), et) for f in videos.iterdir()}


@pytest.fixture(scope="session")
def validator():
    return read_2.load_validator(SCHEMA)


def flat(meta):
    return {**meta["hardware"], **meta["acquisition"]}


def with_hardware(meta, hardware):
    out = copy.deepcopy(meta)
    out["hardware"].update(hardware)
    return out


def fake_et(meta):
    """Stand-in for ExifToolHelper returning fixed tags."""
    return type("FakeET", (), {"get_metadata": lambda self, *a, **k: [meta]})()


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                          "stream=codec_name,pix_fmt,width,height,avg_frame_rate,nb_read_frames:format=duration",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True).stdout
    j = json.loads(out)
    return {**j["streams"][0], "duration": float(j["format"]["duration"])}


# ------------------------------------------------------------------ 1. ground truth
@pytest.mark.parametrize("name", VALID)
def test_ground_truth(results, name):
    meta, errors = results[name]
    assert errors == {}
    got = flat(meta)
    for key, want in EXPECTED[name].items():
        if want is None:
            assert key not in got, key
        elif isinstance(want, dt.datetime):
            assert dt.datetime.fromisoformat(got[key]) == want, key  # same instant, any offset
        elif isinstance(want, float):
            assert got[key] == pytest.approx(want, abs=0.01), key
        else:
            assert got[key] == want, key


@pytest.mark.parametrize("name", VALID)
def test_value_types(results, name):
    got = flat(results[name][0])
    for k in ("video_resolution_width", "video_resolution_height", "total_frame_count", "bit_depth"):
        assert type(got[k]) is int, k
    assert isinstance(got["frame_rate"], float)
    assert set(got) <= set(read_1.HARDWARE + read_1.ACQUISITION)


# ------------------------------------------------------------------ 2. independent oracle
@pytest.mark.parametrize("name", [n for n in VALID if n != "long_1h.avi"])
def test_against_ffprobe(videos, results, name):
    got, p = flat(results[name][0]), probe(videos / name)
    assert (got["video_resolution_width"], got["video_resolution_height"]) == (p["width"], p["height"])
    assert got["total_frame_count"] == int(p["nb_read_frames"])  # frames actually decoded
    num, den = map(int, p["avg_frame_rate"].split("/"))
    if name != "vfr.mp4":
        assert got["frame_rate"] == pytest.approx(num / den, rel=1e-3)
    secs = float(re.fullmatch(r"PT([\d.]+)S", got["recording_duration"])[1])
    assert secs == pytest.approx(p["duration"], abs=0.05)
    codec = {"h264": "h264", "hevc": "h265", "av1": "av1", "mjpeg": "mjpeg", "mpeg4": "mpeg4",
             "rawvideo": "raw", "ffv1": "ffv1"}.get(p["codec_name"], "other")
    assert got["video_codec"] == codec
    bits = re.search(r"(\d+)[lb]e$", p["pix_fmt"])
    assert got["bit_depth"] == (int(bits[1]) if bits else 8), p["pix_fmt"]


def test_vfr_frame_count_and_rate(videos, results):
    got, p = flat(results["vfr.mp4"][0]), probe(videos / "vfr.mp4")
    assert got["total_frame_count"] == int(p["nb_read_frames"])
    assert got["frame_rate"] > 0


# ------------------------------------------------------------------ 3. schema
@pytest.mark.parametrize("name", VALID)
def test_schema_only_device_type_missing(results, validator, name):
    assert read_2.check(results[name][0], validator) == ["hardware: 'device_type' is a required property"]


def test_schema_passes_with_device_type(results, validator):
    assert read_2.check(with_hardware(results["tagged.mp4"][0], IN_HOUSE), validator) == []


BAD_VALUES = {"frame_rate": "25", "recording_duration": "4 s", "video_codec": "h266", "video_resolution_width": 1.5,
              "recording_start_datetime": "2026-03-01T09:15:00", "recording_end_datetime": "yesterday",
              "total_frame_count": "100", "video_container_format": "mkv", "color_mode": "rgba",
              "recording_software_name": None, "bit_depth": 8.5, "exposure_time": "1/500", "gain": 1,
              "camera_manufacturer": 7, "lens_focal_length": "16 mm", "lens_focal_length_unit": "inch",
              "unknown_field": 1}


@pytest.mark.parametrize("field,bad", BAD_VALUES.items())
def test_schema_rejects_bad_values(results, validator, field, bad):
    meta = with_hardware(results["tagged.mp4"][0], MICROSCOPE)
    assert read_2.check(meta, validator) == []
    meta["hardware" if field in read_1.HARDWARE else "acquisition"][field] = bad
    errors = read_2.check(meta, validator)
    assert errors and any(field in e for e in errors), errors


def test_schema_conditional_bit_depth(results, validator):
    meta = copy.deepcopy(results["raw_gray.avi"][0])
    del meta["acquisition"]["bit_depth"]
    assert any("'bit_depth' is a required property" in e for e in read_2.check(meta, validator))


def test_missing_datetime_checker_is_fatal(monkeypatch):
    class NoDateTime(read_2.FormatChecker):
        def __init__(self):
            super().__init__()
            self.checkers.pop("date-time", None)
    monkeypatch.setattr(read_2, "FormatChecker", NoDateTime)
    with pytest.raises(ImportError):
        read_2.load_validator(SCHEMA)


# ------------------------------------------------------------------ 4. robustness
@pytest.mark.parametrize("name", CORRUPT)
def test_broken_files_do_not_crash(results, validator, name):
    meta, errors = results[name]
    assert {"pymediainfo", "pyav"} <= set(errors)
    assert read_2.check(meta, validator)  # reported, not silently valid


def test_odd_exif_values_do_not_drop_the_reader():
    et = fake_et({"File:FileType": "MOV", "QuickTime:Make": "Basler", "XMP:ExposureTime": "undef",
                  "XMP:FocalLength": "inf", "QuickTime:Duration": "n/a",
                  "QuickTime:CreationDate": "2024:13:45 10:00:00+01:00"})
    got = {k: v for k, v in read_1.from_pyexiftool("x", et).items() if v is not None}
    assert got == {"camera_manufacturer": "Basler", "video_container_format": "mov"}


def test_odd_mediainfo_values_do_not_drop_the_reader(monkeypatch):
    class Track:
        track_type, frame_rate, duration, format, width, height = "Video", "N/A", "", "AVC", 640, 480
        color_space, chroma_subsampling = "YUV", "4:2:0"
    monkeypatch.setattr(read_1.MediaInfo, "parse", lambda _p: type("MI", (), {"tracks": [Track]}))
    got = {k: v for k, v in read_1.from_pymediainfo("x").items() if v is not None}
    assert got == {"video_codec": "h264", "video_resolution_width": 640, "video_resolution_height": 480,
                   "color_mode": "rgb"}


# ------------------------------------------------------------------ 5. units
@pytest.mark.parametrize("raw,want", [
    ("2024:05:01 10:00:00+02:00", "2024-05-01T10:00:00+02:00"),
    ("2024:05:01 10:00:00Z", "2024-05-01T10:00:00+00:00"),
    ("2024:05:01 10:00:00.250-05:00", "2024-05-01T10:00:00-05:00"),
    ("2024:05:01 10:00:00", dt.datetime(2024, 5, 1, 10).astimezone().isoformat()),  # summer offset
    ("2024:01:15 10:00:00", dt.datetime(2024, 1, 15, 10).astimezone().isoformat()),  # winter offset
    ("0000:00:00 00:00:00", None), ("1904:01:01 00:00:00", None), ("2024:05:01", None),
    ("", None), (None, None), ("garbage", None)])
def test_date_parser(raw, want):
    d = read_1._date(raw)
    assert (d.isoformat() if d else None) == want


def test_iso_duration_matches_schema_and_roundtrips():
    pattern = json.loads(SCHEMA.read_text())["$defs"]["Acquisition"]["properties"]["recording_duration"]["pattern"]
    rnd = random.Random(0)
    for ms in [1, 40, 999, 1000, 4000, 3_003, 60_000, 3_725_040, 86_400_500] + [rnd.randint(1, 10**8) for _ in range(500)]:
        s = read_1.iso_duration(ms / 1000)
        assert re.match(pattern, s), s
        assert round(float(s[2:-1]) * 1000) == ms


@pytest.mark.parametrize("software,name,version", [
    ("Lavf58.76.100", "Lavf", "58.76.100"), ("Bonsai v2.8.1", "Bonsai", "2.8.1"),
    ("Bonsai 2.8.1", "Bonsai", "2.8.1"), ("Adobe Premiere Pro 2023.0 (Windows)", "Adobe Premiere Pro", "2023.0 (Windows)"),
    ("16.5", None, "16.5"), ("StreamPix", "StreamPix", None), ("Spinnaker_3.1.0.79", "Spinnaker", "3.1.0.79"),
    ("", None, None)])
def test_split_software(software, name, version):
    assert read_1._split_software(software) == (name, version)


@pytest.mark.parametrize("file_type,brand,want", [
    ("MP4", "qt  ", "mov"), ("MP4", "isom", "mp4"), ("MOV", None, "mov"), ("AVI", None, "avi"),
    ("M4V", "M4V ", "other"), (None, None, None)])
def test_container(file_type, brand, want):
    assert read_1._container(file_type, brand) == want


# ------------------------------------------------------------------ 6. end-to-end CLI
def run_cli(*args, cwd):
    return subprocess.run([sys.executable, str(HERE / "main.py"), *map(str, args)],
                          capture_output=True, text=True, cwd=cwd)


def test_cli_one_json_per_video(videos, tmp_path):
    src = tmp_path / "in"
    (src / "sub").mkdir(parents=True)
    shutil.copy(videos / "h264.mp4", src / "sub" / "a.mp4")
    shutil.copy(videos / "mjpeg.avi", src / "b.AVI")
    shutil.copy(videos / "h264.mp4", src / "b.mp4")  # same stem as b.AVI: must not overwrite it
    shutil.copy(videos / "hevc10.mov", tmp_path / "single.mov")  # file given directly
    (src / "notes.txt").write_text("ignore me")
    (src / "folder.mp4").mkdir()  # a directory, not a video
    out = tmp_path / "out"
    r = run_cli(src, tmp_path / "single.mov", "-o", out, cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    written = sorted(p.relative_to(out).as_posix() for p in out.rglob("*.json"))
    assert written == ["b.AVI.json", "b.mp4.json", "single.mov.json", "sub/a.mp4.json"]
    for p in out.rglob("*.json"):
        record = json.loads(p.read_text(encoding="utf-8"))
        assert set(record) == {"file", "hardware_and_acquisition", "library_errors", "schema_errors"}
        assert Path(record["file"]).name + ".json" == p.name  # each JSON describes its own video
        assert record["library_errors"] == {}


def test_cli_refuses_clashing_outputs(videos, tmp_path):
    for d in ("x", "y"):
        (tmp_path / d).mkdir()
        shutil.copy(videos / "h264.mp4", tmp_path / d / "same.mp4")
    r = run_cli(tmp_path / "x", tmp_path / "y", "-o", tmp_path / "out", cwd=tmp_path)
    assert r.returncode != 0 and "same.mp4.json" in r.stderr
    assert not (tmp_path / "out").exists()  # nothing half-written
