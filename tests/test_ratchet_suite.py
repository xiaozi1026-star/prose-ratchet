"""Comprehensive unit and stratified regression suite for Prose-Ratchet v2.1."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))
sys.path.insert(0, os.path.join(REPO_ROOT, "benchmark"))

from engine.ast_lock import (  # noqa: E402
    audit_document_pair,
    parse_markdown_blocks,
    prepare_workbench,
    reconstruct_document,
    verify_and_apply_workbench,
    verify_locked_blocks_sequence,
)
from engine.context_scope import verify_context_scopes  # noqa: E402
from engine.fact_guard import verify_slot_facts  # noqa: E402
from engine.html_report import render_audit_html  # noqa: E402
from engine.style_linter import lint_prose_block, verify_slot_style  # noqa: E402
from run_benchmark import run_benchmark  # noqa: E402

COMPLEX_MD = """---
title: Storage Gateway Audit
---

# 1. 概述

> 核心结论：双可用区压测跑满 48 小时，网关超时率压在 0.02% 以内，未见内存泄漏。

- 控制面节点：3 台（`etcd-v3.5`）
- 数据面吞吐：峰值 168,000 QPS

| 指标 | 基线组 | 实验组 |
| --- | --- | --- |
| P99 | 24.1ms | 18.4ms |
| QPS | 125,000 | 168,000 |

首先，新网关（New Gateway）全方位赋能了流量调度体系。其次，吞吐量提升至 168,000 QPS，错误率控制在 0.02% 以内。

## 结论

