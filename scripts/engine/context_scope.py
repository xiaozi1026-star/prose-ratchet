"""ConText-inspired clause-scope modality/negation guard and cross-domain syntactic entity rescue.

Design references:
- Scope-window negation, uncertainty, and bound-direction checking adapted from the `ConText`
  algorithm (Harkema et al., 2009; `medspacy/medspacy` & `chapmanbe/pyConTextNLP`), using punctuation
  and contrastive conjunctions as scope terminators.
- Cross-domain entity rescue extracts noun phrases from rhetorical syntactic frames (rather than
  hardcoded domain suffix lists), working uniformly across search, infra, DB, compiler, security, and finance.
- Optional sentence-level `mDeBERTa-v3-xnli` check (`--with-nli`) retained only as an opt-in deep check.
"""

from __future__ import annotations

import re
from typing import Any

from .fact_guard import extract_canonical_quantities, strip_fenced_code

NLI_MODEL_ID = "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7"
_NLI_CACHE: dict[str, Any] = {}

# ConText scope terminators: clause punctuation + contrastive markers so negation/uncertainty doesn't bleed across clauses
_CLAUSE_SPLIT_RE = re.compile(
    r"[，,；;。！？!?\n]+|(?:\b(?:but|however|while|although|yet|whereas)\b)|(?:不过|然而|但是)"
)

_EXTREME_ESCALATION_WORDS = (
    "基本都", "全部都", "全都", "彻底解决", "完全消除", "必然导致", "100%证明",
    "绝无可能", "全面解决", "颠覆性", "压倒性",
    "completely eliminated", "entirely solved", "universally", "definitely proves", "guaranteed to",
)

# Epistemic / temporal uncertainty groups: if original carries a group, candidate must retain at least one synonym
_EPISTEMIC_BOUNDARY_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("尚未/未覆盖", ("尚未", "还没", "未覆盖", "并未覆盖", "没赶上", "not yet", "has not covered", "haven't covered")),
    ("待验证/待确认", ("待验证", "有待验证", "尚待验证", "仍需验证", "待排查", "待确认", "仍待观察", "有待观察", "pending verification", "remains to be verified", "yet to be verified", "needs further validation")),
    ("可能/初步推测", ("可能", "或许", "初步", "疑似", "推测", "倾向于", "may", "might", "could", "preliminary", "plausibly")),
    ("偏保守/受限", ("偏保守", "趋于保守", "偏谨慎", "较为保守", "conservative")),
)

_NEGATION_CUES = (
    "尚未", "仍待", "并未", "并非", "并不是", "不是", "没有", "未见", "未发现", "未发生", "未出现",
    "无显著", "不存在", "不涉及", "难以", "零", "无", "免于", "避免",
    "not", "never", "neither", "without", "no ", "no significant", "zero", "free of", "absent",
    "did not", "does not", "failed to",
)

# Qualitative (numberless) negated finding extractors (e.g., `未见内存泄漏`, `no memory leaks`)
_ZH_QUAL_NEG_RE = re.compile(
    r"(?:未见|未发现|未发生|未出现|没有(?:观察到|出现|发现|发生)?|并未(?:出现|发生|观察到|引入)?|不存在|不涉及|无(?!(?:论|法|需|疑|庸|显著)))"
    r"(?P<target>[\u4e00-\u9fffA-Za-z0-9_-]{2,14})"
)
_ZH_MODIFIER_STRIP_RE = re.compile(r"^(?:任何|明显|显著|严重|潜在|线上|系统|样本|数据|服务|集群)的?")
_CRITICAL_QUAL_RISK_NOUNS = (
    "泄漏", "丢包", "死锁", "宕机", "越权", "丢失", "回滚", "失衡", "雪崩", "溢出", "脏读", "崩溃", "异常",
    "leak", "loss", "deadlock", "outage", "corruption", "breach", "regression", "crash", "overflow",
)
_EN_QUAL_NEG_RE = re.compile(
    r"\b(?:no\s+(?:evidence\s+of\s+|signs?\s+of\s+)?|without\s+(?:any\s+)?|zero\s+|did\s+not\s+(?:observe|cause|introduce|detect|trigger)\s+)"
    r"(?P<target>[A-Za-z][A-Za-z0-9_-]*(?:\s+[A-Za-z][A-Za-z0-9_-]*){0,2})\b",
    flags=re.IGNORECASE,
)

