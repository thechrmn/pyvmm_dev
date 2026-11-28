import json

from jsonschema import Draft201909Validator, FormatChecker 


DEFINITION = "HardwareandAcquisition"  


def load_validator(schema_path) -> Draft201909Validator:
    if "date-time" not in FormatChecker().checkers:  
        raise ImportError("pip install rfc3339-validator")
    with open(schema_path, encoding="utf-8") as f:
        defs = json.load(f)["$defs"]
    return Draft201909Validator({"$defs": defs, "$ref": f"#/$defs/{DEFINITION}"}, format_checker=FormatChecker())

def check(record: dict, validator: Draft201909Validator) -> list[str]:
    return sorted(f"{'/'.join(map(str, e.absolute_path)) or '.'}: {e.message}" for e in validator.iter_errors(record))
