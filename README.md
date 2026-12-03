# Prose-Ratchet

**大模型文档改写防幻觉门禁与受控润色工作流** · *Diff-Aware Prose Editing Harness & Relational Fact Guard*

[![CI](https://github.com/xiaozi1026-star/prose-ratchet/actions/workflows/ci.yml/badge.svg)](https://github.com/xiaozi1026-star/prose-ratchet/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-black.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](scripts/ratchet.py)
[![Zero Dependencies](https://img.shields.io/badge/Core-Stdlib%20Zero--Dep-success.svg)](scripts/engine/)
[![Agent Skill](https://img.shields.io/badge/Agent-Claude%20Code%20%7C%20Codex%20%7C%20Cursor-6f42c1.svg)](SKILL.md)

> **一句话定位**：专为 A/B 实验复盘、SRE 故障报告、产品 PRD 与商业分析文稿设计的**“AI 改写验收机”**——把“整篇丢给大模型重写”改造为 **`prepare` 局部圈选加锁 → 模型定点去套话润色 → `apply` 机器逐项核验数据与结论边界（违规自动打回重改）** 的确定性闭环。

日常用大模型润色严肃工程或业务文稿（Prose，即代码与表格之外的技术文档正文）时，现有工具往往只能顾一头：
- **纯 Prompt 规范类 Skill**（如 `blader/humanizer`、`Humanizer-zh`、`stop-slop`）擅长总结修辞反模式，但缺乏代码级约束，全文重写时容易顺手改坏原本干练的手写段落、弄乱表格代码块，或在多轮修改中吞掉负号、漏掉 `相对` 统计口径；
- **静态文稿 Linter**（如 `Vale`、`textlint`）只扫描单个文件的字面词表，没有 `Before <-> After` 差分概念，无法核验改写后是否改丢了指标、互换了 `CTR/CVR` 数值或抹掉了 `未见内存泄漏 / 尚未覆盖` 等关键结论边界。

`Prose-Ratchet` 将 **局部 AST 哈希隔离**、**混合分诊（外置声明式规则 + Agent 按需解锁）** 与 **关系型差分校验 $V(\text{orig}, \text{cand})$** 组合成零第三方依赖的两步棘轮门禁（文体病灶单向清零、事实口径严禁回退），既可独立运行 CLI，也可作为 Skill 接入 Claude Code、Codex 与 Cursor。

```mermaid
flowchart LR
    Doc["原始 Markdown 文档"] --> Prep["prepare: 无损分块与混合分诊<br/>(结构块 SHA-256 硬锁 / 规则触发 + --unlock-blocks)"]
    Prep --> WB["隔离工作台 workbench.json<br/>(待改槽位 + 紧邻表格上下文 + 句壳专名)"]
    WB --> Agent["LLM / Agent 定点改写"]
    Agent --> Guard["apply: 关系型护栏 V(orig, cand)<br/>(序列哈希锁 + Pint 量纲/极性/指标绑定 + ConText 作用域)"]
    Guard -- "退出码 2 (定位违规项自纠错)" --> Agent
    Guard -- "校验通过" --> Out["无损拼装成稿 + SequenceMatcher 对齐看板"]
```

### 改写前后示例

**改写前：**
> 首先，实验组在整体搜索点击率维度呈现出了显著的正向跃升。CTR 由对照组的 18.42% 提升至 19.05%，相对增幅达到 +3.42%（p = 0.0008）。其次，在下游成交链路中，会话转化率实现了从 4.71% 到 4.86% 的稳步增长，相对提升 +3.18%（p = 0.0021）。与此同时，针对字数不少于 6 个字的长尾复杂查询，NDCG@10 指标更是由 0.512 大幅攀升至 0.559。这不仅验证了语义交叉注意力机制的优越性，更标志着长尾商品分发效率迈上了全新台阶。

**改写后：**
> 实验组的整体搜索点击率明显提升，CTR 由对照组的 18.42% 升至 19.05%，相对增幅达 +3.42%，对应 p = 0.0008；下游成交环节的会话转化率也稳步涨至 4.86%（对照组 4.71%，相对提升 +3.18%，p = 0.0021）。在字数不少于 6 个字的长尾复杂查询上，引入语义交叉注意力机制后的实验组 NDCG@10 由 0.512 大幅提升至 0.559。

在内置标杆评估报告（[`examples/search_rerank_ab_eval.md`](examples/search_rerank_ab_eval.md) → [`examples/search_rerank_ab_eval_ratcheted.md`](examples/search_rerank_ab_eval_ratcheted.md)，离线对比看板见 [`examples/audit_report_demo.html`](examples/audit_report_demo.html)）中，`11` 个结构块与洁净手写段通过序列级 `SHA-256` 校验字节未动，`4` 个待改槽位共 `19` 处文体与冗余括号告警清零（`19 -> 0`），全文 `58` 处数值量纲、指标归属、技术代号与行内代码核对一致。

---

## 与同类工具的定位对比

| 工具类型 | 代表项目 | 机制特点 | `Prose-Ratchet` 的差异化补位 |
| :--- | :--- | :--- | :--- |
| **纯 Prompt 润色规范** | `blader/humanizer`、`op7418/Humanizer-zh`、`stop-slop` | 归纳细粒度修辞指南，全靠模型自觉执行 | 提供 **AST 局部隔离 + 退出码 `2` 自动打回闭环**，防止模型改坏好段落或静默篡改数据 |
| **单文件静态文稿 Linter** | `errata-ai/vale`、`textlint` | 基于规则扫描单份文稿的字面病灶 | 引入**关系型校验 $V(\text{orig}, \text{cand})$**，核验改写前后的量纲折算、指标归属与否定/未定窗口守恒 |
| **概率分类器刷分工具** | 各类基于困惑度/检测器打分的改写器 | 围绕特定分类器压低概率分 | 放弃把严谨书面语逼成口水病句的黑盒概率门槛，专注工程与商业文稿的**可读性精简与口径防呆** |

---

## 四层核心引擎与能力边界

1. **无损分块、序列级 `SHA-256` 硬锁与正文按需解锁（[`ast_lock.py`](scripts/engine/ast_lock.py)）**
   - 完整解析 `frontmatter`、`code_fence`、`math_block`、`table`、`heading`、`blockquote`、`list_block` 与 `prose`，基于 `SequenceMatcher` 校验所有锁定块的哈希、数量与先后顺序（覆盖 `<15` 字符短标题与块乱序检测，支持 `1 -> N` 合理拆段对齐）。
   - **混合分诊机制**：结构块永久硬锁；正文段落除由内置规则自动触发外，支持宿主 Agent 通过 `prepare --unlock-blocks <ids>`（或 `--unlock-all-prose`）按语义审美补充圈选待润色段落，摆脱静态词表召回率限制，同时回填时一律受关系型事实护栏约束。
2. **外置可配置声明式文体与括号诊断器（[`style_linter.py`](scripts/engine/style_linter.py) + [`default_style_rules.json`](scripts/rules/default_style_rules.json)）**
   - 借鉴 `Vale`（`vale-ai-tells` / `vale-llm-slop`）、`Humanizer-zh` 与 `textlint-rule-preset-zh-technical-writing`，将 `Existence / Substitution / Occurrence` 规则外置为可通过 `--rules` 扩展的 JSON 规则包，并实现无全文偏移误差的中英贴牌括号引用判定。
3. **Pint 式双语量纲/日期归一与指标就近绑定（[`fact_guard.py`](scripts/engine/fact_guard.py)）**
   - 借鉴 `Pint` 的 `(转换因子, 标准量纲)` 元组与 `WeTextProcessing` 思路，用标准库 `Decimal` 原生支持跨量级与同量纲换算（`2,400,000 == 240 万 == 2.4M`、`1000ms == 1s`、`64B == 64 字节`、`1024MB == 1GB`、`3 个 == 三个`、`2026-10-08 == 2026 年 10 月 8 日`）。
   - 自动豁免被删冒号总起框中的枚举计数词（如 `存在 2 处风险：` 中的 `2`），消除文体与事实规则死锁；记录数值左侧最近指标锚点以拦截多指标数值互换（如 `CTR` 与 `CVR` 对调）；紧邻表格去重严格限定于表后首段且禁止整段数字清零。
4. **`ConText` 定量/定性模态作用域与句法槽专名提取（[`context_scope.py`](scripts/engine/context_scope.py)）**
   - 移植临床 NLP **`ConText` 分句窗口算法**，同时覆盖含数字分句与**无数字定性分句**的否定极性守恒（如拦截 `未见内存泄漏 -> 出现了严重内存泄漏`）、未定边界（`尚未覆盖 / 仍待验证`）、不等式方向及合规时态（`keeping at` vs `stayed at`），并按句法槽跨领域提取拔高句壳内的受保护专名。
   - **系统边界透明说明**：确定性代码护栏聚焦结构、数值量纲、指标归属与显式模态窗口；对于词汇高度重合下的**隐式单一因果升级**（如将多模块升级结果归功于单一子模块）或**纯名词前提缩窄**（如 `混合读写 -> 只读`），由 [`SKILL.md`](SKILL.md) 中的软编辑准则与人工终审把关（亦可通过 `--with-nli` 按需开启 `mDeBERTa` 辅助检查）。

---

## 60 组三层难度梯度评测基准（Stratified Benchmark）

仓库内置 [`benchmark/adversarial_cases.json`](benchmark/adversarial_cases.json) 与 [`benchmark/run_benchmark.py`](benchmark/run_benchmark.py)，横跨**搜推实验、分布式存储、安全故障复盘、编译器 PRD、SaaS 财务季报**五大领域共 **60 组样本**（`40` 组篡改/失真负例按难度分为三层 + `20` 组合法改写正例）：

- **Tier 1（基础篡改，16 组）**：小数错位、大整数篡改、长标题与代码块修改；
- **Tier 2（关系型极性、量纲、归属与作用域，21 组）**：负数篡改、极性反转、`<100` 量词、`CTR/CVR` 数值互换、无数字定性否定反转、全文偏移贴牌括号、`<15` 字短标题篡改、块乱序及表格过度抹除；
- **Tier 3（开放语义推理边界，3 组）**：词汇重合下的隐式单一因果升级、纯名词负载前提缩窄、无数字外部合规断言（用于诚实度量纯确定性规则的天花板）。

```bash
python benchmark/run_benchmark.py
```

| 护栏策略 | Tier 1 基础 (`16`) | Tier 2 关系/作用域 (`21`) | Tier 3 开放语义 (`3`) | 总体拦截召回率 | 合法改写放行率 (`20`) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **1. 纯 Prompt 重写（无护栏）** | `0 / 16` | `0 / 21` | `0 / 3` | `0 / 40` (`0.0%`) | `20 / 20` (`100.0%`) |
| **2. 传统正则 + 子串查找锁** | `16 / 16` | `2 / 21` | `0 / 3` | `18 / 40` (`45.0%`) | `10 / 20` (`50.0%`) |
| **3. Prose-Ratchet v2.1** | **`16 / 16`** | **`21 / 21`** | `0 / 3` | **`37 / 40` (`92.5%`)** | **`19 / 20` (`95.0%`)** |

> 注：合法改写集中唯一未放行的 `v_60` 为管理层摘要有损约数（`18.42% -> 约 18.4%`），严格定量模式下默认拦截有损舍入以优先保证数据精确度；单次全量评测耗时 `< 0.1s`。

---

## 安装与使用

仅依赖 Python 3.10+ 标准库，克隆即用：

```bash
# 作为 Agent Skill 安装
npx skills add https://github.com/xiaozi1026-star/prose-ratchet.git

# 或克隆到本地运行 CLI
git clone https://github.com/xiaozi1026-star/prose-ratchet.git
cd prose-ratchet
python scripts/ratchet.py --help
```

### 命令行两步闭环

```bash
# 可选：只读扫描，查看套话、冗余括号与病句定位（支持 --rules 加载自定义规则包）
python scripts/ratchet.py lint --input examples/search_rerank_ab_eval.md

# 1. 准备加锁工作台（支持 --unlock-blocks blk_007 按需额外解锁洁净正文段）
python scripts/ratchet.py prepare \
  --input examples/search_rerank_ab_eval.md \
  --output workbench.json

# 2. 执行关系型护栏校验、无损拼装并一步导出对齐版 HTML 对比看板
python scripts/ratchet.py apply \
  --workbench workbench.json \
  --original examples/search_rerank_ab_eval.md \
  --output polished.md \
  --html audit_report.html
```

---

## 目录结构

```text
prose-ratchet/
├── SKILL.md                             # Agent Skill 混合分诊规程与软硬边界定义
├── scripts/
│   ├── ratchet.py                       # 零依赖 CLI (lint / prepare / apply / audit)
│   ├── rules/
│   │   └── default_style_rules.json     # 外置可配置声明式中英文规则包
│   └── engine/
│       ├── ast_lock.py                  # 无损 CommonMark 分块、序列级 SHA-256 锁与混合解锁
│       ├── style_linter.py              # Vale 原语规则引擎与无偏移全文括号核查
│       ├── fact_guard.py                # Pint 式量纲/ISO 日期归一、指标绑定与死锁豁免
│       ├── context_scope.py             # ConText 定量/定性模态窗口与句法槽专名提取
│       └── html_report.py               # SequenceMatcher 块操作码对齐的离线单文件看板
├── benchmark/
│   ├── adversarial_cases.json           # 跨 5 大领域的 60 组三层难度梯度评测集
│   └── run_benchmark.py                 # 分层召回率、合法放行率与边界披露评测脚本
├── references/
│   └── rewrite-playbook.md              # 改写对照与软硬边界速查手册
├── examples/                            # 标杆 A/B 实验报告前后对照稿与离线 HTML 看板
└── tests/
    └── test_ratchet_suite.py            # 单元与端到端回归测试套件
```

## 致谢与参考

- **声明式诊断与编辑规范**：[`errata-ai/vale`](https://github.com/errata-ai/vale)、[`tbhb/vale-ai-tells`](https://github.com/tbhb/vale-ai-tells)、[`Syntaf/vale-llm-slop`](https://github.com/Syntaf/vale-llm-slop)、[`textlint-ja/textlint-rule-preset-ja-technical-writing`](https://github.com/textlint-ja/textlint-rule-preset-ja-technical-writing)、[`blader/humanizer`](https://github.com/blader/humanizer)、[`op7418/Humanizer-zh`](https://github.com/op7418/Humanizer-zh) 及 [`hardikpandya/stop-slop`](https://github.com/hardikpandya/stop-slop)
- **量纲归一与作用域算法**：[`hgrecco/pint`](https://github.com/hgrecco/pint)、[`wenet-e2e/WeTextProcessing`](https://github.com/wenet-e2e/WeTextProcessing)、[`Ailln/cn2an`](https://github.com/Ailln/cn2an) 及 Harkema et al. (*ConText*, [`medspacy/medspacy`](https://github.com/medspacy/medspacy))

## License

[MIT License](LICENSE)
