#!/usr/bin/env python3
"""
摘要 LLM 编译式中译（通用 OpenAI 兼容端点，不绑定任何厂商；MyMemory 免费通道已被 B 实测证伪，禁用）
编译式=压缩提炼要点（保留关键数字/结论/设计），非逐句机翻；缓存键=pmid/doi

LLM 配置（三选一来源：技能 .env > ~/.vibe-trading/.env > 环境变量）：
  LLM_API_BASE  端点（OpenAI 兼容 chat/completions）
                默认 https://open.bigmodel.cn/api/coding/paas/v4（智谱 coding 端点）
                其他示例：https://api.openai.com/v1 / https://api.deepseek.com/v1 /
                          https://api.moonshot.cn/v1 / http://localhost:11434/v1(Ollama)
  LLM_API_KEY   对应端点的 key（兼容读取 ZHIPU_API_KEY）
  LLM_MODEL     模型名（默认 glm-5.1；OpenAI→gpt-4o / DeepSeek→deepseek-chat / Ollama→本地模型名）

未配置 key 时返回空串，报告标注"翻译暂不可用"，不阻塞任何流程。
"""
import json
import os
import urllib.request
from pathlib import Path

CACHE = Path(__file__).parent.parent / "search-results" / "trans_cache.json"

DEFAULT_BASE = "https://open.bigmodel.cn/api/coding/paas/v4"
DEFAULT_MODEL = "glm-5.1"

def _load_env():
    """技能 .env > ~/.vibe-trading/.env > 进程环境变量，返回 (base, key, model)"""
    base, key, model = "", "", ""
    for env in [Path(__file__).parent.parent / ".env", Path.home() / ".vibe-trading" / ".env"]:
        if env.exists():
            for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
                for k in ("LLM_API_BASE", "LLM_API_KEY", "LLM_MODEL", "ZHIPU_API_KEY"):
                    if line.startswith(k + "="):
                        v = line.split("=", 1)[1].strip()
                        if k == "LLM_API_BASE" and not base:
                            base = v
                        elif k in ("LLM_API_KEY", "ZHIPU_API_KEY") and not key:
                            key = v
                        elif k == "LLM_MODEL" and not model:
                            model = v
    return (base or os.environ.get("LLM_API_BASE", DEFAULT_BASE),
            key or os.environ.get("LLM_API_KEY", "") or os.environ.get("ZHIPU_API_KEY", ""),
            model or os.environ.get("LLM_MODEL", DEFAULT_MODEL))

def compile_zh(text, cache_key=""):
    """英文摘要 → 中文编译要点（3-5 句）。命中缓存零成本；未配 key 返回空串不阻塞。"""
    if not text:
        return ""
    cache_key = cache_key or text[:60]
    if CACHE.exists():
        try:
            c = json.loads(CACHE.read_text(encoding="utf-8"))
            if cache_key in c:
                return c[cache_key]
        except Exception:
            c = {}
    else:
        c = {}
    base, key, model = _load_env()
    if not key:
        return ""
    url = base.rstrip("/") + "/chat/completions"
    def _has_cjk(s):
        return sum(1 for ch in s if chr(0x4e00) <= ch <= chr(0x9fff)) >= 15
    zh = ""
    for attempt in range(3):
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps({
                    "model": model,
                    "messages": [
                        {"role": "system", "content": "你是医学文献编译助手。用户给出英文文献摘要，你输出3-5句中文编译要点（保留研究设计、关键数字、结论与安全信号），直接输出中文正文，不要标题格式。"},
                        {"role": "user", "content": "编译：" + text[:2500]}],
                    "max_tokens": 600, "temperature": 0.3 + attempt * 0.2, "stream": False,
                }).encode(),
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=150) as r:
                out = json.loads(r.read().decode())
            cand = (out.get("choices") or [{}])[0].get("message", {}).get("content", "").strip()
            while cand.startswith("#"):
                cand = cand.lstrip("# ").strip()
            if _has_cjk(cand):
                zh = cand
                break
        except Exception:
            continue
    if zh:
        c[cache_key] = zh
        CACHE.parent.mkdir(exist_ok=True)
        CACHE.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
    return zh  # 空则调用方标注翻译暂不可用，不阻塞报告
