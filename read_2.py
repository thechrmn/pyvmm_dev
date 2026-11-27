"""read_2.py - QC/QA: validate a record against the bestmeta schema."""
import json

from jsonschema import Draft201909Validator, FormatChecker  # date-time checks need rfc3339-validator

DEFINITION = "HardwareandAcquisition"  # the part of the schema a video file can fill


def load_validator(schema_path) -> Draft201909Validator:
    if "date-time" not in FormatChecker().checkers:  # otherwise date-times would pass unchecked
        raise ImportError("pip install rfc3339-validator")
    with open(schema_path, encoding="utf-8") as f:
        defs = json.load(f)["$defs"]
    return Draft201909Validator({"$defs": defs, "$ref": f"#/$defs/{DEFINITION}"}, format_checker=FormatChecker())


def check(record: dict, validator: Draft201909Validator) -> list[str]:
    """Sorted 'path: message' strings; empty list = valid."""
    return sorted(f"{'/'.join(map(str, e.absolute_path)) or '.'}: {e.message}" for e in validator.iter_errors(record))
