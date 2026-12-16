# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Ryo Higa / SpiralReality
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from conductor.intervention import BreathController, DuetSession, Finding, RefluxController
from conductor.types import ContractError, canonical, strict_json
from experiments.duet_bridge import Bridge, Held, decode, payload_for, simulated
from experiments.duet_cases import material, violations
from experiments.duet_probe import episode, run
from experiments.text_memory_pilot import wire_body


class ProbeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = material()

    def test_isolated_turns_and_targeted_return(self):
        folder = self.root
        bridge = Bridge("simulated", "exact", folder)
        case = self.data["cases"]["b"]
        episode(folder, bridge, case, self.data["branches"]["card"])
        requests = [strict_json(strict_json(path.read_text())["messages"][1]["content"])
                    for path in sorted(folder.glob("*.wire"))]
        self.assertEqual(len(requests), 6)
        self.assertEqual(requests[0]["documents"], requests[1]["documents"])
        self.assertIn(self.data["branches"]["card"], canonical(requests[0]))
        self.assertNotIn(self.data["branches"]["voice"], canonical(requests))
        self.assertNotIn(self.data["readout"]["exact"], canonical(requests))
        self.assertNotIn(case["unique_solution"], canonical(requests))
        for i in [0, 1]:
            cross, repair = requests[i + 2], requests[i + 4]
            self.assertNotIn("不安", canonical(cross))
            self.assertNotIn("不安", canonical(repair))
            self.assertEqual([d["ref"]["id"] for d in cross["documents"]],
                             ["source", "policy", f"output_{i}"])
            self.assertNotEqual(cross["worker"], requests[i]["worker"])
            self.assertEqual(repair["worker"], cross["worker"])
            self.assertEqual(repair["context"]["target"]["id"], f"output_{i + 2}")
        self.assertTrue(all(r["input_tokens"] is None for r in bridge.rows))
        self.assertTrue(all(r["failed"] == ["format"] for r in bridge.rows))

    def test_unique_and_partial_checks(self):
        for key, answer in [("a", "EDCAB"), ("b", "CDABGEF")]:
            case = self.data["cases"][key]
            self.assertEqual(case["unique_solution"], answer)
            self.assertEqual(violations(case["spec"], answer), [])
            self.assertEqual(violations(case["spec"], answer + "A"), ["format"])
        self.assertEqual(violations(self.data["cases"]["a"]["spec"], "ECDAB"), ["1", "2"])

    def test_binding_and_once_only(self):
        folder = self.root
        with DuetSession(folder / "session.sqlite", "shelf") as s:
            s.begin("public", {"task": "write"})
            req = s.reserve("bro", "propose", "write", expected_revision=s.revision)

            def checked(payload, body):
                self.assertEqual(payload["messages"][1]["content"], req.payload_json)
                self.assertEqual(body, wire_body(payload))
                self.assertEqual((folder / "request_0.wire").read_bytes(), body)
                self.assertTrue((folder / "reservations.jsonl").exists())
                with DuetSession(folder / "session.sqlite", "shelf") as other:
                    self.assertEqual(other.pending()["ref"]["id"], req.slot)
                return simulated(payload, body)

            bridge = Bridge("simulated", "open", folder, transport=checked)
            with self.assertRaises(ContractError):
                bridge.turn(s, replace(req, payload_json="{}"), "draft")
            self.assertFalse(list(folder.glob("*.wire")))
            bridge.turn(s, req, "draft")
            with self.assertRaises(ContractError):
                bridge.turn(s, req, "draft")
            self.assertEqual(len(bridge.rows), 1)
            self.assertEqual(len(s.replies()), 1)

    def test_wire_shape_declarations_and_refusal(self):
        with DuetSession(self.root / "db", "shelf") as s:
            s.begin("public", {"task": "write"})
            req = s.reserve("lil", "propose", "write", expected_revision=s.revision)
            p = payload_for(req, "open")
            self.assertFalse(p["store"])
            self.assertEqual(p["response_format"]["json_schema"]["schema"]["properties"]
                             ["use_ids"]["items"]["enum"], ["source", "policy"])
            raw = strict_json(simulated(p, b"").decode())
            for bad in (["source", "source"], ["output_0"], [[]], None):
                raw["choices"][0]["message"]["content"] = canonical(
                    {"text": "test", "use_ids": bad, "disposition": "candidate"})
                with self.assertRaises(ContractError):
                    decode(wire_body(raw), req, "open", {})
            raw["choices"][0]["message"] = {"refusal": "declined"}
            self.assertEqual(decode(wire_body(raw), req, "open", {})["disposition"], "refused")
            raw["choices"][0]["finish_reason"] = "length"
            with self.assertRaises(ContractError):
                decode(wire_body(raw), req, "open", {})
            with self.assertRaises(ContractError):
                decode(simulated(p, b""), replace(req, worker="bro"), "open", {})

    def test_annotation_is_not_bypassed(self):
        with DuetSession(self.root / "db", "shelf") as s:
            s.begin("source", {"task": "write"})
            b, r = BreathController(s), RefluxController(s)
            bridge = Bridge("simulated", "open", self.root)
            b.signal("start", "start", expected_revision=s.revision)
            b.open_round("peer_duet", "propose", "draft", expected_revision=s.revision)
            refs = tuple(bridge.turn(s, b.request(), "draft") for _ in range(2))
            b.signal("candidates", "both", refs=refs, expected_revision=s.revision)
            p = r.propose(Finding("annotation_error", refs[0], (s.ref("source"),), "note", "controller"),
                          expected_revision=s.revision)
            b.signal("recompose", "return", refs=(p,), expected_revision=s.revision)
            req = r.request(p, expected_revision=s.revision)
            with self.assertRaises(Held):
                bridge.turn(s, req, "return")
            self.assertEqual(s.replies()[-1]["disposition"], "held")
            self.assertIsNone(s.pending())

    def test_failure_replay_and_operator_stop(self):
        for fault in ["operator_stop", "transport_failed", "malformed", "interrupted", "refused"]:
            def fixture(payload, body):
                if fault == "interrupted":
                    raise KeyboardInterrupt
                if fault == "transport_failed":
                    raise OSError("SENSITIVE")
                if fault == "refused":
                    return wire_body({"model": payload["model"], "choices": [
                        {"message": {"refusal": "no"}, "finish_reason": "stop"}]})
                return b"{"

            with self.subTest(fault=fault):
                folder = self.root / fault
                stats = run(folder, stopped=lambda: fault == "operator_stop", transport=fixture)
                self.assertEqual(len(stats["held"]), 2)
                self.assertEqual(stats["original_dispatches"], 0 if fault == "operator_stop" else 2)
                record = (folder / "record.json").read_text()
                self.assertNotIn("SENSITIVE", record)
                for case in strict_json(record)["episodes"].values():
                    self.assertEqual(len(case["rows"]), 1)
                    self.assertEqual(case["rows"][0]["status"], fault)
                with patch("urllib.request.OpenerDirector.open", side_effect=AssertionError), \
                        patch("experiments.duet_bridge.simulated", side_effect=AssertionError):
                    result = run(self.root / (fault + "-replay"), "replay", replay=folder)
                    self.assertEqual(result["live_calls"], 0)
                    self.assertEqual(result["held"], stats["held"])

    def test_gates_and_evidence_tampering(self):
        folder = self.root / "source"
        with self.assertRaises(ContractError):
            run(folder, "live", transport=simulated)
        run(folder, stopped=lambda: True)
        with self.assertRaises(FileExistsError):
            run(folder)
        with self.assertRaises(ContractError):
            run(folder / "nested", "replay", replay=folder)
        wire = folder / "open/a/card/request_0.wire"
        wire.write_bytes(wire.read_bytes() + b" ")
        with self.assertRaises(ContractError):
            run(self.root / "bad", "replay", replay=folder)


    def test_followup_excludes_every_started_episode(self):
        from experiments.duet_remainder import follow, remaining

        folder = self.root / "first"
        run(folder, stopped=lambda: True)
        before = (folder / "manifest.json").read_bytes()
        record = strict_json((folder / "record.json").read_text())
        untouched = remaining(self.data, record)
        self.assertEqual(len(untouched), 10)
        self.assertFalse(set(record["episodes"]) & set(untouched))
        with self.assertRaises(ContractError):
            follow(self.root / "invalid", folder, "live")
        rest = self.root / "rest"
        result = follow(rest, folder, stopped=lambda: True)
        self.assertEqual(result["episodes"], ["open/a/voice"])
        self.assertEqual(result["live_calls"], 0)
        with patch("urllib.request.OpenerDirector.open", side_effect=AssertionError):
            replay = follow(self.root / "recreated", folder, "replay", replay=rest)
        self.assertEqual(replay["held"], result["held"])
        self.assertEqual((folder / "manifest.json").read_bytes(), before)
        self.assertFalse((rest / "open/a/card").exists())

    def test_unknown_order_is_not_admitted(self):
        from experiments.duet_readout import exact_totals

        def clipped(payload, body):
            value = strict_json(simulated(payload, body).decode())
            value["choices"][0]["finish_reason"] = "length"
            value["usage"] = {"completion_tokens": 32768}
            return wire_body(value)

        bridge = Bridge("simulated", "exact", self.root, transport=clipped)
        result = episode(self.root, bridge, self.data["cases"]["a"], self.data["branches"]["card"])
        self.assertEqual(result["phase"], "hold")
        self.assertEqual(result["rows"][0]["output_tokens"], 32768)
        self.assertIsNone(result["rows"][0]["output"])
        self.assertNotIn("order", result["rows"][0])
        self.assertEqual(exact_totals({"exact/a/card": result})["draft"], [0, 0])

    def test_published_observation_recounts_scores_and_missing_data(self):
        from experiments.duet_readout import exact_totals
        from experiments.duet_cases import ROOT

        path = ROOT / "examples/observations/duet-shelf-2026-12-17.json"
        report = strict_json(path.read_text(encoding="utf-8"))
        self.assertEqual(self.data, report["material"])
        episodes = report["episodes"]
        self.assertEqual(len(episodes), 12)
        self.assertEqual(exact_totals(episodes), report["exact_totals"])
        self.assertEqual(report["exact_totals"]["same_as_peer"], 8)
        self.assertEqual(report["exact_totals"]["retained"], [2, 8])
        rows = [r for ep in episodes.values() for r in ep["rows"]]
        self.assertEqual(len(rows), sum(c["dispatches"] for c in report["captures"]))
        self.assertEqual(sum(r["finish"] == "length" for r in rows), 2)
        self.assertEqual(sum(r["output_tokens"] for r in rows), 71935)
        self.assertEqual(sum(r["input_tokens"] for r in rows), 53654)
        for key, ep in episodes.items():
            lane, block, _ = key.split("/")
            for row in ep["rows"]:
                if row["finish"] == "length":
                    self.assertIsNone(row["output"])
                    self.assertNotIn("order", row)
                    self.assertEqual(ep["phase"], "hold")
                elif lane == "exact":
                    case = self.data["cases"][block]
                    self.assertEqual(row["failed"], violations(case["spec"], row["order"]))
                    self.assertEqual(not row["failed"], row["order"] == case["unique_solution"])
                if row["stage"] == "cross":
                    parent = next(r for r in ep["rows"] if r["output"] == row["incoming"])
                    self.assertEqual(parent["stage"], "draft")
                    self.assertNotEqual(parent["worker"], row["worker"])