_MILD_DEGREE_CUES = ("轻微", "小幅", "略微", "微弱", "slight", "slightly", "minor", "modest", "marginal")
_SEVERE_DEGREE_CUES = ("大幅", "剧烈", "严重", "暴跌", "激增", "急剧", "sharp", "sharply", "dramatic", "severe", "substantial")

# Lower vs Upper bound inequality cues around quantities
_LOWER_BOUND_RE = re.compile(r"(?:不少于|不低于|至少|多于|超过|高于|>=|≥|\bat\s+least\b|\bno\s+fewer\s+than\b|\bmore\s+than\b|\bover\b)", re.I)
_UPPER_BOUND_RE = re.compile(r"(?:不超过|不高于|以内|以下|不到|小于|低于|控制在|压在|压到|保持在|<=|≤|\bwithin\b|\bunder\b|\bless\s+than\b|\bat\s+most\b|\bmaintaining\b|\bkept\b|\bholding\b)", re.I)
_FALSE_STATIC_RE = re.compile(r"(?:保持不变|维持不变|未发生变化|\bstayed\s+at\b|\bremained\s+unchanged\b)", re.I)

# Cross-domain syntactic frames that trap real technical/business entities inside rhetorical boilerplate
_ZH_SHELL_ENTITY_PATTERNS: tuple[re.Pattern[str], ...] = (
    # e.g., "这不仅验证了<语义交叉注意力机制>的优越性" / "体现了<无锁并发跳表>的高效性"
    re.compile(
        r"(?:这不仅|不仅|充分)?(?:验证|体现|证明|凸显|展示)了"
        r"(?P<ent>[\u4e00-\u9fffA-Za-z0-9_+./-]{3,22}?)"
        r"的(?:优越性|有效性|可行性|先进性|核心价值|显著优势|可靠性|高效性|合理性)"
    ),
    # e.g., "引入<轻量化语义重排模型>成为突破...的核心抓手" / "构建<零信任鉴权网关>成为关键路径"
    re.compile(
        r"(?:引入|采用|构建|接入|升级|部署|设计)"
        r"(?P<ent>[\u4e00-\u9fffA-Za-z0-9_+./-]{3,22}?)"
        r"成为(?:突破|解决|应对|打通|提升|保障)[^，。！？\n]{2,18}的(?:核心抓手|关键路径|必然选择|重要举措|核心底座)"
    ),
)
_ZH_LEAD_PREFIX_STRIP_RE = re.compile(r"^(?:本次|该|这一|通过|借助|依托|利用|基于|引入|接入|采用)+")

# English promotional participial opener: "Leveraging X and Y, ..." / "Harnessing X, Y, and Z, ..."
_EN_PARTICIPIAL_SHELL_RE = re.compile(
    r"(?:^|[.!?]\s+)(?:Leveraging|Harnessing|Utilizing|Combining|Spearheading)\s+(?P<nps>[^,.\n]{6,110}),",
    flags=re.IGNORECASE,
)
_EN_PUFFERY_STOPWORDS = frozenset({
    "synergy", "seamless", "innovation", "cutting-edge", "holistic", "paradigm",
    "excellence", "capabilities", "solutions", "transformation", "ecosystem",
    "the", "and", "with", "for", "from", "into", "between", "across", "our", "its",
})


def _split_clauses(text: str) -> list[str]:
    clean = strip_fenced_code(text)
    return [c.strip() for c in _CLAUSE_SPLIT_RE.split(clean) if len(c.strip()) >= 2]


