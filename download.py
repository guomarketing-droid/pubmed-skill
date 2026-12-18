#!/usr/bin/env python3
"""
OA 全文下载决策树 v2.0（全部免费合法渠道，找到即停）

渠道优先级:
  1  ArXiv 直链          论文有 arXiv ID（doi 10.48550/arxiv.XXXX）
  2  Unpaywall 探测      DOI → oa_status；closed → 提前终止标付费
  3  CORE 聚合器         需 CORE_API_KEY（可选）
  4  OpenAlex 存档       best_oa_location.pdf_url
  5  Semantic Scholar    openAccessPdf
  6  Crossref 链接       link[] content-type=application/pdf
  7  DOI.org 重定向      PDF 直下；landing page 标在线阅读
  8  Europe PMC/PMC      生物医药免费图书馆（NIH/威康资助强制开放，医学场景命中率高）
  9  bioRxiv/medRxiv     生物医学预印本

五态标记: fetched✓(已获取) / online📖(在线阅读) / paid💰(付费墙) / manual🔍(手动) / not_attempted-(未试)

用法:
  python download.py --doi "10.1038/s41591-025-03671-1"
  python download.py --doi "doi1,doi2,doi3"
  python download.py --pmid 40159279                    # PMID → esummary 解析 DOI
  python download.py --file results.json --limit 10     # 检索结果批量
"""

import requests
import sys
import os
import re
import json
import time
import argparse
from pathlib import Path

SKILL_DIR = Path(__file__).parent
DOWNLOAD_DIR = SKILL_DIR / "downloads"

HEADERS = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) pubmed-skill/2.0'}


def _email():
    """Unpaywall 要求邮箱（不做验证，但建议真实）"""
    for k in ("OPENALEX_EMAIL", "UNPAYWALL_EMAIL"):
        v = os.getenv(k, '')
        if v and '@' in v:
            return v
    return "pubmed-skill@user.example.com"


def _save_pdf(content, doi):
    if not content or not content[:5].startswith(b'%PDF'):
        return None
    safe = re.sub(r'[^0-9A-Za-z.\-]', '_', doi)[:80]
    DOWNLOAD_DIR.mkdir(exist_ok=True)
    fp = DOWNLOAD_DIR / f"{safe}.pdf"
    fp.write_bytes(content)
    return str(fp)


def _try_url(url, doi, timeout=30):
    try:
        r = requests.get(url, headers=HEADERS, timeout=timeout, allow_redirects=True)
        ct = r.headers.get('content-type', '')
        if r.status_code == 200 and ('pdf' in ct or r.content[:5].startswith(b'%PDF')):
            return _save_pdf(r.content, doi)
        if r.status_code == 403:
            return '403'
    except Exception:
        pass
    return None


def ch1_arxiv(doi, title=''):
    m = re.search(r'10\.48550/arxiv\.(\d+\.\d+)', doi, re.I)
    if m:
        return _try_url(f"https://arxiv.org/pdf/{m.group(1)}", doi)
    return None


def ch2_unpaywall(doi, title=''):
    """返回 (pdf或None, oa_status或None)"""
    try:
        r = requests.get(f"https://api.unpaywall.org/v2/{doi}",
                         params={'email': _email()}, headers=HEADERS, timeout=20)
        if r.status_code != 200:
            return None, None
        d = r.json()
        status = d.get('oa_status')
        loc = d.get('best_oa_location') or {}
        pdf_url = loc.get('url_for_pdf') or loc.get('url')
        if pdf_url:
            got = _try_url(pdf_url, doi)
            if got and got != '403':
                return got, status
        return None, status
    except Exception:
        return None, None


def ch3_core(doi, title=''):
    key = os.getenv('CORE_API_KEY')
    if not key:
        return None
    try:
        r = requests.get("https://api.core.ac.uk/v3/search/works",
                         params={'q': f'doi:"{doi}"', 'limit': 1},
                         headers={'Authorization': f'Bearer {key}', **HEADERS}, timeout=20)
        if r.status_code == 200:
            items = r.json().get('results', [])
            if items and items[0].get('downloadUrl'):
                return _try_url(items[0]['downloadUrl'], doi)
    except Exception:
        pass
    return None


