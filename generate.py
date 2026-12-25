"""Compile the pinned Draft 4 vocabulary into an offline Blood schema table."""

import hashlib
import json
from pathlib import Path

import ocpp

ROOT = Path(ocpp.__file__).parent / "v16" / "schemas"
FILES = sorted(ROOT.glob("*.json"))


def normalize(s, root):
    if "$ref" in s:
        prefix, key = s["$ref"].rsplit("/", 1)
        assert prefix == "#/definitions" and len(s) == 1
        return normalize(root["definitions"][key], root)
    kind = s["type"]
    result = {"type": kind}
    if kind == "object":
        assert s["additionalProperties"] is False
        result["fields"] = {
            k: normalize(v, root) for k, v in s.get("properties", {}).items()
        }
        result["required"] = s.get("required", [])
    elif kind == "array":
        result["item"] = normalize(s["items"], root)
        result["min"] = s.get("minItems", 0)
    elif kind == "string":
        result["max"] = s.get("maxLength", 2**32)
        result["choices"] = s.get("enum", [])
    elif kind == "number":
        assert s["multipleOf"] == 0.1
    else:
        assert kind in ("boolean", "integer")
    return result


def main():
    if not __debug__:
        raise RuntimeError("validation requires Python assertions")
    digest = hashlib.sha256()
    table = {}
    for path in FILES:
        digest.update(path.name.encode() + b"\0" + path.read_bytes())
        root = json.loads(path.read_text(encoding="utf-8-sig"))
        key = path.stem
        if key.endswith("Response"):
            key = "3" + key.removesuffix("Response")
        else:
            key = "2" + key
        table[key] = normalize(root, root)
    if (
        digest.hexdigest()
        != "ec54d70be5312de00f76e0d977b16e5721346a9509643aa1b8f44a0abbbbfcfc"
    ):
        raise ValueError("unexpected OCPP schema bundle")
    data = json.dumps(table, separators=(",", ":"), sort_keys=True)
    print("namespace codec\n\nfn schemas() -> str { " + json.dumps(data) + " }")


if __name__ == "__main__":
    main()
