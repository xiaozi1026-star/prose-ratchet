"""Declarative JSON-driven Vale/textlint prose style linter and offset-safe parenthetical auditor.

Loads extensible rule packs from `scripts/rules/default_style_rules.json` (or custom `--rules` path),
combining `Existence`, `Substitution`, and `Occurrence` primitives without hardcoded demo patches.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
import re
from typing import Any

from .fact_guard import extract_canonical_quantities, extract_inline_code_spans, extract_tech_identifiers

_DEFAULT_RULES_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "rules",
    "default_style_rules.json",
)
_RULES_CACHE: dict[str, dict[str, Any]] = {}

_MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\([^)]*\)")
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_PAREN_SPAN_RE = re.compile(r"([（(])([^（）()\n]{1,120})([）)])")

_COMPACT_METRIC_RE = re.compile(r"^[\sA-Za-z0-9_+*/=<>.,:%~@-]{1,28}$")
_PURE_EN_GLOSS_RE = re.compile(r"^[A-Za-z][A-Za-z\s,;/、&-]{1,56}$")
_SYMMETRIC_METRIC_PAREN_RE = re.compile(
    r"[（(][^（）()]{0,20}[+-]?\d+(?:\.\d+)?%[，,]\s*p\s*[=<]\s*0\.\d+[）)]",
    flags=re.IGNORECASE,
)


@dataclass(frozen=True)
class LintIssue:
    rule_id: str
    primitive: str  # existence | substitution | occurrence | parenthetical
    severity: str   # error | warning
    span: str
    offset: int
    message: str
    suggestion: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_rule_pack(rules_path: str | None = None) -> dict[str, Any]:
    target = os.path.abspath(rules_path or _DEFAULT_RULES_PATH)
    if target not in _RULES_CACHE:
        with open(target, "r", encoding="utf-8") as f:
            raw = json.load(f)
        compiled_ex = []
        for r in raw.get("existence_rules", []):
            flags = re.IGNORECASE if "I" in r.get("flags", "") else 0
            compiled_ex.append((r["id"], r["severity"], re.compile(r["pattern"], flags), r["message"]))
        compiled_sub = []
        for r in raw.get("substitution_rules", []):
            flags = re.IGNORECASE if "I" in r.get("flags", "") else 0
            compiled_sub.append((r["id"], re.compile(r["pattern"], flags), r.get("suggestion", ""), r["message"]))
        _RULES_CACHE[target] = {
            "thresholds": raw.get("thresholds", {}),
            "existence": compiled_ex,
            "substitution": compiled_sub,
        }
    return _RULES_CACHE[target]


def _mask_code_and_links(text: str) -> str:
    masked = _MD_LINK_RE.sub(lambda m: " " * len(m.group(0)), text)
    masked = _INLINE_CODE_RE.sub(lambda m: " " * len(m.group(0)), masked)
    return masked


def split_sentences_with_offsets(text: str) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    start = 0
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        is_end = False
        if ch in "。！？!?":
            is_end = True
        elif ch == "." and (i > 0 and not text[i - 1].isdigit()) and (i + 1 == n or text[i + 1].isspace()):
            is_end = True
        if is_end:
            seg = text[start : i + 1].strip()
            if seg:
                out.append((seg, start))
            start = i + 1
        i += 1
    tail = text[start:].strip()
    if tail:
        out.append((tail, start))
    return out


def analyze_parentheticals(block_text: str, full_doc: str | None = None) -> dict[str, Any]:
    """Classify prose parentheses without block-vs-document offset bugs."""
    masked_block = _mask_code_and_links(block_text)
    masked_doc = _mask_code_and_links(full_doc) if full_doc is not None else masked_block

    items: list[dict[str, Any]] = []
    for m in _PAREN_SPAN_RE.finditer(masked_block):
        inner = m.group(2).strip()
        full_span = block_text[m.start() : m.end()]
        prefix_char = block_text[m.start() - 1] if m.start() > 0 else ""

        rest_doc = masked_doc.replace(m.group(0), " ", 1)

        if _COMPACT_METRIC_RE.match(inner) and any(c.isdigit() or c in "=<>%" for c in inner):
            kind = "compact_metric_badge"
            advice = "KEEP_OR_INLINE"
        elif _PURE_EN_GLOSS_RE.match(inner) and re.match(r"[\u4e00-\u9fff]", prefix_char):
            acronyms = re.findall(r"\b[A-Z]{2,}[A-Za-z0-9_-]*\b", inner)
            phrase_used = re.search(rf"\b{re.escape(inner)}\b", rest_doc, flags=re.IGNORECASE) is not None
            acro_used = any(re.search(rf"\b{re.escape(ac)}\b", rest_doc) is not None for ac in acronyms)
            if not (phrase_used or acro_used):
                kind = "unsolicited_bilingual_gloss"
                advice = "DELETE_OUTRIGHT"
            else:
                kind = "defined_term_gloss"
                advice = "KEEP_IF_REFERENCED"
        elif extract_canonical_quantities(inner, include_tables=False) or extract_tech_identifiers(inner):
            kind = "hybrid_fact_parenthetical"
            advice = "UNPACK_VARIED_OR_TRIM_WORDS"
        else:
            kind = "verbose_explanatory_aside"
            advice = "DELETE_IF_REDUNDANT"

        items.append({
            "span": full_span,
            "inner": inner,
            "offset": m.start(),
            "char_len": len(inner),
            "kind": kind,
            "advice": advice,
        })

    return {
        "total_parens": len(items),
        "compact_metric_count": sum(1 for x in items if x["kind"] == "compact_metric_badge"),
        "unsolicited_gloss_count": sum(1 for x in items if x["kind"] == "unsolicited_bilingual_gloss"),
        "verbose_aside_count": sum(1 for x in items if x["kind"] == "verbose_explanatory_aside"),
        "hybrid_fact_count": sum(1 for x in items if x["kind"] == "hybrid_fact_parenthetical"),
        "items": items,
    }


def lint_prose_block(
    block_text: str,
    full_doc: str | None = None,
    rules_path: str | None = None,
) -> dict[str, Any]:
    """Run declarative Existence, Substitution, Occurrence, and Parenthetical rules."""
    pack = load_rule_pack(rules_path)
    th = pack["thresholds"]
    max_seg_chars = int(th.get("zh_max_segment_chars", 135))
    max_commas = int(th.get("zh_max_commas_per_segment", 5))
    max_unbroken = int(th.get("zh_max_unbroken_sentence_chars", 260))

    masked = _mask_code_and_links(block_text)
    issues: list[LintIssue] = []

    for rule_id, sev, pat, msg in pack["existence"]:
        for m in pat.finditer(masked):
            issues.append(
                LintIssue(
                    rule_id=rule_id,
                    primitive="existence",
                    severity=sev,
                    span=block_text[m.start() : m.end()],
                    offset=m.start(),
                    message=msg,
                )
            )

    for rule_id, pat, repl, msg in pack["substitution"]:
        for m in pat.finditer(masked):
            issues.append(
                LintIssue(
                    rule_id=rule_id,
                    primitive="substitution",
                    severity="warning",
                    span=block_text[m.start() : m.end()],
                    offset=m.start(),
                    message=msg,
                    suggestion=repl,
                )
            )

    paren_info = analyze_parentheticals(block_text, full_doc=full_doc)
    for p_item in paren_info["items"]:
        if p_item["kind"] == "unsolicited_bilingual_gloss":
            issues.append(
                LintIssue(
                    rule_id="paren.unreferenced_bilingual_gloss",
                    primitive="parenthetical",
                    severity="error",
                    span=p_item["span"],
                    offset=p_item["offset"],
                    message="Unreferenced English label gloss; remove parenthetical translation.",
                )
            )
        elif p_item["kind"] == "verbose_explanatory_aside" and p_item["char_len"] > 12:
            issues.append(
                LintIssue(
                    rule_id="paren.verbose_aside",
                    primitive="parenthetical",
                    severity="warning",
                    span=p_item["span"],
                    offset=p_item["offset"],
                    message="Verbose parenthetical aside; delete if redundant or integrate into clause.",
                )
            )

    cjk_count = len(re.findall(r"[\u4e00-\u9fff]", masked))
    if cjk_count >= 15:
        for sent, s_off in split_sentences_with_offsets(masked):
            if "\n- " in sent or "\n* " in sent:
                continue
            s_len = len(sent.strip())
            core_no_paren = _PAREN_SPAN_RE.sub("", sent)
            if len(core_no_paren.strip()) > max_unbroken:
                issues.append(
                    LintIssue(
                        rule_id="occurrence.max_sentence_length",
                        primitive="occurrence",
                        severity="warning",
                        span=block_text[s_off : min(len(block_text), s_off + 36)] + "...",
                        offset=s_off,
                        message=f"Overlong sentence ({s_len} chars without period); split into separate sentences.",
                    )
                )
                continue
            for seg in re.split(r"[；;]", core_no_paren):
                commas = seg.count("，") + seg.count(",")
                if len(seg.strip()) > max_seg_chars and commas >= max_commas:
                    issues.append(
                        LintIssue(
                            rule_id="occurrence.max_sentence_length",
                            primitive="occurrence",
                            severity="warning",
                            span=block_text[s_off : min(len(block_text), s_off + 36)] + "...",
                            offset=s_off,
                            message=f"Comma-spliced run-on clause ({len(seg.strip())} chars, {commas} commas); break with semicolon or period.",
                        )
                    )
                    break
                if commas > max_commas + 1:
                    issues.append(
                        LintIssue(
                            rule_id="occurrence.max_commas_per_sentence",
                            primitive="occurrence",
                            severity="warning",
                            span=block_text[s_off : min(len(block_text), s_off + 36)] + "...",
                            offset=s_off,
                            message=f"Excessive comma splicing ({commas} commas in one clause); break into cleaner sentences.",
                        )
                    )
                    break

    sym_parens = list(_SYMMETRIC_METRIC_PAREN_RE.finditer(masked))
    if len(sym_parens) >= 2:
        issues.append(
            LintIssue(
                rule_id="occurrence.symmetric_dual_parens",
                primitive="occurrence",
                severity="error",
                span=block_text[sym_parens[0].start() : sym_parens[-1].end()][:48] + "...",
                offset=sym_parens[0].start(),
                message="Cloned '(delta%, p = ...)' parentheticals across clauses; state one inline and keep at most one badge.",
            )
        )

    pval_verbal = re.findall(r"(?:统计显著性(?:水平)?(?:均)?满足|显著性满足|统计检验显示)\s*p\s*[=<]", masked, flags=re.I)
    if len(pval_verbal) >= 1:
        issues.append(
            LintIssue(
                rule_id="occurrence.stiff_pvalue_translationese",
                primitive="occurrence",
                severity="warning",
                span=pval_verbal[0],
                offset=0,
                message="Avoid translationese '统计显著性满足 p = ...'; write 'p = ...' or '(p = ...)' directly.",
            )
        )

    jump_clauses = re.findall(
        r"(?:由|从)[^，,；;。]{1,14}(?:提升至|提升到|提高到|拉升到|升到|涨至|涨到|攀升至|提到了|升至)[^，,；;。]{1,14}",
        masked,
    )
    if len(jump_clauses) >= 3:
        issues.append(
            LintIssue(
                rule_id="occurrence.homogeneous_metric_jumps",
                primitive="occurrence",
                severity="warning",
                span=jump_clauses[0],
                offset=0,
                message=f"Detected {len(jump_clauses)} identical '从 X 升至 Y' clauses in one block; vary verb structure.",
            )
        )

    issues.sort(key=lambda x: x.offset)

    has_facts = bool(
        extract_canonical_quantities(block_text, include_tables=False)
        or extract_tech_identifiers(block_text)
        or extract_inline_code_spans(block_text)
    )
    sents = split_sentences_with_offsets(block_text)
    pure_boilerplate = False
    if not has_facts and len(issues) >= 1 and len(sents) > 0:
        # Exclude paragraphs carrying concrete technical/action clauses (e.g. `通过引入异步批处理队列，缓解了写入压力`)
        has_concrete_action = re.search(
            r"(?:通过|采用|引入|接入|部署|切换)[\u4e00-\u9fffA-Za-z0-9_-]{3,16}[，,][^。！？\n]{4,24}(?:缓解|降低|减少|提升|缩短|避免|解决)",
            block_text,
        ) is not None
        if not has_concrete_action and any(i.severity == "error" for i in issues):
            pure_boilerplate = True

    return {
        "clean": len(issues) == 0,
        "error_count": sum(1 for i in issues if i.severity == "error"),
        "warning_count": sum(1 for i in issues if i.severity == "warning"),
        "issue_count": len(issues),
        "is_pure_boilerplate": pure_boilerplate,
        "parentheses": paren_info,
        "issues": [i.to_dict() for i in issues],
    }


def verify_slot_style(
    orig_slot: str,
    cand_slot: str,
    full_orig_doc: str | None = None,
    rules_path: str | None = None,
) -> dict[str, Any]:
    """Verify that rewriting resolved blocking lint errors without introducing new ones or adding extra parens."""
    orig_lint = lint_prose_block(orig_slot, full_doc=full_orig_doc, rules_path=rules_path)
    cand_doc_ctx = full_orig_doc.replace(orig_slot, cand_slot, 1) if full_orig_doc else cand_slot
    cand_lint = lint_prose_block(cand_slot, full_doc=cand_doc_ctx, rules_path=rules_path)

    blocking_errors: list[str] = []

    for issue in cand_lint["issues"]:
        if issue["severity"] == "error":
            blocking_errors.append(f"[{issue['rule_id']}] '{issue['span']}': {issue['message']}")

    orig_p_cnt = orig_lint["parentheses"]["total_parens"]
    cand_p_cnt = cand_lint["parentheses"]["total_parens"]
    if cand_p_cnt > orig_p_cnt:
        blocking_errors.append(
            f"Parenthesis count increased ({orig_p_cnt} -> {cand_p_cnt}); do not add new parenthetical explanations."
        )

    orig_warn_ids = {i["rule_id"] for i in orig_lint["issues"] if i["severity"] == "warning"}
    for issue in cand_lint["issues"]:
        if (
            issue["severity"] == "warning"
            and issue["rule_id"]
            in (
                "occurrence.max_sentence_length",
                "occurrence.max_commas_per_sentence",
                "occurrence.stiff_pvalue_translationese",
            )
            and issue["rule_id"] not in orig_warn_ids
        ):
            blocking_errors.append(f"[{issue['rule_id']}] {issue['message']}")

    warnings = [
        f"[{i['rule_id']}] '{i['span']}': {i['message']}"
        for i in cand_lint["issues"]
        if i["severity"] == "warning"
    ]

    return {
        "passed": len(blocking_errors) == 0,
        "orig_issues": orig_lint["issue_count"],
        "cand_issues": cand_lint["issue_count"],
        "orig_parens": orig_p_cnt,
        "cand_parens": cand_p_cnt,
        "blocking_errors": blocking_errors,
        "warnings": warnings,
        "cand_lint": cand_lint,
    }