def ch4_openalex(doi, title=''):
    try:
        r = requests.get(f"https://api.openalex.org/works/doi:{doi}", headers=HEADERS, timeout=20)
        if r.status_code == 200:
            loc = r.json().get('best_oa_location') or {}
            if loc.get('pdf_url'):
                return _try_url(loc['pdf_url'], doi)
    except Exception:
        pass
    return None


def ch5_semantic(doi, title=''):
    try:
        r = requests.get(f"https://api.semanticscholar.org/graph/v1/paper/DOI:{doi}",
                         params={'fields': 'openAccessPdf'}, headers=HEADERS, timeout=20)
        if r.status_code == 200:
            pdf = r.json().get('openAccessPdf') or {}
            if pdf.get('url'):
                return _try_url(pdf['url'], doi)
    except Exception:
        pass
    return None


def ch6_crossref(doi, title=''):
    try:
        r = requests.get(f"https://api.crossref.org/works/{doi}", headers=HEADERS, timeout=20)
        if r.status_code == 200:
            for link in r.json().get('message', {}).get('link', []):
                if 'pdf' in (link.get('content-type') or ''):
                    got = _try_url(link['URL'], doi)
                    if got and got != '403':
                        return got
    except Exception:
        pass
    return None


def ch7_doi_redirect(doi, title=''):
    try:
        r = requests.get(f"https://doi.org/{doi}", headers=HEADERS, timeout=25, allow_redirects=True)
        ct = r.headers.get('content-type', '')
        if r.status_code == 200 and ('pdf' in ct or r.content[:5].startswith(b'%PDF')):
            return _save_pdf(r.content, doi)
        if r.status_code == 200 and 'html' in ct:
            return 'ONLINE:' + str(r.url)
        if r.status_code == 403:
            return '403'
    except Exception:
        pass
    return None


def ch8_europepmc(doi, title=''):
    try:
        r = requests.get("https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                         params={'query': f'DOI:"{doi}"', 'format': 'json', 'pageSize': 1},
                         headers=HEADERS, timeout=20)
        if r.status_code == 200:
            results = r.json().get('resultList', {}).get('result', [])
            if results:
                hit = results[0]
                pmcid = hit.get('pmcid', '')
                if pmcid:
                    return _try_url(f"https://europepmc.org/articles/{pmcid}?pdf=render", doi)
                if hit.get('source') == 'PPR':
                    return None  # 预印本交给渠道9
    except Exception:
        pass
    return None


def ch9_biorxiv(doi, title=''):
    for prefix in ('biorxiv', 'medrxiv'):
        try:
            r = requests.get(f"https://api.biorxiv.org/details/{prefix}/{doi}/1/1",
                             headers=HEADERS, timeout=20)
            if r.status_code == 200:
                coll = r.json().get('collection', [])
                if coll:
                    return _try_url(f"https://www.{prefix}.org/content/{doi}v{coll[0].get('version',1)}.full.pdf", doi)
        except Exception:
            pass
    return None


CHANNELS = [
    (1, 'ArXiv 直链', ch1_arxiv),
    (2, 'Unpaywall', ch2_unpaywall),
    (3, 'CORE', ch3_core),
    (4, 'OpenAlex', ch4_openalex),
    (5, 'Semantic Scholar', ch5_semantic),
    (6, 'Crossref', ch6_crossref),
    (7, 'DOI.org', ch7_doi_redirect),
    (8, 'Europe PMC', ch8_europepmc),
    (9, 'bioRxiv/medRxiv', ch9_biorxiv),
]

PUBLISHER_TABLE = """## 出版商排障表
| 出版商 | 现象 | 原因 | 应对 |
|--------|------|------|------|
| OUP(牛津) | 403 | Bronze OA 禁机器下载 | 点链接在线阅读手动保存 |
| IEEE | 403 | 需机构 IP | CC-BY 论文可直下，其余走机构 |
| Elsevier | 403 | 付费墙 | 找 Green OA 版（Unpaywall 已试）|
| Springer Nature | 403 | 付费墙+反爬 | 找 ArXiv 预印本 |
| Nature 系 | 403 | 几乎无免费 PDF | 查作者自存档/机构图书馆 |
| Wiley | 403 | 付费墙 | 同 Elsevier |"""


