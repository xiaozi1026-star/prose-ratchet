---
name: prose-ratchet
description: >-
  Diff-aware, AST-locked prose editing and anti-hallucination verification harness
  for polishing or de-slopping Chinese and English technical docs, A/B experiment
  reviews, incident postmortems, PRDs, and financial/business reports. Hard-locks
  tables/code/headings via verified SHA-256 sequences, supports hybrid rule +
  Agent opt-in prose selection (--unlock-blocks), and enforces Pint-style
  dimensional quantity equivalence, metric attribution, and ConText
  negation/uncertainty conservation.
---

# Prose-Ratchet

**大模型文档改写防幻觉门禁与受控润色工作流** —— 面向定量技术文档、A/B 实验复盘、故障排查、产品 PRD 与商业分析报告的受控改写状态机与关系型事实护栏 $V(\text{orig}, \text{cand})$。

---

## 编辑约束优先级与软硬边界

### 1. 代码层强制校验的硬不变量（Hard Relational Invariants）
- **结构硬锁**：`frontmatter`、代码块、公式、数据表与各级标题永久处于 `STRUCTURAL_LOCKED` 序列级 `SHA-256` 保护下，禁止篡改或调换顺序。
- **量纲、极性与指标归属守恒**：支持自然量纲与格式换算（`2,400,000 == 240 万 == 2.4M`、`1000ms == 1s`、`64B == 64 字节`、`1024MB == 1GB`、`3 个 == 三个`、`2026-10-08 == 2026 年 10 月 8 日`、`出现了 -1.40% 的回落 == 回落了 1.40%`），同时硬拦截正负号翻转、统计口径（`相对` vs `pp`）丢失、基线对调，以及跨指标张冠李戴（如把 `CTR` 与 `CVR` 的数值互换）。
- **紧邻表格受控去重**：仅允许紧跟在锁定 `table` 正下方的第一个正文块精简表内重复报数，且禁止将该段定量指标全部删空。
- **定量与定性模态作用域守恒**：基于 `ConText` 分句窗口拦截数值与定性结论（如 `未见内存泄漏`、`无显著差异`、`尚未覆盖`、`仍待验证`）的否定翻转或边界蒸发，并自动保护句壳内包裹的技术专名。

### 2. 编辑侧需自觉遵守的软准则（Soft Editorial Guidelines）
- **不强加单一模块因果**（对应基准集 Tier 3 边界）：当原段表述为“升级混排服务并引入某机制后指标提升”时，由于词汇高度重合，纯确定性规则不会拦截主语变换，编辑时需自觉将其保留为客观背景或定语（如 `引入语义交叉注意力机制后的实验组`），不写成“该机制独自把指标推高”。
- **不缩窄业务适用前提**：不擅自改动无数字修饰的负载类型或场景前提（如把 `混合读写负载` 改成 `只读负载`）。

---

## 标准混合分诊与回填流程（`prepare -> apply`）

### Step 1：无损分块与混合分诊导出（`prepare`）

```bash
# 默认模式：由外置规则包 (scripts/rules/default_style_rules.json) 自动圈选显性病灶槽位
python scripts/ratchet.py prepare --input "<原稿.md>" --output "<work_dir>/workbench.json"

# 混合分诊模式（推荐）：若通读发现其他无显性套话词的段落也存在行文啰嗦，可按块 ID 按需解锁正文块
python scripts/ratchet.py prepare --input "<原稿.md>" --output "<work_dir>/workbench.json" --unlock-blocks blk_007,blk_012
```

- `--unlock-blocks`（或 `--unlock-all-prose`）仅允许解锁正文段落、列表与引用块，表格、代码块与标题仍受 `SHA-256` 硬锁保护；所有解锁编辑的段落回填时同样强制执行完整的关系型事实与作用域护栏。
- **整段删除前置确认**：若输出 `[USER_CONFIRMATION_NEEDED]`（`pure_boilerplate_candidates` 非空，即某块零事实、零专名且纯属空泛套话），先询问用户是否删除，获准后在 `apply` 时传入 `--drop-blocks <block_id>`。

### Step 2：局部改写与一步校验回填（`apply`）

编辑 `workbench.json` 中各槽位的 `rewritten_text`（详细保留边界见 [`references/rewrite-playbook.md`](references/rewrite-playbook.md)），随后单次运行完成核验、落盘与对比看板导出：

```bash
python scripts/ratchet.py apply \
  --workbench "<work_dir>/workbench.json" \
  --original "<原稿.md>" \
  --output "<输出稿.md>" \
  --html "<work_dir>/audit_report.html" \
  --audit-json "<work_dir>/audit.json"
```

- 若删除了“存在 2 处风险：”之类的枚举总起帽，其中的元话语计数 `2` 会被自动豁免，不会触发漏数误报。
- 若返回退出码 `2`（`[BLOCKED BY RATCHET GUARDRAILS]`），按 `stderr` 报错行号与原因原地修正对应槽位后重跑 `apply`，直至 `PASSED`。
