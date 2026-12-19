#!/usr/bin/env python3
"""
PubMed 医学文献搜索（NCBI E-utilities API）v2.0
- 批量 efetch（200 PMID/请求，比旧版逐条快 10 倍以上）
- 全字段解析：结构化摘要标签 / MeSH 主题词 / publication type / 通讯作者
- --en-query：AI 生成的专业检索式直通（OR 组、药物名全拼缩写）
- --years 年份限定；--article_type 循证过滤器（RCT/Meta/指南）
API Key 可选：环境变量 NCBI_API_KEY（免费申请 https://www.ncbi.nlm.nih.gov/account/settings/）
匿名 3 次/秒，有 key 10 次/秒
"""

import requests
import sys
import argparse
import os
import json
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path


_key_invalid = False  # 进程内标记：无效 Key 一旦检出，后续请求全部直接走匿名


def _ncbi_get(url, params, api_key, timeout=30, max_retries=3):
    """NCBI GET 统一入口：无效 Key 自动降级匿名（全进程一次警告）；429/503 错峰重试（指数退避）"""
    global _key_invalid
    params = dict(params)
    if api_key and not _key_invalid:
        params['api_key'] = api_key
    for attempt in range(max_retries):
        resp = requests.get(url, params=params, timeout=timeout)
        # 400 invalid key → 降级匿名，全进程只警告一次
        if resp.status_code == 400 and 'invalid' in resp.text.lower() and params.get('api_key'):
            _key_invalid = True
            print("⚠️ NCBI_API_KEY 无效，已自动降级匿名访问（免费 3 次/秒，功能不受影响）。"
                  "修复：到 https://www.ncbi.nlm.nih.gov/account/settings/ 重新生成，"
                  '或运行 setx NCBI_API_KEY "" 清除无效配置。', file=sys.stderr)
            params.pop('api_key', None)
            continue
        # 429 = 限流：退避错峰后重试
        if resp.status_code == 429 and attempt < max_retries - 1:
            wait = 3 * (2 ** attempt)  # 3s → 6s → 12s
            print(f"⏳ NCBI 限流（429），{wait} 秒后自动重试（第 {attempt + 2}/{max_retries} 次）…", file=sys.stderr)
            time.sleep(wait)
            continue
        # 503 = 服务暂不可用：同样错峰重试
        if resp.status_code == 503 and attempt < max_retries - 1:
            wait = 5 * (2 ** attempt)
            print(f"⏳ NCBI 暂忙（503），{wait} 秒后自动重试…", file=sys.stderr)
            time.sleep(wait)
            continue
        return resp
    return resp


def search_pubmed(query: str, max_results: int = 100, years: int = 10,
                  article_type: str = None) -> list:
    """
    Args:
        query: 检索式（支持 PubMed 完整语法；优先用 AI 生成的专业检索式）
        max_results: 返回数量
        years: 回溯年数（默认10年）
        article_type: publication type 过滤器，如 'Randomized Controlled Trial' /
                      'Meta-Analysis'，可传 OR 组合
    """
    api_key = os.getenv('NCBI_API_KEY', '')

    this_year = datetime.now().year
    full_query = f"({query}) AND {this_year - years}:{this_year}[pdat]"
    if article_type:
        full_query += f" AND ({article_type})[pt]"

    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"

    # 第一步：esearch 批量拿 PMID（_ncbi_get 统一处理无效Key降级/429错峰）
    search_params = {'db': 'pubmed', 'term': full_query, 'retmax': max_results,
                      'retmode': 'json', 'sort': 'relevance', 'retstart': 0}
    try:
        resp = _ncbi_get(f"{base}/esearch.fcgi", search_params, api_key, timeout=30)
        resp.raise_for_status()
        es = resp.json().get('esearchresult', {})
        pmids = es.get('idlist', [])
        total = es.get('count', '0')
        search_pubmed.last_total = total  # 供 run_pipeline 读取库内总命中数
        if not pmids:
            print(f"PubMed 0 结果（总命中 {total}）检索式: {full_query}", file=sys.stderr)
            return []
        # 进度走 stderr，stdout 保持纯 JSON（--json 管道场景）
        print(f"esearch 命中 {total} 篇，取回 {len(pmids)} 个 PMID", file=sys.stderr)
    except Exception as e:
        print(f"PubMed esearch 失败: {e}", file=sys.stderr)
        return []

    # 第二步：efetch 批量拉详情（200/批一次请求）
    papers = []
    for chunk_start in range(0, len(pmids), 200):
        chunk = pmids[chunk_start:chunk_start + 200]
        fetch_params = {'db': 'pubmed', 'id': ','.join(chunk), 'retmode': 'xml'}
        try:
            fr = _ncbi_get(f"{base}/efetch.fcgi", fetch_params, api_key, timeout=60)
            fr.raise_for_status()
            papers.extend(_parse_xml(fr.content))
        except Exception as e:
            print(f"PubMed efetch 失败: {e}", file=sys.stderr)
    return papers


