# bestmeta video metadata pipeline

```powershell
python -m pip install av pymediainfo pyexiftool jsonschema rfc3339-validator   # + ExifTool on PATH
python main.py D:\videos -o metadata
```

- `main.py`: finds .avi/.mp4/.mov files (folders are searched recursively) and writes one JSON per video:
  `D:\videos\sub\trial_1.mp4` -> `metadata\sub\trial_1.mp4.json` (extension kept, subfolders mirrored)
- `read_1.py`: reads each variable with its assigned library (pymediainfo / pyav / pyexiftool)
- `read_2.py`: validates each record against `$defs/HardwareandAcquisition` of `bestmeta_schema.json`

Verification (needs ffmpeg/ffprobe and exiftool on PATH; builds its own test videos):

```powershell
python -m pip install pytest
python -m pytest -q test_pipeline.py
```

Known limits (by design, not defects):
- `frame_rate`: MediaInfo reports 3 decimals (29.970 instead of 29.97003), which is about 1 frame per 9 h.
- `color_mode`: a monochrome camera recording into a YUV codec (e.g. H.264 yuv420p) reports `rgb`.
- `recording_start_datetime`: QuickTime `CreateDate` is UTC by specification. Some cameras store local time there, or the time the file was closed. AVI times without a zone are read as local time.
- `recording_end_datetime` is start + duration. Files have no end tag.
- `recording_software_*`: files written by FFmpeg report `Lavf`, which is the muxer, not the acquisition software.

Each JSON holds `file`, `hardware_and_acquisition`, `library_errors` and `schema_errors`.
Values a file doesn't contain are left out. `hardware.device_type` is always reported as missing, because it can't be read from a video.
