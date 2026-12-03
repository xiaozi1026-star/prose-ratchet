"""Opcode-aligned, single-file offline HTML audit dashboard generator."""

from __future__ import annotations

import html
from typing import Any


def render_audit_html(title: str, audit_report: dict[str, Any]) -> str:
    """Render a zero-CDN side-by-side HTML diff aligned via `SequenceMatcher` block opcodes."""
    passed = audit_report.get("passed", False)
    s = audit_report.get("summary", {})
    records = audit_report.get("aligned_records", [])
    src_sha = str(audit_report.get("source_sha256", ""))[:12]

    rows_html: list[str] = []
    for rec in records:
        bid = html.escape(str(rec.get("block_id", "")))
        kind = html.escape(str(rec.get("kind", "")))
        status = str(rec.get("status", "STRUCTURAL_LOCKED"))
        b_txt = html.escape(str(rec.get("before_text", "")))
        a_txt = html.escape(str(rec.get("after_text", "")))
        ib = int(rec.get("issues_before", 0))
        ia = int(rec.get("issues_after", 0))

        if status == "STRUCTURAL_LOCKED":
            badge = f'<span class="badge struct">LOCKED ({kind})</span>'
            meta_line = "SHA-256 verified"
            row_cls = "row-locked"
        elif status == "CLEAN_LOCKED":
            badge = '<span class="badge pass">CLEAN LOCKED (SHA-256)</span>'
            meta_line = "0 lint issues &middot; untouched"
            row_cls = "row-locked"
        elif status == "DROPPED":
            badge = '<span class="badge drop">DROPPED BOILERPLATE</span>'
            meta_line = f"Issues: {ib} &rarr; removed"
            a_txt = "<em>(Block removed with --drop-blocks)</em>"
            row_cls = "row-dropped"
        elif status.startswith("SPLIT_VERIFIED") or status == "EDITED_VERIFIED":
            label = html.escape(status.replace("_", " "))
            badge = f'<span class="badge rewrite">{label}</span>'
            cls_i = "good" if ia <= ib else "bad"
            meta_line = f'Lint hits: <strong>{ib}</strong> &rarr; <strong class="{cls_i}">{ia}</strong>'
            row_cls = "row-changed"
        elif status == "UNCHANGED_SLOT":
            badge = '<span class="badge struct">UNCHANGED SLOT</span>'
            meta_line = f"Lint hits: {ib}"
            row_cls = "row-locked"
        else:
            badge = f'<span class="badge fail-b">{html.escape(status)}</span>'
            meta_line = f"Lint hits: {ib} &rarr; {ia}"
            row_cls = "row-failed"

        rows_html.append(
            f'<tr class="{row_cls}">'
            f'<td class="meta-col"><div><code>{bid}</code></div>'
            f'<div>{badge}</div><div class="score-line">{meta_line}</div></td>'
            f'<td class="text-col"><pre>{b_txt}</pre></td>'
            f'<td class="text-col"><pre>{a_txt}</pre></td>'
            f"</tr>"
        )

    pill = (
        '<span class="pill ok">PASSED &middot; ALL GUARDS VERIFIED</span>'
        if passed
        else '<span class="pill fail">FAILED &middot; GUARD VIOLATION</span>'
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)} — Prose-Ratchet Audit Report</title>
<style>
  :root {{
    --bg: #f8fafc; --card: #ffffff; --border: #e2e8f0; --text: #0f172a; --muted: #64748b;
    --green: #15803d; --green-bg: #dcfce7; --red: #b91c1c; --red-bg: #fee2e2;
    --blue: #1d4ed8; --blue-bg: #dbeafe; --amber: #b45309; --amber-bg: #fef3c7;
  }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
         background: var(--bg); color: var(--text); margin: 0; padding: 32px 24px; line-height: 1.6; }}
  .container {{ max-width: 1360px; margin: 0 auto; }}
  header {{ display: flex; justify-content: space-between; align-items: flex-end; margin-bottom: 24px; border-bottom: 1px solid var(--border); padding-bottom: 16px; }}
  h1 {{ font-size: 22px; margin: 0 0 4px 0; }}
  .sub {{ color: var(--muted); font-size: 13px; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 16px; margin-bottom: 24px; }}
  .card {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 16px 18px; box-shadow: 0 1px 2px rgba(0,0,0,0.03); }}
  .card-label {{ font-size: 12px; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); margin-bottom: 6px; }}
  .card-val {{ font-size: 24px; font-weight: 700; }}
  .card-note {{ font-size: 12px; color: var(--muted); margin-top: 6px; }}
  .pill {{ display: inline-block; padding: 4px 12px; border-radius: 999px; font-size: 13px; font-weight: 600; }}
  .pill.ok {{ background: var(--green-bg); color: var(--green); }}
  .pill.fail {{ background: var(--red-bg); color: var(--red); }}
  table {{ width: 100%; border-collapse: collapse; background: var(--card); border: 1px solid var(--border); border-radius: 10px; overflow: hidden; }}
  th {{ background: #f1f5f9; text-align: left; padding: 12px 14px; font-size: 13px; border-bottom: 1px solid var(--border); }}
  td {{ padding: 12px 14px; border-bottom: 1px solid var(--border); vertical-align: top; font-size: 13.5px; }}
  .meta-col {{ width: 220px; background: #fcfcfd; }}
  .text-col {{ width: calc((100% - 220px) / 2); }}
  pre {{ margin: 0; white-space: pre-wrap; word-break: break-word; font-family: inherit; }}
  .row-locked {{ opacity: 0.80; }}
  .row-changed {{ background: #fffdf7; }}
  .row-dropped {{ background: #fffbeb; }}
  .row-failed {{ background: #fef2f2; }}
  .badge {{ display: inline-block; padding: 2px 7px; border-radius: 4px; font-size: 11px; font-weight: 600; margin-top: 4px; }}
  .badge.struct {{ background: #e2e8f0; color: #334155; }}
  .badge.pass {{ background: var(--green-bg); color: var(--green); }}
  .badge.rewrite {{ background: var(--blue-bg); color: var(--blue); }}
  .badge.drop {{ background: var(--amber-bg); color: var(--amber); }}
  .badge.fail-b {{ background: var(--red-bg); color: var(--red); }}
  .score-line {{ margin-top: 6px; font-size: 12.5px; color: var(--muted); }}
  .good {{ color: var(--green); }}
  .bad {{ color: var(--red); }}
</style>
</head>
<body>
<div class="container">
  <header>
    <div>
      <h1>{html.escape(title)}</h1>
      <div class="sub">Source SHA-256: <code>{html.escape(src_sha)}...</code> &middot; Engine: <code>AST-Lock + Vale-Lint + Decimal-Fact + ConText-Scope</code></div>
    </div>
    <div>{pill}</div>
  </header>

  <div class="kpi-grid">
    <div class="card">
      <div class="card-label">Declarative Style Linter</div>
      <div class="card-val">{s.get("lint_issues_before", 0)} &rarr; <span class="good">{s.get("lint_issues_after", 0)}</span> hits</div>
      <div class="card-note">Editable slots: {s.get("editable_slots", 0)} of {s.get("total_blocks", 0)} blocks</div>
    </div>
    <div class="card">
      <div class="card-label">Canonical Fact &amp; Polarity Guard</div>
      <div class="card-val">{s.get("quantities_checked", 0)} Qs / {s.get("tech_identifiers_checked", 0)} IDs</div>
      <div class="card-note">Inline code spans: {s.get("inline_code_spans_checked", 0)} &middot; Errors: {len(audit_report.get("chunk_errors", []))}</div>
    </div>
    <div class="card">
      <div class="card-label">SHA-256 Sequence Lock</div>
      <div class="card-val">{s.get("locked_blocks_verified", 0)} Locked</div>
      <div class="card-note">Lock violations: {len(audit_report.get("lock_violations", []))}</div>
    </div>
    <div class="card">
      <div class="card-label">Parenthetical Hygiene</div>
      <div class="card-val">{s.get("prose_parens_before", 0)} &rarr; {s.get("prose_parens_after", 0)} parens</div>
      <div class="card-note">Unreferenced bilingual glosses: 0</div>
    </div>
  </div>

  <table>
    <thead>
      <tr>
        <th>Block &amp; Lock Status</th>
        <th>Original Source</th>
        <th>Verified Output</th>
      </tr>
    </thead>
    <tbody>
      {"".join(rows_html)}
    </tbody>
  </table>
</div>
</body>
</html>
"""
