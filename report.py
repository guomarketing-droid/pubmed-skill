#!/usr/bin/env python3
"""
PubMed 检索报告生成器 v3.0
主交付物：查询报告.docx（Benchmark 学术风格）+ 文献清单.csv
辅助交付：.ris（NoteExpress/EndNote）/ .bib（Zotero）/ .gbt（GB/T 7714）/ 交互版 .html / md

TOP5 评分（对齐 general-academic-search v2.9）：
  证据等级30% + 权威度20%（IF 分档，顶刊硬编码兜底） + 时效20% + 被引30%（PubMed 无引用→按证据等级补偿）
  里程碑加成：国际顶刊 × RCT/Meta/SR +8 分
TOP5 中文编译双轨：主轨=AI 在对话中直接编译（--translations-file 传入，零配置）；
  副轨=translate_helper.py 任意 OpenAI 兼容端点（LLM_API_KEY 配置，未配自动跳过）
"""

import sys
import csv
import json
import re
import time
import argparse
from pathlib import Path
from collections import Counter

sys.path.insert(0, str(Path(__file__).parent))

EVIDENCE_WEIGHT = [
    (('meta-analysis', 'meta分析', '荟萃分析'), 1.0, 'Meta分析'),
    (('systematic review', '系统综述', '系统评价'), 0.95, '系统综述'),
    (('randomized controlled trial', '随机对照', 'rct'), 0.9, 'RCT'),
    (('guideline', '指南', '共识'), 0.85, '指南/共识'),
    (('clinical trial',), 0.7, '临床试验'),
    (('review', '综述'), 0.6, '综述'),
]
OTHER_WEIGHT = 0.3

TOP_JOURNALS = ('new england journal', 'nejm', 'the lancet', 'lancet', 'jama',
                'british medical journal', 'annals of internal medicine', 'nature', 'cell',
                'bmj', 'european heart journal', 'journal of clinical oncology',
                'the lancet. diabetes')

CSV_FIELDS = ['title', 'authors', 'year', 'venue', 'publication_type', 'keywords',
              'doi', 'pmid', 'citations', 'corr', 'corr_email', 'url', 'abstract']


def evidence_info(paper):
    text = ' '.join(str(paper.get(k) or '') for k in ('publication_type', 'keywords', 'title')).lower()
    for keys, weight, label in EVIDENCE_WEIGHT:
        if any(k in text for k in keys):
            return weight, label
    return OTHER_WEIGHT, None


def journal_authority(paper):
    """IF 查表分档优先（JCR2025 表 22643 刊），未收录：顶刊硬编码 > PubMed 基线"""
    try:
        from if_helper import authority_score
        s = authority_score(paper.get('venue') or '')
        if s is not None:
            return s
    except Exception:
        pass
    venue = (paper.get('venue') or '').lower()
    if any(t in venue for t in TOP_JOURNALS):
        return 1.0
    if paper.get('source') == 'PubMed':
        return 0.6
    return 0.3


def is_milestone(paper):
    """里程碑研究：国际顶刊 × 高等级证据（RCT/Meta/SR）"""
    venue = (paper.get('venue') or '').lower()
    ev_w, _ = evidence_info(paper)
    return any(t in venue for t in TOP_JOURNALS) and ev_w >= 0.9


def paper_score(paper):
    """重点文献评分（PubMed 无引用字段按证据等级补偿，防结构性低估）"""
    ev_w, ev_label = evidence_info(paper)
    citations = paper.get('citations') or 0
    cit_score = min(citations / 50, 1.0) if citations > 0 else ev_w * 0.8
    year = paper.get('year') or 0
    recency = 1.0 if year >= 2024 else (0.7 if year >= 2020 else (0.4 if year else 0.2))
    jauth = journal_authority(paper)
    score = round((cit_score * 0.3 + ev_w * 0.3 + recency * 0.2 + jauth * 0.2) * 100)
    if is_milestone(paper):
        score = min(100, score + 8)
    return score, ev_label


def top_papers(papers, n=5):
    scored = []
    for p in papers:
        if not p.get('title'):
            continue
        score, ev_label = paper_score(p)
        reasons = []
        if ev_label:
            reasons.append(ev_label)
        if (p.get('citations') or 0) > 0:
            reasons.append(f"被引{p['citations']}次")
        if (p.get('year') or 0) >= 2025:
            reasons.append('最新研究')
        if any(t in (p.get('venue') or '').lower() for t in TOP_JOURNALS):
            reasons.append('国际顶刊')
        if p.get('pmid'):
            reasons.append(f"PMID:{p['pmid']}")
        try:
            from if_helper import badge
            b = badge(p.get('venue') or '')
            if b and b != 'IF未收录':
                reasons.append(b)
        except Exception:
            pass
        scored.append((score, p, '、'.join(reasons) or '主题相关'))
    scored.sort(key=lambda x: -x[0])
    return scored[:n]


