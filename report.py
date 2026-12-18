#!/usr/bin/env python3
"""
PubMed 检索报告生成器 v2.0
主交付物：查询报告.docx（Word，Benchmark 学术风格）+ 文献清单.csv（UTF-8-BOM）
辅助：对话摘要（七段式）

评分 = 权威度(40%：IF 分档+核心) + 证据等级(30%) + 时效(20%) + 被引(10%)
（PubMed API 不返回被引数，被引权重低于多源版；IF 表查得，未收录不编造）
"""

import sys
import csv
import json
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

CSV_FIELDS = ['title', 'authors', 'year', 'venue', 'publication_type', 'keywords',
              'doi', 'pmid', 'citations', 'is_oa', 'corr', 'corr_email', 'url', 'abstract']


def evidence_info(paper):
    text = ' '.join(str(paper.get(k) or '') for k in ('publication_type', 'keywords', 'title')).lower()
    for keys, weight, label in EVIDENCE_WEIGHT:
        if any(k in text for k in keys):
            return weight, label
    return OTHER_WEIGHT, None


def paper_score(paper):
    """可解释评分：权威度40% + 证据等级30% + 时效20% + 被引10%"""
    from if_helper import authority_score
    ev_w, ev_label = evidence_info(paper)
    auth = authority_score(paper.get('venue') or '', paper.get('is_core') or False)
    if auth is None:
        # IF 表未收录（多为小众/新刊）：权威度取基线 0.5，绝不编造 IF
        auth = 0.5
    citations = paper.get('citations') or 0
    cit_score = min(citations / 50, 1.0)
    year = paper.get('year') or 0
    recency = 1.0 if year >= 2024 else (0.7 if year >= 2020 else (0.4 if year else 0.2))
    score = round((auth * 0.4 + ev_w * 0.3 + recency * 0.2 + cit_score * 0.1) * 100)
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
        if (p.get('citations') or 0) >= 20:
            reasons.append(f"被引{p['citations']}次")
        if (p.get('year') or 0) >= 2025:
            reasons.append('最新研究')
        if p.get('pmid'):
            reasons.append(f"PMID:{p['pmid']}")
        scored.append((score, p, '、'.join(reasons) or '主题相关'))
    scored.sort(key=lambda x: -x[0])
    return scored[:n]


def summarize_topics(papers, n_topics=5, per_topic=2):
    """关键词聚类主题归纳（MeSH 优先）"""
    topic_papers = {}
    for p in papers:
        for kw in (p.get('keywords') or '').split(';'):
            kw = kw.strip()
            if len(kw) >= 3 and not any(t in kw for t in ('Humans', 'Animals', 'Male', 'Female',
                    'Adult', 'Aged', 'Middle Aged', 'Child', 'Adolescent', 'Female')):
                topic_papers.setdefault(kw.lower(), []).append(p)
    ranked = sorted(topic_papers.items(), key=lambda kv: -len(kv[1]))[:n_topics]
    return [(kw, len(ps), ps[:per_topic]) for kw, ps in ranked]


def conclusion_sentence(paper):
    """从摘要提取结论句（RESULTS/CONCLUSION 段优先）"""
    abstract = paper.get('abstract') or ''
    for tag in ('CONCLUSION:', 'CONCLUSIONS:', 'RESULT:', 'RESULTS:'):
        idx = abstract.find(tag)
        if idx >= 0:
            frag = abstract[idx:idx + 200].split('. ')[0].replace(tag, '').strip()
            if len(frag) >= 10:
                return frag
    return ''


def export_csv(papers, out_path):
    """文献清单 CSV（UTF-8-BOM，Excel 直开）"""
    with open(out_path, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction='ignore')
        w.writeheader()
        for p in papers:
            row = dict(p)
            row['authors'] = '; '.join(p.get('authors') or [])
            row['is_oa'] = '是' if p.get('is_oa') else ''
            row['citations'] = p.get('citations') or 0
            row['abstract'] = (p.get('abstract') or '').replace('\n', ' ')
            w.writerow(row)
    return str(out_path)