def _parse_xml(content) -> list:
    """解析 PubMed XML，提取全字段（结构化摘要标签、MeSH、publication type、通讯作者）"""
    root = ET.fromstring(content)
    papers = []
    for article in root.findall('.//PubmedArticle'):
        title_el = article.find('.//ArticleTitle')
        title = ''.join(title_el.itertext()) if title_el is not None else ''

        authors = []
        for au in article.findall('.//Author'):
            ln, fn = au.find('LastName'), au.find('ForeName')
            if ln is not None and ln.text:
                name = f"{fn.text} {ln.text}" if fn is not None and fn.text else ln.text
                authors.append(name)

        # 注意：Element 的 or 判断有真值歧义（DeprecationWarning），必须显式 is None
        year_el = article.find('.//PubDate/Year')
        if year_el is None or year_el.text is None:
            year_el = article.find('.//DateCompleted/Year')
        year = int(year_el.text[:4]) if year_el is not None and (year_el.text or '')[:4].isdigit() else None

        venue_el = article.find('.//Journal/Title')
        venue = venue_el.text if venue_el is not None else ''

        pmid_el = article.find('.//PMID')
        pmid = pmid_el.text if pmid_el is not None else ''

        doi_el = article.find('.//ArticleId[@IdType="doi"]')
        doi = doi_el.text if doi_el is not None else ''

        # 结构化摘要：保留 BACKGROUND/METHODS 等标签
        parts = []
        for at in article.findall('.//Abstract/AbstractText'):
            label = at.get('Label')
            text = ''.join(at.itertext()).strip()
            if text:
                parts.append(f"{label}: {text}" if label else text)
        abstract = ' '.join(parts)

        pub_types = [pt.text for pt in article.findall('.//PublicationType') if pt.text]

        # MeSH 主题词（PubMed 的受控词表，检索扩词的黄金来源）
        keywords = [mh.findtext('DescriptorName') for mh in article.findall('.//MeshHeading')]
        kw_str = '; '.join(k for k in keywords if k)

        # 通讯作者：取含 email 的 affiliation
        corr, corr_aff, corr_email = '', '', ''
        for au in article.findall('.//Author'):
            aff_el = au.find('.//AffiliationInfo/Affiliation')
            if aff_el is not None and aff_el.text and '@' in aff_el.text:
                ln2, fn2 = au.find('LastName'), au.find('ForeName')
                corr = f"{fn2.text} {ln2.text}" if ln2 is not None and fn2 is not None else (ln2.text if ln2 is not None else '')
                aff_txt = aff_el.text.strip()
                em = re.search(r'[\w.+-]+@[\w.-]+', aff_txt)
                corr_email = em.group(0) if em else ''
                corr_aff = aff_txt.split('(')[0].strip()
                break

        papers.append({
            'title': title,
            'authors': authors,
            'corr': corr,
            'corr_aff': corr_aff,
            'corr_email': corr_email,
            'year': year,
            'citations': 0,  # PubMed API 不提供引用数
            'venue': venue,
            'publication_type': '; '.join(pub_types),
            'keywords': kw_str,
            'doi': doi,
            'pmid': pmid,
            'abstract': abstract,
            'url': f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else '',
            'source': 'PubMed',
        })
    return [p for p in papers if p['title']]


def main():
    if sys.platform == 'win32':
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser(description='PubMed 医学文献搜索 v2.0')
    parser.add_argument('--query', required=True, help='检索式（支持 PubMed 语法）')
    parser.add_argument('--max_results', type=int, default=100, help='返回数量')
    parser.add_argument('--years', type=int, default=10, help='回溯年数')
    parser.add_argument('--article_type', default=None,
                        help="文献类型过滤器，如 'Randomized Controlled Trial'、'Meta-Analysis'，可 OR 组合")
    parser.add_argument('--json', action='store_true', help='输出 JSON 格式（供下游脚本消费）')
    args = parser.parse_args()

    papers = search_pubmed(args.query, args.max_results, args.years, args.article_type)

    if args.json:
        print(json.dumps(papers, ensure_ascii=False))
    else:
        print(f"找到 {len(papers)} 篇")
        for i, paper in enumerate(papers[:10], 1):
            print(f"\n[{i}] {paper['title']}")
            print(f"    {paper['publication_type'][:60]}")
            print(f"    {paper['venue']} | {paper['year']} | PMID:{paper['pmid']} | DOI:{paper['doi']}")


if __name__ == "__main__":
    main()