综上所述，在当今技术演进的背景下，打造高可用底座成为团队突破瓶颈的核心抓手。
"""


class TestProseRatchetSuite(unittest.TestCase):
    def test_lossless_commonmark_blocks_including_list_and_blockquote(self) -> None:
        blocks = parse_markdown_blocks(COMPLEX_MD)
        kinds = [b.kind for b in blocks]
        self.assertIn("blockquote", kinds)
        self.assertIn("list_block", kinds)
        self.assertIn("table", kinds)
        self.assertEqual(reconstruct_document(blocks), COMPLEX_MD)

    def test_cryptographic_sha256_lock_and_hybrid_opt_in_unlocking(self) -> None:
        wb = prepare_workbench("sample.md", COMPLEX_MD)

        # 1. Stale source document detection (`source_sha256` mismatch)
        stale_orig = COMPLEX_MD.replace("18.4ms", "18.5ms")
        ok_stale, _, sum_stale = verify_and_apply_workbench(wb, stale_orig)
        self.assertFalse(ok_stale)
        self.assertIn("SHA-256 mismatch", sum_stale["fatal_error"])

        # 2. Tampering with <15-char short heading (`## 结论` -> `## 总结`) caught
        wb_blocks = parse_markdown_blocks(COMPLEX_MD)
        for b, mb in zip(wb_blocks, wb["blocks_manifest"]):
            b.status = mb["status"]
        v_short = verify_locked_blocks_sequence(wb_blocks, COMPLEX_MD.replace("## 结论", "## 总结"))
        self.assertGreaterEqual(len(v_short), 1)

        # 3. Hybrid opt-in `--unlock-blocks`: allows clean blockquote/prose, refuses structural table!
        clean_quote_id = next(b["block_id"] for b in wb["blocks_manifest"] if b["kind"] == "blockquote")
        table_id = next(b["block_id"] for b in wb["blocks_manifest"] if b["kind"] == "table")
        wb_unlocked = prepare_workbench("sample.md", COMPLEX_MD, unlock_block_ids={clean_quote_id})
        slot_map = {s["block_id"]: s for s in wb_unlocked["slots"]}
        self.assertEqual(slot_map[clean_quote_id]["unlock_reason"], "agent_opt_in")
        with self.assertRaises(ValueError):
            prepare_workbench("sample.md", COMPLEX_MD, unlock_block_ids={table_id})

    def test_pure_boilerplate_drop_authorization_and_html_opcode_alignment(self) -> None:
        wb = prepare_workbench("sample.md", COMPLEX_MD)
        self.assertEqual(len(wb["pure_boilerplate_candidates"]), 1)
        fluff_id = wb["pure_boilerplate_candidates"][0]["block_id"]

        for s in wb["slots"]:
            if s["block_id"] == fluff_id:
                s["rewritten_text"] = ""
        ok_unauth, _, sum_unauth = verify_and_apply_workbench(wb, COMPLEX_MD)
        self.assertFalse(ok_unauth)
        self.assertIn("without user confirmation", sum_unauth["fatal_error"])

        for s in wb["slots"]:
            if s["block_id"] == fluff_id:
                s["rewritten_text"] = s["original_text"]
            else:
                s["rewritten_text"] = "新网关升级流量调度策略后，峰值吞吐提升至 168,000 QPS。\n\n同时线上错误率稳定控制在 0.02% 以内。"

        ok_auth, assembled, sum_auth = verify_and_apply_workbench(wb, COMPLEX_MD, dropped_block_ids={fluff_id})
        self.assertTrue(ok_auth)
        self.assertNotIn("核心抓手", assembled)

        audit_rep = audit_document_pair(COMPLEX_MD, assembled, workbench=wb, dropped_block_ids={fluff_id})
        self.assertTrue(audit_rep["passed"])
        html_str = render_audit_html("sample.md", audit_rep)
        self.assertIn("DROPPED BOILERPLATE", html_str)
        self.assertIn("SPLIT VERIFIED", html_str)

    def test_external_rule_pack_and_offset_safe_parenthetical_gloss(self) -> None:
        with open(os.path.join(REPO_ROOT, "examples", "search_rerank_ab_eval.md"), encoding="utf-8") as f:
            raw_md = f.read()
        wb = prepare_workbench("search_rerank_ab_eval.md", raw_md)
        blk6 = next(s for s in wb["slots"] if s["block_id"] == "blk_006")
        rule_ids = [i["rule_id"] for i in blk6["lint_issues"]]
        self.assertEqual(rule_ids.count("paren.unreferenced_bilingual_gloss"), 2)

        # Immediate-only table scope: blk_010 binds to blk_009, while blk_015 does NOT!
        slot_tables = {s["block_id"]: s["adjacent_table_id"] for s in wb["slots"]}
        self.assertEqual(slot_tables["blk_010"], "blk_009")
        self.assertIsNone(slot_tables["blk_015"])

        # Subtle Chinese & English AI tells (`值得注意的是...蜕变`, `Not only does...fosters...underscores`) caught
        zh_subtle = "值得注意的是，本次架构重构并非简单的代码平移，而是一次从底层逻辑到上层交互的深度蜕变。"
        en_subtle = "Not only does this architecture streamline ingestion, but it also fosters scalability and underscores our unwavering commitment."
        self.assertFalse(lint_prose_block(zh_subtle)["clean"])
        self.assertFalse(lint_prose_block(en_subtle)["clean"])

    def test_dimensional_normalization_meta_count_and_metric_attribution(self) -> None:
        # Corruptions blocked: negative tamper, sign flip, metric cross-swap, total table wipeout
        self.assertFalse(verify_slot_facts("曝光回落 -1.40%", "曝光回落 -9.40%")["passed"])
        self.assertFalse(verify_slot_facts("相对增幅 +3.42%", "相对下降 3.42%")["passed"])
        self.assertFalse(verify_slot_facts("CTR 升至 19.05%，CVR 涨至 4.86%", "CTR 升至 4.86%，CVR 涨至 19.05%")["passed"])
        self.assertFalse(
            verify_slot_facts(
                "CTR 由 18.42% 升至 19.05%，CVR 由 4.71% 升至 4.86%。",
                "核心转化指标全部改善。",
                adjacent_table_text="| 18.42% | 19.05% | 4.71% | 4.86% |",
                allow_table_dedup=True,
            )["passed"]
        )

        # Equivalences & meta-count deadlock exemption pass cleanly
        self.assertTrue(verify_slot_facts("采集 2,400,000 次会话", "采集 240 万次会话")["passed"])
        self.assertTrue(verify_slot_facts("覆盖 3 个核心模块", "覆盖三个核心模块")["passed"])
        self.assertTrue(verify_slot_facts("熔断阈值 1000ms，内存 1024MB", "熔断阈值 1s，内存 1GB")["passed"])
        self.assertTrue(verify_slot_facts("熔断阈值 2 seconds，内存 1024 MB", "熔断阈值 2000 milliseconds，内存 1 GB")["passed"])
        self.assertTrue(verify_slot_facts("策略自 2026-10-08 生效", "策略自 2026 年 10 月 8 日生效")["passed"])

        # Bare byte `64B` vs currency `$64B` / `64B USD` disambiguation
        self.assertTrue(verify_slot_facts("缓存行对齐粒度为 64B。", "缓存行对齐粒度为 64 字节。")["passed"])
        self.assertTrue(verify_slot_facts("采用 64-byte 缓存行对齐。", "采用 64B 缓存行对齐。")["passed"])
        self.assertFalse(verify_slot_facts("缓存行对齐粒度为 64B。", "缓存行对齐粒度为 64,000,000,000。")["passed"])
        self.assertTrue(verify_slot_facts("季度 GMV 达到 $64B。", "季度 GMV 达到 $64 billion。")["passed"])
        self.assertTrue(verify_slot_facts("季度 GMV 达到 64B USD。", "季度 GMV 达到 $64 billion。")["passed"])

        # Right-hand prenominal modifier (`低于 55.0ms 的 SLA 红线`) & parallel `分别 / respectively` attribution
        self.assertTrue(
            verify_slot_facts(
                "实验组 P99 延迟为 46.8ms，SLA 红线为 55.0ms。",
                "实验组 P99 延迟控制在 46.8ms，低于 55.0ms 的 SLA 红线。",
            )["passed"]
        )
        self.assertFalse(
            verify_slot_facts(
                "实验组 P99 延迟为 46.8ms，SLA 红线为 55.0ms。",
                "实验组 P99 延迟控制在 55.0ms，低于 46.8ms 的 SLA 红线。",
            )["passed"]
        )
        self.assertTrue(
            verify_slot_facts("CTR 升至 19.05%，CVR 涨至 4.86%。", "CTR 与 CVR 分别升至 19.05% 与 4.86%。")["passed"]
        )
        self.assertFalse(
            verify_slot_facts("CTR 升至 19.05%，CVR 涨至 4.86%。", "CTR 与 CVR 分别升至 4.86% 与 19.05%。")["passed"]
        )
        self.assertTrue(
            verify_slot_facts(
                "CTR rose to 19.05%, while CVR rose to 4.86%.",
                "CTR and CVR rose to 19.05% and 4.86%, respectively.",
            )["passed"]
        )

        # Colon-totalizer meta-count `2` exempted cleanly without style-vs-fact deadlock
        dl_orig = "综上所述，当前架构存在 2 处风险：第一，冷启动曝光轻微回落 1.40%；第二，峰值算力仍待验证。"
        dl_cand = "不过冷启动曝光轻微回落了 1.40%，且峰值算力仍待验证。"
        self.assertTrue(verify_slot_style(dl_orig, dl_cand)["passed"])
        self.assertTrue(verify_slot_facts(dl_orig, dl_cand)["passed"])

    def test_qualitative_and_quantitative_context_scopes(self) -> None:
        # Numberless qualitative negation flip caught (`未见内存泄漏` -> `出现了严重内存泄漏`)
        self.assertFalse(
            verify_context_scopes("压测跑满 48 小时，未见内存泄漏。", "压测跑满 48 小时，出现了严重内存泄漏。")["passed"]
        )
        self.assertTrue(
            verify_context_scopes("压测跑满 48 小时，未见内存泄漏。", "压测跑满 48 小时，全程没有出现内存泄漏。")["passed"]
        )

        # English NP rescue & temporal compliance distortion caught
        orig = (
            "Leveraging vectorized SIMD execution and dictionary page compression, "
            "engine v3.1.0 raised throughput by +14.2% while maintaining P99 latency at 12.4ms."
        )
        bad = "Engine v3.1.0 uses dictionary page compression to raise throughput by +14.2%. P99 latency stayed at 12.4ms."
        self.assertFalse(verify_context_scopes(orig, bad)["passed"])

    def test_stratified_60_case_benchmark_and_cli_e2e(self) -> None:
        stats = run_benchmark(verbose=False)
        self.assertEqual(stats["total_cases"], 60)
        # Tier 1 (16/16) and Tier 2 (21/21) deterministic invariants must stay 100%
        self.assertEqual(stats["v2_caught_by_tier"]["tier1_basic"], 16)
        self.assertEqual(stats["v2_caught_by_tier"]["tier2_relational"], 21)
        self.assertGreaterEqual(stats["v2_valid_passed"], 19)

        raw_md = os.path.join(REPO_ROOT, "examples", "search_rerank_ab_eval.md")
        rat_md = os.path.join(REPO_ROOT, "examples", "search_rerank_ab_eval_ratcheted.md")
        cli_py = os.path.join(REPO_ROOT, "scripts", "ratchet.py")

        with tempfile.TemporaryDirectory() as tmp:
            wb_json = os.path.join(tmp, "wb.json")
            out_md = os.path.join(tmp, "out.md")
            aud_json = os.path.join(tmp, "audit.json")
            subprocess.run([sys.executable, cli_py, "prepare", "--input", raw_md, "--output", wb_json], check=True)
            with open(wb_json, encoding="utf-8") as f:
                wb = json.load(f)
            with open(rat_md, encoding="utf-8") as f:
                rat_map = {b.block_id: b.raw_text for b in parse_markdown_blocks(f.read())}
            for s in wb["slots"]:
                s["rewritten_text"] = rat_map[s["block_id"]]
            with open(wb_json, "w", encoding="utf-8") as f:
                json.dump(wb, f, ensure_ascii=False, indent=2)
            subprocess.run(
                [
                    sys.executable,
                    cli_py,
                    "apply",
                    "--workbench",
                    wb_json,
                    "--original",
                    raw_md,
                    "--output",
                    out_md,
                    "--audit-json",
                    aud_json,
                ],
                check=True,
            )
            with open(aud_json, encoding="utf-8") as f:
                data = json.load(f)
            self.assertTrue(data["passed"])
            self.assertEqual(data["summary"]["lint_issues_after"], 0)
            self.assertEqual(data["summary"]["locked_blocks_verified"], 11)

            # Verify `audit --unlock-blocks` CLI symmetry on an opt-in clean prose edit
            orig_pair = os.path.join(tmp, "pair_orig.md")
            cand_pair = os.path.join(tmp, "pair_cand.md")
            with open(orig_pair, "w", encoding="utf-8") as f:
                f.write("# 核心结论\n\n实验组 P99 延迟为 46.8ms，SLA 红线为 55.0ms。\n")
            with open(cand_pair, "w", encoding="utf-8") as f:
                f.write("# 核心结论\n\n实验组 P99 延迟控制在 46.8ms，低于 55.0ms 的 SLA 红线。\n")

            # Without `--unlock-blocks`, editing a clean prose block fails lock verification (exit code 1)
            locked_proc = subprocess.run(
                [sys.executable, cli_py, "audit", "--original", orig_pair, "--candidate", cand_pair],
                capture_output=True,
                text=True,
            )
            self.assertEqual(locked_proc.returncode, 1)

            # With `--unlock-blocks blk_002`, clean prose edit passes lock + relational fact guards
            unlocked_proc = subprocess.run(
                [
                    sys.executable,
                    cli_py,
                    "audit",
                    "--original",
                    orig_pair,
                    "--candidate",
                    cand_pair,
                    "--unlock-blocks",
                    "blk_002",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(unlocked_proc.returncode, 0, msg=unlocked_proc.stderr)


if __name__ == "__main__":
    unittest.main()