def summarize_topics(papers, n_topics=5, per_topic=2):
    """MeSH 关键词聚类主题归纳（剔除人口学噪声词）"""
    topic_papers = {}
    noise = ('humans', 'animals', 'male', 'female', 'adult', 'aged', 'middle aged',
             'child', 'adolescent', 'young adult')
    for p in papers:
        for kw in (p.get('keywords') or '').split(';'):
            kw = kw.strip()
            if len(kw) >= 3 and kw.lower() not in noise:
                topic_papers.setdefault(kw.lower(), []).append(p)
    ranked = sorted(topic_papers.items(), key=lambda kv: -len(kv[1]))[:n_topics]
    return [(kw, len(ps), ps[:per_topic]) for kw, ps in ranked]


def conclusion_sentence(paper):
    """从结构化摘要提取结论句（CONCLUSIONS/RESULTS 优先）"""
    abstract = paper.get('abstract') or ''
    for tag in ('CONCLUSION:', 'CONCLUSIONS:', 'RESULT:', 'RESULTS:'):
        idx = abstract.find(tag)
        if idx >= 0:
            frag = abstract[idx:idx + 200].split('. ')[0].replace(tag, '').strip()
            if len(frag) >= 10:
                return frag
    return ''


def make_stem(query, name=None):
    """文件名主干：--name 指定 > 检索式自动提炼短 slug（绝不把整条 OR 组塞进文件名）
    "(GLP-1 OR semaglutide...) AND (obesity OR...)" → "GLP-1_obesity"
    """
    if name:
        return re.sub(r'[\\/:*?"<>|]', '_', name).strip('_')[:30] or '检索结果'
    STOP = {'or', 'and', 'not', 'the', 'of', 'in', 'with', 'for', 'to'}
    groups = re.split(r'\s+AND\s+', query, flags=re.I)
    parts = []
    for g in groups[:3]:
        g = g.strip().strip('()[]')
        toks = [t for t in re.findall(r'[\w.-]+', g) if t.lower() not in STOP]
        if toks:
            parts.append('_'.join(toks[:2]))
    stem = '_'.join(parts)
    stem = re.sub(r'[^0-9A-Za-z一-鿿._-]', '', stem)[:30].strip('_')
    return stem or '检索结果'


# ---------- 导出（CSV / RIS / BibTeX / GB-T） ----------

def export_csv(papers, out_path):
    with open(out_path, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction='ignore')
        w.writeheader()
        for p in papers:
            row = dict(p)
            row['authors'] = '; '.join(p.get('authors') or [])
            row['citations'] = p.get('citations') or 0
            row['abstract'] = (p.get('abstract') or '').replace('\n', ' ')
            w.writerow(row)
    return str(out_path)


def export_ris(papers, out_path):
    """RIS（NoteExpress/EndNote 导入格式）"""
    out = []
    for p in papers:
        out.append('TY  - JOUR')
        out.append(f"TI  - {p.get('title', '')}")
        for a in (p.get('authors') or []):
            out.append(f"AU  - {a}")
        if p.get('year'):
            out.append(f"PY  - {p['year']}")
        if p.get('venue'):
            out.append(f"JO  - {p['venue']}")
        if p.get('keywords'):
            for k in p['keywords'].split(';'):
                k = k.strip()
                if k:
                    out.append(f"KW  - {k}")
        if p.get('abstract'):
            out.append(f"AB  - {p['abstract']}")
        if p.get('doi'):
            out.append(f"DO  - {p['doi']}")
        if p.get('pmid'):
            out.append(f"ID  - PMID:{p['pmid']}")
        if p.get('url'):
            out.append(f"UR  - {p['url']}")
        out.append('ER  - ')
    Path(out_path).write_text('\n'.join(out), encoding='utf-8-sig')
    return str(out_path)


def export_bibtex(papers, out_path):
    entries = []
    seen = set()
    for p in papers:
        authors = '; '.join(p.get('authors') or [])
        first = (authors.split(';')[0] or 'unknown').split()[-1].lower() if authors else 'unknown'
        key = f"{first}{p.get('year') or 'nd'}"
        n = 2
        while key in seen:
            key = f"{first}{p.get('year') or 'nd'}{chr(96 + n)}"
            n += 1
        seen.add(key)
        lines = [f"@article{{{key},", f"  title = {{{p.get('title', '')}}},",
                 f"  author = {{{authors or 'Unknown'}}},"]
        if p.get('year'):
            lines.append(f"  year = {{{p['year']}}},")
        if p.get('venue'):
            lines.append(f"  journal = {{{p['venue']}}},")
        if p.get('doi'):
            lines.append(f"  doi = {{{p['doi']}}},")
        if p.get('pmid'):
            lines.append(f"  pmid = {{{p['pmid']}}},")
        if p.get('keywords'):
            lines.append(f"  keywords = {{{p['keywords']}}},")
        if p.get('url'):
            lines.append(f"  url = {{{p['url']}}}")
        entries.append('\n'.join(lines) + '\n}')
    Path(out_path).write_text('\n\n'.join(entries), encoding='utf-8')
    return str(out_path)