def generate_docx_report(query, papers, meta, out_dir):
    """Word 查询报告（主交付物）"""
    from docx import Document
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx_benchmark_style import (style_document, add_benchmark_table,
                                      add_meta_line, _cjk, C_ACCENT)
    from if_helper import badge

    ts = time.strftime('%Y-%m-%d %H:%M')
    THEME = RGBColor(0x14, 0x14, 0x14)
    year_counter = Counter(str(p.get('year') or '未知') for p in papers)
    ev_counter = Counter()
    for p in papers:
        _, label = evidence_info(p)
        ev_counter[label or '原始研究/其他'] += 1
    n_pmid = sum(1 for p in papers if p.get('pmid'))
    tops = top_papers(papers, 5)
    topics = summarize_topics(papers)

    doc = Document()
    style_document(doc)

    h = doc.add_heading(f'PubMed 文献检索报告：{query}', level=0)
    for run in h.runs:
        run.font.color.rgb = THEME
        _cjk(run, '黑体')
    sub = add_meta_line(doc, f"{ts} · pubmed skill v2.0 · {meta.get('years', 10)}年回溯 · 命中 {len(papers)} 篇")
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
    rows = [['检索词', query],
            ['命中文献总数', f'{len(papers)} 篇'],
            ['含 PMID（可溯源）', f'{n_pmid} 篇'],
            ['检索时间', ts]]
    yr = meta.get('years', 10)
    this_year = time.localtime().tm_year
    rows.append(['年份限定', f'{this_year - yr}-{this_year}（近 {yr} 年）'])
    if meta.get('total_count'):
        rows.append(['库内总命中', f"{meta['total_count']} 篇（本次取回 {len(papers)} 篇）"])
    table(['项目', '数值'], rows)

    # 二、检索策略
    section('二、检索策略')
    doc.add_paragraph(f'检索式：{query}', style='List Bullet')
    if meta.get('article_type'):
        doc.add_paragraph(f"证据类型过滤：{meta['article_type']}[pt]", style='List Bullet')
    doc.add_paragraph(f'数据源：PubMed（MEDLINE，NCBI E-utilities）', style='List Bullet')
    doc.add_paragraph('排序：relevance（NCBI 相关性）', style='List Bullet')

    # 三、结果统计
    section('三、结果统计')
    doc.add_paragraph('年份分布', style='List Bullet')
    table(['年份', '篇数'], [[k, v] for k, v in year_counter.most_common(6)])
    doc.add_paragraph('证据类型分布', style='List Bullet')
    table(['证据类型', '篇数'], [[k, v] for k, v in ev_counter.most_common()])

    # 四、主题聚类综述
    section('四、文献内容综述')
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

    # 五、重点文献 TOP5
    section('五、重点文献推荐（TOP5）')
    doc.add_paragraph('评分 = 权威度(40%：IF 分档) + 证据等级(30%) + 时效(20%) + 被引(10%)，规则透明可解释。')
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
                '导入文献管理：文献清单 csv 可直接导入 Excel / NoteExpress']:
        doc.add_paragraph(tip, style='List Number')

    # 附录：交付文件清单（相对文件名超链接，整目录转发可点）
    section('附录：交付文件清单')
    csv_path = Path(out_dir) / f"{query.replace(' ', '_')[:40]}_{time.strftime('%m%d')}.csv"
    files_meta = [(str(csv_path), '文献清单（14列全字段，Excel 直开）')]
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

    out = Path(out_dir) / f"{query.replace(' ', '_')[:40]}_报告_{time.strftime('%m%d')}.docx"
    out.parent.mkdir(parents=True, exist_ok=True)
    # 兜底：未显式设字体的 run 补宋体/Times New Roman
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
        candidate = Path(out_dir) / f"{query.replace(' ', '_')[:40]}_报告_{time.strftime('%m%d')}{suffix}.docx"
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


