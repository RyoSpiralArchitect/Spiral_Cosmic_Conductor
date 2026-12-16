# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Ryo Higa / SpiralReality
"""Explicit sidecar for untouched cases after a held episode. Never resume a turn."""
import argparse
from pathlib import Path
import signal
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from conductor.types import ContractError, canonical, strict_json
from experiments.duet_bridge import Bridge
from experiments.duet_probe import LANES, episode, hashes, logical, plan, run
from experiments.text_memory_pilot import sha, write_json


def load(path):
    return strict_json(path.read_text(encoding="utf-8"))


def remaining(frozen, previous):
    if not previous["held"]:
        raise ContractError("No held original lane")
    return [f"{lane}/{key}/{arm}" for lane in LANES for key, case in frozen["cases"].items()
            for arm in case["spec"]["arms"] if f"{lane}/{key}/{arm}" not in previous["episodes"]]


def follow(out, after, mode="simulated", *, replay=None, stopped=lambda: False):
    if mode not in ("simulated", "live", "replay") or (mode == "replay") != (replay is not None):
        raise ContractError("Specify a separate capture only with replay")
    if any(out.resolve().is_relative_to(src.resolve()) for src in (after, replay) if src):
        raise ContractError("Use a new sibling output directory")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp) / "base"
        run(base, "replay", replay=after)
        previous = load(base / "record.json")
    frozen = plan()
    names = remaining(frozen, previous)
    origin = previous["origin"]
    if not names or (mode != "replay" and mode != origin):
        raise ContractError("No untouched cases or source mode mismatch")
    if replay:
        manifest = load(replay / "manifest.json")
        if manifest["origin"] != origin or hashes(replay) != manifest["sha256"]:
            raise ContractError("Invalid remainder capture")
    link = {"code": sha(Path(__file__).read_bytes()), "original_record": sha((after / "record.json").read_bytes()),
            "excluded_holds": previous["held"], "new_episodes": names,
            "policy": "Each fresh episode is independent. Hold locally on failure. Operator stop ends the sidecar."}
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    write_json(out / "parent.json", link)
    write_json(out / "plan.json", frozen)
    episodes = {}
    for name in names:
        lane, key, arm = name.split("/")
        folder = out / name
        folder.mkdir(parents=True)
        bridge = Bridge(mode, lane, folder, replay=replay / name if replay else None, stopped=stopped)
        res = episode(folder, bridge, frozen["cases"][key], frozen["branches"][arm])
        episodes[name] = res
        if res["rows"][-1]["status"] in ("operator_stop", "interrupted"):
            break
    calls = sum(r["dispatched"] for e in episodes.values() for r in e["rows"])
    held = [k for k, v in episodes.items() if v["phase"] == "hold"]
    write_json(out / "record.json", {"origin": origin, "episodes": episodes, "dispatches": calls, "held": held})
    files = hashes(out)
    if replay and logical(manifest["sha256"]) != logical(files):
        raise ContractError("Divergent remainder replay")
    write_json(out / "manifest.json", {"origin": origin, "mode": mode, "sha256": files})
    return {"episodes": list(episodes), "held": held, "mode": mode, "live_calls": calls if mode == "live" else 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--after", type=Path, required=True)
    parser.add_argument("--mode", choices=("simulated", "live", "replay"), default="simulated")
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--stop-file", type=Path)
    args = parser.parse_args()
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    result = follow(args.out, args.after, args.mode, replay=args.replay,
                    stopped=lambda: stop.is_set() or bool(args.stop_file and args.stop_file.exists()))
    print(canonical(result))
    sys.exit(1 if result["held"] and args.mode != "replay" else 0)
