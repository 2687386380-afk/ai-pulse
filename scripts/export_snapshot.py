#!/usr/bin/env python3
"""把当前最新真实抓取结果导出为静态快照 public/data/snapshot.json。

纯标准库实现，直接复用 server.py 的并发抓取、解析与聚合逻辑：在临时 SQLite 上
抓取全部内置真实信源，再导出 items / sources / resonance / topics / generated_at，
供纯静态托管（GitHub Pages）零后端渲染。

洁净与隐私保证：
  * 只抓取 BUILTIN_SOURCES，绝不读取 custom_sources.json、AI_PULSE_EXTRA_FEEDS、
    本地 SQLite 里的自定义信源，也绝不导出 user_state（已读 / 收藏）。
  * 默认使用临时数据库，抓完即删，不会把本地开发库的脏数据带进快照。
  * 条目为空时拒绝写盘并以非零码退出，避免用空快照覆盖线上站点。

用法：
    python scripts/export_snapshot.py
    python scripts/export_snapshot.py --output out.json --limit 400
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import server  # noqa: E402

DEFAULT_OUTPUT = os.path.join(ROOT, "public", "data", "snapshot.json")
DEFAULT_LIMIT = 400
SNAPSHOT_SCHEMA = "ai-pulse-snapshot/1"

# 前端静态模式要复刻 /api/items?topic= 的过滤语义，因此把真实词表一并导出，
# 避免在 JS 里另抄一份关键词（两份词表迟早会漂移）。
TOPIC_LEXICON = {**server.RESONANCE_TOPICS, **server.TOPIC_LEXICON}


def _public_item(item: dict) -> dict:
    """去掉本地用户状态（is_read / is_favorite），只保留可公开字段。"""
    return {
        "guid": item["guid"],
        "title": item["title"],
        "link": item["link"],
        "summary": item["summary"],
        "author": item["author"],
        "tags": item["tags"],
        "published_ts": item["published_ts"],
        "published_iso": item["published_iso"],
        "fetched_ts": item["fetched_ts"],
        "fetched_iso": item["fetched_iso"],
        "score": item["score"],
        "comments": item["comments"],
        "source_id": item["source_id"],
        "source_name": item["source_name"],
        "category": item["category"],
    }


def _public_source(source: dict) -> dict:
    return {
        "id": source["id"],
        "name": source["name"],
        "kind": source["kind"],
        "category": source["category"],
        "category_label": source["category_label"],
        "url": source["url"],
        "site": source["site"],
        "note": source["note"],
        "status": source["status"],
        "last_ok_ts": source["last_ok_ts"],
        "last_ok_iso": source["last_ok_iso"],
        "last_try_ts": source["last_try_ts"],
        "last_try_iso": source["last_try_iso"],
        "last_count": source["last_count"],
        "last_error": source["last_error"],
        "total": source["total"],
        "is_custom": False,
    }


def build_snapshot(aggregator, sources: list[dict], now: int | None = None,
                   limit: int = DEFAULT_LIMIT) -> dict:
    """从聚合器读取真实条目并生成快照字典（不写盘）。"""
    now = int(now if now is not None else time.time())
    allowed = {source["id"] for source in sources}
    items = [
        item
        for item in aggregator.query_items(limit=limit, sort="time")
        if item["source_id"] in allowed
    ]
    if not items:
        raise ValueError("没有可导出的真实条目：信源全部不可达或抓取结果为空")

    resonance = server.compute_resonance(items, now=now, per_layer=3)
    resonance["window_hours"] = 0
    topics = server.compute_topics(items)
    topics["window_hours"] = 0

    return {
        "schema": SNAPSHOT_SCHEMA,
        "generated_at": server.to_iso(now),
        "generated_ts": now,
        "items": [_public_item(item) for item in items],
        "sources": [
            _public_source(source)
            for source in aggregator.sources_status()
            if source["id"] in allowed
        ],
        "resonance": resonance,
        "topics": topics,
        "briefing": aggregator.briefing_markdown(items=items),
        "topic_lexicon": TOPIC_LEXICON,
    }


def write_snapshot(snapshot: dict, output: str) -> str:
    """原子写盘：不留下 .tmp 之类的中间文件。"""
    directory = os.path.dirname(os.path.abspath(output))
    if directory:
        os.makedirs(directory, exist_ok=True)
    temporary = output + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(snapshot, handle, ensure_ascii=False, indent=1)
        handle.write("\n")
    os.replace(temporary, output)
    return output


def export(output: str = DEFAULT_OUTPUT, db_path: str | None = None, sources: list[dict] | None = None,
           fetcher=None, now: int | None = None, limit: int = DEFAULT_LIMIT, refresh: bool = True,
           timeout: float = 20.0, workers: int = 8) -> dict:
    """抓取真实信源并把快照写到 output，返回 {"path", "snapshot", "summary"}。"""
    sources = [dict(source) for source in (sources if sources is not None else server.BUILTIN_SOURCES)]
    temp_dir = None
    if db_path is None:
        temp_dir = tempfile.mkdtemp(prefix="ai-pulse-snapshot-")
        db_path = os.path.join(temp_dir, "snapshot.db")

    try:
        aggregator = server.Aggregator(
            db_path=db_path,
            sources=sources,
            fetcher=fetcher or server.http_fetch,
            timeout=timeout,
            workers=workers,
        )
        summary = aggregator.refresh(now=now) if refresh else None
        snapshot = build_snapshot(aggregator, sources, now=now, limit=limit)
        path = write_snapshot(snapshot, output)
        return {"path": path, "snapshot": snapshot, "summary": summary}
    finally:
        if temp_dir:
            shutil.rmtree(temp_dir, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导出 AI Pulse 静态快照")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help="快照输出路径")
    parser.add_argument("--db", default=None, help="复用指定 SQLite（默认使用一次性临时库）")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="导出条目上限")
    parser.add_argument("--timeout", type=float, default=20.0, help="单次抓取超时秒数")
    parser.add_argument("--workers", type=int, default=8, help="并发抓取线程数")
    parser.add_argument("--no-refresh", action="store_true", help="不抓取，只导出 --db 中已有条目")
    args = parser.parse_args(argv)

    try:
        result = export(
            output=args.output,
            db_path=args.db,
            limit=args.limit,
            refresh=not args.no_refresh,
            timeout=args.timeout,
            workers=args.workers,
        )
    except Exception as exc:  # noqa: BLE001 - CLI 边界：任何失败都不得写出残缺快照
        print(f"[ai-pulse] 快照导出失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    snapshot = result["snapshot"]
    summary = result["summary"] or {}
    print(
        json.dumps(
            {
                "output": result["path"],
                "generated_at": snapshot["generated_at"],
                "items": len(snapshot["items"]),
                "sources": len(snapshot["sources"]),
                "ok": summary.get("ok"),
                "attempted": summary.get("attempted"),
                "inserted": summary.get("inserted"),
                "failed_sources": summary.get("failed_sources", []),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