def extract_protected_entities(text: str) -> list[dict[str, Any]]:
    """Extract domain-agnostic technical/business entities trapped inside rhetorical shells."""
    clean = strip_fenced_code(text)
    rescued: list[dict[str, Any]] = []
    seen: set[str] = set()

    # 1. Chinese syntactic frame extraction (works on any engineering/business domain)
    for pat in _ZH_SHELL_ENTITY_PATTERNS:
        for m in pat.finditer(clean):
            raw_ent = _ZH_LEAD_PREFIX_STRIP_RE.sub("", m.group("ent").strip()).strip("的了与及和 ")
            if len(raw_ent) >= 3 and raw_ent not in seen:
                seen.add(raw_ent)
                # Core stem allows natural minor suffix variation (e.g. `轻量化语义重排模型` -> `语义重排模型` or `语义重排`)
                anchors = [raw_ent]
                if len(raw_ent) >= 6:
                    anchors.append(raw_ent[-5:])
                    anchors.append(raw_ent[:-2])
                rescued.append({
                    "entity": raw_ent,
                    "lang": "zh",
                    "match_any": list(dict.fromkeys(a for a in anchors if len(a) >= 3)),
                    "source_shell": m.group(0),
                })

    # 2. Chinese explicit proper-noun quotes 「...」 / 《...》
    for m in re.finditer(r"[「《]([^」》\n]{2,24})[」》]", clean):
        ent = m.group(1).strip()
        if ent not in seen:
            seen.add(ent)
            rescued.append({
                "entity": ent,
                "lang": "zh",
                "match_any": [ent],
                "source_shell": m.group(0),
            })

    # 3. English participial opener coordinated technical NPs (e.g. `multi-granular semantic representations`)
    for m in _EN_PARTICIPIAL_SHELL_RE.finditer(clean):
        np_chunk = m.group("nps")
        parts = [p.strip() for p in re.split(r"\s+and\s+|,\s*", np_chunk, flags=re.I) if len(p.strip()) >= 4]
        for np_phrase in parts:
            words = [
                w.lower()
                for w in re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}", np_phrase)
                if w.lower() not in _EN_PUFFERY_STOPWORDS
            ]
            if not words:
                continue
            key = np_phrase.lower()
            if key not in seen:
                seen.add(key)
                # Require at least the head technical word (or hyphenated compound) to survive in candidate
                head_word = words[-1]
                distinctive = [w for w in words if "-" in w or len(w) >= 6] or [head_word]
                rescued.append({
                    "entity": np_phrase,
                    "lang": "en",
                    "match_any": distinctive,
                    "require_head": head_word,
                    "source_shell": m.group(0),
                })

    return rescued


