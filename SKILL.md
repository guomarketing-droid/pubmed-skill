---
name: "pubmed"
author: "Medinsight"
version: "3.3.2"
display_name: "PubMed 医学文献深度检索"
display_name_en: "PubMed Medical Literature Search"
description: "PubMed 医学文献深度检索技能：专业检索式生成（药物名全拼/缩写/OR 组扩展）、循证分维度检索（RCT/Meta/系统综述/指南四轮去重合并，综述场景一次取回 250+ 篇）、批量高速抓取、全字段解析（MeSH/结构化摘要/通讯作者）、期刊 IF 与中科院分区标注（22643 刊 JCR2025 静态表）、顶刊里程碑分层评分推荐 TOP5（附中文编译）、九级 OA 免费全文下载、Word 检索报告 + CSV/RIS/BibTeX/GB-T 7714/交互 HTML 多格式自动交付。用户说查文献、查 PubMed、找论文、文献检索、写文献综述、找临床证据、查指南共识、download full text，或提供疾病/药物/疗法主题要求检索医学文献、需要 PMID/DOI/IF 信息时，务必使用本技能——即使用户没有明确说 PubMed 也要用。"
description_zh: |-
  PubMed 医学文献专业检索：
  自动生成 PubMed 检索式，检索结果合并去重，DOI 核验。
  对文献标记影响因子，多个数据源查询免费下载全文。
  检索后交付 Word 报告和 CSV 文献清单，清单可直接导入 NoteExpress。
  
  使用方法，在对话中直接陈述需求：
  「整理近 5 年 GLP-1 的 Meta 分析和指南」
  「下载第 3 篇的全文」
description_en: |-
  Professional PubMed literature search:
  AI generates the PubMed query, merges and deduplicates results, verifies DOIs.
  Papers are tagged with impact factors; full texts fetched free through multiple sources.
  Delivers a Word report and a CSV literature list that imports straight into NoteExpress.
  
  Usage - just state your need in the chat:
  "Summarize GLP-1 meta-analyses and guidelines from the last 5 years"
  "Download the full text of paper No. 3"
---

# PubMed 医学文献深度检索 v3.0

从检索式生成到 Word 报告交付的一条龙医学文献检索技能。数据源：PubMed（MEDLINE，NCBI E-utilities，免费，无需 API Key）。

**执行纪律：用现成脚本，不要现场写检索/报告脚本**——本技能已内置批量抓取（比逐条快 100 倍）、UTF-8-BOM、循证过滤器、Benchmark docx 样式，现场重写只会引入 bug。

## 快速开始（AI 执行路径）

用户表达检索意图后，按以下顺序执行：

```
1. 生成专业检索式（见「检索式生成规范」——这一步决定检索质量，不要跳过）
2. 首次检索（先拿数据，AI 后补编译）：
   python report.py search --query "<专业检索式>" --name "<主题短名>" --years <N> --max_results <M> [--dimensions]
   （--name 强烈建议传：主题短名作文件名，如 "GLP-1肥胖与代谢"——不传则自动从检索式提炼，可能混入英文词）
   （--article_type 单一类型过滤，与 --dimensions 互斥二选一）

   取回量按场景定（宁多勿少——对使用者而言，有价值的文献尽量多取回）：
   | 用户场景 | --max_results | --dimensions |
   |---------|--------------|--------------|
   | 快速查证（"有没有证据"） | 50 | 不开 |
   | 常规调研（"查一下 XX 文献"） | 200 | 不开 |
   | 综述/循证梳理/证据全景（"写文献综述""循证证据""证据梳理"） | 300 | **必开**（RCT 40%/Meta 20%/SR 15%/指南 10%/综合补充，四轮去重合并保证证据类型齐全） |
3. 【必做】检索完成后，AI 立即完成两项增强（零 API 成本，AI 在对话内直接做）：
   a. 编译 TOP5 中文摘要：从 results/<本次>.json 读出评分 TOP5 文献的英文摘要，
      AI 编译成 3-5 句中文要点（保留研究设计/关键数字/结论/安全信号），
      写成 JSON 文件（{"PMID": "中文编译…", ...}）→ temp_translations.json
   b. 撰写医学综述：AI 以医学视角写 2-4 段综述（**加粗**用两个星号），
      基于检索结果的证据类型分布、MeSH 主题词、TOP5 研究发现 → temp_summary.txt
4. 带增强参数重出报告（--input 模式不重新检索、不消耗任何 API，报告补上两增强后覆盖交付）：
   python report.py report --input results/<本次>.json --translations-file temp_translations.json --summary-file temp_summary.txt
5. 交付文件（自动生成，在 results/ 下）：
   - 查询报告.docx  —— 八章 Word 报告：概要/策略/统计/AI综述/TOP5（带中文编译）/获取全文/下一步/附录
   - 文献清单.csv   —— 13 列全字段（UTF-8-BOM，Excel 直开）
   - .ris（NoteExpress/EndNote）/ .bib（Zotero）/ .gbt（GB/T 7714 中文投稿引用）
   - 交互版 .html（年份/证据类型/关键词筛选，TOP5 带中文编译）
6. 用户要全文时：
   python download.py --file results/<本次>.json --limit 10
   （或 --doi "10.xxxx/xxx" 单篇、--pmid 12345678）
```

