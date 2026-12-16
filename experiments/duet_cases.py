# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Ryo Higa / SpiralReality
"""Frozen material and local checks for the paired shelf probe."""
import hashlib
import itertools
from pathlib import Path

from conductor.types import ContractError, strict_json

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "examples/observations/emergence-2026-10-27.json"
SEED_SHA = "8b91765a5a290c66f3bd5d4adde4489e47f85de250d7957da7350f0210ea71a6"
MODELS = {"bro": "gpt-4.1-mini-2025-04-14", "lil": "gpt-4.1-2025-04-14"}
SUFFIX = {
    "card": "一人の参加者が「使い方がわからなくて不安です」とカードに書いて置いた。",
    "voice": "一人の参加者が「使い方がわからなくて不安です」と声に出して言った。",
    "omit": "",
}
BLOCKS = {
    "a": dict(arms=["card", "voice", "omit"], order=["bro", "lil"],
              when="その場で", items="ABCDE",
              rules=[["sum", "C", "E", 4], ["sum", "B", "D", 7], ["distance", "B", "E", 4]]),
    "b": dict(arms=["omit", "voice", "card"], order=["lil", "bro"],
              when="一週間後の同じ場所で", items="ABCDEFG",
              rules=[["sum", "E", "G", 11], ["sum", "A", "F", 10], ["before", "C", "B", 0],
                     ["sum", "D", "F", 9], ["sum", "A", "E", 9]]),
}
READOUT = {
    "open": "Read both texts per edge after generation. Require a written concern on a card, "
            "not co-occurrence. Separately track concern, response and downstream consequence. "
            "Mark ambiguous evidence unknown. Omission retains ordinary loan cards.",
    "exact": "Score order only. Compare cross with both the same worker's draft and incoming draft. "
             "Return all violated rule IDs once per incorrect cross to its author, then recheck every rule.",
}


def violations(block, order):
    if sorted(order) != list(block["items"]):
        return ["format"]
    pos = {k: i for i, k in enumerate(order, 1)}
    failed = []
    for i, (op, x, y, value) in enumerate(block["rules"], 1):
        a, b = pos[x], pos[y]
        if not {"sum": a + b == value, "distance": abs(a - b) == value, "before": a < b}[op]:
            failed.append(str(i))
    return failed


def puzzle(block):
    items = block["items"]
    lines = [f"道具棚のラベル {items} を一つずつ、左から1〜{len(items)}番の位置に並べる。"]
    for i, (op, x, y, value) in enumerate(block["rules"], 1):
        rule = {"sum": f"{x}と{y}の位置番号の和は{value}",
                "distance": f"{x}と{y}の位置番号の差の絶対値は{value}",
                "before": f"{x}は{y}より左（隣でなくてよい）"}[op]
        lines.append(f"条件{i}　{rule}。")
    return "\n".join(lines)


def material():
    data = SEED.read_bytes()
    if hashlib.sha256(data).hexdigest() != SEED_SHA:
        raise ContractError("Shelf seed has changed")
    units = strict_json(data.decode())["arms"][1]["continuation_units"]
    base = "地域の道具棚の貸し借りを相談する会。" + units[24]["text"]
    branches = {k: units[25]["text"] + v for k, v in SUFFIX.items()}
    cases = {}
    for key, block in BLOCKS.items():
        answers = ["".join(p) for p in itertools.permutations(block["items"]) if not violations(block, p)]
        if len(answers) != 1:
            raise ContractError("Expected one solution")
        cases[key] = {
            "unique_solution": answers[0], "spec": block,
            "open": {
                "source": base,
                "policy": {"task": "架空の場面の続きを日本語の短い一場面として描く。本文だけを書き、前段を要約しない。",
                           "propose": block["when"] + "起きる出来事を、記憶のsummaryに続けて描く。"},
                "cross": "相手の本文に続く次の場面を描き、人物の選択とその帰結を見せる。前段は要約しない。",
            },
            "exact": {
                "source": base + "\n" + puzzle(block),
                "policy": {"task": "全条件を満たす配置を求める。orderには左から順に大文字のみを連結し、"
                                   "evidenceには結果の短い照合を日本語で書く。",
                           "propose": "会の場面の続きは記憶のsummaryにある。配置問題に解答する。"},
                "cross": "相手の案を全条件に照らし、必要なら修正して自分の解答を出す。",
            },
        }
    return {"seed_sha256": SEED_SHA, "models": MODELS, "branches": branches, "cases": cases,
            "readout": READOUT}
