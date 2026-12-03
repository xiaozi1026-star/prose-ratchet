"""Canonical bilingual quantity/dimension normalization, metric attribution, and polarity guard.

Design references:
- Dimensional `(scale_factor, dimension)` tuple normalization inspired by `hgrecco/pint` and UCUM,
  implemented in pure Python stdlib (`decimal.Decimal` + `unicodedata.normalize('NFKC')`).
- Bilingual numeral & magnitude scaling (`万/亿` <-> `k/M/B`, small Chinese numerals `三个 == 3 个`,
  ISO-8601 dates `2026-10-08 == 2026 年 10 月 8 日`) inspired by `WeTextProcessing` & `cn2an`.
- Exempts discourse meta-enumeration counts inside deleted colon-totalizer headers to prevent
  style-vs-fact deadlocks, and binds quantities to nearest metric subjects to catch cross-swaps.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re
from typing import Any
import unicodedata

_FENCED_CODE_RE = re.compile(r"(?ms)^(\s*)(`{3,}|~{3,}).*?^\1\2\s*$")
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_MD_LINK_URL_RE = re.compile(r"(\]\()([^)\s]+)(\))")

_TECH_IDENTIFIER_RE = re.compile(
    r"(?<![A-Za-z0-9_@.-])"
    r"(?:v\d+(?:\.\d+){1,3}(?:-[A-Za-z0-9.]+)?"
    r"|[A-Za-z][A-Za-z0-9_-]*@\d+"
    r"|[A-Za-z][A-Za-z0-9._-]*[A-Za-z0-9])"
    r"(?![A-Za-z0-9_@.-])"
)

_PURE_QUANTITY_UNIT_ID_RE = re.compile(
    r"\d+(?:\.\d+)?(?:-?(?:ms|us|ns|s|sec|secs|min|mins|h|hr|hrs|d|day|days|week|weeks|"
    r"month|months|year|years|bps|pp|bytes?|B|KB|MB|GB|TB|PB|QPS|RPS|TPS|Hz|kHz|MHz|GHz|k|K|m|M|b|x|X))",
    flags=re.IGNORECASE,
)

# Full date patterns: `2026-10-08` / `2026/10/08` <-> `2026 年 10 月 8 日`
_ISO_DATE_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?P<y>19\d{2}|20\d{2})[-/.](?P<m>0?[1-9]|1[0-2])[-/.](?P<d>0?[1-9]|[12]\d|3[01])(?![A-Za-z0-9_])"
)
_ZH_FULL_DATE_RE = re.compile(
    r"(?P<y>19\d{2}|20\d{2})\s*年\s*(?P<m>0?[1-9]|1[0-2])\s*月\s*(?P<d>0?[1-9]|[12]\d|3[01])\s*[日号]"
)

_ZH_SMALL_NUM_MAP: dict[str, int] = {
    "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}
_ZH_SMALL_QUANT_RE = re.compile(
    r"(?<![一二两三四五六七八九十百千万亿])"
    r"(十[一二三四五六七八九]?|[一二两三四五六七八九]十[一二三四五六七八九]?|[零一二两三四五六七八九十])"
    r"\s*(个百分点|百分点|个字|字符|字|小时|分钟|秒|天|日|周|个月|年|倍|层|轮|个|次|条|项|处|台|位|名|种|类|家|份|段|点|步)"
)

_MAGNITUDE_MULTIPLIERS: dict[str, Decimal] = {
    "十": Decimal("10"),
    "百": Decimal("100"),
    "千": Decimal("1000"),
    "万": Decimal("10000"),
    "亿": Decimal("100000000"),
    "k": Decimal("1000"),
    "m": Decimal("1000000"),
    "b": Decimal("1000000000"),
    "thousand": Decimal("1000"),
    "million": Decimal("1000000"),
    "billion": Decimal("1000000000"),
}

# Pint-style dimensional table: unit_token -> (scale_factor_to_base, canonical_dimension_id)
_DIMENSIONAL_UNITS: dict[str, tuple[Decimal, str]] = {
    "%": (Decimal("1"), "%"),
    "pp": (Decimal("1"), "pp"),
    "percentage point": (Decimal("1"), "pp"),
    "percentage points": (Decimal("1"), "pp"),
    "个百分点": (Decimal("1"), "pp"),
    "百分点": (Decimal("1"), "pp"),
    "bps": (Decimal("1"), "bps"),
    # Time dimension -> canonical base: milliseconds (`dim_time_ms`)
    "ns": (Decimal("0.000001"), "dim_time_ms"),
    "us": (Decimal("0.001"), "dim_time_ms"),
    "μs": (Decimal("0.001"), "dim_time_ms"),
    "ms": (Decimal("1"), "dim_time_ms"),
    "毫秒": (Decimal("1"), "dim_time_ms"),
    "millisecond": (Decimal("1"), "dim_time_ms"),
    "milliseconds": (Decimal("1"), "dim_time_ms"),
    "s": (Decimal("1000"), "dim_time_ms"),
    "sec": (Decimal("1000"), "dim_time_ms"),
    "secs": (Decimal("1000"), "dim_time_ms"),
    "second": (Decimal("1000"), "dim_time_ms"),
    "seconds": (Decimal("1000"), "dim_time_ms"),
    "秒": (Decimal("1000"), "dim_time_ms"),
    "min": (Decimal("60000"), "dim_time_ms"),
    "mins": (Decimal("60000"), "dim_time_ms"),
    "minute": (Decimal("60000"), "dim_time_ms"),
    "minutes": (Decimal("60000"), "dim_time_ms"),
    "分钟": (Decimal("60000"), "dim_time_ms"),
    "h": (Decimal("3600000"), "dim_time_ms"),
    "hr": (Decimal("3600000"), "dim_time_ms"),
    "hrs": (Decimal("3600000"), "dim_time_ms"),
    "hour": (Decimal("3600000"), "dim_time_ms"),
    "hours": (Decimal("3600000"), "dim_time_ms"),
    "小时": (Decimal("3600000"), "dim_time_ms"),
    "d": (Decimal("86400000"), "dim_time_ms"),
    "day": (Decimal("86400000"), "dim_time_ms"),
    "days": (Decimal("86400000"), "dim_time_ms"),
    "天": (Decimal("86400000"), "dim_time_ms"),
    "week": (Decimal("604800000"), "dim_time_ms"),
    "weeks": (Decimal("604800000"), "dim_time_ms"),
    "周": (Decimal("604800000"), "dim_time_ms"),
    "星期": (Decimal("604800000"), "dim_time_ms"),
    # Calendar components
    "日": (Decimal("1"), "day_of_month"),
    "月": (Decimal("1"), "month_of_year"),
    "个月": (Decimal("1"), "duration_month"),
    "month": (Decimal("1"), "duration_month"),
    "months": (Decimal("1"), "duration_month"),
    "year": (Decimal("1"), "duration_year"),
    "years": (Decimal("1"), "duration_year"),
    "年": (Decimal("1"), "duration_year"),
    # Data storage IEC dimension -> canonical base: Byte (`dim_storage_byte`, 1024-base)
    "b": (Decimal("1"), "dim_storage_byte"),
    "byte": (Decimal("1"), "dim_storage_byte"),
    "bytes": (Decimal("1"), "dim_storage_byte"),
    "字节": (Decimal("1"), "dim_storage_byte"),
    "kb": (Decimal("1024"), "dim_storage_byte"),
    "mb": (Decimal("1048576"), "dim_storage_byte"),
    "gb": (Decimal("1073741824"), "dim_storage_byte"),
    "tb": (Decimal("1099511627776"), "dim_storage_byte"),
    "pb": (Decimal("1125899906842624"), "dim_storage_byte"),
    # Throughput & frequency -> base Hz / ops
    "qps": (Decimal("1"), "qps"),
    "rps": (Decimal("1"), "rps"),
    "tps": (Decimal("1"), "tps"),
    "hz": (Decimal("1"), "dim_freq_hz"),
    "khz": (Decimal("1000"), "dim_freq_hz"),
    "mhz": (Decimal("1000000"), "dim_freq_hz"),
    "ghz": (Decimal("1000000000"), "dim_freq_hz"),
    # Ratios, text length, currencies
    "x": (Decimal("1"), "x"),
    "倍": (Decimal("1"), "x"),
    "个字": (Decimal("1"), "char_unit"),
    "字": (Decimal("1"), "char_unit"),
    "字符": (Decimal("1"), "char_unit"),
    "层": (Decimal("1"), "layer_unit"),
    "轮": (Decimal("1"), "round_unit"),
    "$": (Decimal("1"), "usd"),
    "usd": (Decimal("1"), "usd"),
    "¥": (Decimal("1"), "cny"),
    "￥": (Decimal("1"), "cny"),
    "元": (Decimal("1"), "cny"),
    "€": (Decimal("1"), "eur"),
    "£": (Decimal("1"), "gbp"),
    # Generic count classifiers normalize to dimensionless count `""`
    "次": (Decimal("1"), ""),
    "个": (Decimal("1"), ""),
    "条": (Decimal("1"), ""),
    "项": (Decimal("1"), ""),
    "处": (Decimal("1"), ""),
    "台": (Decimal("1"), ""),
    "位": (Decimal("1"), ""),
    "名": (Decimal("1"), ""),
    "种": (Decimal("1"), ""),
    "类": (Decimal("1"), ""),
    "家": (Decimal("1"), ""),
    "份": (Decimal("1"), ""),
    "篇": (Decimal("1"), ""),
    "段": (Decimal("1"), ""),
    "点": (Decimal("1"), ""),
    "步": (Decimal("1"), ""),
}

_QUANTITY_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_.])"
    r"(?:(?P<currency>[$¥￥€£])\s*)?"
    r"(?:(?P<sign>[+-])\s*)?"
    r"(?P<num>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
    r"(?:\s*(?P<mag>million|billion|thousand|[万亿千百kKmMbB])(?![A-Za-z]))?"
    r"(?:(?:\s*|-)(?P<unit>"
    r"percentage\s+points?|个百分点|百分点|pp|bps|"
    r"milliseconds?|seconds?|minutes?|hours?|days?|weeks?|months?|years?|"
    r"ms|us|μs|ns|secs?|mins?|hrs?|"
    r"bytes?|KB|MB|GB|TB|PB|B|QPS|RPS|TPS|GHz|MHz|kHz|Hz|USD|"
    r"字节|毫秒|分钟|小时|个月|个字|字符|"
    r"[%shd秒天日周月年字倍层轮元次个条项处台位名种类家份篇段点步xX]"
    r")(?![A-Za-z]))?",
)

# Discourse meta-enumeration header count (e.g. `存在 2 处风险：`, `以下三个方面：`)
_META_ENUM_HEADER_RE = re.compile(
    r"(?:存在|有|包含|分为|以下|如下|共|面临|总结为|归纳为)\s*"
    r"(?:\d+|[一二两三四五六七八九十]+)\s*"
    r"(?:处|个|点|项|条|大|类|种|方面|维度|问题|风险|约束|建议|挑战)"
    r"[^。！？!?\n]{0,12}[：:]"
)

# Metric subject anchors for nearest-left attribution check (prevents `CTR 19.05%, CVR 4.86%` cross-swaps)
_METRIC_SUBJECT_RE = re.compile(
    r"(?:\b(?:CTR|CVR|NDCG@\d+|Recall@\d+|MRR|MAP|AUC|GMV|ARPU|ARPPU|ROI|ROAS|CPA|CPC|CPM|"
    r"P999|P99|P95|P90|P50|QPS|RPS|TPS|IOPS|SLA|SLO|SRM|DAU|MAU|ARR|MRR|NRR)\b"
    r"|(?:点击率|转化率|留存率|超时率|错误率|丢包率|命中率|召回率|准确率|吞吐量|曝光占比|客单价|毛利率))"
)
_METRIC_SYNONYM_CANON: dict[str, str] = {
    "点击率": "CTR",
    "ctr": "CTR",
    "转化率": "CVR",
    "cvr": "CVR",
    "吞吐量": "THROUGHPUT",
    "qps": "QPS",
}

_UPWARD_CUE_RE = re.compile(
    r"(?:提升|增长|上涨|升至|升到|涨至|涨到|提高|增加|增幅|涨幅|攀升|扩量|上调|高出|"
    r"boost(?:ed|s)?|rais(?:ed|es)|increas(?:ed|es)|grew|rose|up\s+by|gain(?:ed)?)"
    r"[^，,。；;！？!?\n]{0,16}$",
    re.IGNORECASE,
)
_DOWNWARD_CUE_RE = re.compile(
    r"(?:下降|回落|下跌|掉了|减少|降低|缩水|下滑|跌幅|降幅|下调|压在|压到|低了|"
    r"drop(?:ped|s)?|decreas(?:ed|es)|fell|declin(?:ed|es)|down\s+by|reduc(?:ed|es)|cut(?:\s+\w+)*\s+by)"
    r"[^，,。；;！？!?\n]{0,16}$",
    re.IGNORECASE,
)
_NEGATED_CHANGE_RE = re.compile(r"(?:未|没|无|not|no|never)[^，,。；;\n]{0,6}$", re.IGNORECASE)

_REL_BASIS_PCT_RE = re.compile(
    r"(?:相对(?:增幅|提升|增长|涨幅|变化|下降|回落|降低)|relative\s+(?:increase|gain|lift|drop|change))"
    r"[^，,。；;（）()\n]{0,12}?([+-]?\d+(?:\.\d+)?%)",
    re.IGNORECASE,
)
_ABS_BASIS_PCT_RE = re.compile(
    r"(?:(?:绝对(?:增幅|提升|变化|相差)|百分点)[^，,。；;（）()\n]{0,12}?([+-]?\d+(?:\.\d+)?(?:%|pp)?)"
    r"|([+-]?\d+(?:\.\d+)?)\s*(?:个百分点|百分点|pp)\b)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class CanonicalQuantity:
    raw: str
    value: Decimal
    unit: str
    polarity: int  # +1 upward, -1 downward, 0 neutral/level
    is_meta_count: bool = False
    metric_anchor: str = ""

    @property
    def key(self) -> tuple[Decimal, str]:
        return (self.value.normalize(), self.unit)


def strip_fenced_code(text: str) -> str:
    return _FENCED_CODE_RE.sub("", text)


def strip_tables_and_code(text: str) -> str:
    no_code = strip_fenced_code(text)
    return "\n".join(ln for ln in no_code.splitlines() if not ln.strip().startswith("|"))


def extract_inline_code_spans(text: str) -> set[str]:
    prose_only = strip_fenced_code(text)
    return {m.group(1).strip() for m in _INLINE_CODE_RE.finditer(prose_only) if m.group(1).strip()}


_SPACED_UNIT_ACRONYMS = {
    "b", "kb", "mb", "gb", "tb", "pb", "usd", "eur", "gbp", "cny",
    "hz", "khz", "mhz", "ghz", "ms", "us", "ns", "pp", "bps",
}


def extract_tech_identifiers(text: str) -> set[str]:
    prose_only = _MD_LINK_URL_RE.sub(r"\1 \3", strip_fenced_code(text))
    tokens: set[str] = set()
    for m in _TECH_IDENTIFIER_RE.finditer(prose_only):
        tok = m.group(0)
        if _PURE_QUANTITY_UNIT_ID_RE.fullmatch(tok):
            continue
        if tok.lower() in _SPACED_UNIT_ACRONYMS and re.search(r"\d[kKmMbB]?\s*$", prose_only[: m.start()]):
            continue
        upper_count = sum(1 for c in tok if c.isupper())
        has_internal_upper = any(c.isupper() for c in tok[1:])
        has_digit_or_sym = any(c.isdigit() or c in "@." for c in tok)
        if upper_count >= 2 or has_internal_upper or has_digit_or_sym:
            tokens.add(tok)
    return tokens


def _parse_zh_small_int(s: str) -> int | None:
    if s in _ZH_SMALL_NUM_MAP:
        return _ZH_SMALL_NUM_MAP[s]
    if s.startswith("十") and len(s) == 2 and s[1] in _ZH_SMALL_NUM_MAP:
        return 10 + _ZH_SMALL_NUM_MAP[s[1]]
    if "十" in s:
        parts = s.split("十", 1)
        tens = _ZH_SMALL_NUM_MAP.get(parts[0], 0)
        ones = _ZH_SMALL_NUM_MAP.get(parts[1], 0) if parts[1] else 0
        if tens:
            return tens * 10 + ones
    return None


def _mask_non_quantity_spans(text: str) -> str:
    chars = list(text)

    def _blank_matches(pattern: re.Pattern[str], predicate=None) -> None:
        cur = "".join(chars)
        for m in pattern.finditer(cur):
            if predicate is not None and not predicate(m):
                continue
            for idx in range(m.start(), m.end()):
                if chars[idx] != "\n":
                    chars[idx] = " "

    _blank_matches(_FENCED_CODE_RE)
    _blank_matches(_INLINE_CODE_RE)
    _blank_matches(_MD_LINK_URL_RE)

    def _is_true_id(m: re.Match[str]) -> bool:
        tok = m.group(0)
        if _PURE_QUANTITY_UNIT_ID_RE.fullmatch(tok):
            return False
        return any(c.isalpha() for c in tok) and any(c.isdigit() for c in tok)

    _blank_matches(_TECH_IDENTIFIER_RE, predicate=_is_true_id)
    _blank_matches(re.compile(r"(?m)^\s*(?:#{1,6}\s+\d+(?:\.\d+)*\.?|\d+[.)](?=\s))"))
    return "".join(chars)


def _infer_polarity(prefix_window: str, explicit_sign: str | None, unit: str) -> int:
    if explicit_sign == "+":
        return 1
    if explicit_sign == "-":
        return -1
    if unit in ("%", "pp", "bps"):
        clause_tail = re.split(r"[，,。；;！？!?\n]", prefix_window)[-1]
        if not _NEGATED_CHANGE_RE.search(clause_tail):
            if _DOWNWARD_CUE_RE.search(clause_tail):
                return -1
            if _UPWARD_CUE_RE.search(clause_tail):
                return 1
    return 0


def _canon_metric_name(raw_m: str) -> str:
    return _METRIC_SYNONYM_CANON.get(raw_m.lower(), _METRIC_SYNONYM_CANON.get(raw_m, raw_m.upper()))


_RIGHT_PRENOMINAL_METRIC_RE = re.compile(
    r"^\s*(?:的\s*|of\s+|for\s+)?(?P<m>" + _METRIC_SUBJECT_RE.pattern + r")",
    flags=re.IGNORECASE,
)
_CLAUSE_DELIM_RE = re.compile(r"[。！？；;，\n]|(?<!\d),|,(?!\d)")
_RESPECTIVELY_RE = re.compile(r"(?:分别|各自|\brespectively\b)", flags=re.IGNORECASE)
_COMMA_BEFORE_RESPECTIVELY_RE = re.compile(r",\s*(?=respectively\b)", flags=re.IGNORECASE)


def _nearest_metric_anchor(full_text: str, start_pos: int, end_pos: int) -> str:
    """Resolve metric subject for a quantity at `[start_pos, end_pos)` without cross-comma bleed.

    1. Check immediate right-hand prenominal head (`低于 55.0ms 的 SLA 红线` -> `SLA`);
    2. Otherwise look left within the SAME comma sub-clause (ignoring thousands-separator commas like `1,200`).
    """
    right_slice = full_text[end_pos : min(len(full_text), end_pos + 20)]
    rm = _RIGHT_PRENOMINAL_METRIC_RE.match(right_slice)
    if rm:
        return _canon_metric_name(rm.group("m"))

    prefix = full_text[:start_pos]
    delims = list(_CLAUSE_DELIM_RE.finditer(prefix))
    clause_start = delims[-1].end() if delims else 0
    window = full_text[clause_start:start_pos]
    matches = list(_METRIC_SUBJECT_RE.finditer(window))
    if not matches:
        return ""
    return _canon_metric_name(matches[-1].group(0))


def _resolve_unit(unit_raw: str, curr_raw: str) -> tuple[Decimal, str]:
    if unit_raw:
        u_key = re.sub(r"\s+", " ", unit_raw.lower())
        if u_key in _DIMENSIONAL_UNITS:
            return _DIMENSIONAL_UNITS[u_key]
        if unit_raw in _DIMENSIONAL_UNITS:
            return _DIMENSIONAL_UNITS[unit_raw]
        return (Decimal("1"), u_key)
    if curr_raw:
        c_key = curr_raw.lower()
        return _DIMENSIONAL_UNITS.get(c_key, (Decimal("1"), c_key))
    return (Decimal("1"), "")


def extract_canonical_quantities(text: str, include_tables: bool = True) -> list[CanonicalQuantity]:
    """Extract normalized quantities with dimensional conversion, ISO date matching, and meta-count tagging."""
    norm_txt = unicodedata.normalize("NFKC", text)
    if not include_tables:
        norm_txt = "\n".join(ln for ln in norm_txt.splitlines() if not ln.strip().startswith("|"))

    # Identify discourse meta-enumeration header spans (`存在 2 处风险：`) on unmasked text
    meta_spans = [(m.start(), m.end()) for m in _META_ENUM_HEADER_RE.finditer(norm_txt)]

    masked = _mask_non_quantity_spans(norm_txt)
    items: list[CanonicalQuantity] = []
    occupied: list[tuple[int, int]] = []

    def _overlaps(s: int, e: int) -> bool:
        return any(not (e <= os_ or s >= oe_) for os_, oe_ in occupied)

    # 1. Full ISO / Chinese calendar dates (`2026-10-08` == `2026 年 10 月 8 日`)
    for date_pat in (_ISO_DATE_RE, _ZH_FULL_DATE_RE):
        for m in date_pat.finditer(masked):
            if _overlaps(m.start(), m.end()):
                continue
            y, mo, d = int(m.group("y")), int(m.group("m")), int(m.group("d"))
            canonical_ymd = Decimal(f"{y:04d}{mo:02d}{d:02d}")
            items.append(
                CanonicalQuantity(
                    raw=m.group(0).strip(),
                    value=canonical_ymd,
                    unit="iso_date",
                    polarity=0,
                )
            )
            occupied.append((m.start(), m.end()))

    # 2. Arabic numeric quantities with Pint-style dimensional scaling
    for m in _QUANTITY_TOKEN_RE.finditer(masked):
        if _overlaps(m.start(), m.end()):
            continue
        sign = m.group("sign")
        if sign == "-" and m.start() > 0 and masked[m.start() - 1].isascii() and masked[m.start() - 1].isalnum():
            continue

        num_str = m.group("num").replace(",", "")
        mag_raw = (m.group("mag") or "").strip()
        unit_raw = (m.group("unit") or "").strip()
        curr_raw = (m.group("currency") or "").strip()

        try:
            val = Decimal(num_str)
        except InvalidOperation:
            continue

        if mag_raw:
            # Disambiguate single-letter `B`: `$64B` / `64B USD` / `64B 元` = billion (10^9), whereas bare `64B` = 64 bytes!
            if mag_raw in ("B", "b") and not curr_raw and not unit_raw:
                unit_raw = "b"
                mag_raw = ""
            else:
                mult = _MAGNITUDE_MULTIPLIERS.get(mag_raw.lower()) or _MAGNITUDE_MULTIPLIERS.get(mag_raw)
                if mult is not None:
                    val = val * mult

        unit_scale, canon_dim = _resolve_unit(unit_raw, curr_raw)
        val = val * unit_scale

        if (
            not canon_dim
            and not unit_raw
            and not mag_raw
            and not sign
            and "." not in num_str
            and val < 10
        ):
            prefix_2 = norm_txt[max(0, m.start() - 2) : m.start()]
            if any(ch in prefix_2 for ch in ("第", "步骤", "阶段")):
                continue

        is_meta = any(m.start() >= ms and m.end() <= me for ms, me in meta_spans)
        prefix_win = masked[max(0, m.start() - 24) : m.start()]
        polarity = _infer_polarity(prefix_win, sign, canon_dim)
        anchor = _nearest_metric_anchor(norm_txt, m.start(), m.end())

        items.append(
            CanonicalQuantity(
                raw=m.group(0).strip(),
                value=val,
                unit=canon_dim,
                polarity=polarity,
                is_meta_count=is_meta,
                metric_anchor=anchor,
            )
        )
        occupied.append((m.start(), m.end()))

    # 3. Chinese small-numeral quantifiers (`三个模块` == `3 个模块`, `七天` == `7 天`)
    for m in _ZH_SMALL_QUANT_RE.finditer(masked):
        if _overlaps(m.start(), m.end()):
            continue
        zh_num, zh_unit = m.group(1), m.group(2)
        parsed_int = _parse_zh_small_int(zh_num)
        if parsed_int is None:
            continue
        unit_scale, canon_dim = _resolve_unit(zh_unit, "")
        is_meta = any(m.start() >= ms and m.end() <= me for ms, me in meta_spans)
        items.append(
            CanonicalQuantity(
                raw=m.group(0).strip(),
                value=Decimal(parsed_int) * unit_scale,
                unit=canon_dim,
                polarity=0,
                is_meta_count=is_meta,
                metric_anchor=_nearest_metric_anchor(norm_txt, m.start(), m.end()),
            )
        )
        occupied.append((m.start(), m.end()))

    # 4. Resolve parallel `分别 / respectively` sub-clauses (`CTR 与 CVR 分别升至 19.05% 与 4.86%`)
    if _RESPECTIVELY_RE.search(norm_txt) and len(items) >= 2:
        # Mask serial/adverbial comma immediately before `respectively` (`19.05% and 4.86%, respectively`) keeping length exact
        delim_scan_txt = _COMMA_BEFORE_RESPECTIVELY_RE.sub(lambda m: " " * len(m.group(0)), norm_txt)
        prop_spans: list[tuple[int, int]] = []
        p_start = 0
        for pm in _CLAUSE_DELIM_RE.finditer(delim_scan_txt):
            prop_spans.append((p_start, pm.start()))
            p_start = pm.end()
        if p_start < len(norm_txt):
            prop_spans.append((p_start, len(norm_txt)))

        ordered_occ = sorted(enumerate(occupied), key=lambda x: x[1][0])
        for ps, pe in prop_spans:
            prop_txt = norm_txt[ps:pe]
            if not _RESPECTIVELY_RE.search(prop_txt):
                continue
            prop_metrics = list(dict.fromkeys(_canon_metric_name(mm.group(0)) for mm in _METRIC_SUBJECT_RE.finditer(prop_txt)))
            prop_q_indices = [idx for idx, (qs, qe) in ordered_occ if qs >= ps and qe <= pe and items[idx].unit != "iso_date"]
            if len(prop_metrics) >= 2 and len(prop_metrics) == len(prop_q_indices):
                for q_i, m_name in zip(prop_q_indices, prop_metrics):
                    old_q = items[q_i]
                    items[q_i] = CanonicalQuantity(
                        raw=old_q.raw,
                        value=old_q.value,
                        unit=old_q.unit,
                        polarity=old_q.polarity,
                        is_meta_count=old_q.is_meta_count,
                        metric_anchor=m_name,
                    )
            elif len(prop_metrics) >= 2:
                # Clear single-metric bleed when 2+ metrics map to multiple baselines+targets (e.g. 2 metrics -> 4 numbers)
                for q_i in prop_q_indices:
                    old_q = items[q_i]
                    items[q_i] = CanonicalQuantity(
                        raw=old_q.raw,
                        value=old_q.value,
                        unit=old_q.unit,
                        polarity=old_q.polarity,
                        is_meta_count=old_q.is_meta_count,
                        metric_anchor="",
                    )

    return items


def check_metric_basis_conservation(original: str, candidate: str) -> list[str]:
    orig_prose = unicodedata.normalize("NFKC", strip_tables_and_code(original))
    cand_prose = unicodedata.normalize("NFKC", strip_tables_and_code(candidate))
    errors: list[str] = []

    for m in _REL_BASIS_PCT_RE.finditer(orig_prose):
        raw_pct = m.group(1)
        unsigned_pct = raw_pct.lstrip("+-")
        if unsigned_pct in cand_prose:
            has_rel = (
                re.search(rf"(?:相对|relative)[^。！？!?\n]{{0,22}}{re.escape(unsigned_pct)}", cand_prose, re.I) is not None
                or re.search(rf"{re.escape(unsigned_pct)}[^，,。；;\n]{{0,12}}(?:相对|relative)", cand_prose, re.I) is not None
            )
            if not has_rel:
                errors.append(
                    f"Statistical basis dropped for '{raw_pct}': original specified '相对/relative'; "
                    "preserve explicit basis so it is not confused with percentage points (pp)."
                )

    for m in _ABS_BASIS_PCT_RE.finditer(orig_prose):
        raw_tok = m.group(1) or m.group(2) or ""
        unsigned_num = re.sub(r"(?:%|pp)$", "", raw_tok.lstrip("+-"), flags=re.I)
        if unsigned_num and unsigned_num in cand_prose:
            has_abs = (
                re.search(rf"(?:绝对|百分点|absolute)[^。！？!?\n]{{0,20}}{re.escape(unsigned_num)}", cand_prose, re.I) is not None
                or re.search(rf"{re.escape(unsigned_num)}\s*(?:个百分点|百分点|pp)\b", cand_prose, re.I) is not None
            )
            if not has_abs:
                errors.append(
                    f"Statistical basis dropped for '{unsigned_num}': original specified percentage points ('pp/百分点/绝对'); "
                    "do not collapse into an unqualified percentage."
                )

    return errors


_TRANSITION_PAIR_RE = re.compile(
    r"(?:由|从|from)\s*([^，,。；;]{1,24}?)\s*"
    r"(?:提升至|提升到|提高到|提高至|升至|升到|涨至|涨到|增长至|增长到|攀升至|降至|降到|回落至|回落到|下跌至|to)\s*"
    r"([^，,。；;（(]{1,24})",
    re.IGNORECASE,
)


def _check_baseline_transition_reversal(orig_text: str, cand_text: str) -> list[str]:
    errors: list[str] = []
    orig_pairs: set[tuple[Decimal, Decimal]] = set()
    for m in _TRANSITION_PAIR_RE.finditer(orig_text):
        q1 = extract_canonical_quantities(m.group(1), include_tables=False)
        q2 = extract_canonical_quantities(m.group(2), include_tables=False)
        if q1 and q2 and q1[-1].value != q2[0].value:
            orig_pairs.add((q1[-1].value.normalize(), q2[0].value.normalize()))

    for m in _TRANSITION_PAIR_RE.finditer(cand_text):
        q1 = extract_canonical_quantities(m.group(1), include_tables=False)
        q2 = extract_canonical_quantities(m.group(2), include_tables=False)
        if q1 and q2:
            a, b = q1[-1].value.normalize(), q2[0].value.normalize()
            if (b, a) in orig_pairs and (a, b) not in orig_pairs:
                errors.append(
                    f"Baseline/treatment values swapped: original transitioned {b} -> {a}, but candidate wrote {a} -> {b}."
                )
    return errors


def _check_metric_attribution_swaps(orig_qs: list[CanonicalQuantity], cand_qs: list[CanonicalQuantity]) -> list[str]:
    """Catch cross-swapping values between distinct named metrics (e.g., `CTR 19.05%, CVR 4.86%` -> `CTR 4.86%, CVR 19.05%`)."""
    orig_by_metric: dict[str, set[tuple[Decimal, str]]] = {}
    for q in orig_qs:
        if q.metric_anchor:
            orig_by_metric.setdefault(q.metric_anchor, set()).add(q.key)

    if len(orig_by_metric) < 2:
        return []

    errors: list[str] = []
    for cq in cand_qs:
        m_cand = cq.metric_anchor
        if not m_cand or m_cand not in orig_by_metric:
            continue
        if cq.key in orig_by_metric[m_cand]:
            continue
        # Check if `cq.key` originally belonged exclusively to a DIFFERENT metric `m_other`!
        other_owners = [m_other for m_other, keys in orig_by_metric.items() if m_other != m_cand and cq.key in keys]
        if other_owners:
            errors.append(
                f"Metric-value misattribution: '{cq.raw}' belonged to {other_owners[0]} in original, "
                f"but became bound to {m_cand} in candidate."
            )
    return errors


def compare_quantities(
    orig_text: str,
    cand_text: str,
    adjacent_table_text: str = "",
    allow_table_dedup: bool = True,
    include_tables: bool = False,
) -> dict[str, Any]:
    orig_qs = extract_canonical_quantities(orig_text, include_tables=include_tables)
    cand_qs = extract_canonical_quantities(cand_text, include_tables=include_tables)
    table_qs = extract_canonical_quantities(adjacent_table_text, include_tables=True) if adjacent_table_text else []
    table_keys = {q.key for q in table_qs}

    cand_pool = list(cand_qs)
    missing: list[str] = []
    deduped_in_table: list[str] = []
    exempted_meta_counts: list[str] = []
    polarity_flips: list[str] = []

    for oq in orig_qs:
        exact_idx = next(
            (
                i
                for i, cq in enumerate(cand_pool)
                if cq.key == oq.key
                and (oq.polarity == 0 or cq.polarity == 0 or cq.polarity == oq.polarity)
                and not (oq.polarity == -1 and cq.polarity != -1)
                and not (oq.polarity == 1 and cq.polarity == -1)
            ),
            None,
        )
        if exact_idx is not None:
            cand_pool.pop(exact_idx)
            continue

        flip_idx = next((i for i, cq in enumerate(cand_pool) if cq.key == oq.key), None)
        if flip_idx is not None:
            bad_cq = cand_pool.pop(flip_idx)
            polarity_flips.append(
                f"Sign/direction flip on '{oq.raw}' -> '{bad_cq.raw}' (polarity {oq.polarity:+d} vs {bad_cq.polarity:+d})."
            )
            continue

        # Exempt discourse meta-enumeration counts (`存在 2 处风险：`) removed with colon-totalizer headers
        if oq.is_meta_count:
            exempted_meta_counts.append(oq.raw)
            continue

        if allow_table_dedup and oq.key in table_keys:
            deduped_in_table.append(oq.raw)
        else:
            missing.append(oq.raw)

    blocking_errors: list[str] = []

    # Guard against wiping 100% of numbers from a quantitative summary paragraph via table dedup
    substantive_orig = [q for q in orig_qs if not q.is_meta_count]
    if allow_table_dedup and len(substantive_orig) >= 2 and len(cand_qs) == 0 and deduped_in_table:
        blocking_errors.append(
            "Over-erasure against adjacent table: candidate stripped all quantitative figures from a metric paragraph; "
            "retain at least key headline delta(s)."
        )

    invented = [cq.raw for cq in cand_pool]
    basis_errors = check_metric_basis_conservation(orig_text, cand_text)
    swap_errors = _check_baseline_transition_reversal(orig_text, cand_text)
    attr_errors = _check_metric_attribution_swaps(orig_qs, cand_qs)

    if missing:
        blocking_errors.append(f"Missing numeric/unit fact(s): {missing}")
    if invented:
        blocking_errors.append(f"Invented/altered numeric fact(s): {invented}")
    blocking_errors.extend(polarity_flips)
    blocking_errors.extend(basis_errors)
    blocking_errors.extend(swap_errors)
    blocking_errors.extend(attr_errors)

    return {
        "passed": len(blocking_errors) == 0,
        "orig_count": len(orig_qs),
        "cand_count": len(cand_qs),
        "missing_quantities": missing,
        "invented_quantities": invented,
        "deduplicated_against_table": deduped_in_table,
        "exempted_meta_counts": exempted_meta_counts,
        "polarity_flips": polarity_flips,
        "metric_basis_errors": basis_errors,
        "swap_errors": swap_errors,
        "attribution_errors": attr_errors,
        "blocking_errors": blocking_errors,
    }


def verify_slot_facts(
    orig_slot: str,
    cand_slot: str,
    adjacent_table_text: str = "",
    allow_table_dedup: bool = True,
) -> dict[str, Any]:
    q_res = compare_quantities(
        orig_slot,
        cand_slot,
        adjacent_table_text=adjacent_table_text,
        allow_table_dedup=allow_table_dedup,
        include_tables=False,
    )

    orig_ids = extract_tech_identifiers(orig_slot)
    cand_ids = extract_tech_identifiers(cand_slot)
    table_ids = extract_tech_identifiers(adjacent_table_text) if (adjacent_table_text and allow_table_dedup) else set()
    missing_ids = sorted(orig_ids - cand_ids - table_ids)

    orig_codes = extract_inline_code_spans(orig_slot)
    cand_codes = extract_inline_code_spans(cand_slot)
    missing_codes = sorted(orig_codes - cand_codes)

    blocking = list(q_res["blocking_errors"])
    if missing_ids:
        blocking.append(f"Missing technical identifier(s): {missing_ids}")
    if missing_codes:
        blocking.append(f"Dropped inline code span(s): {missing_codes}")

    return {
        "passed": len(blocking) == 0,
        "quantities": q_res,
        "missing_tech_identifiers": missing_ids,
        "missing_inline_code": missing_codes,
        "blocking_errors": blocking,
    }
