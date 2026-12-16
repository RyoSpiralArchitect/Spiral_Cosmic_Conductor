# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Ryo Higa / SpiralReality
"""Same public handoff in two concurrent lanes. Explicit --mode live only."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import signal
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from conductor.intervention import BranchMemory, BreathController, DuetSession, Finding, RefluxController
from conductor.types import ContractError, canonical, strict_json
from experiments.duet_bridge import Bridge, Held
from experiments.duet_cases import material, violations
from experiments.text_memory_pilot import sha, write_json

LANES = ("open", "exact")


def plan():
    files = list((ROOT / "conductor").glob("*.py"))
    files.extend(ROOT / "experiments" / (name + ".py") for name in (
        "duet_cases", "duet_probe", "duet_bridge", "provider_pilot", "source_alignment_pilot", "text_memory_pilot"))
    return {"schema": "duet_shelf.v1", **material(),
            "code": {str(p.relative_to(ROOT)): sha(p.read_bytes()) for p in sorted(files)},
            "protocol": ["independent", "cross_with_peer_only", "exact_conflict_return", "yield_unassessed"],
            "resource_policy": "Two concurrent lanes. One dispatch per reservation. No implicit retries. "
                               "No runner call, time or output cutoffs. Stop between requests."}


def interact(s, bridge, case, scene):
    b, m, r = BreathController(s), BranchMemory(s), RefluxController(s)
    task = case[bridge.lane]
    s.begin(task["source"], task["policy"])
    m.create("root", "Shared setting", expected_revision=s.revision)
    m.fork("root", "scene", "Isolated continuation", expected_revision=s.revision)
    node = m.remember("hypothesis", scene, "この場面の続きとして与えられた設定。",
                      evidence=(s.ref("source"),), expected_revision=s.revision)
    m.attach("scene", node, "Public setting", expected_revision=s.revision)
    b.signal("start", "Independent proposals", expected_revision=s.revision)
    m.open_round("scene", (node,), "peer_duet", "propose", "Same scene for both peers",
                 expected_revision=s.revision)

    def turn(req, stage, parent=None):
        ref = bridge.turn(s, req, stage, parent)
        if bridge.lane == "exact":
            row = bridge.rows[-1]
            order = strict_json(row["text"])["order"]
            row.update(order=order, failed=violations(case["spec"], order))
        return ref

    drafts = tuple(turn(b.request(), "draft") for _ in s.participants)
    b.signal("candidates", "Retain both", refs=drafts, expected_revision=s.revision)
    b.signal("recompose", "Cross the proposals", refs=drafts, expected_revision=s.revision)
    crossed = []
    for worker, other in zip(reversed(s.participants), drafts):
        q = s.reserve(worker, "cross", task["cross"], refs=(other,), expected_revision=s.revision)
        crossed.append(turn(q, "cross", other))
    b.signal("recheck", "Record both handoffs", refs=tuple(crossed), expected_revision=s.revision)
    final = list(crossed)
    if bridge.lane == "exact":
        for i, row in enumerate(bridge.rows[-2:]):
            if not row["failed"]:
                continue
            target = crossed[i]
            reason = "再照合で満たされなかった条件番号（formatは並べ方の形式）　" + "、".join(row["failed"])
            finding = Finding("source_conflict", target, (s.ref("source"),), reason, "controller")
            p = r.propose(finding, expected_revision=s.revision)
            b.signal("recompose", "Return to author", refs=(p,), expected_revision=s.revision)
            final[i] = turn(r.request(p, expected_revision=s.revision), "return", target)
            b.signal("recheck", "All rules scored locally", refs=(final[i],), expected_revision=s.revision)
    b.signal("yield", "Retain outputs regardless of score", refs=tuple(final), expected_revision=s.revision)


def episode(folder, bridge, case, scene):
    with DuetSession(folder / "session.sqlite", "shelf", tuple(case["spec"]["order"])) as s:
        try:
            interact(s, bridge, case, scene)
        except Held as exc:
            BreathController(s).signal("hold", str(exc), expected_revision=s.revision)
        result = {"phase": BreathController(s).phase, "rows": bridge.rows, "audit": s.memory.audit()}
        write_json(folder / "events.json", s.memory.events())
        write_json(folder / "result.json", result)
    return result


def hashes(folder):
    hashes_by_name = {}
    for p in sorted(folder.rglob("*")):
        if p.is_symlink():
            raise ContractError("Symlinks not allowed in captures")
        if p.is_file() and p != folder / "manifest.json":
            hashes_by_name[p.relative_to(folder).as_posix()] = sha(p.read_bytes())
    return hashes_by_name


def logical(files):
    # SQLite page bytes may vary. Compare every public event and all wire data.
    return {k: v for k, v in files.items() if not k.endswith("/session.sqlite")}


def run(out, mode="simulated", *, replay=None, transport=None, stopped=lambda: False):
    if mode not in ("simulated", "live", "replay") or (mode == "replay") != (replay is not None):
        raise ContractError("Specify a capture only with replay")
    if mode != "simulated" and transport is not None:
        raise ContractError("Custom transport is simulation-only")
    frozen = plan()
    origin = mode
    if replay is not None:
        if out.resolve().is_relative_to(replay.resolve()):
            raise ContractError("Use a separate replay destination")
        manifest = strict_json((replay / "manifest.json").read_text("utf-8"))
        origin = manifest["origin"]
        if origin not in ("live", "simulated") or hashes(replay) != manifest["sha256"]:
            raise ContractError("Invalid source capture")
        if canonical(strict_json((replay / "plan.json").read_text("utf-8"))) != canonical(frozen):
            raise ContractError("Different plan or source code")
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    write_json(out / "plan.json", frozen)

    def lane_run(lane):
        results = {}
        for key, case in frozen["cases"].items():
            for arm in case["spec"]["arms"]:
                name = f"{lane}/{key}/{arm}"
                folder = out / name
                folder.mkdir(parents=True)
                bridge = Bridge(mode, lane, folder, replay=replay / name if replay else None,
                                transport=transport, stopped=stopped)
                res = episode(folder, bridge, case, frozen["branches"][arm])
                results[name] = res
                if res["phase"] == "hold":
                    break
            else:
                continue
            break
        return results

    with ThreadPoolExecutor(max_workers=len(LANES)) as pool:
        episodes = {k: v for group in pool.map(lane_run, LANES) for k, v in group.items()}
    rows = [r for e in episodes.values() for r in e["rows"]]
    record = {"origin": origin, "episodes": episodes, "dispatches": sum(r["dispatched"] for r in rows),
              "held": [k for k, v in episodes.items() if v["phase"] == "hold"]}
    write_json(out / "record.json", record)
    files = hashes(out)
    if replay and logical(manifest["sha256"]) != logical(files):
        raise ContractError("Replay diverged from capture")
    write_json(out / "manifest.json", {"origin": origin, "mode": mode, "sha256": files})
    return {"episodes": len(episodes), "held": record["held"], "mode": mode,
            "original_dispatches": record["dispatches"], "live_calls": record["dispatches"] if mode == "live" else 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--mode", choices=("simulated", "live", "replay"), default="simulated")
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--stop-file", type=Path)
    args = parser.parse_args()
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    result = run(args.out, args.mode, replay=args.replay,
                 stopped=lambda: stop.is_set() or bool(args.stop_file and args.stop_file.exists()))
    print(canonical(result))
    sys.exit(1 if result["held"] and args.mode != "replay" else 0)
