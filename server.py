#!/usr/bin/env python3
"""AI Pulse - 全球顶尖公司 AI 要闻与最火话题情报网。

纯 Python 标准库实现：并发聚合真实公开 RSS/Atom、Hacker News Firebase API
与 arXiv 每日 RSS，落库 SQLite，提供 JSON API 与零 CDN 静态前端。

启动：python server.py   然后访问 http://127.0.0.1:8098
"""

from __future__ import annotations

import argparse
import email.utils
import html
import http.client
import json
import os
import re
import socket
import sqlite3
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PUBLIC_DIR = os.path.join(BASE_DIR, "public")
DEFAULT_DB = os.path.join(BASE_DIR, "data", "ai_pulse.db")
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8098
DEFAULT_REFRESH_MINUTES = 30

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 AI-Pulse/1.0 (+stdlib)"
)

HN_TOP_URL = "https://hacker-news.firebaseio.com/v0/topstories.json"
HN_ITEM_URL = "https://hacker-news.firebaseio.com/v0/item/{}.json"
HN_ITEM_PAGE = "https://news.ycombinator.com/item?id={}"

MAX_SUMMARY = 320

# 收藏 / 已读备份契约：schema 变化即视为不兼容，拒绝导入而不是猜测修复。
MARKS_BACKUP_SCHEMA = "ai-pulse-marks/1"
MARKS_BACKUP_MAX_ENTRIES = 5000
# 单次批量状态提交上限：够覆盖一页 120 条，又不会让一次误操作写爆 SQLite。
BULK_STATE_MAX = 500

# --------------------------------------------------------------------------
# 信源清单（全部为真实公开源，零 API Key）
# --------------------------------------------------------------------------

BUILTIN_SOURCES = [
    {
        "id": "openai",
        "name": "OpenAI",
        "kind": "feed",
        "category": "company",
        "url": "https://openai.com/news/rss.xml",
        "site": "https://openai.com/news/",
    },
    {
        "id": "deepmind",
        "name": "Google DeepMind",
        "kind": "feed",
        "category": "company",
        "url": "https://deepmind.google/blog/rss.xml",
        "site": "https://deepmind.google/blog/",
    },
    {
        "id": "googleai",
        "name": "Google AI Blog",
        "kind": "feed",
        "category": "company",
        "url": "https://blog.google/technology/ai/rss/",
        "site": "https://blog.google/technology/ai/",
    },
    {
        "id": "huggingface",
        "name": "Hugging Face",
        "kind": "feed",
        "category": "company",
        "url": "https://huggingface.co/blog/feed.xml",
        "site": "https://huggingface.co/blog",
    },
    {
        "id": "msr",
        "name": "Microsoft Research",
        "kind": "feed",
        "category": "company",
        "url": "https://www.microsoft.com/en-us/research/feed/",
        "site": "https://www.microsoft.com/en-us/research/blog/",
    },
    {
        "id": "nvidia",
        "name": "NVIDIA Blog",
        "kind": "feed",
        "category": "company",
        "url": "https://blogs.nvidia.com/feed/",
        "site": "https://blogs.nvidia.com/blog/",
    },
    {
        "id": "anthropic",
        "name": "Anthropic",
        "kind": "card",
        "category": "company",
        "url": "",
        "site": "https://www.anthropic.com/news",
        "note": "官方未提供标准 RSS，展示官方直达卡片",
    },
    {
        "id": "metaai",
        "name": "Meta AI",
        "kind": "card",
        "category": "company",
        "url": "",
        "site": "https://ai.meta.com/blog/",
        "note": "官方未提供标准 RSS，展示官方直达卡片",
    },
    {
        "id": "hn",
        "name": "Hacker News",
        "kind": "hn",
        "category": "hn",
        "url": HN_TOP_URL,
        "site": "https://news.ycombinator.com/",
    },
    {
        "id": "arxiv-ai",
        "name": "arXiv cs.AI",
        "kind": "feed",
        "category": "arxiv",
        "url": "https://rss.arxiv.org/rss/cs.AI",
        "site": "https://arxiv.org/list/cs.AI/recent",
    },
    {
        "id": "arxiv-cl",
        "name": "arXiv cs.CL",
        "kind": "feed",
        "category": "arxiv",
        "url": "https://rss.arxiv.org/rss/cs.CL",
        "site": "https://arxiv.org/list/cs.CL/recent",
    },
    {
        "id": "arxiv-se",
        "name": "arXiv cs.SE",
        "kind": "feed",
        "category": "arxiv",
        "url": "https://rss.arxiv.org/rss/cs.SE",
        "site": "https://arxiv.org/list/cs.SE/recent",
    },
    {
        "id": "arxiv-lg",
        "name": "arXiv cs.LG",
        "kind": "feed",
        "category": "arxiv",
        "url": "https://rss.arxiv.org/rss/cs.LG",
        "site": "https://arxiv.org/list/cs.LG/recent",
    },
    {
        "id": "aws-ml",
        "name": "AWS Machine Learning Blog",
        "kind": "feed",
        "category": "company",
        "url": "https://aws.amazon.com/blogs/machine-learning/feed/",
        "site": "https://aws.amazon.com/blogs/machine-learning/",
    },
    {
        "id": "simon-willison",
        "name": "Simon Willison's Weblog",
        "kind": "feed",
        "category": "blog",
        "url": "https://simonwillison.net/atom/everything/",
        "site": "https://simonwillison.net/",
    },
    {
        "id": "mit-ai",
        "name": "MIT News AI",
        "kind": "feed",
        "category": "blog",
        "url": "https://news.mit.edu/topic/mitartificial-intelligence2-rss.xml",
        "site": "https://news.mit.edu/topic/artificial-intelligence2",
    },
    {
        "id": "latent-space",
        "name": "Latent Space",
        "kind": "feed",
        "category": "builders",
        "url": "https://www.latent.space/feed",
        "site": "https://www.latent.space/",
    },
    {
        "id": "lil-log",
        "name": "Lil'Log (Lilian Weng)",
        "kind": "feed",
        "category": "builders",
        "url": "https://lilianweng.github.io/index.xml",
        "site": "https://lilianweng.github.io/",
    },
    {
        "id": "ahead-of-ai",
        "name": "Ahead of AI (Sebastian Raschka)",
        "kind": "feed",
        "category": "builders",
        "url": "https://magazine.sebastianraschka.com/feed",
        "site": "https://magazine.sebastianraschka.com/",
    },
    {
        "id": "eugene-yan",
        "name": "Eugene Yan",
        "kind": "feed",
        "category": "builders",
        "url": "https://eugeneyan.com/rss/",
        "site": "https://eugeneyan.com/",
    },
    {
        "id": "interconnects",
        "name": "Interconnects (Nathan Lambert)",
        "kind": "feed",
        "category": "builders",
        "url": "https://www.interconnects.ai/feed",
        "site": "https://www.interconnects.ai/",
    },
]

CATEGORY_LABELS = {
    "company": "顶尖公司官宣",
    "hn": "HN 最火热议",
    "arxiv": "arXiv 前沿论文",
    "blog": "AI 博客 · 高校动态",
    "builders": "一线 Builders · 深度播客",
    "custom": "自定义信源",
}

# --------------------------------------------------------------------------
# AI 话题过滤（Hacker News）
# --------------------------------------------------------------------------

AI_TERMS = (
    "ai", "a.i", "llm", "llms", "gpt", "chatgpt", "openai", "anthropic", "claude",
    "gemini", "deepmind", "llama", "mistral", "deepseek", "qwen", "huggingface",
    "hugging face", "transformer", "transformers", "diffusion", "agent", "agents",
    "agentic", "rag", "inference", "gpu", "gpus", "cuda", "nvidia", "tpu",
    "benchmark", "benchmarks", "multimodal", "reasoning", "alignment", "safety",
    "neural", "pytorch", "tensorflow", "copilot", "cursor", "sora", "midjourney",
    "embedding", "embeddings", "mcp", "prompt", "prompting", "tokenizer",
    "quantization", "vllm", "mlx", "tensor", "weights", "finetune", "fine-tuning",
    "model", "models", "chatbot", "superintelligence", "agi",
)

AI_STEMS = (
    "fine-tun", "finetun", "hallucinat", "machine learning", "deep learning",
    "neural net", "vector database", "open-source model", "open source model",
    "language model", "model context protocol", "reinforcement learning",
    "computer vision", "speech recognition", "text-to-image", "text-to-video",
)

AI_TERM_RE = re.compile(
    r"(?<![a-z0-9])(?:" + "|".join(re.escape(t) for t in AI_TERMS) + r")(?![a-z0-9])",
    re.IGNORECASE,
)

# --------------------------------------------------------------------------
# 话题词典（热词归一）
# --------------------------------------------------------------------------

