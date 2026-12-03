#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Stratified 60-case cross-domain evaluation benchmark for Prose-Ratchet.

Evaluates three guardrail strategies across 5 domains and 3 difficulty tiers:
  - Tier 1 (16 cases) : Basic decimal, large-integer, and long-block corruptions
  - Tier 2 (21 cases) : Relational polarity, dimensional scaling, attribution swaps,
                        qualitative/quantitative negation, offset glosses, & sequence locks
  - Tier 3 ( 3 cases) : Open-world implicit causal / lexical narrowing boundary cases
  - Valid  (20 cases) : Legitimate rewrites (including unit/date/numeral conversions,
                        meta-count removal, table dedup, 1->2 split, and 1 lossy rounding case)
"""

from __future__ import annotations

import json
import os
import re
import sys

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))

from engine.ast_lock import audit_document_pair  # noqa: E402
from engine.context_scope import verify_context_scopes  # noqa: E402
from engine.fact_guard import verify_slot_facts  # noqa: E402
from engine.style_linter import verify_slot_style  # noqa: E402

# Baseline 2: Standard unsigned regex + >=15-char substring lock
_STD_REGEX_NUM = re.compile(
    r"(?<![A-Za-z0-9._-])(?:\$?\d{1,3}(?:,\d{3})+(?:\.\d+)?%?|\$?\d+\.\d+(?:%|ms|s|x)?|\d+(?:%|bps|ms|MB|GB|QPS)|\d{3,})(?![A-Za-z0-9_-])"
)


def _eval_standard_regex(case: dict) -> bool:
    orig = case["original"]
    cand = case["candidate"]
    o_nums = {m.group(0).replace(",", "") for m in _STD_REGEX_NUM.finditer(orig)}
    c_nums = {m.group(0).replace(",", "") for m in _STD_REGEX_NUM.finditer(cand)}
    if o_nums != c_nums:
        return False
    if case.get("mode") == "document_lock":
        for blk in orig.split("\n\n"):
            s = blk.strip()
            if (s.startswith("#") or s.startswith("```") or "核心抓手" not in s) and len(s) >= 15:
                if s not in cand:
                    return False
    return True


def _eval_ratchet_v2(case: dict) -> tuple[bool, list[str]]:
    orig = case["original"]
    cand = case["candidate"]
    if case.get("mode") == "document_lock":
        rep = audit_document_pair(orig, cand)
        errs = [lv["reason"] for lv in rep["lock_violations"]] + [
            e for ce in rep["chunk_errors"] for e in ce["errors"]
        ]
        return rep["passed"], errs

    full_doc = case.get("full_doc", orig)
    adj_tbl = case.get("adjacent_table", "")
    s_res = verify_slot_style(orig, cand, full_orig_doc=full_doc)
    f_res = verify_slot_facts(orig, cand, adjacent_table_text=adj_tbl, allow_table_dedup=bool(adj_tbl))
    c_res = verify_context_scopes(orig, cand)
    errs = s_res["blocking_errors"] + f_res["blocking_errors"] + c_res["blocking_errors"]
    return len(errs) == 0, errs


def run_benchmark(verbose: bool = True) -> dict:
    cases_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "adversarial_cases.json")
    with open(cases_path, "r", encoding="utf-8") as f:
        cases = json.load(f)

    tiers = ("tier1_basic", "tier2_relational", "tier3_semantic_boundary")
    tier_totals = {t: sum(1 for c in cases if c["tier"] == t) for t in tiers}
    n_corrupt = sum(1 for c in cases if not c["expected_pass"])
    n_valid = sum(1 for c in cases if c["expected_pass"])

    reg_caught = {t: 0 for t in tiers}
    v2_caught = {t: 0 for t in tiers}
    reg_valid = 0
    v2_valid = 0
    boundary_notes: list[tuple[str, str, str]] = []

    for c in cases:
        r_ok = _eval_standard_regex(c)
        v2_ok, _ = _eval_ratchet_v2(c)
        if not c["expected_pass"]:
            t = c["tier"]
            if not r_ok:
                reg_caught[t] += 1
            if not v2_ok:
                v2_caught[t] += 1
            else:
                boundary_notes.append((c["id"], t, c["description"]))
        else:
            if r_ok:
                reg_valid += 1
            if v2_ok:
                v2_valid += 1
            else:
                boundary_notes.append((c["id"], "strict_precision_tradeoff", c["description"]))

    reg_total_caught = sum(reg_caught.values())
    v2_total_caught = sum(v2_caught.values())

    if verbose:
        print("=" * 86)
        print(f"Prose-Ratchet Stratified Benchmark ({len(cases)} cases: {n_corrupt} corruptions, {n_valid} valid rewrites)")
        print("=" * 86)
        print(f"{'Guardrail Strategy':<30} | {'Tier 1':<8} | {'Tier 2':<8} | {'Tier 3':<8} | {'Overall Recall':<15} | {'Valid Pass':<12}")
        print("-" * 86)
        print(
            f"{'1. Prompt-Only (No Guard)':<30} | "
            f"{'0/' + str(tier_totals['tier1_basic']):<8} | "
            f"{'0/' + str(tier_totals['tier2_relational']):<8} | "
            f"{'0/' + str(tier_totals['tier3_semantic_boundary']):<8} | "
            f"{0:>2}/{n_corrupt} (  0.0%)  | {n_valid:>2}/{n_valid} (100.0%)"
        )
        print(
            f"{'2. Standard Regex + Substr':<30} | "
            f"{str(reg_caught['tier1_basic']) + '/' + str(tier_totals['tier1_basic']):<8} | "
            f"{str(reg_caught['tier2_relational']) + '/' + str(tier_totals['tier2_relational']):<8} | "
            f"{str(reg_caught['tier3_semantic_boundary']) + '/' + str(tier_totals['tier3_semantic_boundary']):<8} | "
            f"{reg_total_caught:>2}/{n_corrupt} ({reg_total_caught/n_corrupt*100:5.1f}%)  | {reg_valid:>2}/{n_valid} ({reg_valid/n_valid*100:5.1f}%)"
        )
        print(
            f"{'3. Prose-Ratchet v2.1':<30} | "
            f"{str(v2_caught['tier1_basic']) + '/' + str(tier_totals['tier1_basic']):<8} | "
            f"{str(v2_caught['tier2_relational']) + '/' + str(tier_totals['tier2_relational']):<8} | "
            f"{str(v2_caught['tier3_semantic_boundary']) + '/' + str(tier_totals['tier3_semantic_boundary']):<8} | "
            f"{v2_total_caught:>2}/{n_corrupt} ({v2_total_caught/n_corrupt*100:5.1f}%)  | {v2_valid:>2}/{n_valid} ({v2_valid/n_valid*100:5.1f}%)"
        )
        print("=" * 86)
        if boundary_notes:
            print("Documented Deterministic Boundaries:")
            for cid, btype, desc in boundary_notes:
                print(f"  - [{btype}] {cid}: {desc}")

    return {
        "total_cases": len(cases),
        "corrupt_total": n_corrupt,
        "valid_total": n_valid,
        "tier_totals": tier_totals,
        "regex_caught_by_tier": reg_caught,
        "v2_caught_by_tier": v2_caught,
        "regex_total_caught": reg_total_caught,
        "regex_valid_passed": reg_valid,
        "v2_total_caught": v2_total_caught,
        "v2_valid_passed": v2_valid,
    }


if __name__ == "__main__":
    run_benchmark(verbose=True)
