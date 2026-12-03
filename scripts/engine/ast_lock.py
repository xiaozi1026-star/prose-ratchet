"""Lossless CommonMark block parser, verified SHA-256 block locking, and 4-layer verification harness."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import difflib
import hashlib
import os
import re
from typing import Any

from .context_scope import (
    extract_protected_entities,
    verify_context_scopes,
    verify_optional_bidirectional_nli,
)
from .fact_guard import (
    compare_quantities,
    extract_canonical_quantities,
    extract_inline_code_spans,
    extract_tech_identifiers,
    verify_slot_facts,
)
from .style_linter import lint_prose_block, verify_slot_style


def sha256_text(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


@dataclass
class DocumentBlock:
    block_id: str
    index: int
    kind: str  # frontmatter | code_fence | math_block | table | heading | horizontal_rule | html_block | blockquote | list_block | prose | whitespace
    raw_text: str
    trailing_sep: str
    sha256: str
    start_line: int
    end_line: int
    status: str = "STRUCTURAL_LOCKED"  # STRUCTURAL_LOCKED | CLEAN_LOCKED | EDITABLE_SLOT
    adjacent_table_id: str | None = None
    diagnostics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_BULLET_OR_ORDERED_RE = re.compile(r"^(\s*)(?:[-*+]|\d+[.)])\s+\S")
_BLOCKQUOTE_RE = re.compile(r"^\s{0,3}>")
_FENCE_OPEN_RE = re.compile(r"^(\s*)(`{3,}|~{3,})")
_ATX_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}(?:\s+\S|\s*$)")
_HR_RE = re.compile(r"^\s{0,3}([-*_])(?:\s*\1){2,}\s*$")


def _is_special_block_start(line: str, next_line: str | None = None) -> bool:
    s = line.strip()
    if not s:
        return True
    if _FENCE_OPEN_RE.match(line):
        return True
    if s.startswith("$$"):
        return True
    if _ATX_HEADING_RE.match(line):
        return True
    if _HR_RE.match(s):
        return True
    if _BLOCKQUOTE_RE.match(line):
        return True
    if _BULLET_OR_ORDERED_RE.match(line):
        return True
    if s.startswith(("<!--", "<div", "<table", "<details", "<figure")):
        return True
    if "|" in s and (
        s.startswith("|")
        or (next_line is not None and re.match(r"^\s*\|?[\s:-]+\|[\s|:-]*$", next_line) is not None)
    ):
        return True
    return False


def parse_markdown_blocks(source: str) -> list[DocumentBlock]:
    """Split a Markdown document into lossless contiguous blocks (including lists and blockquotes)."""
    if not source:
        return []

    lines = source.splitlines(keepends=True)
    n = len(lines)
    raw_chunks: list[tuple[str, int, int, str, str]] = []
    i = 0

    def _consume_blank_sep(pos: int) -> tuple[str, int]:
        sep_parts: list[str] = []
        while pos < n and lines[pos].strip() == "":
            sep_parts.append(lines[pos])
            pos += 1
        return "".join(sep_parts), pos

    if i < n and lines[i].strip() == "":
        sep_str, i = _consume_blank_sep(i)
        raw_chunks.append(("whitespace", 1, i, "", sep_str))

    while i < n:
        start_ln = i + 1
        cur = lines[i]
        stripped = cur.strip()

        # 1. YAML Frontmatter
        if start_ln == 1 and stripped == "---":
            end_i = i + 1
            while end_i < n and lines[end_i].strip() not in ("---", "..."):
                end_i += 1
            if end_i < n:
                end_i += 1
                body = "".join(lines[i:end_i])
                sep_str, next_i = _consume_blank_sep(end_i)
                raw_chunks.append(("frontmatter", start_ln, end_i, body, sep_str))
                i = next_i
                continue

        # 2. Fenced Code Block
        fence_match = _FENCE_OPEN_RE.match(cur)
        if fence_match:
            fence_marker = fence_match.group(2)[0]
            fence_len = len(fence_match.group(2))
            end_i = i + 1
            close_pat = re.compile(rf"^\s*{re.escape(fence_marker)}{{{fence_len},}}\s*$")
            while end_i < n and not close_pat.match(lines[end_i]):
                end_i += 1
            if end_i < n:
                end_i += 1
            body = "".join(lines[i:end_i])
            sep_str, next_i = _consume_blank_sep(end_i)
            raw_chunks.append(("code_fence", start_ln, end_i, body, sep_str))
            i = next_i
            continue

        # 3. Display Math Block
        if stripped.startswith("$$"):
            end_i = i + 1
            if not (len(stripped) > 2 and stripped.endswith("$$")):
                while end_i < n and not lines[end_i].strip().endswith("$$"):
                    end_i += 1
                if end_i < n:
                    end_i += 1
            body = "".join(lines[i:end_i])
            sep_str, next_i = _consume_blank_sep(end_i)
            raw_chunks.append(("math_block", start_ln, end_i, body, sep_str))
            i = next_i
            continue

        # 4. ATX Heading
        if _ATX_HEADING_RE.match(cur):
            body = cur
            sep_str, next_i = _consume_blank_sep(i + 1)
            raw_chunks.append(("heading", start_ln, i + 1, body, sep_str))
            i = next_i
            continue

        # 5. Horizontal Rule
        if _HR_RE.match(stripped):
            body = cur
            sep_str, next_i = _consume_blank_sep(i + 1)
            raw_chunks.append(("horizontal_rule", start_ln, i + 1, body, sep_str))
            i = next_i
            continue

        # 6. GFM Pipe Table
        if "|" in stripped and (
            stripped.startswith("|")
            or (i + 1 < n and re.match(r"^\s*\|?[\s:-]+\|[\s|:-]*$", lines[i + 1]))
        ):
            end_i = i + 1
            while end_i < n and "|" in lines[end_i] and lines[end_i].strip() != "":
                end_i += 1
            body = "".join(lines[i:end_i])
            sep_str, next_i = _consume_blank_sep(end_i)
            raw_chunks.append(("table", start_ln, end_i, body, sep_str))
            i = next_i
            continue

        # 7. Blockquote (`> ...`)
        if _BLOCKQUOTE_RE.match(cur):
            end_i = i + 1
            while end_i < n and _BLOCKQUOTE_RE.match(lines[end_i]):
                end_i += 1
            body = "".join(lines[i:end_i])
            sep_str, next_i = _consume_blank_sep(end_i)
            raw_chunks.append(("blockquote", start_ln, end_i, body, sep_str))
            i = next_i
            continue

        # 8. Bullet / Ordered List Block (`- ...` / `1. ...` + indented continuation lines)
        if _BULLET_OR_ORDERED_RE.match(cur):
            end_i = i + 1
            while end_i < n:
                nxt = lines[end_i]
                if nxt.strip() == "":
                    break
                if _BULLET_OR_ORDERED_RE.match(nxt) or nxt.startswith(("  ", "\t")):
                    end_i += 1
                else:
                    break
            body = "".join(lines[i:end_i])
            sep_str, next_i = _consume_blank_sep(end_i)
            raw_chunks.append(("list_block", start_ln, end_i, body, sep_str))
            i = next_i
            continue

        # 9. HTML Block
        if stripped.startswith(("<!--", "<div", "<table", "<details", "<figure")):
            end_i = i + 1
            if stripped.startswith("<!--") and "-->" not in stripped:
                while end_i < n and "-->" not in lines[end_i]:
                    end_i += 1
                if end_i < n:
                    end_i += 1
            else:
                while end_i < n and lines[end_i].strip() != "":
                    end_i += 1
            body = "".join(lines[i:end_i])
            sep_str, next_i = _consume_blank_sep(end_i)
            raw_chunks.append(("html_block", start_ln, end_i, body, sep_str))
            i = next_i
            continue

        # 10. Prose Paragraph
        end_i = i + 1
        while end_i < n:
            peek_next = lines[end_i + 1] if (end_i + 1) < n else None
            if _is_special_block_start(lines[end_i], peek_next):
                break
            end_i += 1

        body = "".join(lines[i:end_i])
        sep_str, next_i = _consume_blank_sep(end_i)
        raw_chunks.append(("prose", start_ln, end_i, body, sep_str))
        i = next_i

    blocks: list[DocumentBlock] = []
    for idx, (kind, s_ln, e_ln, body, sep) in enumerate(raw_chunks, 1):
        if body.endswith("\r\n"):
            body, sep = body[:-2], "\r\n" + sep
        elif body.endswith("\n"):
            body, sep = body[:-1], "\n" + sep
        blocks.append(
            DocumentBlock(
                block_id=f"blk_{idx:03d}",
                index=idx,
                kind=kind,
                raw_text=body,
                trailing_sep=sep,
                sha256=sha256_text(body),
                start_line=s_ln,
                end_line=e_ln,
                status="STRUCTURAL_LOCKED",
            )
        )
    return blocks


def reconstruct_document(blocks: list[DocumentBlock], dropped_ids: set[str] | None = None) -> str:
    dropped = dropped_ids or set()
    return "".join(b.raw_text + b.trailing_sep for b in blocks if b.block_id not in dropped)


_EDITABLE_KINDS = frozenset({"prose", "blockquote", "list_block"})


def prepare_workbench(
    source_path_label: str,
    full_source: str,
    unlock_block_ids: set[str] | None = None,
    unlock_all_prose: bool = False,
    rules_path: str | None = None,
) -> dict[str, Any]:
    """Parse document, run declarative linter, lock structural/clean blocks via SHA-256, and export slots.

    Supports hybrid opt-in unlocking (`unlock_block_ids` / `unlock_all_prose`) so host Agents can
    select semantically stilted prose paragraphs beyond the static linter's recall while keeping
    100% of structural locks and relational fact/scope guardrails active during `apply`.
    """
    unlock_ids = unlock_block_ids or set()
    source_hash = sha256_text(full_source)
    blocks = parse_markdown_blocks(full_source)

    # Validate explicit unlock IDs never target non-existent or structural blocks
    block_lookup = {b.block_id: b for b in blocks}
    for uid in sorted(unlock_ids):
        if uid not in block_lookup:
            raise ValueError(f"Unknown block_id in `--unlock-blocks`: {uid}")
        if block_lookup[uid].kind not in _EDITABLE_KINDS:
            raise ValueError(
                f"Cannot unlock structural block {uid} ({block_lookup[uid].kind}); "
                "tables, code fences, headings, and math blocks are permanently locked."
            )

    immediate_prev_table_id: str | None = None
    table_map: dict[str, str] = {}
    pure_boilerplate_candidates: list[dict[str, Any]] = []
    slots: list[dict[str, Any]] = []

    for blk in blocks:
        if blk.kind == "whitespace":
            continue
        if blk.kind == "table":
            immediate_prev_table_id = blk.block_id
            table_map[blk.block_id] = blk.raw_text
            blk.status = "STRUCTURAL_LOCKED"
            continue
        if blk.kind not in _EDITABLE_KINDS or not blk.raw_text.strip():
            immediate_prev_table_id = None
            blk.status = "STRUCTURAL_LOCKED"
            continue

        # Bind ONLY the single immediately preceding table (never leak across later paragraphs!)
        blk.adjacent_table_id = immediate_prev_table_id
        immediate_prev_table_id = None

        lint_res = lint_prose_block(blk.raw_text, full_doc=full_source, rules_path=rules_path)
        rescued = extract_protected_entities(blk.raw_text)
        blk.diagnostics = {
            "issue_count": lint_res["issue_count"],
            "error_count": lint_res["error_count"],
            "warning_count": lint_res["warning_count"],
            "is_pure_boilerplate": lint_res["is_pure_boilerplate"],
            "issues": lint_res["issues"],
            "parentheses": lint_res["parentheses"],
            "rescued_entities": [r["entity"] for r in rescued],
        }

        opt_in_unlocked = unlock_all_prose or (blk.block_id in unlock_ids)
        if lint_res["clean"] and not opt_in_unlocked:
            blk.status = "CLEAN_LOCKED"
        else:
            blk.status = "EDITABLE_SLOT"
            unlock_reason = "lint_triggered" if not lint_res["clean"] else "agent_opt_in"
            adj_table_txt = table_map.get(blk.adjacent_table_id, "") if blk.adjacent_table_id else ""
            adj_table_qs = [q.raw for q in extract_canonical_quantities(adj_table_txt)] if adj_table_txt else []

            if lint_res["is_pure_boilerplate"]:
                pure_boilerplate_candidates.append({
                    "block_id": blk.block_id,
                    "lines": f"L{blk.start_line}-L{blk.end_line}",
                    "text": blk.raw_text,
                    "prompt_for_user": (
                        f"Block {blk.block_id} (L{blk.start_line}) carries zero concrete facts or domain entities. "
                        "Ask user before erasing via `--drop-blocks`."
                    ),
                })

            slots.append({
                "block_id": blk.block_id,
                "kind": blk.kind,
                "lines": f"L{blk.start_line}-L{blk.end_line}",
                "unlock_reason": unlock_reason,
                "original_sha256": blk.sha256,
                "is_pure_boilerplate": lint_res["is_pure_boilerplate"],
                "adjacent_table_id": blk.adjacent_table_id,
                "adjacent_table_quantities": adj_table_qs,
                "protected_entities": [r["entity"] for r in rescued],
                "lint_issues": lint_res["issues"],
                "original_text": blk.raw_text,
                "rewritten_text": blk.raw_text,
            })

    return {
        "schema_version": "2.1",
        "source_file": source_path_label,
        "source_sha256": source_hash,
        "rules_path": os.path.basename(rules_path) if rules_path else "default_style_rules.json",
        "total_blocks": len(blocks),
        "structural_locked_count": sum(1 for b in blocks if b.status == "STRUCTURAL_LOCKED"),
        "clean_locked_count": sum(1 for b in blocks if b.status == "CLEAN_LOCKED"),
        "editable_slot_count": len(slots),
        "pure_boilerplate_candidates": pure_boilerplate_candidates,
        "instructions": (
            "1. If `pure_boilerplate_candidates` is non-empty, ask the user first before passing `--drop-blocks <id>`.\n"
            "2. To polish additional clean-linted prose paragraphs, re-run `prepare --unlock-blocks <ids>` (or `--unlock-all-prose`).\n"
            "3. Edit ONLY `rewritten_text` inside `slots`: resolve `lint_issues` while preserving `protected_entities`, "
            "dimensional quantities & metric attributions, statistical basis ('相对' vs 'pp'), and ConText negation/uncertainty scopes."
        ),
        "slots": slots,
        "blocks_manifest": [b.to_dict() for b in blocks],
    }


def verify_locked_blocks_sequence(
    orig_blocks: list[DocumentBlock],
    cand_text: str,
    dropped_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Cryptographically verify EVERY locked block's SHA-256, multiplicity, and exact sequential order.

    Never skips short headings (`< 15` chars) and never relies on naive substring `in` matching.
    """
    dropped = dropped_ids or set()
    cand_blocks = parse_markdown_blocks(cand_text)

    locked_orig = [
        b for b in orig_blocks
        if b.block_id not in dropped
        and b.kind != "whitespace"
        and b.status in ("STRUCTURAL_LOCKED", "CLEAN_LOCKED")
    ]
    cand_non_ws = [b for b in cand_blocks if b.kind != "whitespace"]

    # Match locked_orig SHA-256 sequence as an ordered subsequence within cand_non_ws SHA-256 sequence
    orig_hashes = [b.sha256 for b in locked_orig]
    cand_hashes = [b.sha256 for b in cand_non_ws]

    matcher = difflib.SequenceMatcher(a=orig_hashes, b=cand_hashes, autojunk=False)
    matched_orig_indices: set[int] = set()
    for tag, i1, i2, _j1, _j2 in matcher.get_opcodes():
        if tag == "equal":
            for k in range(i1, i2):
                matched_orig_indices.add(k)

    violations: list[dict[str, Any]] = []
    for idx, blk in enumerate(locked_orig):
        if idx not in matched_orig_indices:
            reason = (
                "Reordered or duplicated out-of-sequence"
                if blk.sha256 in cand_hashes
                else "Modified or deleted (SHA-256 mismatch)"
            )
            violations.append({
                "block_id": blk.block_id,
                "kind": blk.kind,
                "status": blk.status,
                "lines": f"L{blk.start_line}-L{blk.end_line}",
                "expected_sha256": blk.sha256,
                "reason": reason,
                "excerpt": blk.raw_text[:60] + ("..." if len(blk.raw_text) > 60 else ""),
            })

    # Also detect unauthorized duplication of a locked block (e.g. pasting a locked paragraph twice)
    from collections import Counter
    orig_locked_counts = Counter(orig_hashes)
    cand_counts = Counter(cand_hashes)
    for h_val, req_cnt in orig_locked_counts.items():
        if cand_counts[h_val] > req_cnt:
            sample_blk = next(b for b in locked_orig if b.sha256 == h_val)
            # Only flag duplication for substantive blocks (> 3 chars, excluding horizontal rules `---`)
            if sample_blk.kind != "horizontal_rule" and len(sample_blk.raw_text.strip()) > 3:
                violations.append({
                    "block_id": sample_blk.block_id,
                    "kind": sample_blk.kind,
                    "status": sample_blk.status,
                    "lines": f"L{sample_blk.start_line}-L{sample_blk.end_line}",
                    "expected_sha256": h_val,
                    "reason": f"Locked block duplicated ({req_cnt} -> {cand_counts[h_val]} copies)",
                    "excerpt": sample_blk.raw_text[:60],
                })

    return violations