**TOP5 中文编译双轨**：
- 主轨（步骤 3a，必做）：AI 在对话中直接把 TOP5 英文摘要编译成 3-5 句中文要点，经 `--translations-file` 传入——报告第五章每篇显示"中文编译"。这是报告质量的关键增强，不要省略
- 副轨（自动兜底）：未传时脚本走 translate_helper.py（任意 OpenAI 兼容端点，.env 配 LLM_API_BASE/LLM_API_KEY/LLM_MODEL，不绑定厂商；未配 key 自动跳过，该篇标注编译暂缺）

**AI 执笔综述**（步骤 3b，必做）：AI 以医学视角综述本批文献（当前证据格局/主要发现/研究缺口），经 `--summary-file` 传入；未传时用 MeSH 主题聚类+结论句规则综述兜底（质量明显不如 AI 执笔）。

**命中数说明（用户问"库内命中 X 篇为啥只取回 N 篇"时主动解释）**：`--max_results` 是取回上限，库内总命中是检索式在 PubMed 的匹配总数。取回的是相关性排序前列的文献；skill 的原则是**有价值的文献尽量多取回**（批量协议下多取的边际成本≈0），常规调研默认 200 篇起，综述场景开 --dimensions 取 300 篇。仍不够时提高 --max_results 重跑。

## 检索式生成规范（核心，先读）

裸关键词检索是最大的质量陷阱。实测对比：GLP-1 主题裸词命中 12,051 篇 → 专业检索式命中 19,275 篇（+59%）。生成检索式时必须遵循：

1. **药物名全拼+缩写并列**：`(semaglutide OR Ozempic OR Rybelsus OR Wegovy)`
2. **同义词/新旧名 OR 组**：`(iron deficiency anemia OR IDA OR ferropenic anemia)`
3. **概念组间 AND**：疾病组 AND 干预组 AND （人群 OR 结局）组
4. **MeSH 扩词来源**：检索完成后，文献的 keywords 字段就是 MeSH 主题词——用户追问"再搜相关的"时，从中取词扩展
5. **不要拆词**：`(K=缺铁 AND K=贫血)` 这类拆解会引入大量噪声，专业词组直接用

示例——用户说"查缺铁性贫血静脉铁剂的循证证据"：

```
生成：(iron deficiency anemia OR IDA) AND (ferric carboxymaltose OR ferumoxytol
      OR iron sucrose OR "intravenous iron") AND (randomized OR systematic review)
执行：python report.py search --query "<上述检索式>" --years 10
```

循证分维度（用户要"循证证据/写综述"时加 `--article_type`）：
- RCT：`"Randomized Controlled Trial"`；Meta：`"Meta-Analysis"`；综述：`"Systematic Review"`
- 指南：`"Practice Guideline"`；可 OR 组合：`"Meta-Analysis" OR "Systematic Review"`

## 输出规范

**对话呈现**（检索完成后，AI 在对话中按此结构输出，前缀加粗）：

```
**检索目标**
「<检索主题>」——PubMed 命中 N 篇（库内总命中 M 篇）
**检索策略**
数据源 PubMed · N 年回溯 · 检索式：<实际使用>
**标志性研究**（TOP3，评分选自 Word 报告 TOP5）
<RCT/Meta/综述>：<标题>（<期刊> <年份>）
**交付物**
查询报告：<路径> ｜ 文献清单：<路径>
**下一步可选**
1) 回复文献编号，查看摘要与详情
2) 说「下载全文」——九级 OA 渠道探测免费 PDF
3) 说「继续检索」——放宽年份/扩词再跑
```

**Word 报告结构**（report.py 自动生成，无需 AI 参与）：
一、检索概要 → 二、检索策略 → 三、结果统计（年份/证据类型分布）→ 四、文献内容综述（MeSH 主题聚类+结论句）→ 五、重点文献 TOP5（可解释评分+IF 徽章+通讯作者+摘要）→ 六、获取全文 → 七、下一步 → 附录文件清单（相对路径超链接，整目录转发可点击）

