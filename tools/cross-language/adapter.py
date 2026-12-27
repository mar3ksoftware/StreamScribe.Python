"""Cross-language integration adapter (Python port).

Driven by tools/cross-language/run.py in the StreamScribe (.NET) repo.
  python3 tools/cross-language/adapter.py encode <corpus.json> <out.json>
  python3 tools/cross-language/adapter.py verify <corpus.json> <exchangeDir> <out.json>

encode: for every corpus case, encode the row and report the hex bytes,
        plus decodeOk (decode corpus hex -> re-encode == corpus hex) and
        shortOk (decode shortHex -> re-encode starts with shortHex;
        None when the case has no short form).
verify: for every <exchangeDir>/<sourcePort>/<case>.bin, decode with this
        port and re-encode; ok = re-encoded bytes == the file bytes.
        This is the port-vs-port leg: bytes written by other ports must
        decode and re-encode identically here.
"""

import json
import sys
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from streamscribe import (  # noqa: E402
    ScribeDateTimeOffset,
    crc32_converter,
    define_model,
    define_union,
    deserialize,
    deserialize_union,
    serialize,
    serialize_union,
)

PORT = "python"


# ---------------------------------------------------------------------------
# Corpus interpretation (mirrors tests/test_conformance.py)
# ---------------------------------------------------------------------------

def _build_all(corpus):
    models_spec = corpus["models"]
    unions_spec = corpus["unions"]
    built_models = {}
    built_unions = {}

    def build_union(name):
        if name in built_unions:
            return built_unions[name]
        spec = unions_spec[name]
        cases = {int(tag): build_model(m) for tag, m in spec["cases"].items()}
        union = define_union(name=spec["name"], cases=cases)
        built_unions[name] = union
        return union

    def resolve_field(field):
        out = dict(field)
        if "textEncoding" in out:
            out["text_encoding"] = out.pop("textEncoding")
        if "element" in out:
            out["element"] = resolve_field(out["element"])
        if isinstance(out.get("model"), str):
            out["model"] = build_model(out["model"])
        if isinstance(out.get("union"), str):
            out["union"] = build_union(out["union"])
        if out.get("converter") == "crc32":
            out["converter"] = crc32_converter
        return out

    def build_model(name):
        if name in built_models:
            return built_models[name]
        spec = models_spec[name]
        model = define_model(spec["name"], [resolve_field(f) for f in spec["fields"]])
        built_models[name] = model
        return model

    for name in models_spec:
        build_model(name)
    for name in unions_spec:
        build_union(name)
    return built_models, built_unions


def convert(value):
    """Tagged JSON -> runtime row values (see CONFORMANCE.md for the tag set)."""
    if isinstance(value, list):
        return [convert(v) for v in value]
    if isinstance(value, dict):
        if len(value) == 1 and next(iter(value)).startswith("$"):
            tag = next(iter(value))
            val = value[tag]
            if tag == "$i64":
                return int(val)
            if tag == "$bytes":
                return bytes.fromhex(val)
            if tag == "$guid":
                return uuid.UUID(val)
            if tag == "$decimal":
                return Decimal(val)
            if tag == "$datetime":
                return datetime.fromisoformat(val.replace("Z", "+00:00"))
            if tag == "$dto":
                return ScribeDateTimeOffset(int(val["ticks"]), int(val["offsetMinutes"]))
            if tag == "$float":
                return {"NaN": float("nan"), "Infinity": float("inf"),
                        "-Infinity": float("-inf"), "-0": -0.0}[val]
            if tag == "$union":
                return {"tag": val["tag"], "value": convert(val["value"])}
            raise ValueError(f"unknown corpus tag {tag}")
        return {k: convert(v) for k, v in value.items()}
    return value


def main(argv):
    if len(argv) < 3 or argv[1] not in ("encode", "verify"):
        print(__doc__, file=sys.stderr)
        return 2
    mode = argv[1]
    corpus = json.loads(Path(argv[2]).read_text(encoding="utf-8"))
    built_models, built_unions = _build_all(corpus)
    cases = corpus["cases"]
    by_name = {c["name"]: c for c in cases}

    def encode_case(case, row):
        if "union" in case:
            return serialize_union(built_unions[case["union"]], row)
        return serialize(built_models[case["model"]], row)

    def decode_case(case, data):
        if "union" in case:
            return deserialize_union(built_unions[case["union"]], data)
        return deserialize(built_models[case["model"]], data)

    if mode == "encode":
        out_path = argv[3]
        results = []
        for case in cases:
            entry = {"name": case["name"], "hex": None, "decodeOk": False,
                     "shortOk": None, "error": None}
            try:
                entry["hex"] = encode_case(case, convert(case["row"])).hex()
            except Exception as exc:  # noqa: BLE001 - reported per case
                entry["error"] = f"encode: {exc}"
                results.append(entry)
                continue
            try:
                decoded = decode_case(case, bytes.fromhex(case["hex"]))
                entry["decodeOk"] = encode_case(case, decoded).hex() == case["hex"]
            except Exception:  # noqa: BLE001 - boolean result carries it
                entry["decodeOk"] = False
            if "shortHex" in case:
                try:
                    short_decoded = decode_case(case, bytes.fromhex(case["shortHex"]))
                    # Short forms cannot re-encode to the full bytes
                    # (trailing optionals decode to defaults), so the
                    # canonical check is: re-encoded bytes start with
                    # the short bytes.
                    entry["shortOk"] = encode_case(case, short_decoded).hex().startswith(case["shortHex"])
                except Exception:  # noqa: BLE001
                    entry["shortOk"] = False
            results.append(entry)
        Path(out_path).write_text(
            json.dumps({"port": PORT, "cases": results}, indent=1) + "\n", encoding="utf-8")
        return 0

    # verify
    exchange_dir = Path(argv[3])
    out_path = argv[4]
    results = []
    sources = sorted(p.name for p in exchange_dir.iterdir() if p.is_dir())
    for source in sources:
        for bin_path in sorted((exchange_dir / source).glob("*.bin")):
            case_name = bin_path.stem
            case = by_name.get(case_name)
            entry = {"case": case_name, "source": source, "ok": False,
                     "rehex": None, "error": None}
            if case is None:
                entry["error"] = "unknown case for this corpus"
                results.append(entry)
                continue
            try:
                data = bin_path.read_bytes()
                decoded = decode_case(case, data)
                entry["rehex"] = encode_case(case, decoded).hex()
                entry["ok"] = entry["rehex"] == data.hex()
            except Exception as exc:  # noqa: BLE001 - reported per case
                entry["error"] = str(exc)
            results.append(entry)
    results.sort(key=lambda e: f"{e['source']}/{e['case']}")
    Path(out_path).write_text(
        json.dumps({"port": PORT, "results": results}, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