def download_one(doi, title=''):
    """单篇决策树，返回记录 dict"""
    if sys.platform == 'win32':
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    doi = (doi or '').strip().replace('https://doi.org/', '')
    rec = {'doi': doi, 'title': (title or '')[:60], 'status': 'manual', 'mark': '[全文:手动 🔍]',
           'channel': '—', 'file': '', 'note': ''}
    if not doi:
        rec.update(status='not_attempted', mark='[全文:未尝试 -]', note='无 DOI')
        return rec
    oa_status = None
    for num, name, fn in CHANNELS:
        try:
            result = fn(doi, title)
        except Exception:
            result = None
        if num == 2:
            result, oa_status = result if isinstance(result, tuple) else (result, None)
        if isinstance(result, str) and result.startswith('ONLINE:'):
            rec.update(status='online', mark='[全文:在线 📖]', channel=f'渠道{num} {name}',
                       file=result[7:], note='可在线阅读，需手动保存')
            return rec
        if result and result != '403':
            rec.update(status='fetched', mark='[全文:已获取 ✓]', channel=f'渠道{num} {name}', file=result)
            return rec
        if result == '403':
            rec['note'] = f'渠道{num} 403'
        # Unpaywall closed → 提前终止标付费（下游注定失败不浪费时间）
        if num == 2 and oa_status == 'closed':
            rec.update(status='paid', mark='[全文:付费 💰]', note='closed access（Unpaywall 判定）')
            return rec
        time.sleep(0.2)
    rec['note'] = (rec.get('note') or '') + (f' | oa={oa_status}' if oa_status else '')
    return rec


def _pmid_to_doi(pmid):
    r = requests.get("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
                     params={'db': 'pubmed', 'id': pmid, 'retmode': 'json'}, timeout=20)
    art = r.json()['result'][str(pmid)]
    doi = next((i['value'] for i in art.get('articleids', []) if i['idtype'] == 'doi'), '')
    return doi, art.get('title', '')


def main():
    parser = argparse.ArgumentParser(description='OA 全文下载决策树')
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--doi', help='DOI，多篇逗号分隔')
    group.add_argument('--file', help='检索结果 JSON（自动取全部 DOI）')
    group.add_argument('--pmid', help='PubMed PMID，先解析为 DOI')
    parser.add_argument('--limit', type=int, default=20, help='批量上限')
    args = parser.parse_args()
    if sys.platform == 'win32':
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')

    targets = []
    if args.doi:
        for d in args.doi.split(','):
            targets.append((d.strip(), ''))
    elif args.pmid:
        try:
            targets.append(_pmid_to_doi(args.pmid))
        except Exception as e:
            print(f"PMID 解析失败: {e}")
            sys.exit(1)
    else:
        data = json.loads(Path(args.file).read_text(encoding='utf-8'))
        papers = data.get('zh_papers', []) + data.get('en_papers', []) if isinstance(data, dict) else data
        if isinstance(data, dict) and not papers:
            papers = data.get('papers', [])
        seen = set()
        for p in papers:
            d = (p.get('doi') or '').strip()
            if d and d not in seen:
                seen.add(d)
                targets.append((d, p.get('title', '')))
        targets = targets[:args.limit]

    print(f"下载决策树 | 目标 {len(targets)} 篇")
    print("=" * 60)
    results = []
    for doi, title in targets:
        rec = download_one(doi, title)
        results.append(rec)
        print(f"{rec['mark']} {rec['title'] or rec['doi'][:50]}")
        if rec['file']:
            print(f"   -> {rec['file']}")
        if rec['channel'] != '—':
            print(f"   渠道: {rec['channel']}")

    fetched = sum(1 for r in results if r['status'] == 'fetched')
    online = sum(1 for r in results if r['status'] == 'online')
    paid = sum(1 for r in results if r['status'] == 'paid')
    print("\n" + "=" * 60)
    print(f"已获取 {fetched} | 在线可读 {online} | 付费墙 {paid} | 手动/其他 {len(results) - fetched - online - paid}")
    if paid:
        print("\n" + PUBLISHER_TABLE)

    # 结果落盘（供报告引用）
    out = DOWNLOAD_DIR / f"download_report_{time.strftime('%m%d_%H%M')}.json"
    DOWNLOAD_DIR.mkdir(exist_ok=True)
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f"\n结果已保存: {out}")


if __name__ == "__main__":
    main()