def verify_context_scopes(orig_text: str, cand_text: str) -> dict[str, Any]:
    """Run ConText clause-window negation, uncertainty, bound-direction, and rescued-entity checks."""
    errors: list[str] = []
    warnings: list[str] = []

    orig_clauses = _split_clauses(orig_text)
    cand_clauses = _split_clauses(cand_text)
    cand_lower = cand_text.lower()

    # 1. Ungrounded extreme / universal quantifier injection
    orig_ext = {w for w in _EXTREME_ESCALATION_WORDS if w.lower() in orig_text.lower()}
    cand_ext = {w for w in _EXTREME_ESCALATION_WORDS if w.lower() in cand_lower}
    added_ext = sorted(cand_ext - orig_ext)
    if added_ext:
        errors.append(
            f"[ConText Escalation] Candidate injected ungrounded extreme/universal modifier(s) {added_ext} absent from original."
        )

    # 2. Epistemic / uncertainty boundary conservation
    for group_label, synonyms in _EPISTEMIC_BOUNDARY_GROUPS:
        if any(s.lower() in orig_text.lower() for s in synonyms):
            if not any(s.lower() in cand_lower for s in synonyms):
                errors.append(
                    f"[ConText Uncertainty Loss] Epistemic/temporal boundary '{group_label}' was erased in rewrite."
                )

    # 3. Mild <-> Severe intensity contradiction & salient sharp-jump conservation
    has_mild_orig = any(w in orig_text.lower() for w in _MILD_DEGREE_CUES)
    has_severe_orig = any(w in orig_text.lower() for w in _SEVERE_DEGREE_CUES)
    has_severe_cand = any(w in cand_lower for w in _SEVERE_DEGREE_CUES)

    if has_mild_orig and not has_severe_orig and has_severe_cand:
        errors.append(
            "[ConText Intensity Flip] Original qualified change as mild/slight, but candidate escalated it to sharp/severe."
        )
    if "大幅" in orig_text and not any(w in cand_text for w in ("大幅", "显著", "明显")):
        # Check if the metric in the `大幅` clause was still retained in candidate
        sharp_clauses = [cl for cl in orig_clauses if "大幅" in cl]
        sharp_qs = [q.key for cl in sharp_clauses for q in extract_canonical_quantities(cl, include_tables=False)]
        cand_q_keys = {q.key for q in extract_canonical_quantities(cand_text, include_tables=False)}
        if not sharp_qs or any(k in cand_q_keys for k in sharp_qs):
            warnings.append(
                "[ConText Intensity Drift] Original emphasized a sharp jump ('大幅'), which was softened or omitted."
            )

    # 4. Clause-window Negation & Bound-Direction conservation around target quantities
    for o_cl in orig_clauses:
        o_qs = extract_canonical_quantities(o_cl, include_tables=False)
        o_neg = any(neg in o_cl.lower() for neg in _NEGATION_CUES)
        o_lower_b = _LOWER_BOUND_RE.search(o_cl) is not None
        o_upper_b = _UPPER_BOUND_RE.search(o_cl) is not None

        for oq in o_qs:
            matching_c_clauses = [
                c_cl for c_cl in cand_clauses
                if any(cq.key == oq.key for cq in extract_canonical_quantities(c_cl, include_tables=False))
            ]
            if not matching_c_clauses:
                continue

            # Check negation flip on quantitative finding (e.g. `无显著差异 (p = 0.41)` -> `显著差异 (p = 0.41)`)
            if o_neg:
                if not any(any(neg in c_cl.lower() for neg in _NEGATION_CUES) for c_cl in matching_c_clauses):
                    errors.append(
                        f"[ConText Negation Flip] Quantity '{oq.raw}' was in a negated scope ('{o_cl}'), "
                        "but negation disappeared in candidate."
                    )

            # Check inequality bound reversal (`不少于 6 个字` -> `6 个字以内` or `maintaining at 46.8ms` -> `stayed at 46.8ms`)
            if o_lower_b and not o_upper_b:
                if any(_UPPER_BOUND_RE.search(c_cl) and not _LOWER_BOUND_RE.search(c_cl) for c_cl in matching_c_clauses):
                    errors.append(
                        f"[ConText Bound Reversal] Lower bound ('>= / 不少于 / at least') around '{oq.raw}' flipped to upper bound."
                    )
            if o_upper_b and not o_lower_b:
                if any(_LOWER_BOUND_RE.search(c_cl) and not _UPPER_BOUND_RE.search(c_cl) for c_cl in matching_c_clauses):
                    errors.append(
                        f"[ConText Bound Reversal] Upper bound ('<= / 以内 / within') around '{oq.raw}' flipped to lower bound."
                    )
                if not _FALSE_STATIC_RE.search(o_cl) and any(_FALSE_STATIC_RE.search(c_cl) for c_cl in matching_c_clauses):
                    errors.append(
                        f"[ConText Temporal Distortion] '{oq.raw}' changed from compliance/bound ('maintaining/控制在') "
                        "to false static assertion ('stayed at / 保持不变')."
                    )

        # 4b. Qualitative (numberless) negated finding conservation (e.g. `未见内存泄漏` -> `出现了内存泄漏`)
        for zm in _ZH_QUAL_NEG_RE.finditer(o_cl):
            raw_t = zm.group("target").strip("的了。，； ")
            if raw_t.startswith(("难发现", "可或缺")):
                continue
            core_t = _ZH_MODIFIER_STRIP_RE.sub("", raw_t)
            head_t = core_t[-4:] if len(core_t) >= 4 else core_t
            if len(head_t) < 2:
                continue
            hit_c_clauses = [c_cl for c_cl in cand_clauses if head_t in c_cl]
            if hit_c_clauses:
                if not any(any(neg in c_cl.lower() for neg in _NEGATION_CUES) for c_cl in hit_c_clauses):
                    errors.append(
                        f"[ConText Qualitative Negation Flip] Negated finding '{o_cl}' flipped to affirmative in candidate."
                    )
            elif any(rk in head_t for rk in _CRITICAL_QUAL_RISK_NOUNS):
                errors.append(
                    f"[ConText Negated Safety Finding Dropped] Critical negated finding '{o_cl}' was omitted in candidate."
                )

        for em in _EN_QUAL_NEG_RE.finditer(o_cl):
            raw_et = em.group("target").strip().lower()
            if raw_et.startswith(("significant", "more", "less", "fewer", "longer", "only")):
                continue
            head_ew = raw_et.split()[-1].rstrip("s")
            if len(head_ew) < 3:
                continue
            hit_e_clauses = [c_cl for c_cl in cand_clauses if head_ew in c_cl.lower()]
            if hit_e_clauses:
                if not any(any(neg in c_cl.lower() for neg in _NEGATION_CUES) for c_cl in hit_e_clauses):
                    errors.append(
                        f"[ConText Qualitative Negation Flip] Negated finding '{o_cl}' flipped to affirmative in candidate."
                    )
            elif any(rk in raw_et for rk in _CRITICAL_QUAL_RISK_NOUNS):
                errors.append(
                    f"[ConText Negated Safety Finding Dropped] Critical negated finding '{o_cl}' was omitted in candidate."
                )

    # 5. Cross-domain rescued entities from rhetorical shells
    rescued_entities = extract_protected_entities(orig_text)
    dropped_entities: list[str] = []
    for item in rescued_entities:
        if item["lang"] == "zh":
            matched = any(tok in cand_text for tok in item["match_any"])
        else:
            head_ok = re.search(rf"\b{re.escape(item['require_head'])}\w*\b", cand_lower) is not None
            mod_ok = any(re.search(rf"\b{re.escape(tok)}\w*\b", cand_lower) is not None for tok in item["match_any"])
            matched = head_ok and mod_ok
        if not matched:
            dropped_entities.append(item["entity"])
            errors.append(
                f"[Rescued Entity Dropped] Domain concept '{item['entity']}' (inside '{item['source_shell']}') "
                "was erased; strip the promotional shell while keeping the technical concept."
            )

    return {
        "passed": len(errors) == 0,
        "rescued_entities": [x["entity"] for x in rescued_entities],
        "dropped_entities": dropped_entities,
        "blocking_errors": errors,
        "warnings": warnings,
    }


