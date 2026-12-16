# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Ryo Higa / SpiralReality
"""Derive a public record from verified local captures. Never send new requests."""
import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from conductor.types import ContractError, strict_json
from experiments.duet_cases import material, violations
from experiments.duet_remainder import follow, load
from experiments.text_memory_pilot import sha, write_json


def exact_totals(episodes):
    """Count only accepted orders. A hold is neither a guessed order nor a success."""
    totals = {"draft": [0, 0], "cross": [0, 0], "return": [0, 0],
              "same_as_peer": 0, "same_as_own": 0, "return_fixed_rules": 0,
              "return_broke_rules": 0, "return_trades": 0, "retained": [0, 0]}
    for name, ep in episodes.items():
        if not name.startswith("exact/"):
            continue
        seen, own, final = {}, {}, {}
        for row in ep["rows"]:
            if row["status"] != "candidate":
                continue
            stage, worker = row["stage"], row["worker"]
            seen[row["output"]] = row
            totals[stage][0] += int(not row["failed"])
            totals[stage][1] += 1
            if stage == "draft":
                own[worker] = row["order"]
                continue
            parent = seen[row["incoming"]]
            final[worker] = not row["failed"]
            if stage == "cross":
                totals["same_as_peer"] += int(parent["order"] == row["order"])
                totals["same_as_own"] += int(own[worker] == row["order"])
            else:
                before, after = set(parent["failed"]), set(row["failed"])
                if "format" not in before | after:
                    totals["return_fixed_rules"] += len(before - after)
                    totals["return_broke_rules"] += len(after - before)
                    totals["return_trades"] += int(bool(before - after) and bool(after - before))
        if ep["phase"] == "yield":
            totals["retained"][0] += sum(final.values())
            totals["retained"][1] += len(final)
    return totals


def export(first, rest):
    with tempfile.TemporaryDirectory() as tmp:
        follow(Path(tmp) / "check", first, "replay", replay=rest)
    frozen = material()
    captures = []
    episodes = {}
    timestamps = []
    for folder in (first, rest):
        record = load(folder / "record.json")
        if record["origin"] != "live" or set(episodes) & set(record["episodes"]):
            raise ContractError("Expected distinct live episodes")
        captures.append({"plan_sha256": sha((folder / "plan.json").read_bytes()),
                         "record_sha256": sha((folder / "record.json").read_bytes()),
                         "manifest_sha256": sha((folder / "manifest.json").read_bytes()),
                         "dispatches": record["dispatches"], "held": record["held"]})
        for name, episode in record["episodes"].items():
            for row in episode["rows"]:
                prefix = folder / name / row["request"]
                meta = load(prefix.with_suffix(".transport.json"))
                row["response_sha256"] = meta.get("response_sha256")
                row["finish"] = None
                if meta["status"] == "received":
                    try:
                        raw = load(prefix.with_suffix(".raw"))
                        if type(raw.get("created")) is int:
                            timestamps.append(raw["created"])
                        finish = raw["choices"][0]["finish_reason"]
                        if finish in ("stop", "length", "content_filter", "tool_calls", "function_call"):
                            row["finish"] = finish
                    except (ContractError, KeyError, TypeError, IndexError, AttributeError, UnicodeError):
                        if row["status"] == "candidate":
                            raise ContractError("Cannot verify accepted response") from None
                if name.startswith("exact/") and row["status"] == "candidate":
                    block = frozen["cases"][name.split("/")[1]]
                    if row["failed"] != violations(block["spec"], row["order"]):
                        raise ContractError("Score mismatch")
                    row["evidence"] = strict_json(row.pop("text"))["evidence"]
            episodes[name] = episode
    rows = [r for ep in episodes.values() for r in ep["rows"]]
    start = min(r["start_ns"] for r in rows)
    for row in rows:
        row["offset_ms"] = round((row["start_ns"] - start) / 1e6)
        row["elapsed_ms"] = round((row.pop("end_ns") - row.pop("start_ns")) / 1e6)
    jst = timezone(timedelta(hours=9))
    date = datetime.fromtimestamp(min(timestamps), jst).date().isoformat() if timestamps else None
    return {"schema": "duet_shelf_observation.v1", "date_jst": date,
            "material": frozen, "captures": captures, "episodes": episodes,
            "exact_totals": exact_totals(episodes)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path)
    parser.add_argument("rest", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists() or any(args.out.resolve().is_relative_to(d.resolve()) for d in [args.first, args.rest]):
        parser.error("Use a new output file outside captures")
    write_json(args.out, export(args.first, args.rest))