def export_gbt(papers, out_path):
    """GB/T 7714-2015（中文投稿参考文献格式）"""
    lines = []
    for i, p in enumerate(papers, 1):
        authors = [a.strip() for a in ('; '.join(p.get('authors') or [])).split(';') if a.strip()]
        if not authors:
            astr = '佚名'
        elif len(authors) <= 3:
            astr = ', '.join(authors)
        else:
            astr = ', '.join(authors[:3]) + ', et al'
        tail = ', '.join(x for x in [p.get('venue', ''), str(p.get('year') or '')] if x)
        entry = f"[{i}] {astr}. {p.get('title', '')}[J]. {tail}."
        if p.get('doi'):
            entry += f" DOI: {p['doi']}."
        lines.append(entry)
    Path(out_path).write_text('\n'.join(lines), encoding='utf-8')
    return str(out_path)


def export_html(papers, query, meta, out_dir, translations=None, stem=None):
    """交互版 HTML（Benchmark 配色，内嵌 JSON+年份/证据/关键词筛选）"""
    import html as _h
    try:
        from if_helper import badge
    except Exception:
        badge = lambda v: ""
    translations = translations or {}
    rows = []
    for p in papers:
        if not p.get('title'):
            continue
        k = str(p.get('pmid') or p.get('doi') or '')
        rows.append({
            'title': p['title'], 'authors': p.get('authors') or [], 'year': p.get('year'),
            'venue': p.get('venue') or '', 'source': p.get('source') or 'PubMed',
            'publication_type': p.get('publication_type') or '', 'keywords': p.get('keywords') or '',
            'abstract': p.get('abstract') or '', 'url': p.get('url') or '',
            'ifb': badge(p.get('venue') or ''), 'zh': translations.get(k, ''),
        })
    tpl = """<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8"><title>__TITLE__</title><style>
:root{--bg:#faf9f5;--card:#fff;--border:#e8e6dc;--text:#141413;--muted:#b0aea5;--accent:#d97757;--hd:#141413;--hdt:#faf9f5}
*{box-sizing:border-box}body{font-family:Georgia,'Times New Roman','宋体',serif;background:var(--bg);color:var(--text);margin:0;padding:24px}
h1{font-size:22px;margin:0 0 4px}.meta{color:var(--muted);font-size:12px;margin-bottom:18px}
.bar{display:flex;gap:10px;flex-wrap:wrap;margin:14px 0;padding:12px;background:var(--card);border:1px solid var(--border);border-radius:6px}
select,input{font:inherit;padding:5px 9px;border:1px solid var(--border);border-radius:5px;background:#fff}
input{flex:1;min-width:180px}
table{width:100%;border-collapse:collapse;background:var(--card);font-size:13px}
th{background:var(--hd);color:var(--hdt);text-align:left;padding:9px 10px;font-weight:500}
td{border:1px solid var(--border);padding:7px 10px;vertical-align:middle}
tr:nth-child(even) td{background:#faf9f5}tr:hover td{background:rgba(217,119,87,.06)}
a{color:#1f4e79}.ifb{color:var(--accent);white-space:nowrap;font-size:12px}
.abs{color:#555;font-size:12px;margin-top:4px;max-width:640px}
.zh{color:#7a4a00;font-size:12px;margin-top:3px;max-width:640px}
.cnt{font-size:12px;color:var(--muted);margin:8px 0}</style></head><body>
<h1>__TITLE__</h1><div class="meta">__META__</div>
<div class="bar"><select id="fYear"><option value="">全部年份</option></select>
<select id="fType"><option value="">全部证据类型</option></select>
<input id="fQ" placeholder="标题/期刊/作者 关键词…"></div>
<div class="cnt" id="cnt"></div>
<table><thead><tr><th style="width:46%">标题 / 摘要</th><th>期刊 / IF</th><th>年份</th><th>证据类型</th><th>PMID</th></tr></thead><tbody id="tb"></tbody></table>
<script>
const D=__DATA__;const esc=s=>String(s||'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function fill(sel,vals){vals.sort().reverse().forEach(v=>{const o=document.createElement('option');o.value=o.textContent=v;sel.appendChild(o);});}
fill(fYear,[...new Set(D.map(x=>x.year).filter(Boolean))]);
fill(fType,[...new Set(D.map(ev).filter(Boolean))]);
function ev(p){const t=(p.publication_type||'')+(p.keywords||'');if(/meta/i.test(t))return'Meta分析';if(/systematic/i.test(t))return'系统综述';if(/randomized|clinical trial/i.test(t))return'RCT';if(/guideline/i.test(t))return'指南';return'研究/其他';}
function row(p){return `<tr><td><a href="${esc(p.url)}" target="_blank">${esc(p.title)}</a>${p.abstract?`<div class="abs">${esc(p.abstract.slice(0,220))}…</div>`:''}${p.zh?`<div class="zh">中文编译：${esc(p.zh)}</div>`:''}</td><td>${esc((p.venue||'').slice(0,30))}${p.ifb?`<div class="ifb">${esc(p.ifb)}</div>`:''}</td><td>${esc(p.year)}</td><td>${esc(p.ev||ev(p))}</td><td>${esc((p.url||'').split('/').filter(Boolean).pop())}</td></tr>`;}
function apply(){const y=fYear.value,t=fType.value,q=fQ.value.trim().toLowerCase();
const out=D.map(p=>({...p,ev:ev(p)})).filter(p=>(!y||String(p.year)===y)&&(!t||p.ev===t)&&(!q||(p.title+' '+(p.venue||'')+' '+(p.authors||[]).join(' ')).toLowerCase().includes(q)));
tb.innerHTML=out.map(row).join('');cnt.textContent=`${out.length} / ${D.length} 篇`;}
[fYear,fType,fQ].forEach(x=>x.addEventListener('input',apply));apply();
</script></body></html>"""
    title = "PubMed 文献检索报告"  # 标题保持简洁；检索主题在 meta 行与「检索概要」章展示
    meta_line = (f"{time.strftime('%Y-%m-%d %H:%M')} · pubmed skill v3.0 · {len(papers)} 篇"
                 + (f" · {meta.get('years', 10)}年回溯" if meta.get('years') else ''))
    page = (tpl.replace("__TITLE__", _h.escape(title))
               .replace("__META__", _h.escape(meta_line))
               .replace("__DATA__", json.dumps(rows, ensure_ascii=False)))
    stem = stem or make_stem(query)
    out = Path(out_dir) / f"{stem}_交互版_{time.strftime('%m%d')}.html"
    out.write_text(page, encoding='utf-8')
    return str(out)