def verify_and_apply_workbench(
    workbench: dict[str, Any],
    full_orig_doc: str,
    dropped_block_ids: set[str] | None = None,
    allow_table_dedup: bool = True,
    enable_nli: bool = False,
    rules_path: str | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    """Verify source & block SHA-256 hashes, run 4-layer deterministic guards on edited slots, and assemble."""
    dropped = dropped_block_ids or set()

    # Gate 0: Cryptographic verification of original source document & block manifest
    actual_source_sha = sha256_text(full_orig_doc)
    expected_source_sha = workbench.get("source_sha256", "")
    if expected_source_sha and actual_source_sha != expected_source_sha:
        return (
            False,
            "",
            {
                "passed": False,
                "fatal_error": (
                    f"Source SHA-256 mismatch (expected {expected_source_sha[:12]}..., "
                    f"got {actual_source_sha[:12]}...). Re-run `prepare` on the current file."
                ),
            },
        )

    live_blocks = parse_markdown_blocks(full_orig_doc)
    manifest_blocks = workbench.get("blocks_manifest", [])
    if len(live_blocks) != len(manifest_blocks):
        return (
            False,
            "",
            {
                "passed": False,
                "fatal_error": "Block count mismatch between original document and workbench manifest.",
            },
        )

    # Restore exact status & verify every single block's baseline SHA-256
    table_map: dict[str, str] = {}
    for live_b, man_b in zip(live_blocks, manifest_blocks):
        if live_b.sha256 != man_b.get("sha256"):
            return (
                False,
                "",
                {
                    "passed": False,
                    "fatal_error": f"Block {live_b.block_id} SHA-256 mismatch against manifest.",
                },
            )
        live_b.status = man_b.get("status", "STRUCTURAL_LOCKED")
        live_b.adjacent_table_id = man_b.get("adjacent_table_id")
        live_b.diagnostics = man_b.get("diagnostics", {})
        if live_b.kind == "table":
            table_map[live_b.block_id] = live_b.raw_text

    slot_map = {s["block_id"]: s for s in workbench.get("slots", [])}

    # Verify `--drop-blocks` only targets editable slots (never STRUCTURAL_LOCKED or CLEAN_LOCKED without explicit slot)
    for d_id in dropped:
        target_b = next((b for b in live_blocks if b.block_id == d_id), None)
        if target_b is None:
            return False, "", {"passed": False, "fatal_error": f"Unknown block_id in `--drop-blocks`: {d_id}"}
        if target_b.status == "STRUCTURAL_LOCKED":
            return (
                False,
                "",
                {"passed": False, "fatal_error": f"Cannot drop STRUCTURAL_LOCKED block {d_id} ({target_b.kind})."},
            )

    decisions: list[dict[str, Any]] = []
    gate_failures: list[dict[str, Any]] = []
    block_records: list[dict[str, Any]] = []
    edited_count = 0

    for blk in live_blocks:
        if blk.kind == "whitespace":
            continue
        if blk.block_id in dropped:
            block_records.append({
                "block_id": blk.block_id,
                "kind": blk.kind,
                "status": "DROPPED",
                "before_text": blk.raw_text,
                "after_text": "",
                "issues_before": blk.diagnostics.get("issue_count", 0),
                "issues_after": 0,
            })
            continue

        if blk.status in ("STRUCTURAL_LOCKED", "CLEAN_LOCKED") or blk.block_id not in slot_map:
            # Byte-exact preservation guaranteed by construction + verified SHA-256
            block_records.append({
                "block_id": blk.block_id,
                "kind": blk.kind,
                "status": blk.status,
                "before_text": blk.raw_text,
                "after_text": blk.raw_text,
                "sha256": blk.sha256,
                "issues_before": 0,
                "issues_after": 0,
            })
            continue

        slot_obj = slot_map[blk.block_id]
        if slot_obj.get("original_sha256") and slot_obj["original_sha256"] != blk.sha256:
            return (
                False,
                "",
                {"passed": False, "fatal_error": f"Slot {blk.block_id} original_sha256 tampered in workbench.json."},
            )

        cand_txt = str(slot_obj.get("rewritten_text", "")).strip()
        if not cand_txt:
            return (
                False,
                "",
                {
                    "passed": False,
                    "fatal_error": (
                        f"Slot {blk.block_id} was emptied without user confirmation via `--drop-blocks {blk.block_id}`."
                    ),
                },
            )

        if cand_txt == blk.raw_text:
            block_records.append({
                "block_id": blk.block_id,
                "kind": blk.kind,
                "status": "UNCHANGED_SLOT",
                "before_text": blk.raw_text,
                "after_text": blk.raw_text,
                "issues_before": blk.diagnostics.get("issue_count", 0),
                "issues_after": blk.diagnostics.get("issue_count", 0),
            })
            continue

        edited_count += 1
        adj_table_txt = table_map.get(blk.adjacent_table_id, "") if blk.adjacent_table_id else ""

        # Layer 1: Declarative Style & Parenthetical Gate
        style_res = verify_slot_style(blk.raw_text, cand_txt, full_orig_doc=full_orig_doc, rules_path=rules_path)

        # Layer 2: Canonical Quantity, Sign Polarity, Basis, Identifier & Code Gate (with adjacent table dedup)
        fact_res = verify_slot_facts(
            blk.raw_text,
            cand_txt,
            adjacent_table_text=adj_table_txt,
            allow_table_dedup=allow_table_dedup,
        )

        # Layer 3: ConText Negation / Uncertainty / Bound-Direction & Cross-Domain Entity Rescue Gate
        scope_res = verify_context_scopes(blk.raw_text, cand_txt)

        # Layer 4 (Optional): Deep Sentence/Clause Bidirectional NLI Gate
        nli_res = verify_optional_bidirectional_nli(blk.raw_text, cand_txt) if enable_nli else {"passed": True, "blocking_errors": []}

        slot_errors = (
            style_res["blocking_errors"]
            + fact_res["blocking_errors"]
            + scope_res["blocking_errors"]
            + nli_res["blocking_errors"]
        )
        slot_warnings = style_res["warnings"] + scope_res["warnings"]
        slot_passed = len(slot_errors) == 0

        entry = {
            "block_id": blk.block_id,
            "lines": f"L{blk.start_line}-L{blk.end_line}",
            "passed": slot_passed,
            "issues_before": style_res["orig_issues"],
            "issues_after": style_res["cand_issues"],
            "parens_before_after": f"{style_res['orig_parens']} -> {style_res['cand_parens']}",
            "deduplicated_table_quantities": fact_res["quantities"]["deduplicated_against_table"],
            "rescued_entities": scope_res["rescued_entities"],
            "errors": slot_errors,
            "warnings": slot_warnings,
        }
        decisions.append(entry)

        if not slot_passed:
            gate_failures.append(entry)
        else:
            orig_before = blk.raw_text
            n_sub = len([p for p in parse_markdown_blocks(cand_txt) if p.kind != "whitespace"])
            st_label = f"SPLIT_VERIFIED (1->{n_sub})" if n_sub > 1 else "EDITED_VERIFIED"
            blk.raw_text = cand_txt
            blk.sha256 = sha256_text(cand_txt)
            block_records.append({
                "block_id": blk.block_id,
                "kind": blk.kind,
                "status": st_label,
                "before_text": orig_before,
                "after_text": cand_txt,
                "issues_before": style_res["orig_issues"],
                "issues_after": style_res["cand_issues"],
            })

    all_passed = len(gate_failures) == 0
    assembled = reconstruct_document(live_blocks, dropped_ids=dropped) if all_passed else ""

    # Post-assembly cryptographic sanity check on locked sequence
    lock_violations: list[dict[str, Any]] = []
    if all_passed:
        orig_parsed = [DocumentBlock(**b) for b in manifest_blocks]
        lock_violations = verify_locked_blocks_sequence(orig_parsed, assembled, dropped_ids=dropped)
        if lock_violations:
            all_passed = False
            assembled = ""

    summary = {
        "passed": all_passed,
        "source_sha256_verified": True,
        "edited_slots": edited_count,
        "dropped_blocks": sorted(dropped),
        "failed_slots": len(gate_failures),
        "locked_blocks_verified": sum(1 for b in manifest_blocks if b.get("status") in ("STRUCTURAL_LOCKED", "CLEAN_LOCKED") and b.get("kind") != "whitespace"),
        "lock_violations": lock_violations,
        "slot_decisions": decisions,
        "gate_failures": gate_failures,
        "aligned_records": block_records if all_passed else [],
    }
    return all_passed, assembled, summary


def build_audit_report_from_apply(
    original: str,
    assembled: str,
    workbench: dict[str, Any],
    apply_summary: dict[str, Any],
    rules_path: str | None = None,
) -> dict[str, Any]:
    """Construct audit report directly from `verify_and_apply_workbench` output without re-running slot guards."""
    records = apply_summary.get("aligned_records", [])
    issues_before = sum(int(r.get("issues_before", 0)) for r in records)
    issues_after = sum(int(r.get("issues_after", 0)) for r in records)

    orig_nw = [DocumentBlock(**b) for b in workbench.get("blocks_manifest", []) if b.get("kind") != "whitespace"]
    cand_nw = [b for b in parse_markdown_blocks(assembled) if b.kind != "whitespace"]

    orig_parens = sum(
        b.diagnostics.get("parentheses", {}).get("total_parens", 0)
        for b in orig_nw
        if b.kind in _EDITABLE_KINDS
    )
    cand_parens = sum(
        lint_prose_block(cb.raw_text, full_doc=assembled, rules_path=rules_path)["parentheses"]["total_parens"]
        for cb in cand_nw
        if cb.kind in _EDITABLE_KINDS
    )

    return {
        "passed": apply_summary["passed"],
        "source_sha256": workbench["source_sha256"],
        "summary": {
            "total_blocks": len(orig_nw),
            "locked_blocks_verified": apply_summary["locked_blocks_verified"],
            "editable_slots": workbench["editable_slot_count"],
            "lint_issues_before": issues_before,
            "lint_issues_after": issues_after,
            "prose_parens_before": orig_parens,
            "prose_parens_after": cand_parens,
            "quantities_checked": len(extract_canonical_quantities(original, include_tables=True)),
            "tech_identifiers_checked": len(extract_tech_identifiers(original)),
            "inline_code_spans_checked": len(extract_inline_code_spans(original)),
        },
        "lock_violations": apply_summary["lock_violations"],
        "chunk_errors": [],
        "aligned_records": records,
    }


def audit_document_pair(
    original: str,
    candidate: str,
    workbench: dict[str, Any] | None = None,
    dropped_block_ids: set[str] | None = None,
    allow_table_dedup: bool = True,
    unlock_block_ids: set[str] | None = None,
    unlock_all_prose: bool = False,
    rules_path: str | None = None,
) -> dict[str, Any]:
    """Audit any (original, candidate) Markdown pair using true SHA-256 sequence locking and 4-layer guards."""
    dropped = dropped_block_ids or set()
    wb = workbench or prepare_workbench(
        "document.md",
        original,
        unlock_block_ids=unlock_block_ids,
        unlock_all_prose=unlock_all_prose,
        rules_path=rules_path,
    )

    if sha256_text(original) != wb.get("source_sha256"):
        return {
            "passed": False,
            "fatal_error": "Original document SHA-256 does not match workbench source_sha256.",
        }

    orig_blocks = [DocumentBlock(**b) for b in wb["blocks_manifest"]]
    if workbench is not None and (unlock_block_ids or unlock_all_prose):
        extra_unlock = unlock_block_ids or set()
        known_ids = {b.block_id for b in orig_blocks}
        unknown_ids = sorted(bid for bid in extra_unlock if bid not in known_ids)
        if unknown_ids:
            raise ValueError(f"Unknown block_id(s) in --unlock-blocks: {unknown_ids}")
        for idx, b in enumerate(orig_blocks):
            if b.status == "STRUCTURAL_LOCKED" and b.block_id in extra_unlock:
                raise ValueError(
                    f"Cannot unlock structural block {b.block_id} ({b.kind}); headings, tables, code fences, math, and frontmatter are permanently locked."
                )
            if b.status == "CLEAN_LOCKED" and b.kind in _EDITABLE_KINDS and (unlock_all_prose or b.block_id in extra_unlock):
                orig_blocks[idx] = DocumentBlock(
                    block_id=b.block_id,
                    kind=b.kind,
                    raw_text=b.raw_text,
                    sha256=b.sha256,
                    start_line=b.start_line,
                    end_line=b.end_line,
                    status="OPT_IN_EDITABLE",
                    lock_reason="Unlocked by caller opt-in (`--unlock-blocks` / `--unlock-all-prose`); relational fact/scope guards active.",
                    adjacent_table_id=b.adjacent_table_id,
                    diagnostics=b.diagnostics,
                )

    lock_violations = verify_locked_blocks_sequence(orig_blocks, candidate, dropped_ids=dropped)

    # Align non-whitespace blocks via SequenceMatcher on SHA-256 hashes so split/dropped paragraphs align cleanly!
    orig_nw = [b for b in orig_blocks if b.kind != "whitespace"]
    cand_nw = [b for b in parse_markdown_blocks(candidate) if b.kind != "whitespace"]

    matcher = difflib.SequenceMatcher(
        a=[b.sha256 for b in orig_nw],
        b=[b.sha256 for b in cand_nw],
        autojunk=False,
    )

    table_map = {b.block_id: b.raw_text for b in orig_nw if b.kind == "table"}
    aligned_records: list[dict[str, Any]] = []
    chunk_errors: list[dict[str, Any]] = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for ob, cb in zip(orig_nw[i1:i2], cand_nw[j1:j2]):
                aligned_records.append({
                    "block_id": ob.block_id,
                    "kind": ob.kind,
                    "status": ob.status,
                    "before_text": ob.raw_text,
                    "after_text": cb.raw_text,
                    "issues_before": ob.diagnostics.get("issue_count", 0),
                    "issues_after": ob.diagnostics.get("issue_count", 0),
                })
        elif tag == "delete":
            for ob in orig_nw[i1:i2]:
                st = "DROPPED" if ob.block_id in dropped else "UNAUTHORIZED_DELETE"
                if st == "UNAUTHORIZED_DELETE":
                    chunk_errors.append({"block_id": ob.block_id, "errors": [f"Block {ob.block_id} deleted without `--drop-blocks`."]})
                aligned_records.append({
                    "block_id": ob.block_id,
                    "kind": ob.kind,
                    "status": st,
                    "before_text": ob.raw_text,
                    "after_text": "",
                    "issues_before": ob.diagnostics.get("issue_count", 0),
                    "issues_after": 0,
                })
        elif tag == "insert":
            cand_joined = "\n\n".join(cb.raw_text for cb in cand_nw[j1:j2])
            chunk_errors.append({"block_id": "INSERTED", "errors": [f"Unanchored block(s) inserted: {cand_joined[:50]}..."]})
            aligned_records.append({
                "block_id": "INSERTED",
                "kind": "prose",
                "status": "UNANCHORED_INSERT",
                "before_text": "",
                "after_text": cand_joined,
                "issues_before": 0,
                "issues_after": 0,
            })
        elif tag == "replace":
            orig_slice = [ob for ob in orig_nw[i1:i2] if ob.block_id not in dropped]
            dropped_in_slice = [ob for ob in orig_nw[i1:i2] if ob.block_id in dropped]
            for dob in dropped_in_slice:
                aligned_records.append({
                    "block_id": dob.block_id,
                    "kind": dob.kind,
                    "status": "DROPPED",
                    "before_text": dob.raw_text,
                    "after_text": "",
                    "issues_before": dob.diagnostics.get("issue_count", 0),
                    "issues_after": 0,
                })

            cand_slice = cand_nw[j1:j2]
            # Handle 1 -> N paragraph splitting cleanly when len(orig_slice) == 1 and len(cand_slice) >= 1
            if len(orig_slice) == 1 and len(cand_slice) >= 1:
                ob = orig_slice[0]
                joined_cand = "\n\n".join(cb.raw_text for cb in cand_slice)
                adj_tbl = table_map.get(ob.adjacent_table_id, "") if ob.adjacent_table_id else ""
                s_res = verify_slot_style(ob.raw_text, joined_cand, full_orig_doc=original, rules_path=rules_path)
                f_res = verify_slot_facts(ob.raw_text, joined_cand, adjacent_table_text=adj_tbl, allow_table_dedup=allow_table_dedup)
                c_res = verify_context_scopes(ob.raw_text, joined_cand)
                errs = s_res["blocking_errors"] + f_res["blocking_errors"] + c_res["blocking_errors"]
                if errs:
                    chunk_errors.append({"block_id": ob.block_id, "errors": errs})
                label_status = (
                    f"SPLIT_VERIFIED (1->{len(cand_slice)})"
                    if (len(cand_slice) > 1 and not errs)
                    else ("EDITED_VERIFIED" if not errs else "FAILED_GUARD")
                )
                aligned_records.append({
                    "block_id": ob.block_id,
                    "kind": ob.kind,
                    "status": label_status,
                    "before_text": ob.raw_text,
                    "after_text": joined_cand,
                    "issues_before": s_res["orig_issues"],
                    "issues_after": s_res["cand_issues"],
                })
            else:
                orig_joined = "\n\n".join(ob.raw_text for ob in orig_slice)
                cand_joined = "\n\n".join(cb.raw_text for cb in cand_slice)
                adj_ids = [ob.adjacent_table_id for ob in orig_slice if ob.adjacent_table_id]
                adj_tbl = table_map.get(adj_ids[0], "") if adj_ids else ""
                s_res = verify_slot_style(orig_joined, cand_joined, full_orig_doc=original, rules_path=rules_path)
                f_res = verify_slot_facts(orig_joined, cand_joined, adjacent_table_text=adj_tbl, allow_table_dedup=allow_table_dedup)
                c_res = verify_context_scopes(orig_joined, cand_joined)
                errs = s_res["blocking_errors"] + f_res["blocking_errors"] + c_res["blocking_errors"]
                bid = "+".join(ob.block_id for ob in orig_slice) or "SPAN"
                if errs:
                    chunk_errors.append({"block_id": bid, "errors": errs})
                aligned_records.append({
                    "block_id": bid,
                    "kind": "prose",
                    "status": "EDITED_VERIFIED" if not errs else "FAILED_GUARD",
                    "before_text": orig_joined,
                    "after_text": cand_joined,
                    "issues_before": s_res["orig_issues"],
                    "issues_after": s_res["cand_issues"],
                })

    # Whole-document summary telemetry
    orig_lint_total = sum(b.diagnostics.get("issue_count", 0) for b in orig_nw)
    cand_lint_total = sum(
        lint_prose_block(cb.raw_text, full_doc=candidate, rules_path=rules_path)["issue_count"]
        for cb in cand_nw
        if cb.kind in _EDITABLE_KINDS
    )
    orig_parens = sum(
        b.diagnostics.get("parentheses", {}).get("total_parens", 0)
        for b in orig_nw
        if b.kind in _EDITABLE_KINDS
    )
    cand_parens = sum(
        lint_prose_block(cb.raw_text, full_doc=candidate, rules_path=rules_path)["parentheses"]["total_parens"]
        for cb in cand_nw
        if cb.kind in _EDITABLE_KINDS
    )

    doc_quantities = extract_canonical_quantities(original, include_tables=True)
    doc_ids = extract_tech_identifiers(original)
    doc_codes = extract_inline_code_spans(original)

    passed = len(lock_violations) == 0 and len(chunk_errors) == 0
    return {
        "passed": passed,
        "source_sha256": wb["source_sha256"],
        "summary": {
            "total_blocks": len(orig_nw),
            "locked_blocks_verified": sum(1 for b in orig_nw if b.status in ("STRUCTURAL_LOCKED", "CLEAN_LOCKED") and b.block_id not in dropped),
            "editable_slots": sum(1 for b in orig_nw if b.status in ("EDITABLE", "OPT_IN_EDITABLE")),
            "lint_issues_before": orig_lint_total,
            "lint_issues_after": cand_lint_total,
            "prose_parens_before": orig_parens,
            "prose_parens_after": cand_parens,
            "quantities_checked": len(doc_quantities),
            "tech_identifiers_checked": len(doc_ids),
            "inline_code_spans_checked": len(doc_codes),
        },
        "lock_violations": lock_violations,
        "chunk_errors": chunk_errors,
        "aligned_records": aligned_records,
    }
