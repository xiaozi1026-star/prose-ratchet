#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CLI for Prose-Ratchet: Diff-aware AST-locked prose editing and relational verification harness.

Commands:
  - `lint`    : Read-only Vale/textlint-style diagnostic scan over Markdown blocks.
  - `prepare` : Lossless block parse, SHA-256 locking, hybrid `--unlock-blocks` selection, and workbench export.
  - `apply`   : Verify SHA-256 locks + relational guardrails V(orig, cand), assemble output, and render HTML diff.
  - `audit`   : Standalone relational verification between any original and edited Markdown file pair.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from engine.ast_lock import (  # noqa: E402
    audit_document_pair,
    build_audit_report_from_apply,
    prepare_workbench,
    verify_and_apply_workbench,
)
from engine.context_scope import is_nli_available, verify_context_scopes  # noqa: E402
from engine.fact_guard import verify_slot_facts  # noqa: E402
from engine.html_report import render_audit_html  # noqa: E402
from engine.style_linter import verify_slot_style  # noqa: E402


def _maybe_reexec_with_uv(argv: list[str]) -> None:
    if "--uv-nli" not in argv:
        return
    clean_argv = [a for a in argv if a != "--uv-nli"]
    if "--with-nli" not in clean_argv:
        clean_argv.append("--with-nli")
    if is_nli_available():
        sys.argv = [sys.argv[0], *clean_argv]
        return
    uv_bin = shutil.which("uv")
    if not uv_bin:
        sys.stderr.write("Error: `--uv-nli` requested, but `uv` was not found on PATH.\n")
        sys.exit(1)
    py_args = ["--python", "3.12"] if sys.version_info >= (3, 13) else []
    cmd = [
        uv_bin,
        "run",
        *py_args,
        "--with", "torch",
        "--with", "transformers",
        "--with", "sentencepiece",
        "--with", "protobuf",
        "python",
        os.path.abspath(__file__),
        *clean_argv,
    ]
    res = subprocess.run(cmd)
    sys.exit(res.returncode)


def _read_utf8(path: str) -> str:
    if not os.path.exists(path):
        sys.stderr.write(f"Error: file not found: {path}\n")
        sys.exit(1)
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _write_json(path: str, payload: dict) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def _write_text(path: str, content: str) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(content)


def _parse_csv_ids(raw: str | None) -> set[str]:
    if not raw:
        return set()
    return {x.strip() for x in raw.split(",") if x.strip()}


def cmd_lint(args: argparse.Namespace) -> None:
    raw = _read_utf8(args.input)
    wb = prepare_workbench(os.path.basename(args.input), raw, rules_path=args.rules)
    total_issues = sum(len(s["lint_issues"]) for s in wb["slots"])

    if args.json_out:
        _write_json(args.json_out, wb)

    print(
        f"[lint] file={wb['source_file']} | blocks={wb['total_blocks']} | "
        f"STRUCTURAL_LOCKED={wb['structural_locked_count']} | "
        f"CLEAN_LOCKED={wb['clean_locked_count']} | "
        f"EDITABLE_SLOTS={wb['editable_slot_count']} | issues={total_issues}"
    )
    for slot in wb["slots"]:
        print(f"  * {slot['block_id']} ({slot['lines']}, {slot['kind']}):")
        for iss in slot["lint_issues"]:
            print(f"      [{iss['severity'].upper()}] {iss['rule_id']}: '{iss['span']}' -> {iss['message']}")
    if wb["pure_boilerplate_candidates"]:
        print("\n[USER_CONFIRMATION_NEEDED] Zero-fact pure boilerplate block(s) detected:")
        for c in wb["pure_boilerplate_candidates"]:
            print(f"  - {c['block_id']} ({c['lines']}): {c['text'][:72]}...")


def cmd_prepare(args: argparse.Namespace) -> None:
    raw = _read_utf8(args.input)
    unlock_ids = _parse_csv_ids(args.unlock_blocks)
    try:
        wb = prepare_workbench(
            os.path.basename(args.input),
            raw,
            unlock_block_ids=unlock_ids,
            unlock_all_prose=args.unlock_all_prose,
            rules_path=args.rules,
        )
    except ValueError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        sys.exit(1)

    _write_json(args.output, wb)
    total_issues = sum(len(s["lint_issues"]) for s in wb["slots"])
    print(
        f"[prepare] sha256={wb['source_sha256'][:12]}... | "
        f"editable_slots={wb['editable_slot_count']} | "
        f"locked={wb['structural_locked_count'] + wb['clean_locked_count']} | "
        f"lint_hits={total_issues} -> {args.output}"
    )
    if wb["pure_boilerplate_candidates"]:
        print("\n[USER_CONFIRMATION_NEEDED] Zero-fact pure boilerplate block(s) detected:")
        for item in wb["pure_boilerplate_candidates"]:
            print(f"  - {item['block_id']} ({item['lines']}): {item['text'][:72]}...")
        print("Ask the user BEFORE applying whether to drop them via `--drop-blocks <id>`.")