# ---------- Word 报告 ----------

def _add_hyperlink(paragraph, url, text, bold=False):
    """docx 真超链接（外部关系+XML）。url 若为已存在文件则用 as_uri()，保证中文路径可开"""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    fp = Path(url)
    target = fp.resolve().as_uri() if fp.exists() else url
    part = paragraph.part
    r_id = part.relate_to(target, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink", is_external=True)
    hyperlink = OxmlElement('w:hyperlink')
    hyperlink.set(qn('r:id'), r_id)
    new_run = OxmlElement('w:r')
    rPr = OxmlElement('w:rPr')
    new_run.append(rPr)
    if bold:
        b = OxmlElement('w:b')
        rPr.append(b)
    t = OxmlElement('w:t')
    t.text = text
    new_run.append(t)
    hyperlink.append(new_run)
    paragraph._p.append(hyperlink)


def generate_docx_report(query, papers, meta, out_dir, translations=None, export_files=None, stem=None):
    """Word 查询报告（主交付物）。translations=TOP5 中文编译 dict（键=pmid）"""
    from docx import Document
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx_benchmark_style import (style_document, add_benchmark_table,
                                      add_meta_line, _cjk, C_ACCENT)
    from if_helper import badge

    translations = translations or {}
    export_files = export_files or {}
    ts = time.strftime('%Y-%m-%d %H:%M')
    THEME = RGBColor(0x14, 0x14, 0x14)
    year_counter = Counter(str(p.get('year') or '未知') for p in papers)
    ev_counter = Counter()
    for p in papers:
        _, label = evidence_info(p)
        ev_counter[label or '原始研究/其他'] += 1
    n_pmid = sum(1 for p in papers if p.get('pmid'))
    n_top = sum(1 for p in papers if any(t in (p.get('venue') or '').lower() for t in TOP_JOURNALS))
    tops = top_papers(papers, 5)
    topics = summarize_topics(papers)

    doc = Document()
    style_document(doc)

    h = doc.add_heading('PubMed 文献检索报告', level=0)  # 简洁主标题；检索主题见「一、检索概要」检索式行
    h.alignment = WD_ALIGN_PARAGRAPH.CENTER  # 主标题置中
    for run in h.runs:
        run.font.color.rgb = THEME
        _cjk(run, '黑体')
    sub = add_meta_line(doc, f"检索主题：{meta.get('name') or make_stem(query)} · {ts} · {meta.get('years', 10)}年回溯 · 命中 {len(papers)} 篇")
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER

    def section(t):
        hp = doc.add_heading(t, level=1)
        for run in hp.runs:
            run.font.color.rgb = THEME
            _cjk(run, '黑体')

    def table(headers, rows):
        return add_benchmark_table(doc, headers, rows)

    # 一、检索概要
    section('一、检索概要')
    yr = meta.get('years', 10)
    this_year = time.localtime().tm_year
    rows = [['检索式', query],
            ['命中文献总数', f'{len(papers)} 篇'],
            ['含 PMID（可溯源）', f'{n_pmid} 篇'],
            ['国际顶刊文献', f'{n_top} 篇'],
            ['检索时间', ts],
            ['年份限定', f'{this_year - yr}-{this_year}（近 {yr} 年）']]
    if meta.get('total_count'):
        rows.append(['库内总命中', f"{meta['total_count']} 篇（本次取回 {len(papers)} 篇）"])
    table(['项目', '数值'], rows)

    # 二、检索策略
    section('二、检索策略')
    doc.add_paragraph(f'检索式：{query}', style='List Bullet')
    doc.add_paragraph(f'年份限定：{this_year - yr}-{this_year}[pdat]（近 {yr} 年）', style='List Bullet')
    if meta.get('article_type'):
        doc.add_paragraph(f"证据类型过滤：{meta['article_type']}[pt]", style='List Bullet')
    if meta.get('total_count'):
        doc.add_paragraph(f"命中对照：库内总命中 {meta['total_count']} 篇，本次取回 {len(papers)} 篇"
                          + (f"（取回上限 {meta.get('max_results', '—')}）" if meta.get('max_results') else ''),
                          style='List Bullet')
    doc.add_paragraph('数据源：PubMed（MEDLINE，NCBI E-utilities）', style='List Bullet')
    doc.add_paragraph('排序：relevance（NCBI 相关性）', style='List Bullet')

    # 三、结果统计
    section('三、结果统计')
    doc.add_paragraph('年份分布', style='List Bullet')
    table(['年份', '篇数'], [[k, v] for k, v in year_counter.most_common(6)])
    doc.add_paragraph('证据类型分布', style='List Bullet')
    table(['证据类型', '篇数'], [[k, v] for k, v in ev_counter.most_common()])

    # 四、文献内容综述
    section('四、文献内容综述')
    if meta.get('ai_summary'):
        for para in meta['ai_summary'].split("\n\n"):
            para = para.strip()
            if not para:
                continue
            pp = doc.add_paragraph()
            pos = 0
            ast = chr(42) * 2
            pat = re.compile(re.escape(ast) + '(.+?)' + re.escape(ast))
            for m in pat.finditer(para):
                if m.start() > pos:
                    _cjk(pp.add_run(para[pos:m.start()]))
                rb = pp.add_run(m.group(1))
                rb.bold = True
                _cjk(rb, '黑体')
                pos = m.end()
            if pos < len(para):
                _cjk(pp.add_run(para[pos:]))
    else:
        doc.add_paragraph(f'总览：本批 {len(papers)} 篇文献，证据类型覆盖 '
                          + "、".join(f"{k} {v} 篇" for k, v in ev_counter.most_common(3))
                          + '。以下按 MeSH 主题词聚类归纳主要研究方向。')
        for ti, (kw, n, reps) in enumerate(topics, 1):
            ph = doc.add_paragraph()
            rr = ph.add_run(f'{ti}. {kw}（相关 {n} 篇）')
            rr.bold = True
            _cjk(rr, '黑体')
            for p in reps:
                concl = conclusion_sentence(p)
                venue = (p.get('venue') or '').strip() or '来源未标注'
                doc.add_paragraph(f"《{p['title'][:60]}》（{venue} {p.get('year','')}）"
                                  + (f"：{concl}" if concl else ""), style='List Bullet')

    # 五、TOP5
    section('五、重点文献推荐（TOP5）')
    doc.add_paragraph('评分 = 被引30%（PubMed 无引用按证据等级补偿） + 证据等级30% + 时效20% + 期刊权威度20%'
                      '（IF 分档 JCR2025，顶刊硬编码兜底）；顶刊里程碑研究 +8 分。规则透明可解释。')
    for i, (score, p, reason) in enumerate(tops, 1):
        pp = doc.add_paragraph()
        if p.get('url'):
            _pre = pp.add_run(f'{i}. ')
            _pre.bold = True
            _cjk(_pre, '黑体')
            _add_hyperlink(pp, p['url'], p['title'], bold=True)
        else:
            rr = pp.add_run(f"{i}. {p['title']}")
            rr.bold = True
            _cjk(rr, '黑体')
        doc.add_paragraph(f'推荐理由：{reason}（{score} 分）', style='List Bullet')
        try:
            b = badge(p.get('venue') or '')
            if b and b != 'IF未收录':
                _bp = doc.add_paragraph()
                _br = _bp.add_run(b + '（JCR2025 年度值）')
                _br.font.size = Pt(9)
                _br.font.color.rgb = C_ACCENT
                _cjk(_br)
        except Exception:
            pass
        if p.get('corr'):
            _cp = doc.add_paragraph()
            _cr = _cp.add_run(f"通讯：{p['corr']}"
                              + (f"｜{p['corr_aff']}" if p.get('corr_aff') else '')
                              + (f"｜{p['corr_email']}" if p.get('corr_email') else ''))
            _cr.font.size = Pt(9)
            _cjk(_cr)
        authors = (p.get('authors') or ['佚名'])[0]
        et_al = ' 等' if len(p.get('authors') or []) > 1 else ''
        meta_line = f'{authors}{et_al}｜{p.get("venue") or "来源未标注"}｜{p.get("year", "")}'
        if p.get('pmid'):
            meta_line += f'｜PMID:{p["pmid"]}'
        if p.get('doi'):
            meta_line += f'｜DOI:{p["doi"]}'
        mp = doc.add_paragraph()
        mr = mp.add_run(meta_line)
        mr.font.size = Pt(9)
        _cjk(mr)
        abstract = (p.get('abstract') or '').replace('\n', ' ')
        if abstract:
            ap = doc.add_paragraph()
            ar = ap.add_run('摘要：' + abstract[:300] + ('…' if len(abstract) > 300 else ''))
            ar.font.size = Pt(9.5)
            _cjk(ar)
        # 中文编译（双轨：AI 传入 > translate_helper 端点 > 跳过）
        k = str(p.get('pmid') or p.get('doi') or '')
        zh = translations.get(k, '')
        if not zh:
            try:
                from translate_helper import compile_zh
                zh = compile_zh(p.get('abstract') or '', k)
            except Exception:
                zh = ''
        if zh:
            zp = doc.add_paragraph()
            zr = zp.add_run('中文编译：' + zh)
            zr.font.size = Pt(9.5)
            _cjk(zr)

    # 六、获取全文
    section('六、获取全文')
    doc.add_paragraph('以上文献如需原文，建议按以下顺序获取：')
    p1 = doc.add_paragraph()
    r1 = p1.add_run('1. 智能体免费下载（推荐优先尝试）：')
    r1.bold = True
    _cjk(r1)
    p1.add_run('回到智能体对话，输入「')
    rkey = p1.add_run('帮助我下载原文')
    rkey.bold = True
    _cjk(rkey)
    p1.add_run('」——智能体将通过 ArXiv、Unpaywall、Europe PMC 等开放获取渠道，自动探测并下载合法免费的 PDF 全文，无需任何费用。')
    p2 = doc.add_paragraph()
    r2 = p2.add_run('2. 官方渠道获取：')
    r2.bold = True
    _cjk(r2)
    p2.add_run('若智能体提示无法免费获取（文献在出版商付费墙内），可点击文献清单（csv）中的链接直达文献页面，通过期刊官网、所在机构图书馆订阅，或联系通讯作者获取全文。')

    # 七、下一步
    section('七、下一步可选操作')
    for tip in ['写综述初稿：直接告诉 AI「撰写综述」',
                '获取全文：见「六、获取全文」，或直接说「帮助我下载原文」',
                '查看详情：文献清单按行查看，或把 PMID/DOI 发给 AI',
                '扩充文献：让 AI 生成更宽的检索式重跑，或放宽年份/文献类型',
                '导入文献管理：.ris → NoteExpress/EndNote；.bib → Zotero；.gbt → 中文投稿引用']:
        doc.add_paragraph(tip, style='List Number')

    # 附录：交付文件清单（相对文件名超链接 + exists() 验证铁律）
    section('附录：交付文件清单')
    files_meta = []
    for ext, label in [('csv', '文献清单（Excel 直开）'), ('ris', 'RIS（NoteExpress/EndNote 导入）'),
                       ('bib', 'BibTeX（Zotero 导入）'), ('gbt', 'GB/T 7714（中文投稿引用）'),
                       ('html', '交互版报告（可筛选）')]:
        fp = export_files.get(ext)
        if fp:
            files_meta.append((fp, label))
    for fp, label in files_meta:
        para = doc.add_paragraph(style='List Bullet')
        try:
            if Path(fp).exists():
                _add_hyperlink(para, Path(fp).name, Path(fp).name)
            else:
                para.add_run(f'{Path(fp).name}（文件不在本机，路径：{fp}）')
        except Exception:
            para.add_run(str(fp))
        tail = para.add_run(f' —— {label}')
        _cjk(tail)

    stem = stem or make_stem(query)
    out = Path(out_dir) / f"{stem}_报告_{time.strftime('%m%d')}.docx"
    out.parent.mkdir(parents=True, exist_ok=True)
    for r_el in doc.element.body.iter(qn('w:r')):
        rPr = r_el.find(qn('w:rPr'))
        if rPr is None:
            rPr = r_el.makeelement(qn('w:rPr'), {})
            r_el.insert(0, rPr)
        rf = rPr.find(qn('w:rFonts'))
        if rf is None:
            rf = rPr.makeelement(qn('w:rFonts'), {})
            rPr.insert(0, rf)
        if not rf.get(qn('w:ascii')):
            rf.set(qn('w:ascii'), 'Times New Roman')
            rf.set(qn('w:hAnsi'), 'Times New Roman')
        if not rf.get(qn('w:eastAsia')):
            rf.set(qn('w:eastAsia'), '宋体')
    saved = False
    for suffix in ('', '_v2', '_v3'):
        candidate = Path(out_dir) / f"{stem}_报告_{time.strftime('%m%d')}{suffix}.docx"
        try:
            doc.save(str(candidate))
            out = candidate
            saved = True
            break
        except PermissionError:
            continue
    if not saved:
        raise PermissionError('所有候选文件名均被占用，请关闭 Word 中的旧报告')
    return str(out)


def print_dialog_summary(query, papers, meta, report_docx, csv_path, n_translated=0):
    """对话摘要"""
    tops = top_papers(papers, 3)
    ev_counter = Counter()
    for p in papers:
        _, label = evidence_info(p)
        ev_counter[label or '原始研究/其他'] += 1
    print("\n" + "=" * 62)
    print(f"检索摘要｜{query}")
    print("=" * 62)
    print("[检索目标]")
    print(f"  「{query}」——PubMed 命中 {len(papers)} 篇"
          + (f"（库内总命中 {meta['total_count']} 篇）" if meta.get('total_count') else ''))
    tc = meta.get('total_count') or 0
    try:
        tc = int(tc)
    except (TypeError, ValueError):
        tc = 0
    if tc and len(papers) * 3 < tc:
        print(f"  [提示] 库内共 {tc} 篇，本次取回 {len(papers)} 篇——需要更全的文献池时说「扩充到 300 篇」，AI 将提高 --max_results 重跑")
    print("[检索策略]")
    print(f"  数据源 PubMed · {meta.get('years', 10)} 年回溯 · relevance 排序")
    if meta.get('article_type'):
        print(f"  证据类型过滤：{meta['article_type']}[pt]")
    print("  证据分布：" + "、".join(f"{k} {v} 篇" for k, v in ev_counter.most_common(4)))
    if tops:
        print("[标志性研究]")
        for score, p, reason in tops:
            ev = reason.split('、')[0] if reason else '相关'
            venue = (p.get('venue') or '').strip()
            print(f"  {ev}：{p['title'][:52]}（{venue} {p.get('year','')}）")
    print("[交付物]")
    print(f"  查询报告：{report_docx}")
    print(f"  文献清单：{csv_path}")
    if n_translated:
        print(f"  （TOP5 中文编译 {n_translated}/5 篇）")
    print("[下一步可选]")
    print("  1) 回复文献编号，查看摘要与详情")
    print("  2) 说「下载全文」——九级 OA 渠道探测免费 PDF")
    print("  3) 说「继续检索」——放宽年份/扩词再跑")
    print("  4) 文献管理——.ris 导入 NoteExpress / .bib 导入 Zotero / .gbt 直接用于中文投稿")
    print("=" * 62)


DIMENSIONS = [
    ('Randomized Controlled Trial', 0.40),
    ('Meta-Analysis', 0.20),
    ('Systematic Review', 0.15),
    ('Practice Guideline', 0.10),
]


def search_dimensions(query, total, years, out_dir=None):
    """循证分维度检索：RCT/Meta/SR/指南四轮独立检索 + 综合补充 → PMID 去重合并。
    用于综述/循证场景：单轮 relevance 排序偏向 RCT，Meta/指南常排不进前列——分轮保证证据结构完整。"""
    import pubmed_search
    papers, seen = [], set()
    used = 0
    for pt, ratio in DIMENSIONS:
        quota = max(10, round(total * ratio))
        batch = pubmed_search.search_pubmed(query, quota, years, pt)
        new = [p for p in batch if p.get('pmid') and p['pmid'] not in seen]
        seen.update(p.get('pmid') for p in new)
        papers.extend(new)
        used += len(new)
        print(f"  维度[{pt}]: +{len(new)} 篇（累计 {used}）")
    # 综合补充到目标
    if used < total:
        batch = pubmed_search.search_pubmed(query, total - used, years, None)
        new = [p for p in batch if p.get('pmid') and p['pmid'] not in seen]
        seen.update(p.get('pmid') for p in new)
        papers.extend(new)
        print(f"  维度[综合补充]: +{len(new)} 篇（合计 {len(papers)}）")
    return papers


def run_pipeline(query, max_results=100, years=10, article_type=None, out_dir=None,
                 translations_file=None, summary_file=None, name=None, dimensions=False):
    """一条龙：检索 → 全格式导出 → docx 报告 → 对话摘要。
    dimensions=True 走循证分维度多轮合并（综述/循证场景，产出 150-300 篇）"""
    import pubmed_search
    if dimensions:
        print("循证分维度检索（RCT 40% / Meta 20% / SR 15% / 指南 10% / 综合补充）：")
        papers = search_dimensions(query, max_results, years)
        # 库内总命中以综合轮为准
        pubmed_search.search_pubmed(query, 1, years, None)
        total = getattr(pubmed_search.search_pubmed, 'last_total', None) or len(papers)
    else:
        papers = pubmed_search.search_pubmed(query, max_results, years, article_type)
        total = getattr(pubmed_search.search_pubmed, 'last_total', None) or len(papers)
    if not papers:
        print("0 结果，未生成交付物")
        return None
    meta = {'years': years, 'article_type': article_type, 'name': name,
            'total_count': total, 'max_results': max_results, 'dimensions': dimensions}
    if summary_file:
        meta['ai_summary'] = Path(summary_file).read_text(encoding='utf-8').strip()
    out_dir = out_dir or str(Path(__file__).parent / "results")
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    stem = make_stem(query, name)
    ts = time.strftime('%m%d')
    # 全格式导出
    export_files = {}
    export_files['csv'] = export_csv(papers, Path(out_dir) / f"{stem}_{ts}.csv")
    export_files['ris'] = export_ris(papers, Path(out_dir) / f"{stem}_{ts}.ris")
    export_files['bib'] = export_bibtex(papers, Path(out_dir) / f"{stem}_{ts}.bib")
    export_files['gbt'] = export_gbt(papers, Path(out_dir) / f"{stem}_{ts}.gbt")
    print(f"文献清单: {export_files['csv']}")
    # 主交付：Word 报告
    docx_path = generate_docx_report(query, papers, meta, out_dir,
                                     translations=translations_file, export_files=export_files, stem=stem)
    print(f"查询报告: {docx_path}")
    # 交互版 HTML
    try:
        html_path = export_html(papers, query, meta, out_dir, translations=translations_file, stem=stem)
        print(f"交互报告: {html_path}")
    except Exception as e:
        print(f"html 跳过: {str(e)[:60]}")
    # 原始 JSON
    json_path = Path(out_dir) / f"{stem}_{ts}.json"
    json_path.write_text(json.dumps({'query': query, 'name': name, 'years': years,
                                      'article_type': article_type, 'dimensions': dimensions,
                                      'total_count': meta.get('total_count'),
                                      'papers': papers}, ensure_ascii=False), encoding='utf-8')
    n_tr = sum(1 for _s, p, _r in top_papers(papers, 5)
               if translations_file and translations_file.get(str(p.get('pmid') or '')))
    print_dialog_summary(query, papers, meta, docx_path, export_files['csv'], n_translated=n_tr)
    return docx_path


def main():
    if sys.platform == 'win32':
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser(description='PubMed 检索报告生成器 v3.0')
    sub = parser.add_subparsers(dest='cmd')
    p1 = sub.add_parser('search', help='一条龙')
    p1.add_argument('--query', required=True)
    p1.add_argument('--max_results', type=int, default=100)
    p1.add_argument('--years', type=int, default=10)
    p1.add_argument('--article_type', default=None)
    p1.add_argument('--outdir', default=None)
    p1.add_argument('--name', default=None, help='交付文件名主干（如 "GLP-1肥胖"）；未传则自动从检索式提炼短名')
    p1.add_argument('--dimensions', action='store_true', help='循证分维度检索（RCT/Meta/SR/指南四轮+综合补充，综述/循证场景必开，产出150-300篇）')
    p1.add_argument('--translations-file', default=None,
                    help='AI 编译的 TOP5 中文摘要 JSON（键=pmid）——主轨，AI 在对话中生成后传入')
    p1.add_argument('--summary-file', default=None,
                    help='AI 执笔综述文本文件（有则第四章替代规则聚类）')
    p2 = sub.add_parser('report', help='对已有 JSON 补报告（--input 模式：不重新检索，补中文编译/AI综述后重出）')
    p2.add_argument('--input', required=True)
    p2.add_argument('--outdir', default=None)
    p2.add_argument('--translations-file', default=None)
    p2.add_argument('--summary-file', default=None)
    args = parser.parse_args()

    if args.cmd == 'search':
        tf = None
        if args.translations_file:
            try:
                tf = json.loads(Path(args.translations_file).read_text(encoding='utf-8'))
            except Exception as e:
                print(f"translations-file 读取失败（忽略）: {e}")
        sf = None
        if args.summary_file:
            try:
                sf = args.summary_file
            except Exception:
                pass
        run_pipeline(args.query, args.max_results, args.years, args.article_type,
                     args.outdir, translations_file=tf, summary_file=sf, name=args.name,
                     dimensions=args.dimensions)
    elif args.cmd == 'report':
        data = json.loads(Path(args.input).read_text(encoding='utf-8'))
        papers = data.get('papers') or (data.get('zh_papers', []) + data.get('en_papers', []))
        tf = None
        if args.translations_file:
            try:
                tf = json.loads(Path(args.translations_file).read_text(encoding='utf-8'))
            except Exception:
                pass
        sf = None
        if args.summary_file:
            try:
                sf = Path(args.summary_file).read_text(encoding='utf-8').strip()
            except Exception:
                pass
        meta = {'years': data.get('years', 10), 'article_type': data.get('article_type'),
                'name': data.get('name'), 'total_count': data.get('total_count', len(papers))}
        if sf:
            meta['ai_summary'] = sf
        out_dir = args.outdir or str(Path(args.input).parent)
        query = data.get('query', 'results')
        stem2 = make_stem(query, data.get('name'))
        export_files = {'csv': export_csv(papers, Path(out_dir) / f"{stem2}_{time.strftime('%m%d')}.csv")}
        export_files['ris'] = export_ris(papers, Path(out_dir) / f"{stem2}_{time.strftime('%m%d')}.ris")
        export_files['bib'] = export_bibtex(papers, Path(out_dir) / f"{stem2}_{time.strftime('%m%d')}.bib")
        export_files['gbt'] = export_gbt(papers, Path(out_dir) / f"{stem2}_{time.strftime('%m%d')}.gbt")
        docx_p = generate_docx_report(query, papers, meta, out_dir, translations=tf, export_files=export_files, stem=stem2)
        try:
            html_p = export_html(papers, query, meta, out_dir, translations=tf, stem=stem2)
            print("报告已生成：")
            print("  docx:", docx_p)
            print("  html:", html_p)
        except Exception:
            print("  docx:", docx_p)
        # AI 编译引导：未传 translations 时，输出 TOP5 的 PMID+摘要位置供 AI 下一步编译
        if not tf:
            tops = top_papers(papers, 5)
            missing = [p for _s, p, _r in tops if str(p.get('pmid') or '') not in (tf or {})]
            if missing:
                print("\n【下一步·TOP5 中文编译清单】（AI 按 SKILL.md 步骤 3a 编译后经 --translations-file 传入重跑）")
                for i, p in enumerate(missing, 1):
                    print(f"  {i}. PMID:{p.get('pmid')} | {p['title'][:56]}")
                print(f"（摘要全文见 {args.input} 或 TOP5 已在本对话上下文中）")


if __name__ == "__main__":
    main()