def is_nli_available() -> bool:
    try:
        import torch  # noqa: F401
        import transformers  # noqa: F401
        return True
    except ImportError:
        return False


def _score_nli_pairs(pairs: list[tuple[str, str]]) -> list[dict[str, float]]:
    if not pairs:
        return []
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    if "nli" not in _NLI_CACHE:
        tok = AutoTokenizer.from_pretrained(NLI_MODEL_ID)
        mdl = AutoModelForSequenceClassification.from_pretrained(NLI_MODEL_ID)
        mdl.eval()
        device = "cuda" if torch.cuda.is_available() else "cpu"
        mdl.to(device)
        id2label = {int(k): v.lower() for k, v in mdl.config.id2label.items()}
        ent_idx = next(i for i, name in id2label.items() if "entail" in name)
        neu_idx = next(i for i, name in id2label.items() if "neutral" in name)
        con_idx = next(i for i, name in id2label.items() if "contradict" in name)
        _NLI_CACHE["nli"] = (tok, mdl, device, ent_idx, neu_idx, con_idx)

    tok, mdl, device, ent_idx, neu_idx, con_idx = _NLI_CACHE["nli"]
    out: list[dict[str, float]] = []
    with torch.no_grad():
        for start in range(0, len(pairs), 16):
            batch = pairs[start : start + 16]
            enc = tok(
                [p for p, _ in batch],
                [h for _, h in batch],
                padding=True,
                truncation=True,
                max_length=512,
                return_tensors="pt",
            ).to(device)
            probs = torch.softmax(mdl(**enc).logits, dim=-1).detach().cpu().tolist()
            for row in probs:
                out.append({
                    "entailment": round(float(row[ent_idx]), 4),
                    "neutral": round(float(row[neu_idx]), 4),
                    "contradiction": round(float(row[con_idx]), 4),
                })
    return out


def verify_optional_bidirectional_nli(orig_text: str, cand_text: str) -> dict[str, Any]:
    """Opt-in sentence/clause bidirectional NLI check (checks ALL subclauses including numeric ones)."""
    if not is_nli_available():
        return {"enabled": False, "passed": True, "blocking_errors": []}

    cand_clauses = [c for c in _split_clauses(cand_text) if len(c) >= 6]
    if not cand_clauses:
        return {"enabled": True, "passed": True, "blocking_errors": []}

    scores = _score_nli_pairs([(orig_text, cl) for cl in cand_clauses])
    errors: list[str] = []
    details: list[dict[str, Any]] = []
    for cl, sc in zip(cand_clauses, scores):
        details.append({"clause": cl, **sc})
        if sc["entailment"] < 0.15 and sc["contradiction"] >= 0.65:
            errors.append(
                f"[NLI Contradiction] Clause '{cl}' contradicts source paragraph (P_contradict={sc['contradiction']:.2f})."
            )
        elif sc["entailment"] < 0.05 and sc["neutral"] >= 0.88:
            errors.append(
                f"[NLI Ungrounded Addition] Clause '{cl}' has no support in source paragraph (P_entail={sc['entailment']:.3f})."
            )

    return {
        "enabled": True,
        "passed": len(errors) == 0,
        "blocking_errors": errors,
        "clause_scores": details,
    }