def cmd_apply(args: argparse.Namespace) -> None:
    wb = json.loads(_read_utf8(args.workbench))
    orig_doc = _read_utf8(args.original)
    drop_ids = _parse_csv_ids(args.drop_blocks)
    allow_dedup = not args.forbid_table_dedup

    passed, assembled, summary = verify_and_apply_workbench(
        workbench=wb,
        full_orig_doc=orig_doc,
        dropped_block_ids=drop_ids,
        allow_table_dedup=allow_dedup,
        enable_nli=args.with_nli,
        rules_path=args.rules,
    )

    if args.summary:
        _write_json(args.summary, summary)

    if not passed:
        sys.stderr.write("\n[BLOCKED BY RATCHET GUARDRAILS] Fix offending slot(s) before applying:\n")
        if summary.get("fatal_error"):
            sys.stderr.write(f"  FATAL: {summary['fatal_error']}\n")
        for fail in summary.get("gate_failures", []):
            sys.stderr.write(f"  * Slot {fail['block_id']} ({fail['lines']}):\n")
            for err in fail["errors"]:
                sys.stderr.write(f"      - {err}\n")
        for lv in summary.get("lock_violations", []):
            sys.stderr.write(f"  * Lock violation on {lv['block_id']}: {lv['reason']}\n")
        sys.exit(2)

    _write_text(args.output, assembled)

    if args.html or args.audit_json:
        audit_rep = build_audit_report_from_apply(
            original=orig_doc,
            assembled=assembled,
            workbench=wb,
            apply_summary=summary,
            rules_path=args.rules,
        )
        if args.audit_json:
            _write_json(args.audit_json, audit_rep)
        if args.html:
            _write_text(args.html, render_audit_html(os.path.basename(args.output), audit_rep))

    for dec in summary.get("slot_decisions", []):
        for w in dec.get("warnings", []):
            print(f"[style-note] {dec['block_id']}: {w}")

    print(
        f"[apply] PASSED | edited={summary['edited_slots']} | dropped={len(drop_ids)} | "
        f"locked_verified={summary['locked_blocks_verified']} -> {args.output}"
    )


def cmd_audit(args: argparse.Namespace) -> None:
    orig_txt = _read_utf8(args.original)
    cand_txt = _read_utf8(args.candidate)
    wb = json.loads(_read_utf8(args.workbench)) if args.workbench else None
    drop_ids = _parse_csv_ids(args.drop_blocks)
    unlock_ids = _parse_csv_ids(args.unlock_blocks)

    try:
        report = audit_document_pair(
            original=orig_txt,
            candidate=cand_txt,
            workbench=wb,
            dropped_block_ids=drop_ids,
            allow_table_dedup=not args.forbid_table_dedup,
            unlock_block_ids=unlock_ids,
            unlock_all_prose=args.unlock_all_prose,
            rules_path=args.rules,
        )
    except ValueError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        sys.exit(1)
    if args.output:
        _write_json(args.output, report)
    if args.html:
        _write_text(args.html, render_audit_html(os.path.basename(args.candidate), report))

    if report.get("fatal_error"):
        sys.stderr.write(f"[audit] FATAL: {report['fatal_error']}\n")
        sys.exit(1)

    s = report["summary"]
    print(
        f"[audit] passed={report['passed']} | lint_hits: {s['lint_issues_before']} -> {s['lint_issues_after']} | "
        f"parens: {s['prose_parens_before']} -> {s['prose_parens_after']} | "
        f"locked_verified={s['locked_blocks_verified']} | "
        f"lock_violations={len(report['lock_violations'])} | "
        f"chunk_errors={len(report['chunk_errors'])}"
    )
    if not report["passed"]:
        for lv in report["lock_violations"]:
            sys.stderr.write(f"  * Lock violation {lv['block_id']} ({lv['lines']}): {lv['reason']}\n")
        for ce in report["chunk_errors"]:
            for e in ce["errors"]:
                sys.stderr.write(f"  * {ce['block_id']}: {e}\n")
        sys.exit(1)