评分 = 权威度(40%：IF 分档，JCR2025 表查得，未收录不编造) + 证据等级(30%) + 时效(20%) + 被引(10%)。

## 九级 OA 下载决策树

用户说"下载全文""帮我下载""要原文"时触发。全部免费合法渠道，找到即停：

| # | 渠道 | 说明 |
|---|------|------|
| 1 | ArXiv 直链 | 有 arXiv ID 时最快 |
| 2 | Unpaywall | OA 状态探测；closed → 提前终止标付费 |
| 3 | CORE | 需 CORE_API_KEY（可选，未配自动跳过） |
| 4 | OpenAlex | best_oa_location.pdf_url |
| 5 | Semantic Scholar | openAccessPdf |
| 6 | Crossref | link[] PDF 链接 |
| 7 | DOI.org | 内容协商；landing page 标在线可读 |
| 8 | Europe PMC/PMC | 生物医药免费图书馆（NIH 资助强制开放，医学命中率高） |
| 9 | bioRxiv/medRxiv | 生物医学预印本 |

五态标记：`[全文:已获取 ✓]` `[全文:在线 📖]`（可读不可下，给链接）`[全文:付费 💰]`（付费墙，建议机构图书馆）`[全文:手动 🔍]` `[全文:未尝试 -]`。PDF 存 downloads/ 目录。

## 环境配置（全部可选）

| 变量 | 作用 | 获取 |
|------|------|------|
| NCBI_API_KEY | 3→10 次/秒 | https://www.ncbi.nlm.nih.gov/account/settings/ 免费申请 |
| OPENALEX_EMAIL | Unpaywall 渠道礼貌标识 | 任意真实邮箱 |
| CORE_API_KEY | 解锁渠道 3 | https://core.ac.uk 免费申请 |
| LLM_API_BASE/KEY/MODEL | TOP5 中文编译副轨（任意 OpenAI 兼容端点） | 可选：智谱/OpenAI/DeepSeek/Kimi/Ollama；未配走主轨或跳过 |

未配置任何 Key 时功能完整可用（检索/报告/大部分下载渠道）。

**Key 安全铁律**：所有 Key（NCBI_API_KEY / LLM_API_KEY 等）只存使用者自己的环境变量（`setx` 或系统设置），**永不要写进 SKILL.md / 脚本 / .env 之外的任何 skill 文件**——skill 是公开分发的，文件内 Key 等于公开泄露。

## 脚本清单

| 脚本 | 用途 |
|------|------|
| report.py | **主入口**。`search` 子命令一条龙（检索→CSV→Word 报告→对话摘要）；`report` 子命令对已有 JSON 补报告 |
| pubmed_search.py | 检索引擎（批量 efetch、全字段解析）。可独立 `--json` 输出 |
| download.py | 九级 OA 下载决策树。--doi/--pmid/--file 三种入口 |
| if_helper.py + journal_if_map.json | 期刊 IF/分区查询（22,643 刊 JCR2025+中科院分区，静态表离线可用） |
| translate_helper.py | TOP5 中文编译副轨（任意 OpenAI 兼容端点，主轨=AI 对话中直接编译传入） |
| docx_benchmark_style.py | Word 报告 Benchmark 学术样式 |

## 技能边界

- 只检索 PubMed（英文）。需要**中文文献**（万方/百度学术）或全科多源时，建议用户安装 general-academic-search 技能
- 付费墙内文献无法获取全文（如实告知，给替代建议）
- 引用数来自 PubMed 之外（API 不返回被引数，评分中权重已下调）

## 常见问题

| 问题 | 处理 |
|------|------|
| 检索 0 结果 | 检查检索式语法（括号配对、字段标签）；放宽年份；去掉 AND 限定 |
| 结果不相关 | 收窄：加 AND 限定、用 [ti] 标题字段、加 --article_type |
| NCBI_API_KEY 无效 | 脚本自动降级匿名访问（免费 3 次/秒）并提示；修复：重新生成 Key 或 `setx NCBI_API_KEY ""` 清除 |
| NCBI 限流 429 | 脚本自动错峰：3s→6s→12s 指数退避重试 3 次；仍失败则提示稍后再试 |
| Word 报告打不开 | 文件被占用时脚本自动换 _v2 后缀，关闭旧文件重跑 |
| 下载全部失败 | 多为付费墙；看 download_report JSON 的 oa 状态；给用户机构图书馆建议 |