TOPIC_LEXICON = {
    "Agent": ["agent", "agents", "agentic", "multi-agent", "autonomous"],
    "Reasoning": ["reasoning", "chain-of-thought", "chain of thought", "thinking", "o1", "r1"],
    "Open-Source": ["open source", "open-source", "open weights", "open-weight", "apache", "mit license"],
    "Inference": ["inference", "serving", "latency", "throughput", "quantization", "quantized", "kv cache", "vllm"],
    "Benchmark": ["benchmark", "benchmarks", "evaluation", "evaluations", "eval", "leaderboard", "sota"],
    "Multimodal": ["multimodal", "vision", "image", "video", "audio", "speech", "vlm"],
    "Safety": ["safety", "alignment", "guardrail", "guardrails", "red team", "red-team", "policy", "regulation", "risk"],
    "LLM": ["llm", "llms", "language model", "gpt", "chatgpt", "claude", "gemini", "llama", "qwen", "deepseek", "mistral"],
    "GPU": ["gpu", "gpus", "cuda", "nvidia", "tpu", "chip", "chips", "semiconductor", "h100", "blackwell"],
    "RAG": ["rag", "retrieval", "vector", "embedding", "embeddings", "search"],
    "Training": ["training", "pretraining", "pre-training", "fine-tuning", "finetuning", "dataset", "datasets"],
    "Coding": ["copilot", "coding", "code generation", "developer", "developers", "ide", "swe"],
    "Robotics": ["robot", "robots", "robotics", "embodied", "humanoid", "simulation"],
    "Research": ["paper", "papers", "arxiv", "neurips", "icml", "iclr", "study", "research"],
}

STOPWORDS = frozenset(
    """
    a an and are as at be been but by can could did do does for from had has have he her his how i if in into is it
    its just like more most new no not now of on one only or other our out over own so some such than that the their
    them then there these they this to up us use used using via was we were what when where which who why will with
    you your about after all also any because before between both during each few first get gets got here into last
    make many may might much must my need never next off per said same say see set should since still take than too
    very want way well what while with within without work world year years today tomorrow yesterday blog post
    update updates news show hn ask tell news.ycombinator.com http https www com org net
    """.split()
)

# --------------------------------------------------------------------------
# 抓取
# --------------------------------------------------------------------------


def _decode_body(response, payload: bytes) -> bytes:
    """按 Content-Encoding 或魔数透明解压 gzip / deflate 响应体。"""
    encoding = (response.headers.get("Content-Encoding") or "").lower()
    if "gzip" in encoding or payload[:2] == b"\x1f\x8b":
        import gzip

        return gzip.decompress(payload)
    if "deflate" in encoding:
        import zlib

        try:
            return zlib.decompress(payload)
        except zlib.error:
            return zlib.decompress(payload, -zlib.MAX_WBITS)
    return payload


def build_ssl_context() -> ssl.SSLContext:
    """标准 TLS 上下文：保留严格证书校验，仅容忍 OpenSSL 3 的非标准 EOF。

    OpenSSL 3 把「对端未发 close_notify 就断开」视为协议违规并直接报错，
    这会让 Hugging Face 等在握手后立即关闭连接的站点被误杀。
    OP_IGNORE_UNEXPECTED_EOF 只放宽这一条，证书链与主机名校验完全不变。
    """
    context = ssl.create_default_context()
    context.options |= getattr(ssl, "OP_IGNORE_UNEXPECTED_EOF", 0)
    return context


SSL_CONTEXT = build_ssl_context()

# 值得重试的瞬时故障：超时、TLS 抖动、非标准 EOF、连接被重置、响应体截断。
TRANSIENT_ERRORS = (
    TimeoutError,
    socket.timeout,
    socket.gaierror,
    ssl.SSLError,
    http.client.IncompleteRead,
    http.client.RemoteDisconnected,
    ConnectionError,
)

RETRY_BACKOFF = (0.6, 1.2)


def is_transient_error(exc: BaseException) -> bool:
    """只有瞬时故障才重试；证书校验失败与 4xx 属于永久错误，立即失败。"""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code >= 500
    if isinstance(exc, ssl.SSLCertVerificationError):
        return False
    if isinstance(exc, TRANSIENT_ERRORS):
        return True
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        return is_transient_error(reason) if isinstance(reason, BaseException) else True
    return False