def cmd_check_slot(args: argparse.Namespace) -> None:
    orig = args.original_text
    cand = args.candidate_text
    full_doc = _read_utf8(args.original_doc) if args.original_doc else orig
    s_res = verify_slot_style(orig, cand, full_orig_doc=full_doc, rules_path=args.rules)
    f_res = verify_slot_facts(orig, cand, allow_table_dedup=False)
    c_res = verify_context_scopes(orig, cand)
    errors = s_res["blocking_errors"] + f_res["blocking_errors"] + c_res["blocking_errors"]
    payload = {
        "passed": len(errors) == 0,
        "blocking_errors": errors,
        "style": s_res,
        "facts": f_res,
        "context_scope": c_res,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if errors:
        sys.exit(2)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ratchet.py",
        description="Prose-Ratchet: Diff-aware AST-locked prose editing and relational fact/scope guardrails.",
    )
    p.add_argument("--uv-nli", action="store_true", help="Auto-invoke via `uv run` with mDeBERTa NLI enabled")
    sub = p.add_subparsers(dest="command", required=True)

    s_lint = sub.add_parser("lint", help="Read-only declarative style, parenthesis, and boilerplate scan")
    s_lint.add_argument("--input", required=True)
    s_lint.add_argument("--rules", required=False, help="Optional custom JSON style rule pack")
    s_lint.add_argument("--json-out", required=False)
    s_lint.set_defaults(func=cmd_lint)

    s_prep = sub.add_parser("prepare", help="Parse lossless AST blocks, compute SHA-256 locks, and export workbench")
    s_prep.add_argument("--input", required=True)
    s_prep.add_argument("--output", required=True)
    s_prep.add_argument("--unlock-blocks", required=False, help="Comma-separated clean prose block IDs to opt-in for editing")
    s_prep.add_argument("--unlock-all-prose", action="store_true", help="Unlock all non-structural prose/list/quote blocks while keeping relational fact guards")
    s_prep.add_argument("--rules", required=False, help="Optional custom JSON style rule pack")
    s_prep.set_defaults(func=cmd_prepare)

    s_app = sub.add_parser("apply", help="Verify SHA-256 locks + relational guardrails V(orig, cand) and write output")
    s_app.add_argument("--workbench", required=True)
    s_app.add_argument("--original", required=True)
    s_app.add_argument("--output", required=True)
    s_app.add_argument("--html", required=False, help="Optional output path for single-file HTML diff report")
    s_app.add_argument("--audit-json", required=False, help="Optional output path for full audit JSON")
    s_app.add_argument("--summary", required=False)
    s_app.add_argument("--drop-blocks", required=False, help="Comma-separated pure-boilerplate block IDs approved for deletion")
    s_app.add_argument("--forbid-table-dedup", action="store_true", help="Require slots to repeat numbers already in immediate preceding table")
    s_app.add_argument("--with-nli", action="store_true", help="Enable optional mDeBERTa-v3-xnli clause entailment check")
    s_app.add_argument("--rules", required=False, help="Optional custom JSON style rule pack")
    s_app.set_defaults(func=cmd_apply)

    s_aud = sub.add_parser("audit", help="Audit any original and edited Markdown pair for lock, fact, and scope integrity")
    s_aud.add_argument("--original", required=True)
    s_aud.add_argument("--candidate", required=True)
    s_aud.add_argument("--workbench", required=False)
    s_aud.add_argument("--output", required=False)
    s_aud.add_argument("--html", required=False)
    s_aud.add_argument("--drop-blocks", required=False, help="Comma-separated pure-boilerplate block IDs approved for deletion")
    s_aud.add_argument("--unlock-blocks", required=False, help="Comma-separated clean prose block IDs opted-in for editing")
    s_aud.add_argument("--unlock-all-prose", action="store_true", help="Allow editing all non-structural prose/list/quote blocks under relational fact guards")
    s_aud.add_argument("--forbid-table-dedup", action="store_true")
    s_aud.add_argument("--rules", required=False, help="Optional custom JSON style rule pack")
    s_aud.set_defaults(func=cmd_audit)

    s_cs = sub.add_parser("check-slot", help="Quick single-paragraph relational check")
    s_cs.add_argument("--original-text", required=True)
    s_cs.add_argument("--candidate-text", required=True)
    s_cs.add_argument("--original-doc", required=False)
    s_cs.add_argument("--rules", required=False)
    s_cs.set_defaults(func=cmd_check_slot)

    return p


def main() -> None:
    _maybe_reexec_with_uv(sys.argv[1:])
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
