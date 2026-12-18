#!/usr/bin/env python3
"""
期刊影响因子查表（JCR2025 年度版，22643 刊，源自 pubmed-literature-search 的离线表）
口径：IF 为 JCR2025 年度值，非文章发表当年 IF；查不到不编造（返回 None，调用方打"IF未收录"徽章）
"""
import json
from pathlib import Path

_MAP = None
_ABSENT, _NULL = -1, -2

def _load():
    global _MAP
    if _MAP is not None:
        return _MAP
    p = Path(__file__).parent / "journal_if_map.json"
    d = json.loads(p.read_text(encoding="utf-8-sig").lstrip("\ufeff") if False else p.read_bytes().decode("utf-8-sig"))
    if not (isinstance(d, dict) and "rows" in d and "cols" in d):
        _MAP = d  # 旧对象格式直接用
        return _MAP
    cols, dic = d["cols"], d.get("dict") or {}
    qrt, yr, cls, top = dic.get("q", []), dic.get("y", []), dic.get("c", []), dic.get("t", [])

    def _undef(v, table):
        if v == _ABSENT:
            return _ABSENT
        if v is None or v == _NULL:
            return None
        if isinstance(v, int) and table:
            return table[v] if 0 <= v < len(table) else None
        return v

    out = {}
    for r in d["rows"]:
        rec = dict(zip(cols, r))
        name = rec.pop("name", None)
        if not name:
            continue
        if_val = _undef(rec.get("if"), None)
        clean = {}
        if if_val != _ABSENT:
            clean["if"] = if_val
        for f, tb in (("jcr_quartile", qrt), ("year", yr), ("cas_big_class", cls),
                      ("cas_top", top), ("jcr_category", None), ("cas_big_partition", None)):
            val = _undef(rec.get(f), tb) if tb is not None else rec.get(f)
            if val != _ABSENT:
                clean[f] = val
        out[name] = clean
    _MAP = out
    return _MAP

def canon(name):
    """期刊名规范化（对标 B 的 journal_canon：去标点/统一大写/压缩空格）"""
    import re
    s = (name or "").upper()
    s = re.sub(r"[&.]", "", s)
    s = s.replace("-", " ")
    s = re.sub(r"\s+", " ", s).strip()
    if s.startswith("THE "):
        s = s[4:]
    return s

def lookup(journal_name):
    """查 IF 信息：{'if': 109, 'jcr_quartile': 'Q1', 'cas_big_class': '医学', ...} 或 None"""
    m = _load()
    key = canon(journal_name)
    if key in m:
        return m[key]
    # 宽松兜底：前后缀包含匹配（缩写刊名）
    for k, v in m.items():
        if key and (k.startswith(key + " ") or k.endswith(" " + key)):
            return v
    # 子刊/缩写兜底：双向包含（限长防误配）
    if len(key) >= 10:
        _k2 = key.replace("&", "").replace("  ", " ")
        for k, v in m.items():
            _kk = k.replace("&", "").replace("  ", " ")
            if (_k2 in _kk or _kk in _k2) and abs(len(_kk) - len(_k2)) <= 14:
                return v
    return None

def authority_score(journal_name, is_core=False):
    """期刊权威度分档（report.py TOP5 评分用）：中文核心=1.0；IF 分档；未收录走兜底"""
    if is_core:
        return 1.0
    info = lookup(journal_name)
    if not info:
        return None  # 调用方走原 13 顶刊/PubMed 基线兜底
    ifv = info.get("if")
    if not isinstance(ifv, (int, float)) or ifv is None:
        return 0.5
    if ifv >= 20: return 1.0
    if ifv >= 10: return 0.95
    if ifv >= 5: return 0.85
    if ifv >= 3: return 0.7
    return 0.5

def badge(journal_name):
    """报告展示用：'IF 109 Q1' / 'IF 6.2 Q2' / 'IF未收录'"""
    info = lookup(journal_name)
    if not info or info.get("if") is None:
        return "IF未收录"
    q = info.get("jcr_quartile") or ""
    ifv = info["if"]
    return f"IF {ifv:g} {q}".strip()