def http_fetch(url: str, timeout: float = 20.0, retries: int = 2) -> bytes:
    """抓取 URL，返回字节内容。瞬时故障按短退避重试，失败时抛出异常由上层按源隔离。"""
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            request = urllib.request.Request(
                url,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, application/json, */*",
                    "Accept-Language": "en-US,en;q=0.9",
                    "Accept-Encoding": "gzip, deflate",
                },
            )
            with urllib.request.urlopen(request, timeout=timeout, context=SSL_CONTEXT) as response:
                return _decode_body(response, response.read())
        except Exception as exc:  # noqa: BLE001 - 单源容错，交由上层记录
            last_error = exc
            if attempt >= retries or not is_transient_error(exc):
                break
            time.sleep(RETRY_BACKOFF[min(attempt, len(RETRY_BACKOFF) - 1)])
    raise last_error if last_error else RuntimeError("unknown fetch error")


# --------------------------------------------------------------------------
# 解析工具
# --------------------------------------------------------------------------


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _children(element, *names):
    wanted = set(names)
    return [child for child in element if _local_name(child.tag) in wanted]


def _child_text(element, *names) -> str:
    for child in _children(element, *names):
        text = "".join(child.itertext())
        if text and text.strip():
            return text.strip()
    return ""


def clean_text(raw: str, limit: int = MAX_SUMMARY) -> str:
    """去除 HTML 标签与实体，压缩空白，截断过长文本。"""
    if not raw:
        return ""
    text = re.sub(r"<script[\s\S]*?</script>", " ", raw, flags=re.IGNORECASE)
    text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^arXiv:\S+\s*Announce Type:\s*\w+\s*", "", text)
    text = re.sub(r"^Abstract:\s*", "", text)
    if limit and len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:") + "..."
    return text


TRACKING_PARAMS = frozenset(
    {
        "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
        "ref", "ref_src", "source", "fbclid", "gclid", "mc_cid", "mc_eid",
        "spm", "igshid", "ncid", "cmpid",
    }
)


def canonical_url(url: str) -> str:
    """URL 归一化：用于去重（去 fragment、去跟踪参数、去尾部斜杠）。"""
    if not url:
        return ""
    url = url.strip()
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    if not parts.scheme or not parts.netloc:
        return url
    query = [
        (key, value)
        for key, value in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in TRACKING_PARAMS
    ]
    path = parts.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    return urllib.parse.urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), path, urllib.parse.urlencode(query), "")
    )


def parse_timestamp(value) -> int | None:
    """把 RFC 822 / ISO 8601 时间统一为 UTC epoch 秒。无法解析返回 None（绝不伪造）。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    if not text:
        return None

    try:
        parsed = email.utils.parsedate_to_datetime(text)
        if parsed is not None:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return int(parsed.timestamp())
    except (TypeError, ValueError, IndexError):
        pass

    iso = text.replace("Z", "+00:00").replace("z", "+00:00")
    iso = re.sub(r"(\.\d{1,6})\d+", r"\1", iso)
    try:
        parsed = datetime.fromisoformat(iso)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp())
    except ValueError:
        pass

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S"):
        try:
            parsed = datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
            return int(parsed.timestamp())
        except ValueError:
            continue
    return None


def to_iso(ts) -> str:
    if ts is None:
        return ""
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _atom_link(entry) -> str:
    fallback = ""
    for link in _children(entry, "link"):
        href = (link.get("href") or "").strip()
        if not href:
            text = (link.text or "").strip()
            if text:
                href = text
        if not href:
            continue
        rel = (link.get("rel") or "alternate").lower()
        if rel == "alternate":
            return href
        if rel not in ("self", "enclosure", "replies") and not fallback:
            fallback = href
    return fallback


def parse_feed(data: bytes, source: dict, fetched_ts: int, limit: int = 30) -> list[dict]:
    """解析 RSS 2.0 与 Atom 两种格式，返回统一结构的条目列表。"""
    if isinstance(data, str):
        data = data.encode("utf-8")
    root = ET.fromstring(data)
    root_name = _local_name(root.tag).lower()

    entries = []
    if root_name == "feed":
        entries = [child for child in root if _local_name(child.tag) == "entry"]
        atom = True
    else:
        entries = root.findall(".//item")
        if not entries:
            entries = [child for child in root.iter() if _local_name(child.tag) == "item"]
        atom = False

    items: list[dict] = []
    for entry in entries:
        title = clean_text(_child_text(entry, "title"), limit=240)
        if not title:
            continue

        if atom:
            link = _atom_link(entry)
            raw_summary = _child_text(entry, "summary", "content")
            raw_date = _child_text(entry, "published", "updated", "date")
            raw_guid = _child_text(entry, "id")
            author = _child_text(entry, "name", "creator")
            author_node = _children(entry, "author")
            if author_node and not author:
                author = _child_text(author_node[0], "name")
        else:
            link = _child_text(entry, "link")
            raw_summary = _child_text(entry, "description", "encoded", "summary")
            raw_date = _child_text(entry, "pubDate", "date", "published", "updated")
            raw_guid = _child_text(entry, "guid", "id")
            author = _child_text(entry, "creator", "author")

        if not link and raw_guid.lower().startswith("http"):
            link = raw_guid
        if not link:
            continue

        tags = []
        for node in _children(entry, "category"):
            value = (node.get("term") or node.text or "").strip()
            if value and value not in tags:
                tags.append(value)
        tags = tags[:6]

        published_ts = parse_timestamp(raw_date)
        guid = canonical_url(link) or canonical_url(raw_guid) or link

        items.append(
            {
                "guid": guid,
                "title": title,
                "link": link.strip(),
                "summary": clean_text(raw_summary),
                "author": clean_text(author, limit=120),
                "tags": ",".join(tags),
                "published_ts": published_ts,
                "fetched_ts": int(fetched_ts),
                "score": 0,
                "comments": 0,
                "source_id": source["id"],
                "source_name": source["name"],
                "category": source.get("category", "custom"),
            }
        )

    items.sort(key=lambda item: item["published_ts"] or 0, reverse=True)
    return items[:limit] if limit else items


# --------------------------------------------------------------------------
# Hacker News
# --------------------------------------------------------------------------


def is_ai_topic(text: str) -> bool:
    if not text:
        return False
    lowered = text.lower()
    if AI_TERM_RE.search(lowered):
        return True
    return any(stem in lowered for stem in AI_STEMS)


def matched_ai_terms(text: str, limit: int = 4) -> list[str]:
    lowered = (text or "").lower()
    found = []
    for match in AI_TERM_RE.finditer(lowered):
        term = match.group(0)
        if term not in found:
            found.append(term)
        if len(found) >= limit:
            break
    return found


def build_hn_items(stories: list[dict], source: dict, fetched_ts: int, keep: int = 60) -> list[dict]:
    """把 HN story JSON 转换为统一条目，并只保留 AI 相关讨论。"""
    items: list[dict] = []
    for story in stories:
        if not isinstance(story, dict):
            continue
        if story.get("type") not in (None, "story"):
            continue
        title = clean_text(story.get("title") or "", limit=240)
        if not title or not is_ai_topic(title):
            continue
        story_id = story.get("id")
        link = (story.get("url") or "").strip() or HN_ITEM_PAGE.format(story_id)
        items.append(
            {
                "guid": canonical_url(link) or link,
                "title": title,
                "link": link,
                "summary": clean_text(story.get("text") or ""),
                "author": clean_text(story.get("by") or "", limit=80),
                "tags": ",".join(matched_ai_terms(title)),
                "published_ts": parse_timestamp(story.get("time")),
                "fetched_ts": int(fetched_ts),
                "score": int(story.get("score") or 0),
                "comments": int(story.get("descendants") or 0),
                "source_id": source["id"],
                "source_name": source["name"],
                "category": source.get("category", "hn"),
            }
        )
    items.sort(key=lambda item: (item["score"], item["comments"], item["published_ts"] or 0), reverse=True)
    return items[:keep] if keep else items


# --------------------------------------------------------------------------
# 话题统计
# --------------------------------------------------------------------------


def _term_present(text: str, term: str) -> bool:
    if not term:
        return False
    if " " in term or "-" in term:
        return term in text
    return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", text) is not None


def matches_topic(title: str, topic: str) -> bool:
    keywords = TOPIC_LEXICON.get(topic) or RESONANCE_TOPICS.get(topic)
    if not keywords:
        return bool(topic) and topic.lower() in (title or "").lower()
    lowered = (title or "").lower()
    return any(_term_present(lowered, keyword.lower()) for keyword in keywords)


def tokenize(text: str) -> list[str]:
    words = re.findall(r"[a-zA-Z][a-zA-Z0-9+#.-]{1,}", text or "")
    result = []
    for word in words:
        lowered = word.lower().strip(".-")
        if len(lowered) < 3 or lowered in STOPWORDS:
            continue
        if lowered.isdigit():
            continue
        result.append(lowered)
    return result


def compute_topics(items: list[dict], limit: int = 16, word_limit: int = 36) -> dict:
    """基于真实标题做词频统计，输出归一话题榜与原始热词云。"""
    topic_counts: dict[str, int] = {}
    word_counts: dict[str, int] = {}
    for item in items:
        title = item.get("title") or ""
        lowered = title.lower()
        for topic, keywords in TOPIC_LEXICON.items():
            if any(_term_present(lowered, keyword.lower()) for keyword in keywords):
                topic_counts[topic] = topic_counts.get(topic, 0) + 1
        for word in tokenize(title):
            word_counts[word] = word_counts.get(word, 0) + 1

    topics = [
        {"name": name, "count": count, "keywords": TOPIC_LEXICON[name][:4]}
        for name, count in sorted(topic_counts.items(), key=lambda pair: (-pair[1], pair[0]))
    ][:limit]

    words = [
        {"word": word, "count": count}
        for word, count in sorted(word_counts.items(), key=lambda pair: (-pair[1], pair[0]))
    ][:word_limit]

    return {
        "topics": topics,
        "words": words,
        "total": len(items),
    }


# --------------------------------------------------------------------------
# 跨源共振雷达（Cross-Source Resonance Matrix）
# --------------------------------------------------------------------------

# 三个互相独立的信号层：只有同时出现在多层的话题才算「高置信信号」。
RESONANCE_LAYERS = (
    {"key": "company", "label": "顶尖公司官宣", "short": "官宣"},
    {"key": "hn", "label": "全球工程师社区热议", "short": "社区"},
    {"key": "arxiv", "label": "学术前沿论文", "short": "论文"},
)

# 七个核心话题直接复用 TOPIC_LEXICON，保证共振矩阵计数与 /api/items?topic= 过滤结果完全一致；
# Systems/GPU 是跨源雷达独有的系统层视角（覆盖 GPU 词表的超集）。
RESONANCE_TOPICS = {
    "Agent": list(TOPIC_LEXICON["Agent"]),
    "Reasoning": list(TOPIC_LEXICON["Reasoning"]),
    "Inference": list(TOPIC_LEXICON["Inference"]),
    "Multimodal": list(TOPIC_LEXICON["Multimodal"]),
    "Open-Source": list(TOPIC_LEXICON["Open-Source"]),
    "Coding": list(TOPIC_LEXICON["Coding"]),
    "Safety": list(TOPIC_LEXICON["Safety"]),
    "Systems/GPU": [
        "gpu", "gpus", "cuda", "nvidia", "tpu", "chip", "chips", "semiconductor",
        "h100", "blackwell", "kernel", "kernels", "cluster", "hardware",
    ],
}

RESONANCE_LEVEL_LABELS = {
    3: "3/3 三层共振 · 高置信信号",
    2: "2/3 双层共振",
    1: "1/3 单源动态",
    0: "0/3 暂无覆盖",
}

PULSE_DAYS = 7


def resonance_topics(title: str) -> list[str]:
    """返回标题命中的核心技术话题（只按标题匹配，与 /api/items?topic= 完全一致）。"""
    lowered = (title or "").lower()
    return [
        name
        for name, keywords in RESONANCE_TOPICS.items()
        if any(_term_present(lowered, keyword.lower()) for keyword in keywords)
    ]


def pulse_buckets(pairs, now: int, days: int = PULSE_DAYS) -> dict:
    """按 UTC 自然日把条目分进最近 days 天的脉冲桶。

    pairs 为 (published_ts, fetched_ts) 序列：没有发布时间的条目归入其真实抓取日，
    绝不伪造历史发布时间；窗口外的条目计入 outside_window。
    """
    now = int(now)
    day = 86400
    today_start = (now // day) * day
    start = today_start - (days - 1) * day
    counts = [0] * days
    outside = 0

    for published_ts, fetched_ts in pairs:
        ts = int(published_ts or fetched_ts or 0)
        if not ts:
            continue
        if ts < start or ts >= today_start + day:
            outside += 1
            continue
        counts[(ts - start) // day] += 1

    total = sum(counts)
    peak_index = max(range(days), key=lambda index: counts[index]) if total else -1
    peak_count = max(counts) if counts else 0

    recent = counts[-2:]
    earlier = counts[:-2]
    recent_sum = sum(recent)
    recent_avg = recent_sum / len(recent) if recent else 0.0
    earlier_avg = sum(earlier) / len(earlier) if earlier else 0.0
    if recent_sum > 0 and recent_avg > earlier_avg * 1.25:
        trend = "surging"
    elif recent_avg < earlier_avg * 0.75:
        trend = "cooling"
    else:
        trend = "steady"

    return {
        "days": [
            {
                "date": datetime.fromtimestamp(start + index * day, tz=timezone.utc).strftime("%Y-%m-%d"),
                "count": counts[index],
            }
            for index in range(days)
        ],
        "total": total,
        "peak_index": peak_index,
        "peak_count": peak_count,
        "trend": trend,
        "outside_window": outside,
    }


def _resonance_rank(item: dict) -> tuple:
    return (
        int(item.get("score") or 0),
        int(item.get("comments") or 0),
        int(item.get("published_ts") or item.get("fetched_ts") or 0),
    )


def _resonance_item(item: dict) -> dict:
    return {
        "title": item.get("title") or "",
        "link": item.get("link") or "",
        "source_name": item.get("source_name") or "",
        "category": item.get("category") or "",
        "published_ts": item.get("published_ts"),
        "published_iso": item.get("published_iso") or to_iso(item.get("published_ts")),
        "score": int(item.get("score") or 0),
        "comments": int(item.get("comments") or 0),
    }


def compute_resonance(items: list[dict], now: int | None = None, per_layer: int = 3,
                      days: int = PULSE_DAYS) -> dict:
    """对真实条目做三层跨源共振分析，输出共振等级、代表条目与 7 天脉冲。"""
    now = int(now if now is not None else time.time())
    layer_keys = [layer["key"] for layer in RESONANCE_LAYERS]
    grouped = {name: {key: [] for key in layer_keys} for name in RESONANCE_TOPICS}
    layer_totals = {key: 0 for key in layer_keys}

    for item in items:
        category = item.get("category") or ""
        if category in layer_totals:
            layer_totals[category] += 1
        for name in resonance_topics(item.get("title") or ""):
            bucket = grouped[name]
            if category in bucket:
                bucket[category].append(item)

    topics = []
    for name, bucket in grouped.items():
        covered = [key for key in layer_keys if bucket[key]]
        if not covered:
            continue
        level = len(covered)
        layers = {}
        for key in layer_keys:
            entries = sorted(bucket[key], key=_resonance_rank, reverse=True)[:per_layer]
            layers[key] = {
                "count": len(bucket[key]),
                "items": [_resonance_item(entry) for entry in entries],
            }
        pairs = [
            (entry.get("published_ts"), entry.get("fetched_ts"))
            for key in layer_keys
            for entry in bucket[key]
        ]
        topics.append(
            {
                "topic": name,
                "keywords": RESONANCE_TOPICS[name][:4],
                "level": level,
                "level_label": RESONANCE_LEVEL_LABELS[level],
                "covered": covered,
                "total": sum(len(bucket[key]) for key in layer_keys),
                "layers": layers,
                "pulse": pulse_buckets(pairs, now, days=days),
            }
        )

    topics.sort(key=lambda entry: (-entry["level"], -entry["total"], entry["topic"]))

    return {
        "generated_ts": now,
        "generated_iso": to_iso(now),
        "total_items": len(items),
        "layers": [dict(layer, count=layer_totals[layer["key"]]) for layer in RESONANCE_LAYERS],
        "topics": topics,
        "summary": {
            "triple": sum(1 for entry in topics if entry["level"] == 3),
            "double": sum(1 for entry in topics if entry["level"] == 2),
            "single": sum(1 for entry in topics if entry["level"] == 1),
            "topics": len(topics),
            "items": len(items),
        },
        "pulse": pulse_buckets(
            [(item.get("published_ts"), item.get("fetched_ts")) for item in items],
            now,
            days=days,
        ),
    }


# --------------------------------------------------------------------------
# 自定义信源
# --------------------------------------------------------------------------


def load_custom_sources(base_dir: str = BASE_DIR) -> list[dict]:
    """从 custom_sources.json 与环境变量 AI_PULSE_EXTRA_FEEDS 读取扩展信源。"""
    custom: list[dict] = []
    path = os.path.join(base_dir, "custom_sources.json")
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
            entries = payload.get("sources", payload) if isinstance(payload, dict) else payload
            if isinstance(entries, list):
                for entry in entries:
                    if not isinstance(entry, dict):
                        continue
                    url = (entry.get("url") or "").strip()
                    name = (entry.get("name") or "").strip()
                    if not url or not name:
                        continue
                    custom.append(
                        {
                            "id": (entry.get("id") or re.sub(r"[^a-z0-9]+", "-", name.lower())).strip("-"),
                            "name": name,
                            "kind": "feed",
                            "category": entry.get("category") or "custom",
                            "url": url,
                            "site": entry.get("site") or url,
                        }
                    )
        except (OSError, ValueError):
            pass

    raw = os.environ.get("AI_PULSE_EXTRA_FEEDS", "").strip()
    if raw:
        for chunk in raw.split(";"):
            chunk = chunk.strip()
            if not chunk:
                continue
            if "|" in chunk:
                name, url = chunk.split("|", 1)
            else:
                name, url = os.path.basename(chunk), chunk
            name, url = name.strip(), url.strip()
            if not name or not url:
                continue
            custom.append(
                {
                    "id": re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "custom",
                    "name": name,
                    "kind": "feed",
                    "category": "custom",
                    "url": url,
                    "site": url,
                }
            )
    return custom


def build_sources(extra: list[dict] | None = None) -> list[dict]:
    sources = [dict(source) for source in BUILTIN_SOURCES]
    seen = {source["id"] for source in sources}
    for source in extra or load_custom_sources():
        if source["id"] in seen:
            continue
        seen.add(source["id"])
        sources.append(dict(source))
    return sources


# --------------------------------------------------------------------------
# 导出与备份（OPML 订阅源 / 收藏备份）
# --------------------------------------------------------------------------


def build_opml(sources: list[dict], now: int | None = None, title: str = "AI Pulse 订阅源") -> str:
    """把信源清单导出为标准 OPML 2.0 文档，可直接导入任何 RSS 阅读器。

    只有 kind == "feed" 且带真实 xmlUrl 的信源会被导出：HN 走 JSON API、
    官宣直达卡片没有订阅地址，导出它们只会让阅读器报错。
    """
    opml = ET.Element("opml", {"version": "2.0"})
    head = ET.SubElement(opml, "head")
    ET.SubElement(head, "title").text = title
    ET.SubElement(head, "dateCreated").text = to_iso(int(now if now is not None else time.time()))
    body = ET.SubElement(opml, "body")

    grouped: dict[str, list[dict]] = {}
    for source in sources:
        url = (source.get("url") or "").strip()
        if source.get("kind") != "feed" or not url:
            continue
        grouped.setdefault(source.get("category") or "custom", []).append(source)

    for category in sorted(grouped):
        label = CATEGORY_LABELS.get(category, category)
        folder = ET.SubElement(body, "outline", {"text": label, "title": label})
        for source in sorted(grouped[category], key=lambda entry: entry.get("name") or ""):
            name = source.get("name") or source.get("id") or "feed"
            attributes = {"type": "rss", "text": name, "title": name, "xmlUrl": source["url"].strip()}
            site = (source.get("site") or "").strip()
            if site:
                attributes["htmlUrl"] = site
            ET.SubElement(folder, "outline", attributes)

    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(opml, encoding="unicode") + "\n"


def validate_marks_backup(payload) -> dict[str, dict[str, bool]]:
    """严格校验收藏 / 已读备份：任何一处结构不合规都整体拒绝，绝不部分导入。

    返回 {guid: {"read": bool, "favorite": bool}}；结构非法时抛 ValueError。
    """
    if not isinstance(payload, dict):
        raise ValueError("备份文件结构非法：顶层必须是对象")
    if payload.get("schema") != MARKS_BACKUP_SCHEMA:
        raise ValueError(f"备份文件 schema 不匹配：应为 {MARKS_BACKUP_SCHEMA}")
    marks = payload.get("marks")
    if not isinstance(marks, dict):
        raise ValueError("备份文件缺少 marks 对象")
    if len(marks) > MARKS_BACKUP_MAX_ENTRIES:
        raise ValueError(f"备份条目过多：最多 {MARKS_BACKUP_MAX_ENTRIES} 条")

    cleaned: dict[str, dict[str, bool]] = {}
    for guid, entry in marks.items():
        if not isinstance(guid, str) or not guid.strip():
            raise ValueError("备份文件包含非法 guid")
        if not isinstance(entry, dict):
            raise ValueError(f"备份条目 {guid} 结构非法：必须是对象")
        read = entry.get("read")
        favorite = entry.get("favorite")
        if not isinstance(read, bool) or not isinstance(favorite, bool):
            raise ValueError(f"备份条目 {guid} 的 read / favorite 必须是布尔值")
        cleaned[guid] = {"read": read, "favorite": favorite}
    return cleaned


def validate_state_entries(entries) -> list[tuple[str, bool | None, bool | None]]:
    """校验批量状态提交，全部通过才返回规范化结果，避免半截写入。"""
    if not isinstance(entries, list) or not entries:
        raise ValueError("items 必须是非空数组")
    if len(entries) > BULK_STATE_MAX:
        raise ValueError(f"单次最多提交 {BULK_STATE_MAX} 条")

    cleaned: list[tuple[str, bool | None, bool | None]] = []
    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            raise ValueError(f"第 {index} 项结构非法：必须是对象")
        guid = entry.get("guid")
        guid = guid.strip() if isinstance(guid, str) else ""
        if not guid:
            raise ValueError(f"第 {index} 项缺少 guid")
        read = entry.get("read")
        favorite = entry.get("favorite")
        if read is not None and not isinstance(read, bool):
            raise ValueError(f"第 {index} 项的 read 必须是布尔值")
        if favorite is not None and not isinstance(favorite, bool):
            raise ValueError(f"第 {index} 项的 favorite 必须是布尔值")
        cleaned.append((guid, read, favorite))
    return cleaned


# --------------------------------------------------------------------------
# 存储与聚合
# --------------------------------------------------------------------------


SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guid TEXT NOT NULL UNIQUE,
    source_id TEXT NOT NULL,
    source_name TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    link TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '',
    published_ts INTEGER,
    fetched_ts INTEGER NOT NULL,
    score INTEGER NOT NULL DEFAULT 0,
    comments INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_items_published ON items(published_ts DESC);
CREATE INDEX IF NOT EXISTS idx_items_source ON items(source_id);
CREATE INDEX IF NOT EXISTS idx_items_category ON items(category);

CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    site TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    last_ok_ts INTEGER,
    last_try_ts INTEGER,
    last_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    is_custom INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS user_state (
    guid TEXT PRIMARY KEY,
    is_read INTEGER NOT NULL DEFAULT 0,
    is_favorite INTEGER NOT NULL DEFAULT 0,
    updated_ts INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);
"""


class Aggregator:
    """并发抓取 + SQLite 落库 + 查询。fetcher 可注入，便于离线测试。"""

    def __init__(
        self,
        db_path: str = DEFAULT_DB,
        sources: list[dict] | None = None,
        fetcher=None,
        timeout: float = 20.0,
        workers: int = 8,
        per_source: int = 30,
        hn_scan: int = 150,
        hn_keep: int = 60,
    ):
        self.db_path = db_path
        self.sources = sources if sources is not None else build_sources()
        self.fetcher = fetcher or http_fetch
        self.timeout = timeout
        self.workers = max(1, int(workers))
        self.per_source = per_source
        self.hn_scan = hn_scan
        self.hn_keep = hn_keep
        self._refresh_lock = threading.Lock()
        self.refreshing = False
        self.last_refresh: dict | None = None
        self.auto_refresh_minutes = 0
        self.next_auto_refresh_ts: int | None = None
        self._init_db()
        if sources is None:
            self.sources.extend(self._db_custom_sources())

    # -- 基础 ---------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=20)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.Error:
            pass
        return conn

    def _init_db(self) -> None:
        directory = os.path.dirname(os.path.abspath(self.db_path))
        if directory:
            os.makedirs(directory, exist_ok=True)
        with closing(self._connect()) as conn:
            conn.executescript(SCHEMA)
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(sources)")}
            if "is_custom" not in columns:
                conn.execute("ALTER TABLE sources ADD COLUMN is_custom INTEGER NOT NULL DEFAULT 0")
            for source in self.sources:
                conn.execute(
                    """
                    INSERT INTO sources (id, name, kind, category, url, site, note)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name=excluded.name, kind=excluded.kind, category=excluded.category,
                        url=excluded.url, site=excluded.site, note=excluded.note
                    """,
                    (
                        source["id"],
                        source["name"],
                        source["kind"],
                        source.get("category", "custom"),
                        source.get("url", ""),
                        source.get("site", ""),
                        source.get("note", ""),
                    ),
                )
            conn.commit()

    def _db_custom_sources(self) -> list[dict]:
        """读取用户通过 /api/sources 持久化的自定义信源。"""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT id, name, category, url, site, note FROM sources WHERE is_custom = 1 ORDER BY rowid"
            ).fetchall()
        known = {source["id"] for source in self.sources}
        return [
            {
                "id": row["id"],
                "name": row["name"],
                "kind": "feed",
                "category": row["category"] or "custom",
                "url": row["url"],
                "site": row["site"] or row["url"],
                "note": row["note"],
            }
            for row in rows
            if row["id"] not in known
        ]

    # -- 抓取 ---------------------------------------------------------
    def _fetch_feed(self, source: dict, now: int) -> list[dict]:
        payload = self.fetcher(source["url"], self.timeout)
        return parse_feed(payload, source, now, limit=self.per_source)

    def _fetch_hn(self, source: dict, now: int) -> list[dict]:
        raw = self.fetcher(source["url"], self.timeout)
        ids = json.loads(raw)
        if not isinstance(ids, list):
            raise ValueError("HN topstories 响应不是数组")
        ids = [int(value) for value in ids[: self.hn_scan]]

        stories: list[dict] = []
        if ids:
            with ThreadPoolExecutor(max_workers=min(16, max(4, self.workers * 2))) as pool:
                futures = {
                    pool.submit(self.fetcher, HN_ITEM_URL.format(item_id), self.timeout): item_id
                    for item_id in ids
                }
                for future in as_completed(futures):
                    try:
                        story = json.loads(future.result())
                    except Exception:  # noqa: BLE001 - 单条失败不影响整体
                        continue
                    if isinstance(story, dict):
                        stories.append(story)
        return build_hn_items(stories, source, now, keep=self.hn_keep)

    def refresh(self, now: int | None = None) -> dict:
        """并发刷新全部信源。任何单源失败都被隔离并记录，不影响其他信源。"""
        return self._run_refresh(self.sources, now, scope="all", source_id=None)

    def refresh_source(self, source_id: str, now: int | None = None) -> dict:
        """只刷新一个信源，用于信源健康卡上的「单独重试」。"""
        targets = [source for source in self.sources if source["id"] == source_id]
        if not targets:
            raise KeyError(source_id)
        return self._run_refresh(targets, now, scope="single", source_id=source_id)

    def _run_refresh(self, targets: list[dict], now: int | None, scope: str,
                     source_id: str | None) -> dict:
        if not self._refresh_lock.acquire(blocking=False):
            return {"started": False, "refreshing": True}

        started = time.time()
        now = int(now if now is not None else started)
        self.refreshing = True
        results: list[dict] = []
        inserted = updated = 0
        errors: list[str] = []

        try:
            fetchers = {}
            with ThreadPoolExecutor(max_workers=self.workers) as pool:
                for source in targets:
                    if source["kind"] == "feed":
                        fetchers[pool.submit(self._fetch_feed, source, now)] = source
                    elif source["kind"] == "hn":
                        fetchers[pool.submit(self._fetch_hn, source, now)] = source
                for future in as_completed(fetchers):
                    source = fetchers[future]
                    try:
                        items = future.result()
                    except Exception as exc:  # noqa: BLE001
                        message = f"{type(exc).__name__}: {exc}"[:240]
                        errors.append(f"{source['name']}: {message}")
                        results.append(
                            {"id": source["id"], "name": source["name"], "status": "error",
                             "count": 0, "error": message}
                        )
                        self._record_source(source, "error", 0, message, now)
                    else:
                        new_count, updated_count = self._store_items(items)
                        inserted += new_count
                        updated += updated_count
                        results.append(
                            {"id": source["id"], "name": source["name"], "status": "ok",
                             "count": len(items), "error": "", "inserted": new_count,
                             "updated": updated_count}
                        )
                        self._record_source(source, "ok", len(items), "", now)

            for source in targets:
                if source["kind"] == "card":
                    results.append(
                        {"id": source["id"], "name": source["name"], "status": "card",
                         "count": 0, "error": "", "note": source.get("note", "")}
                    )
                    self._record_source(source, "card", 0, "", now)

            results.sort(key=lambda item: item["name"])
            ok_count = sum(1 for item in results if item["status"] == "ok")
            err_count = sum(1 for item in results if item["status"] == "error")
            failed_sources = [item["name"] for item in results if item["status"] == "error"]
            if err_count == 0:
                outcome = "ok"
            elif ok_count > 0:
                outcome = "partial"
            else:
                outcome = "failed"
            summary = {
                "started": True,
                "refreshing": False,
                "scope": scope,
                "source_id": source_id,
                "started_ts": now,
                "finished_ts": int(time.time()),
                "duration_ms": int((time.time() - started) * 1000),
                "ok": ok_count,
                "errors_count": err_count,
                "attempted": ok_count + err_count,
                "outcome": outcome,
                "failed_sources": failed_sources,
                "inserted": inserted,
                "updated": updated,
                "offline": err_count > 0 and ok_count == 0,
                "sources": results,
                "errors": errors,
            }
            if scope == "all":
                self.last_refresh = summary
                with closing(self._connect()) as conn:
                    conn.execute(
                        "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                        ("last_refresh", json.dumps(summary, ensure_ascii=False)),
                    )
                    conn.commit()
            return summary
        finally:
            self.refreshing = False
            self._refresh_lock.release()

    # -- 落库 ---------------------------------------------------------
    def _store_items(self, items: list[dict]) -> tuple[int, int]:
        inserted = updated = 0
        if not items:
            return 0, 0
        with closing(self._connect()) as conn:
            for item in items:
                row = conn.execute("SELECT id FROM items WHERE guid = ?", (item["guid"],)).fetchone()
                if row:
                    # 归属不可变：同一条 URL 可能被多个信源同时收录，只刷新内容，
                    # 不改写 source_name / category，否则删除自定义源会留下幽灵条目。
                    conn.execute(
                        """
                        UPDATE items SET title=?, link=?, summary=?, author=?, tags=?,
                            published_ts=COALESCE(?, published_ts), fetched_ts=?, score=?, comments=?
                        WHERE guid=?
                        """,
                        (
                            item["title"], item["link"], item["summary"], item["author"], item["tags"],
                            item["published_ts"], item["fetched_ts"], item["score"], item["comments"],
                            item["guid"],
                        ),
                    )
                    updated += 1
                else:
                    conn.execute(
                        """
                        INSERT INTO items (guid, source_id, source_name, category, title, link, summary,
                            author, tags, published_ts, fetched_ts, score, comments)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            item["guid"], item["source_id"], item["source_name"], item["category"],
                            item["title"], item["link"], item["summary"], item["author"], item["tags"],
                            item["published_ts"], item["fetched_ts"], item["score"], item["comments"],
                        ),
                    )
                    inserted += 1
            conn.commit()
        return inserted, updated

    def _record_source(self, source: dict, status: str, count: int, error: str, now: int) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                UPDATE sources SET status=?, last_try_ts=?, last_count=?, last_error=?,
                    last_ok_ts=CASE WHEN ?='ok' THEN ? ELSE last_ok_ts END
                WHERE id=?
                """,
                (status, now, count, error, status, now, source["id"]),
            )
            conn.commit()

    # -- 自定义信源 ---------------------------------------------------
    def add_custom_source(self, name: str, url: str, site: str = "", category: str = "custom") -> dict:
        """校验并持久化一个用户自定义 RSS/Atom 源。"""
        name = (name or "").strip()
        url = (url or "").strip()
        site = (site or "").strip()
        if not name:
            raise ValueError("name is required")
        if len(name) > 80:
            raise ValueError("name 过长")
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError("url 必须是 http/https 绝对地址")

        taken = {source["id"] for source in self.sources}
        base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "custom"
        source_id = base
        suffix = 2
        while source_id in taken:
            source_id = f"{base}-{suffix}"
            suffix += 1

        source = {
            "id": source_id,
            "name": name,
            "kind": "feed",
            "category": category or "custom",
            "url": url,
            "site": site or url,
            "note": "用户自定义信源",
        }
        with closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT INTO sources (id, name, kind, category, url, site, note, is_custom)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (source["id"], source["name"], source["kind"], source["category"],
                 source["url"], source["site"], source["note"]),
            )
            conn.commit()
        self.sources.append(source)
        return dict(source, is_custom=True)

    def remove_custom_source(self, source_id: str) -> dict:
        """只允许删除用户自定义信源；内置信源必须保留。"""
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT is_custom FROM sources WHERE id=?", (source_id,)).fetchone()
            if row is None:
                raise KeyError(source_id)
            if not row["is_custom"]:
                raise PermissionError("内置信源不可删除")
            conn.execute("DELETE FROM sources WHERE id=?", (source_id,))
            conn.execute("DELETE FROM items WHERE source_id=?", (source_id,))
            conn.commit()
        self.sources = [source for source in self.sources if source["id"] != source_id]
        return {"deleted": source_id}

    # -- 查询 ---------------------------------------------------------
    def query_items(
        self,
        category: str | None = None,
        source_id: str | None = None,
        q: str | None = None,
        topic: str | None = None,
        sort: str = "time",
        limit: int = 120,
        unread_only: bool = False,
        favorite_only: bool = False,
        since_ts: int | None = None,
        topics_any: list[str] | None = None,
    ) -> list[dict]:
        sql = [
            """
            SELECT i.*, COALESCE(u.is_read, 0) AS is_read, COALESCE(u.is_favorite, 0) AS is_favorite
            FROM items i LEFT JOIN user_state u ON u.guid = i.guid
            WHERE 1=1
            """
        ]
        params: list = []

        if category and category not in ("all", "fav"):
            sql.append("AND i.category = ?")
            params.append(category)
        if source_id:
            sql.append("AND i.source_id = ?")
            params.append(source_id)
        if q:
            like = f"%{q.strip()}%"
            sql.append("AND (i.title LIKE ? OR i.summary LIKE ? OR i.source_name LIKE ? OR i.tags LIKE ?)")
            params.extend([like, like, like, like])
        if unread_only:
            sql.append("AND COALESCE(u.is_read, 0) = 0")
        if favorite_only:
            sql.append("AND COALESCE(u.is_favorite, 0) = 1")
        if since_ts:
            sql.append("AND COALESCE(i.published_ts, i.fetched_ts) >= ?")
            params.append(int(since_ts))

        if sort == "hot":
            sql.append("ORDER BY i.score DESC, i.comments DESC, COALESCE(i.published_ts, 0) DESC")
        else:
            sql.append("ORDER BY COALESCE(i.published_ts, 0) DESC, i.id DESC")

        sql.append("LIMIT ?")
        scan_limit = int(limit) if limit else 400
        # 话题过滤在 Python 侧完成，先放大扫描窗口再截断，保证过滤后的条数与共振矩阵计数一致
        params.append(max(scan_limit, 2000) if (topic or topics_any is not None) else scan_limit)

        with closing(self._connect()) as conn:
            rows = conn.execute(" ".join(sql), params).fetchall()

        items = [self._row_to_item(row) for row in rows]
        if topic:
            items = [item for item in items if matches_topic(item["title"], topic)]
        if topics_any is not None:
            items = [
                item for item in items
                if any(matches_topic(item["title"], name) for name in topics_any)
            ]
        if topic or topics_any is not None:
            items = items[:scan_limit]
        return items

    @staticmethod
    def _row_to_item(row: sqlite3.Row) -> dict:
        tags = [tag for tag in (row["tags"] or "").split(",") if tag]
        return {
            "guid": row["guid"],
            "title": row["title"],
            "link": row["link"],
            "summary": row["summary"],
            "author": row["author"],
            "tags": tags,
            "published_ts": row["published_ts"],
            "published_iso": to_iso(row["published_ts"]),
            "fetched_ts": row["fetched_ts"],
            "fetched_iso": to_iso(row["fetched_ts"]),
            "score": row["score"],
            "comments": row["comments"],
            "source_id": row["source_id"],
            "source_name": row["source_name"],
            "category": row["category"],
            "is_read": bool(row["is_read"]),
            "is_favorite": bool(row["is_favorite"]),
        }

    def count_items(self) -> int:
        with closing(self._connect()) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM items").fetchone()[0])

    def category_counts(self) -> dict:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT category, COUNT(*) AS n FROM items GROUP BY category").fetchall()
        return {row["category"]: int(row["n"]) for row in rows}

    def sources_status(self) -> list[dict]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT s.*, (SELECT COUNT(*) FROM items i WHERE i.source_id = s.id) AS total
                FROM sources s ORDER BY s.is_custom, s.category, s.name
                """
            ).fetchall()
        return [
            {
                "id": row["id"],
                "name": row["name"],
                "kind": row["kind"],
                "category": row["category"],
                "category_label": CATEGORY_LABELS.get(row["category"], row["category"]),
                "url": row["url"],
                "site": row["site"],
                "note": row["note"],
                "status": row["status"],
                "last_ok_ts": row["last_ok_ts"],
                "last_ok_iso": to_iso(row["last_ok_ts"]),
                "last_try_ts": row["last_try_ts"],
                "last_try_iso": to_iso(row["last_try_ts"]),
                "last_count": row["last_count"],
                "last_error": row["last_error"],
                "total": row["total"],
                "is_custom": bool(row["is_custom"]),
            }
            for row in rows
        ]

    def set_state(self, guid: str, read: bool | None = None, favorite: bool | None = None) -> dict:
        now = int(time.time())
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO user_state (guid, is_read, is_favorite, updated_ts) VALUES (?, 0, 0, ?)",
                (guid, now),
            )
            if read is not None:
                conn.execute("UPDATE user_state SET is_read=?, updated_ts=? WHERE guid=?", (1 if read else 0, now, guid))
            if favorite is not None:
                conn.execute(
                    "UPDATE user_state SET is_favorite=?, updated_ts=? WHERE guid=?",
                    (1 if favorite else 0, now, guid),
                )
            conn.commit()
            row = conn.execute("SELECT is_read, is_favorite FROM user_state WHERE guid=?", (guid,)).fetchone()
        return {"guid": guid, "read": bool(row["is_read"]), "favorite": bool(row["is_favorite"])}

    def set_states(self, entries) -> dict:
        """批量写入已读 / 收藏状态：先整体校验再落库，任何一项非法都不写盘。"""
        cleaned = validate_state_entries(entries)
        now = int(time.time())
        with closing(self._connect()) as conn:
            for guid, read, favorite in cleaned:
                conn.execute(
                    "INSERT OR IGNORE INTO user_state (guid, is_read, is_favorite, updated_ts) VALUES (?, 0, 0, ?)",
                    (guid, now),
                )
                if read is not None:
                    conn.execute("UPDATE user_state SET is_read=?, updated_ts=? WHERE guid=?", (1 if read else 0, now, guid))
                if favorite is not None:
                    conn.execute(
                        "UPDATE user_state SET is_favorite=?, updated_ts=? WHERE guid=?",
                        (1 if favorite else 0, now, guid),
                    )
            conn.commit()
        return {"updated": len(cleaned)}

    def export_marks(self) -> dict:
        """把库内全部已读 / 收藏记录导出为可离线保存的备份文档。"""
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT guid, is_read, is_favorite FROM user_state ORDER BY guid").fetchall()
        return {
            "schema": MARKS_BACKUP_SCHEMA,
            "exported_at": to_iso(int(time.time())),
            "marks": {
                row["guid"]: {"read": bool(row["is_read"]), "favorite": bool(row["is_favorite"])}
                for row in rows
            },
        }

    def import_marks(self, payload) -> dict:
        """校验并恢复备份文档；结构非法时抛 ValueError，库内状态保持原样。"""
        marks = validate_marks_backup(payload)
        now = int(time.time())
        with closing(self._connect()) as conn:
            for guid, entry in marks.items():
                conn.execute(
                    "INSERT OR IGNORE INTO user_state (guid, is_read, is_favorite, updated_ts) VALUES (?, 0, 0, ?)",
                    (guid, now),
                )
                conn.execute(
                    "UPDATE user_state SET is_read=?, is_favorite=?, updated_ts=? WHERE guid=?",
                    (1 if entry["read"] else 0, 1 if entry["favorite"] else 0, now, guid),
                )
            conn.commit()
        return {"imported": len(marks)}

    def topics(self, hours: int = 72, limit: int = 16) -> dict:
        items = self.query_items(limit=400, sort="time")
        window = int(hours) * 3600 if hours else 0
        if window:
            cutoff = int(time.time()) - window
            scoped = [
                item for item in items
                if (item["published_ts"] or item["fetched_ts"] or 0) >= cutoff
            ]
            if len(scoped) >= 15:
                items = scoped
        result = compute_topics(items, limit=limit)
        result["window_hours"] = hours
        return result

    def resonance(self, hours: int = 168, per_layer: int = 3, days: int = PULSE_DAYS,
                  now: int | None = None) -> dict:
        """跨源共振矩阵：分析库内真实条目的三层覆盖情况。"""
        now = int(now if now is not None else time.time())
        items = self.query_items(limit=600, sort="time")
        window = int(hours) * 3600 if hours else 0
        if window:
            cutoff = now - window
            scoped = [
                item for item in items
                if (item["published_ts"] or item["fetched_ts"] or 0) >= cutoff
            ]
            if len(scoped) >= 15:
                items = scoped
        result = compute_resonance(items, now=now, per_layer=per_layer, days=days)
        result["window_hours"] = hours
        return result

    def resonance_topic_names(self, min_level: int = 2, hours: int = 0,
                              now: int | None = None) -> list[str]:
        """共振等级 >= min_level 的话题名，供「仅看高置信共振信号」过滤复用。"""
        result = self.resonance(hours=hours, now=now)
        return [entry["topic"] for entry in result["topics"] if entry["level"] >= min_level]

    def status(self) -> dict:
        last = self.last_refresh
        if last is None:
            with closing(self._connect()) as conn:
                row = conn.execute("SELECT value FROM meta WHERE key='last_refresh'").fetchone()
            if row:
                try:
                    last = json.loads(row["value"])
                except ValueError:
                    last = None
        last = last or {}
        return {
            "refreshing": self.refreshing,
            "last_refresh_ts": last.get("finished_ts"),
            "last_refresh_iso": to_iso(last.get("finished_ts")),
            "ok": last.get("ok", 0),
            "errors_count": last.get("errors_count", 0),
            "attempted": last.get("attempted", 0),
            "outcome": last.get("outcome", ""),
            "failed_sources": last.get("failed_sources", []),
            "inserted": last.get("inserted", 0),
            "offline": bool(last.get("offline", False)),
            "total_items": self.count_items(),
            "categories": self.category_counts(),
            "source_count": len(self.sources),
            "auto_refresh_minutes": self.auto_refresh_minutes,
            "next_auto_refresh_ts": self.next_auto_refresh_ts,
            "next_auto_refresh_iso": to_iso(self.next_auto_refresh_ts),
            "last_refresh_summary": {
                "finished_ts": last.get("finished_ts"),
                "ok": last.get("ok", 0),
                "errors_count": last.get("errors_count", 0),
                "attempted": last.get("attempted", 0),
                "inserted": last.get("inserted", 0),
                "outcome": last.get("outcome", ""),
                "failed_sources": last.get("failed_sources", []),
            },
        }

    # -- 简报 ---------------------------------------------------------
    def briefing_markdown(self, hours: int = 36, per_section: int = 8,
                          items: list[dict] | None = None) -> str:
        now = int(time.time())
        if items is None:
            items = self.query_items(limit=400, sort="time")
            if hours:
                cutoff = now - hours * 3600
                scoped = [item for item in items if (item["published_ts"] or item["fetched_ts"] or 0) >= cutoff]
                if len(scoped) >= 12:
                    items = scoped

        topics = compute_topics(items, limit=10)
        counts = {}
        for item in items:
            counts[item["category"]] = counts.get(item["category"], 0) + 1

        lines = [
            "# AI Pulse 每日情报简报",
            "",
            f"- 生成时间（UTC）：{to_iso(now)}",
            f"- 统计窗口：最近 {hours} 小时（若源更新较慢则自动放宽）",
            f"- 条目总数：{len(items)}"
            + "（"
            + " / ".join(
                f"{CATEGORY_LABELS.get(key, key)} {value}" for key, value in sorted(counts.items())
            )
            + "）",
            "- 数据来源：官方 RSS/Atom、Hacker News Firebase 公开 API、arXiv RSS（均为实时抓取的真实条目）",
            "",
        ]

        if topics["topics"]:
            lines.append("## 今日最火话题")
            lines.append("")
            for topic in topics["topics"]:
                lines.append(f"- {topic['name']} ×{topic['count']}")
            lines.append("")

        sections = [
            ("company", CATEGORY_LABELS["company"]),
            ("blog", CATEGORY_LABELS["blog"]),
            ("builders", CATEGORY_LABELS["builders"]),
            ("hn", CATEGORY_LABELS["hn"]),
            ("arxiv", CATEGORY_LABELS["arxiv"]),
            ("custom", CATEGORY_LABELS["custom"]),
        ]
        for category, title in sections:
            section_items = [item for item in items if item["category"] == category]
            if not section_items:
                continue
            lines.append(f"## {title}")
            lines.append("")
            if category == "hn":
                section_items.sort(key=lambda item: (item["score"], item["comments"]), reverse=True)
            for item in section_items[:per_section]:
                stamp = to_iso(item["published_ts"]) or "发布时间未知"
                meta = [stamp, item["source_name"]]
                if category == "hn":
                    meta.append(f"{item['score']} points / {item['comments']} comments")
                lines.append(f"- [{item['title']}]({item['link']}) — {' · '.join(meta)}")
                if item["summary"]:
                    lines.append(f"  - {item['summary'][:180]}")
            lines.append("")

        if not items:
            lines.append("> 当前没有可展示的条目：可能尚未刷新成功或处于离线状态。")
            lines.append("")

        return "\n".join(lines).rstrip() + "\n"


# --------------------------------------------------------------------------
# HTTP 服务
# --------------------------------------------------------------------------

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".ico": "image/x-icon",
}


class AutoRefresher:
    """轻量守护线程：按固定分钟间隔自动同步，异常自愈，绝不阻塞主服务。"""

    def __init__(self, aggregator: Aggregator, minutes: int, verbose: bool = False):
        self.aggregator = aggregator
        self.minutes = max(0, int(minutes))
        self.verbose = verbose
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if not self.minutes:
            return
        self.aggregator.auto_refresh_minutes = self.minutes
        self._mark_next()
        self._thread = threading.Thread(target=self._run, name="ai-pulse-auto-refresh", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2)

    def _mark_next(self) -> None:
        self.aggregator.next_auto_refresh_ts = int(time.time()) + self.minutes * 60

    def _run(self) -> None:
        while not self._stop.wait(self.minutes * 60):
            try:
                summary = self.aggregator.refresh()
                if self.verbose:
                    print(
                        f"[ai-pulse] 自动刷新完成：{summary.get('ok')}/{summary.get('attempted')} 个信源成功，"
                        f"新增 {summary.get('inserted')} 条",
                        file=sys.stderr,
                    )
            except Exception as exc:  # noqa: BLE001 - 守护线程必须自愈
                print(f"[ai-pulse] 自动刷新异常：{exc}", file=sys.stderr)
            finally:
                self._mark_next()


class PulseHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler_class, aggregator: Aggregator,
                 refresh_minutes: int = 0, verbose: bool = False):
        super().__init__(address, handler_class)
        self.aggregator = aggregator
        self.verbose = verbose
        self.auto_refresher = AutoRefresher(aggregator, refresh_minutes, verbose=verbose)

    def start_scheduler(self) -> None:
        self.auto_refresher.start()

    def server_close(self) -> None:
        self.auto_refresher.stop()
        super().server_close()


class PulseRequestHandler(BaseHTTPRequestHandler):
    server_version = "AIPulse/1.0"
    protocol_version = "HTTP/1.1"

    # -- 工具 ---------------------------------------------------------
    @property
    def aggregator(self) -> Aggregator:
        return self.server.aggregator  # type: ignore[attr-defined]

    def log_message(self, fmt, *args):  # noqa: A003
        if getattr(self.server, "verbose", False):
            super().log_message(fmt, *args)

    def _send_bytes(self, status: int, payload: bytes, content_type: str, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _send_json(self, status: int, data) -> None:
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, payload, "application/json; charset=utf-8")

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    # -- 路由 ---------------------------------------------------------
    def do_GET(self):  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        route = parsed.path
        params = urllib.parse.parse_qs(parsed.query)

        def first(key, default=""):
            values = params.get(key)
            return values[0] if values else default

        try:
            if route == "/api/items":
                since_hours = max(0, int(first("since_hours", "0") or 0))
                resonance_min = max(0, min(3, int(first("resonance_min", "0") or 0)))
                items = self.aggregator.query_items(
                    category=first("category") or None,
                    source_id=first("source") or None,
                    q=first("q") or None,
                    topic=first("topic") or None,
                    sort=first("sort", "time"),
                    limit=int(first("limit", "120") or 120),
                    unread_only=first("unread") == "1",
                    favorite_only=first("favorite") == "1",
                    since_ts=int(time.time()) - since_hours * 3600 if since_hours else None,
                    topics_any=(
                        self.aggregator.resonance_topic_names(min_level=resonance_min)
                        if resonance_min else None
                    ),
                )
                status = self.aggregator.status()
                self._send_json(
                    200,
                    {"items": items, "count": len(items), "offline": status["offline"],
                     "since_hours": since_hours, "resonance_min": resonance_min},
                )
                return

            if route == "/api/topics":
                hours = int(first("hours", "72") or 72)
                self._send_json(200, self.aggregator.topics(hours=hours))
                return

            if route == "/api/resonance":
                hours = int(first("hours", "168") or 168)
                per_layer = max(1, min(8, int(first("per_layer", "3") or 3)))
                self._send_json(200, self.aggregator.resonance(hours=hours, per_layer=per_layer))
                return

            if route == "/api/sources":
                self._send_json(200, {"sources": self.aggregator.sources_status()})
                return

            if route == "/api/status":
                self._send_json(200, self.aggregator.status())
                return

            if route == "/api/briefing":
                markdown = self.aggregator.briefing_markdown()
                self._send_json(200, {"markdown": markdown, "generated_iso": to_iso(int(time.time()))})
                return

            if route == "/api/briefing.md":
                markdown = self.aggregator.briefing_markdown()
                stamp = time.strftime("%Y%m%d-%H%M", time.gmtime())
                self._send_bytes(
                    200,
                    markdown.encode("utf-8"),
                    "text/markdown; charset=utf-8",
                    {"Content-Disposition": f'attachment; filename="ai-pulse-briefing-{stamp}.md"'},
                )
                return

            if route == "/api/export/opml":
                opml = build_opml(self.aggregator.sources)
                stamp = time.strftime("%Y%m%d", time.gmtime())
                self._send_bytes(
                    200,
                    opml.encode("utf-8"),
                    "text/x-opml; charset=utf-8",
                    {"Content-Disposition": f'attachment; filename="ai-pulse-sources-{stamp}.opml"'},
                )
                return

            if route == "/api/export/marks.json":
                payload = json.dumps(self.aggregator.export_marks(), ensure_ascii=False, indent=1)
                stamp = time.strftime("%Y%m%d", time.gmtime())
                self._send_bytes(
                    200,
                    payload.encode("utf-8"),
                    "application/json; charset=utf-8",
                    {"Content-Disposition": f'attachment; filename="ai-pulse-marks-{stamp}.json"'},
                )
                return

            if route.startswith("/api/"):
                self._send_json(404, {"error": "not found"})
                return

            self._serve_static(route)
        except Exception as exc:  # noqa: BLE001
            self._send_json(500, {"error": f"{type(exc).__name__}: {exc}"})

    def do_HEAD(self):  # noqa: N802
        self.do_GET()

    def do_POST(self):  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        route = parsed.path
        params = urllib.parse.parse_qs(parsed.query)
        try:
            if route == "/api/refresh":
                source_id = (params.get("source_id") or [""])[0].strip()
                if source_id:
                    if not any(source["id"] == source_id for source in self.aggregator.sources):
                        self._send_json(404, {"error": f"unknown source: {source_id}"})
                        return
                    threading.Thread(
                        target=self._refresh_worker, args=(source_id,), daemon=True
                    ).start()
                    self._send_json(
                        202, {"started": True, "refreshing": True, "scope": "single", "source_id": source_id}
                    )
                    return
                if self.aggregator.refreshing:
                    self._send_json(202, {"started": False, "refreshing": True})
                    return
                threading.Thread(target=self._refresh_worker, daemon=True).start()
                self._send_json(202, {"started": True, "refreshing": True, "scope": "all"})
                return

            if route == "/api/sources":
                body = self._read_json()
                try:
                    source = self.aggregator.add_custom_source(
                        name=body.get("name", ""),
                        url=body.get("url", ""),
                        site=body.get("site", ""),
                    )
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(201, {"source": source})
                return

            if route == "/api/state":
                body = self._read_json()
                guid = (body.get("guid") or "").strip()
                if not guid:
                    self._send_json(400, {"error": "guid is required"})
                    return
                read = body.get("read")
                favorite = body.get("favorite")
                result = self.aggregator.set_state(
                    guid,
                    read=bool(read) if read is not None else None,
                    favorite=bool(favorite) if favorite is not None else None,
                )
                self._send_json(200, result)
                return

            if route == "/api/state/bulk":
                body = self._read_json()
                try:
                    result = self.aggregator.set_states(body.get("items"))
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200, result)
                return

            if route == "/api/state/import":
                body = self._read_json()
                try:
                    result = self.aggregator.import_marks(body)
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200, result)
                return

            self._send_json(404, {"error": "not found"})
        except Exception as exc:  # noqa: BLE001
            self._send_json(500, {"error": f"{type(exc).__name__}: {exc}"})

    def do_DELETE(self):  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        params = urllib.parse.parse_qs(parsed.query)
        try:
            if parsed.path != "/api/sources":
                self._send_json(404, {"error": "not found"})
                return
            source_id = (params.get("id") or [""])[0].strip()
            if not source_id:
                self._send_json(400, {"error": "id is required"})
                return
            try:
                result = self.aggregator.remove_custom_source(source_id)
            except KeyError:
                self._send_json(404, {"error": f"unknown source: {source_id}"})
                return
            except PermissionError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            self._send_json(200, result)
        except Exception as exc:  # noqa: BLE001
            self._send_json(500, {"error": f"{type(exc).__name__}: {exc}"})

    def _refresh_worker(self, source_id: str | None = None) -> None:
        verbose = getattr(self.server, "verbose", False)
        try:
            if source_id:
                summary = self.aggregator.refresh_source(source_id)
                label = f"单源刷新 {source_id}"
            else:
                summary = self.aggregator.refresh()
                label = "手动刷新"
            if verbose:
                print(
                    f"[ai-pulse] {label}：{summary.get('ok')}/{summary.get('attempted')} 源成功，"
                    f"新增 {summary.get('inserted')} 条",
                    file=sys.stderr,
                )
        except Exception as exc:  # noqa: BLE001
            print(f"[ai-pulse] 刷新失败：{exc}", file=sys.stderr)

    def _serve_static(self, route: str) -> None:
        relative = urllib.parse.unquote(route.lstrip("/")) or "index.html"
        root = os.path.realpath(PUBLIC_DIR)
        target = os.path.realpath(os.path.join(root, relative))
        if target != root and not target.startswith(root + os.sep):
            self._send_json(403, {"error": "forbidden"})
            return
        if not os.path.isfile(target):
            self._send_json(404, {"error": "not found"})
            return
        with open(target, "rb") as handle:
            payload = handle.read()
        extension = os.path.splitext(target)[1].lower()
        self._send_bytes(200, payload, CONTENT_TYPES.get(extension, "application/octet-stream"))


def create_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    aggregator: Aggregator | None = None,
    refresh_minutes: int = 0,
    verbose: bool = False,
) -> PulseHTTPServer:
    aggregator = aggregator or Aggregator()
    return PulseHTTPServer(
        (host, port), PulseRequestHandler, aggregator, refresh_minutes=refresh_minutes, verbose=verbose
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI Pulse 情报网服务")
    parser.add_argument("--host", default=os.environ.get("AI_PULSE_HOST", DEFAULT_HOST))
    parser.add_argument("--port", type=int, default=int(os.environ.get("AI_PULSE_PORT", DEFAULT_PORT)))
    parser.add_argument("--db", default=os.environ.get("AI_PULSE_DB", DEFAULT_DB))
    parser.add_argument(
        "--refresh-interval",
        type=int,
        default=int(os.environ.get("AI_PULSE_REFRESH_MINUTES", DEFAULT_REFRESH_MINUTES)),
        help="后台自动刷新间隔（分钟），0 表示关闭",
    )
    parser.add_argument("--no-refresh", action="store_true", help="启动时不立即抓取")
    parser.add_argument("--once", action="store_true", help="只抓取一次并打印结果后退出")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    aggregator = Aggregator(db_path=args.db)

    if args.once:
        summary = aggregator.refresh()
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    server = create_server(
        args.host, args.port, aggregator, refresh_minutes=args.refresh_interval, verbose=args.verbose
    )

    if not args.no_refresh:
        threading.Thread(target=aggregator.refresh, daemon=True).start()

    server.start_scheduler()

    print(f"AI Pulse 已启动： http://{args.host}:{args.port}")
    print(f"数据库：{args.db}")
    print(f"信源：{len(aggregator.sources)} 个（自动刷新间隔 {args.refresh_interval} 分钟）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