def _add_hyperlink(paragraph, url, text, bold=False):
    """docx 真超链接（外部关系+XML；相对文件名也走此通道，Word 按报告目录解析）"""
    part = paragraph.part
    r_id = part.relate_to(url, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink", is_external=True)
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    hyperlink = OxmlElement('w:hyperlink')
    hyperlink.set(qn('r:id'), r_id)
    new_run = OxmlElement('w:r')
    rPr = OxmlElement('w:rPr')
    new_run.append(rPr)
    t = OxmlElement('w:t')
    t.text = text
    new_run.append(t)
    hyperlink.append(new_run)
    paragraph._p.append(hyperlink)


def print_dialog_summary(query, papers, meta, report_docx, csv_path):
    """对话摘要（AI 渲染时按 SKILL.md 模板加粗前缀）"""
    tops = top_papers(papers, 3)
    src_years = Counter(str(p.get('year') or '?') for p in papers)
    print("\n" + "=" * 62)
    print(f"检索摘要｜{query}")
    print("=" * 62)
    print("[检索目标]")
    print(f"  「{query}」——PubMed 命中 {len(papers)} 篇")
    if meta.get('total_count'):
        print(f"  （库内总命中 {meta['total_count']} 篇，本次取回 {len(papers)} 篇）")
    print("[检索策略]")
    print(f"  数据源：PubMed（MEDLINE）· {meta.get('years', 10)} 年回溯 · relevance 排序")
    if meta.get('article_type'):
        print(f"  证据类型过滤：{meta['article_type']}[pt]")
    print(f"  近年分布：" + "、".join(f"{y}年 {n}篇" for y, n in src_years.most_common(3)))
    if tops:
        print("[标志性研究]")
        for score, p, reason in tops:
            ev = reason.split('、')[0] if reason else '相关'
            venue = (p.get('venue') or '').strip()
            year = p.get('year', '')
            print(f"  {ev}：{p['title'][:52]}（{venue} {year}）")
    print("[交付物]")
    print(f"  查询报告：{report_docx}")
    print(f"  文献清单：{csv_path}")
    print("[下一步可选]")
    print("  1) 回复文献编号，查看摘要与详情")
    print("  2) 说「下载全文」——九级 OA 渠道探测免费 PDF")
    print("  3) 说「继续检索」——放宽年份/扩词再跑")
    print("  4) 文献清单 csv → Excel / NoteExpress 直接导入")
    print("=" * 62)


def run_pipeline(query, max_results=100, years=10, article_type=None, out_dir=None):
    """一条龙：检索 → CSV → docx 报告 → 对话摘要"""
    import pubmed_search
    papers = pubmed_search.search_pubmed(query, max_results, years, article_type)
    if not papers:
        print("0 结果，未生成交付物")
        return None, None, None
    meta = {'years': years, 'article_type': article_type,
            'total_count': getattr(pubmed_search.search_pubmed, 'last_total', None) or len(papers)}
    out_dir = out_dir or str(Path(__file__).parent / "results")
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    stem = query.replace(' ', '_')[:40]
    csv_path = export_csv(papers, Path(out_dir) / f"{stem}_{time.strftime('%m%d')}.csv")
    print(f"文献清单: {csv_path}")
    docx_path = generate_docx_report(query, papers, meta, out_dir)
    print(f"查询报告: {docx_path}")
    # 原始 JSON 存档（下载脚本 --file 消费）
    json_path = Path(out_dir) / f"{stem}_{time.strftime('%m%d')}.json"
    json_path.write_text(json.dumps({'query': query, 'papers': papers}, ensure_ascii=False), encoding='utf-8')
    print_dialog_summary(query, papers, meta, docx_path, csv_path)
    return docx_path, csv_path, str(json_path)


def main():
    if sys.platform == 'win32':
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser(description='PubMed 检索报告生成器')
    sub = parser.add_subparsers(dest='cmd')
    p1 = sub.add_parser('search', help='一条龙：检索→CSV→Word报告')
    p1.add_argument('--query', required=True)
    p1.add_argument('--max_results', type=int, default=100)
    p1.add_argument('--years', type=int, default=10)
    p1.add_argument('--article_type', default=None)
    p1.add_argument('--outdir', default=None)
    p2 = sub.add_parser('report', help='对已有 JSON 补生成报告')
    p2.add_argument('--input', required=True)
    p2.add_argument('--outdir', default=None)
    args = parser.parse_args()

    if args.cmd == 'search':
        run_pipeline(args.query, args.max_results, args.years, args.article_type, args.outdir)
    elif args.cmd == 'report':
        data = json.loads(Path(args.input).read_text(encoding='utf-8'))
        papers = data.get('papers') or (data.get('zh_papers', []) + data.get('en_papers', []))
        meta = {'years': data.get('years', 10), 'article_type': data.get('article_type'),
                'total_count': data.get('total_count', len(papers))}
        out_dir = args.outdir or str(Path(args.input).parent)
        query = data.get('query', 'results')
        csv_path = export_csv(papers, Path(out_dir) / f"{query.replace(' ', '_')[:40]}_{time.strftime('%m%d')}.csv")
        generate_docx_report(query, papers, meta, out_dir)
        print(f"文献清单: {csv_path}")


if __name__ == "__main__":
    main()
