"""AI Pulse 离线自动化测试。

全部用例均不依赖外网：RSS/Atom/HN 数据通过可注入的 fetcher 模拟，
HTTP 用例在临时端口上启动真实服务。

运行：python -m unittest discover -s tests -v
"""

from __future__ import annotations

import http.client
import importlib.util
import json
import os
import re
import shutil
import socket
import ssl
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from unittest import mock

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import server  # noqa: E402

FIXED_NOW = 1796970000

RSS2_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"
     xmlns:content="http://purl.org/rss/1.0/modules/content/">
  <channel>
    <title>Mock AI Blog</title>
    <link>https://mock.test/</link>
    <item>
      <title><![CDATA[Agentic reasoning benchmark released]]></title>
      <link>https://mock.test/posts/agent-benchmark?utm_source=rss</link>
      <guid isPermaLink="true">https://mock.test/posts/agent-benchmark</guid>
      <description><![CDATA[<p>Hello <b>world</b> &amp; friends.</p>]]></description>
      <pubDate>Thu, 10 Dec 2026 15:00:00 GMT</pubDate>
      <category>AI</category>
      <category>Agents</category>
      <dc:creator>Jane Doe</dc:creator>
    </item>
    <item>
      <title>Open-source inference engine hits new throughput record</title>
      <link>https://mock.test/posts/inference-engine/</link>
      <description>Plain text summary about inference.</description>
      <pubDate>Fri, 11 Dec 2026 02:00:19 +0000</pubDate>
      <content:encoded><![CDATA[<div>Long form body</div>]]></content:encoded>
    </item>
    <item>
      <title>Older multimodal safety note</title>
      <link>https://mock.test/posts/older</link>
      <description>Older entry.</description>
      <pubDate>Mon, 01 Dec 2026 08:00:00 GMT</pubDate>
    </item>
  </channel>
</rss>
"""

ATOM_SAMPLE = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Mock Atom Lab</title>
  <link rel="self" href="https://mock.test/atom.xml"/>
  <link rel="alternate" href="https://mock.test/"/>
  <entry>
    <title>GPU kernel fusion for LLM training</title>
    <link rel="self" href="https://mock.test/atom/self-link"/>
    <link rel="alternate" href="https://mock.test/atom/gpu-kernel"/>
    <id>tag:mock.test,2026:gpu-kernel</id>
    <published>2026-12-10T09:30:00Z</published>
    <updated>2026-12-10T10:00:00Z</updated>
    <summary type="html">&lt;p&gt;Faster &lt;em&gt;training&lt;/em&gt; loops.&lt;/p&gt;</summary>
    <author><name>Atom Author</name></author>
    <category term="GPU"/>
  </entry>
  <entry>
    <title>Entry without alternate link</title>
    <link href="https://mock.test/atom/second"/>
    <id>tag:mock.test,2026:second</id>
    <updated>2026-12-09T09:30:00+08:00</updated>
    <content>Second body</content>
  </entry>
</feed>
"""

MALFORMED_XML = b"<?xml version='1.0'?><rss><channel><item><title>broken"

HN_STORIES = {
    1: {
        "id": 1,
        "type": "story",
        "title": "Show HN: An open-source agent framework for LLM inference",
        "url": "https://mock.test/hn/agent-framework",
        "score": 512,
        "descendants": 203,
        "by": "alice",
        "time": 1796900000,
    },
    2: {
        "id": 2,
        "type": "story",
        "title": "The best sourdough recipe of the year",
        "url": "https://mock.test/hn/bread",
        "score": 900,
        "descendants": 120,
        "by": "bob",
        "time": 1796900100,
    },
    3: {
        "id": 3,
        "type": "story",
        "title": "Ask HN: How do you run CUDA kernels on new GPUs?",
        "score": 120,
        "descendants": 45,
        "by": "carol",
        "time": 1796900200,
    },
    4: {
        "id": 4,
        "type": "job",
        "title": "AI company is hiring engineers",
        "url": "https://mock.test/hn/job",
        "score": 10,
        "descendants": 0,
        "by": "dave",
        "time": 1796900300,
    },
}

TEST_SOURCES = [
    {
        "id": "mockrss",
        "name": "Mock RSS Blog",
        "kind": "feed",
        "category": "company",
        "url": "https://mock.test/rss.xml",
        "site": "https://mock.test/",
    },
    {
        "id": "mockatom",
        "name": "Mock Atom Lab",
        "kind": "feed",
        "category": "company",
        "url": "https://mock.test/atom.xml",
        "site": "https://mock.test/atom",
    },
    {
        "id": "hn",
        "name": "Hacker News",
        "kind": "hn",
        "category": "hn",
        "url": server.HN_TOP_URL,
        "site": "https://news.ycombinator.com/",
    },
    {
        "id": "mockcard",
        "name": "Mock Card",
        "kind": "card",
        "category": "company",
        "url": "",
        "site": "https://mock.test/card",
        "note": "官方直达卡片",
    },
]


class FakeFetcher:
    """可注入的抓取器：按 URL 返回预置数据或抛出异常，并记录调用。"""

    def __init__(self, routes=None, failures=None):
        self.routes = routes or {}
        self.failures = failures or set()
        self.calls = []

    def __call__(self, url, timeout=20):
        self.calls.append(url)
        for prefix in self.failures:
            if url.startswith(prefix):
                raise urllib.error.URLError(f"mock failure for {url}")
        if url in self.routes:
            value = self.routes[url]
            if isinstance(value, bytes):
                return value
            return json.dumps(value).encode("utf-8")
        raise AssertionError(f"unexpected url: {url}")


def default_routes():
    routes = {
        "https://mock.test/rss.xml": RSS2_SAMPLE.encode("utf-8"),
        "https://mock.test/atom.xml": ATOM_SAMPLE.encode("utf-8"),
        server.HN_TOP_URL: list(HN_STORIES.keys()),
    }
    for story_id, story in HN_STORIES.items():
        routes[server.HN_ITEM_URL.format(story_id)] = story
    return routes


class TempAggregatorMixin:
    def make_aggregator(self, fetcher=None, sources=None, **kwargs):
        self.tmpdir = tempfile.mkdtemp(prefix="ai-pulse-test-")
        self.addCleanup(shutil.rmtree, self.tmpdir, ignore_errors=True)
        db_path = os.path.join(self.tmpdir, "test.db")
        return server.Aggregator(
            db_path=db_path,
            sources=sources if sources is not None else [dict(source) for source in TEST_SOURCES],
            fetcher=fetcher or FakeFetcher(default_routes()),
            **kwargs,
        )


# ---------------------------------------------------------------------------
# 解析器
# ---------------------------------------------------------------------------


class FeedParserTests(unittest.TestCase):
    def setUp(self):
        self.source = TEST_SOURCES[0]

    def test_parse_rss2_fields(self):
        items = server.parse_feed(RSS2_SAMPLE.encode("utf-8"), self.source, FIXED_NOW)
        self.assertEqual(len(items), 3)
        first = items[0]
        self.assertEqual(first["title"], "Open-source inference engine hits new throughput record")
        self.assertEqual(first["link"], "https://mock.test/posts/inference-engine/")
        self.assertEqual(first["guid"], "https://mock.test/posts/inference-engine")
        self.assertEqual(first["source_id"], "mockrss")
        self.assertEqual(first["source_name"], "Mock RSS Blog")
        self.assertEqual(first["category"], "company")
        self.assertEqual(first["fetched_ts"], FIXED_NOW)
        self.assertEqual(first["published_ts"], server.parse_timestamp("Fri, 11 Dec 2026 02:00:19 +0000"))
        self.assertEqual(server.to_iso(first["published_ts"]), "2026-12-11T02:00:19Z")

    def test_parse_rss2_cdata_html_and_metadata(self):
        items = server.parse_feed(RSS2_SAMPLE.encode("utf-8"), self.source, FIXED_NOW)
        by_title = {item["title"]: item for item in items}
        entry = by_title["Agentic reasoning benchmark released"]
        self.assertEqual(entry["summary"], "Hello world & friends.")
        self.assertEqual(entry["author"], "Jane Doe")
        self.assertEqual(entry["tags"], "AI,Agents")
        # 跟踪参数被剥离后作为去重键
        self.assertEqual(entry["guid"], "https://mock.test/posts/agent-benchmark")

    def test_parse_rss2_sorted_and_limited(self):
        items = server.parse_feed(RSS2_SAMPLE.encode("utf-8"), self.source, FIXED_NOW, limit=2)
        self.assertEqual(len(items), 2)
        self.assertGreaterEqual(items[0]["published_ts"], items[1]["published_ts"])

    def test_parse_atom(self):
        atom_source = TEST_SOURCES[1]
        items = server.parse_feed(ATOM_SAMPLE.encode("utf-8"), atom_source, FIXED_NOW)
        self.assertEqual(len(items), 2)
        first = items[0]
        self.assertEqual(first["title"], "GPU kernel fusion for LLM training")
        self.assertEqual(first["link"], "https://mock.test/atom/gpu-kernel")
        self.assertEqual(first["summary"], "Faster training loops.")
        self.assertEqual(first["author"], "Atom Author")
        self.assertEqual(first["tags"], "GPU")
        self.assertEqual(first["published_ts"], server.parse_timestamp("2026-12-10T09:30:00Z"))

    def test_parse_atom_falls_back_to_any_link(self):
        items = server.parse_feed(ATOM_SAMPLE.encode("utf-8"), TEST_SOURCES[1], FIXED_NOW)
        links = {item["title"]: item["link"] for item in items}
        self.assertEqual(links["Entry without alternate link"], "https://mock.test/atom/second")

    def test_missing_pubdate_is_none_not_fabricated(self):
        xml = """<?xml version="1.0"?><rss version="2.0"><channel>
        <item><title>No date</title><link>https://mock.test/no-date</link></item>
        </channel></rss>"""
        items = server.parse_feed(xml.encode("utf-8"), self.source, FIXED_NOW)
        self.assertEqual(len(items), 1)
        self.assertIsNone(items[0]["published_ts"])

    def test_items_without_title_or_link_are_skipped(self):
        xml = """<?xml version="1.0"?><rss version="2.0"><channel>
        <item><title>No link</title></item>
        <item><link>https://mock.test/no-title</link></item>
        <item><title>Good</title><link>https://mock.test/good</link></item>
        </channel></rss>"""
        items = server.parse_feed(xml.encode("utf-8"), self.source, FIXED_NOW)
        self.assertEqual([item["title"] for item in items], ["Good"])

    def test_invalid_xml_raises(self):
        with self.assertRaises(Exception):
            server.parse_feed(MALFORMED_XML, self.source, FIXED_NOW)

    def test_parse_feed_accepts_str_input(self):
        items = server.parse_feed(RSS2_SAMPLE, self.source, FIXED_NOW)
        self.assertEqual(len(items), 3)

    def test_canonical_url_normalisation(self):
        self.assertEqual(
            server.canonical_url("https://Mock.test/posts/a/?utm_source=rss&fbclid=1#top"),
            "https://mock.test/posts/a",
        )
        self.assertEqual(server.canonical_url("https://mock.test/"), "https://mock.test/")
        self.assertEqual(server.canonical_url("not a url"), "not a url")
        self.assertEqual(server.canonical_url(""), "")

    def test_clean_text_strips_arxiv_boilerplate(self):
        raw = "arXiv:2612.15599v1 Announce Type: new \nAbstract: We study agents."
        self.assertEqual(server.clean_text(raw), "We study agents.")

    def test_clean_text_truncates_long_text(self):
        text = server.clean_text("word " * 400, limit=50)
        self.assertLessEqual(len(text), 54)
        self.assertTrue(text.endswith("..."))


class TimeNormalisationTests(unittest.TestCase):
    def test_rfc822_gmt(self):
        self.assertEqual(server.parse_timestamp("Thu, 10 Dec 2026 15:00:00 GMT"), 1796914800)

    def test_rfc822_offset(self):
        self.assertEqual(server.parse_timestamp("Fri, 11 Dec 2026 02:00:19 +0000"), 1796954419)

    def test_iso8601_zulu(self):
        self.assertEqual(server.parse_timestamp("2026-12-10T09:30:00Z"), 1796895000)

    def test_iso8601_offset(self):
        self.assertEqual(server.parse_timestamp("2026-12-09T09:30:00+08:00"), 1796779800)

    def test_iso8601_naive_assumed_utc(self):
        # 无时区信息时按 UTC 处理，与带 Z 的结果一致
        self.assertEqual(server.parse_timestamp("2026-12-10T09:30:00"), 1796895000)

    def test_date_only(self):
        self.assertEqual(server.parse_timestamp("2026-12-10"), 1796860800)

    def test_epoch_passthrough(self):
        self.assertEqual(server.parse_timestamp(1796900000), 1796900000)

    def test_invalid_returns_none(self):
        for value in ("", "   ", "not a date", None):
            self.assertIsNone(server.parse_timestamp(value))

    def test_to_iso(self):
        self.assertEqual(server.to_iso(1796895000), "2026-12-10T09:30:00Z")
        self.assertEqual(server.to_iso(None), "")


# ---------------------------------------------------------------------------
# Hacker News
# ---------------------------------------------------------------------------


class HackerNewsTests(TempAggregatorMixin, unittest.TestCase):
    def setUp(self):
        self.source = TEST_SOURCES[2]

    def test_ai_topic_filter(self):
        self.assertTrue(server.is_ai_topic("AI agents are everywhere"))
        self.assertTrue(server.is_ai_topic("Show HN: fine-tuning LLMs on a single GPU"))
        self.assertTrue(server.is_ai_topic("New CUDA kernel for inference"))
        self.assertTrue(server.is_ai_topic("Machine learning for protein folding"))
        self.assertFalse(server.is_ai_topic("Rain in Spain stays mainly in the plain"))
        self.assertFalse(server.is_ai_topic("The best sourdough recipe of the year"))
        self.assertFalse(server.is_ai_topic(""))

    def test_build_hn_items_filters_and_maps(self):
        items = server.build_hn_items(list(HN_STORIES.values()), self.source, FIXED_NOW)
        titles = [item["title"] for item in items]
        self.assertIn("Show HN: An open-source agent framework for LLM inference", titles)
        self.assertIn("Ask HN: How do you run CUDA kernels on new GPUs?", titles)
        self.assertNotIn("The best sourdough recipe of the year", titles)
        self.assertNotIn("AI company is hiring engineers", titles)  # type=job 被排除

        top = items[0]
        self.assertEqual(top["score"], 512)
        self.assertEqual(top["comments"], 203)
        self.assertEqual(top["author"], "alice")
        self.assertEqual(top["published_ts"], 1796900000)
        self.assertEqual(top["category"], "hn")
        self.assertEqual(top["source_name"], "Hacker News")

    def test_missing_url_falls_back_to_hn_item_page(self):
        items = server.build_hn_items([HN_STORIES[3]], self.source, FIXED_NOW)
        self.assertEqual(items[0]["link"], "https://news.ycombinator.com/item?id=3")

    def test_items_sorted_by_score(self):
        items = server.build_hn_items(list(HN_STORIES.values()), self.source, FIXED_NOW)
        scores = [item["score"] for item in items]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_matched_terms_are_real(self):
        terms = server.matched_ai_terms("Show HN: An open-source agent framework for LLM inference")
        self.assertTrue(terms)
        self.assertLessEqual(len(terms), 4)

    def test_aggregator_hn_fetch_tolerates_single_item_failure(self):
        routes = default_routes()
        fetcher = FakeFetcher(routes, failures={server.HN_ITEM_URL.format(2)})
        aggregator = self.make_aggregator(fetcher=fetcher)
        summary = aggregator.refresh(now=FIXED_NOW)
        hn_result = next(item for item in summary["sources"] if item["id"] == "hn")
        self.assertEqual(hn_result["status"], "ok")
        self.assertEqual(hn_result["count"], 2)


# ---------------------------------------------------------------------------
# 话题统计
# ---------------------------------------------------------------------------


class TopicTests(unittest.TestCase):
    def test_compute_topics_counts_canonical_topics(self):
        items = [
            {"title": "Agent framework for LLM inference"},
            {"title": "Multi-agent systems benchmark"},
            {"title": "Open-source weights released"},
            {"title": "Reasoning models improve safety"},
        ]
        result = server.compute_topics(items)
        names = {entry["name"]: entry["count"] for entry in result["topics"]}
        self.assertEqual(names["Agent"], 2)
        self.assertEqual(names["Open-Source"], 1)
        self.assertEqual(names["Reasoning"], 1)
        self.assertEqual(names["Safety"], 1)
        self.assertEqual(result["total"], 4)

    def test_topics_sorted_by_count(self):
        items = [{"title": "agent agent"} for _ in range(3)] + [{"title": "gpu kernel"}]
        result = server.compute_topics(items)
        counts = [entry["count"] for entry in result["topics"]]
        self.assertEqual(counts, sorted(counts, reverse=True))

    def test_matches_topic(self):
        self.assertTrue(server.matches_topic("New agentic workflow", "Agent"))
        self.assertFalse(server.matches_topic("New GPU kernel", "Agent"))
        self.assertTrue(server.matches_topic("open-source model release", "Open-Source"))
        self.assertFalse(server.matches_topic("unrelated headline", "NotATopic"))

    def test_tokenize_drops_stopwords_and_numbers(self):
        tokens = server.tokenize("The new model and the 2026 models are here")
        self.assertNotIn("the", tokens)
        self.assertNotIn("and", tokens)
        self.assertIn("model", tokens)

    def test_compute_topics_on_empty_input(self):
        result = server.compute_topics([])
        self.assertEqual(result["topics"], [])
        self.assertEqual(result["words"], [])
        self.assertEqual(result["total"], 0)


# ---------------------------------------------------------------------------
# 存储、去重与查询
# ---------------------------------------------------------------------------


class StoreTests(TempAggregatorMixin, unittest.TestCase):
    def setUp(self):
        self.aggregator = self.make_aggregator()
        self.aggregator.refresh(now=FIXED_NOW)

    def test_refresh_stores_items_and_source_health(self):
        total = self.aggregator.count_items()
        self.assertEqual(total, 3 + 2 + 2)

        sources = {source["id"]: source for source in self.aggregator.sources_status()}
        self.assertEqual(sources["mockrss"]["status"], "ok")
        self.assertEqual(sources["mockrss"]["last_count"], 3)
        self.assertEqual(sources["mockrss"]["total"], 3)
        self.assertEqual(sources["mockcard"]["status"], "card")
        self.assertEqual(sources["mockcard"]["note"], "官方直达卡片")
        self.assertEqual(sources["hn"]["status"], "ok")

    def test_second_refresh_deduplicates(self):
        before = self.aggregator.count_items()
        summary = self.aggregator.refresh(now=FIXED_NOW + 60)
        self.assertEqual(self.aggregator.count_items(), before)
        self.assertEqual(summary["inserted"], 0)
        self.assertEqual(summary["updated"], before)

    def test_dedupe_updates_score(self):
        routes = default_routes()
        routes[server.HN_ITEM_URL.format(1)] = dict(HN_STORIES[1], score=999)
        self.aggregator.fetcher = FakeFetcher(routes)
        self.aggregator.refresh(now=FIXED_NOW + 120)
        item = next(
            entry
            for entry in self.aggregator.query_items(category="hn", limit=10)
            if entry["title"].startswith("Show HN")
        )
        self.assertEqual(item["score"], 999)

    def test_query_filters(self):
        company = self.aggregator.query_items(category="company")
        self.assertTrue(company)
        self.assertTrue(all(item["category"] == "company" for item in company))

        by_source = self.aggregator.query_items(source_id="mockatom")
        self.assertEqual(len(by_source), 2)

        searched = self.aggregator.query_items(q="inference")
        self.assertEqual(len(searched), 2)

        hot = self.aggregator.query_items(sort="hot", limit=5)
        self.assertEqual(hot[0]["category"], "hn")

        topic = self.aggregator.query_items(topic="GPU")
        self.assertTrue(topic)
        self.assertTrue(all("GPU" in item["title"] or "gpu" in item["title"].lower() for item in topic))

    def test_query_returns_normalised_payload(self):
        item = self.aggregator.query_items(limit=1)[0]
        for key in ("guid", "title", "link", "summary", "published_iso", "fetched_iso", "source_name", "tags"):
            self.assertIn(key, item)
        self.assertIsInstance(item["tags"], list)
        self.assertRegex(item["published_iso"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_read_and_favorite_persist(self):
        item = self.aggregator.query_items(limit=1)[0]
        self.aggregator.set_state(item["guid"], read=True, favorite=True)

        stored = self.aggregator.query_items(limit=1)[0]
        self.assertTrue(stored["is_read"])
        self.assertTrue(stored["is_favorite"])

        self.assertEqual(len(self.aggregator.query_items(unread_only=True)), self.aggregator.count_items() - 1)
        self.assertEqual(len(self.aggregator.query_items(favorite_only=True)), 1)

        self.aggregator.set_state(item["guid"], favorite=False)
        self.assertEqual(len(self.aggregator.query_items(favorite_only=True)), 0)

    def test_topics_endpoint_data(self):
        topics = self.aggregator.topics(hours=0)
        names = [entry["name"] for entry in topics["topics"]]
        self.assertIn("Agent", names)
        self.assertTrue(topics["words"])
        self.assertEqual(topics["total"], self.aggregator.count_items())

    def test_status_payload(self):
        status = self.aggregator.status()
        self.assertFalse(status["offline"])
        self.assertEqual(status["total_items"], self.aggregator.count_items())
        self.assertEqual(status["source_count"], len(TEST_SOURCES))
        self.assertIn("company", status["categories"])


# ---------------------------------------------------------------------------
# 容错
# ---------------------------------------------------------------------------


class ResilienceTests(TempAggregatorMixin, unittest.TestCase):
    def test_single_source_failure_is_isolated(self):
        fetcher = FakeFetcher(default_routes(), failures={"https://mock.test/rss.xml"})
        aggregator = self.make_aggregator(fetcher=fetcher)
        summary = aggregator.refresh(now=FIXED_NOW)

        self.assertFalse(summary["offline"])
        self.assertEqual(summary["errors_count"], 1)
        failed = next(item for item in summary["sources"] if item["id"] == "mockrss")
        self.assertEqual(failed["status"], "error")
        self.assertIn("mock failure", failed["error"])

        ok = next(item for item in summary["sources"] if item["id"] == "mockatom")
        self.assertEqual(ok["status"], "ok")
        self.assertGreater(aggregator.count_items(), 0)

    def test_malformed_feed_recorded_as_error(self):
        routes = default_routes()
        routes["https://mock.test/rss.xml"] = MALFORMED_XML
        aggregator = self.make_aggregator(fetcher=FakeFetcher(routes))
        summary = aggregator.refresh(now=FIXED_NOW)
        failed = next(item for item in summary["sources"] if item["id"] == "mockrss")
        self.assertEqual(failed["status"], "error")
        self.assertIn("ParseError", failed["error"])
        self.assertEqual(summary["ok"], 2)

    def test_all_sources_failing_serves_cached_items(self):
        aggregator = self.make_aggregator()
        aggregator.refresh(now=FIXED_NOW)
        cached = aggregator.count_items()
        self.assertGreater(cached, 0)

        aggregator.fetcher = FakeFetcher({}, failures={"https://", "http://"})
        summary = aggregator.refresh(now=FIXED_NOW + 300)

        self.assertTrue(summary["offline"])
        self.assertEqual(summary["ok"], 0)
        self.assertEqual(aggregator.count_items(), cached)
        self.assertTrue(aggregator.status()["offline"])
        self.assertEqual(len(aggregator.query_items(limit=10)), min(cached, 10))

    def test_refresh_is_not_reentrant(self):
        aggregator = self.make_aggregator()
        aggregator._refresh_lock.acquire()
        try:
            result = aggregator.refresh(now=FIXED_NOW)
        finally:
            aggregator._refresh_lock.release()
        self.assertFalse(result["started"])
        self.assertTrue(result["refreshing"])

    def test_custom_sources_from_file_and_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "custom_sources.json"), "w", encoding="utf-8") as handle:
                json.dump([{"name": "Extra Feed", "url": "https://extra.test/feed.xml"}], handle)
            with mock.patch.dict(os.environ, {"AI_PULSE_EXTRA_FEEDS": "Env Feed|https://env.test/rss"}):
                custom = server.load_custom_sources(base_dir=tmp)

        names = [source["name"] for source in custom]
        self.assertIn("Extra Feed", names)
        self.assertIn("Env Feed", names)
        self.assertTrue(all(source["kind"] == "feed" for source in custom))

        merged = server.build_sources(custom)
        ids = [source["id"] for source in merged]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("extra-feed", ids)

    def test_build_sources_dedupes_ids(self):
        duplicate = [dict(TEST_SOURCES[0])]
        merged = server.build_sources(duplicate)
        self.assertEqual(sum(1 for source in merged if source["id"] == "mockrss"), 1)


# ---------------------------------------------------------------------------
# Markdown 简报
# ---------------------------------------------------------------------------


class BriefingTests(TempAggregatorMixin, unittest.TestCase):
    def test_briefing_contains_real_entries(self):
        aggregator = self.make_aggregator()
        aggregator.refresh(now=FIXED_NOW)
        markdown = aggregator.briefing_markdown(hours=0)

        self.assertIn("# AI Pulse 每日情报简报", markdown)
        self.assertIn("## 今日最火话题", markdown)
        self.assertIn("## 顶尖公司官宣", markdown)
        self.assertIn("## HN 最火热议", markdown)
        self.assertIn("Agentic reasoning benchmark released", markdown)
        self.assertIn("https://mock.test/posts/agent-benchmark?utm_source=rss", markdown)
        self.assertIn("512 points / 203 comments", markdown)
        self.assertIn("2026-12-10T15:00:00Z", markdown)

    def test_briefing_on_empty_database(self):
        aggregator = self.make_aggregator(fetcher=FakeFetcher({}, failures={"https://", "http://"}))
        aggregator.refresh(now=FIXED_NOW)
        markdown = aggregator.briefing_markdown(hours=0)
        self.assertIn("# AI Pulse 每日情报简报", markdown)
        self.assertIn("当前没有可展示的条目", markdown)


# ---------------------------------------------------------------------------
# 跨源共振雷达与 7 天脉冲
# ---------------------------------------------------------------------------

DAY = 86400


def make_item(title, category, published_ts=None, fetched_ts=FIXED_NOW, score=0, comments=0,
              source_name="Mock Source", link=None):
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return {
        "guid": link or f"https://mock.test/{slug}",
        "title": title,
        "link": link or f"https://mock.test/{slug}",
        "summary": "",
        "author": "",
        "tags": [],
        "published_ts": published_ts,
        "published_iso": server.to_iso(published_ts),
        "fetched_ts": fetched_ts,
        "score": score,
        "comments": comments,
        "source_id": "mock",
        "source_name": source_name,
        "category": category,
        "is_read": False,
        "is_favorite": False,
    }


class ResonanceTests(unittest.TestCase):
    def test_three_layers_are_declared(self):
        self.assertEqual([layer["key"] for layer in server.RESONANCE_LAYERS], ["company", "hn", "arxiv"])
        self.assertEqual(len(server.RESONANCE_LAYERS), 3)

    def test_core_topics_are_covered(self):
        for name in ("Agent", "Reasoning", "Inference", "Multimodal", "Open-Source",
                     "Coding", "Safety", "Systems/GPU"):
            self.assertIn(name, server.RESONANCE_TOPICS, name)

    def test_triple_resonance_requires_all_three_layers(self):
        items = [
            make_item("Agent framework ships", "company"),
            make_item("Show HN: agent runtime", "hn"),
            make_item("Agent evaluation paper", "arxiv"),
        ]
        result = server.compute_resonance(items, now=FIXED_NOW)
        self.assertEqual(len(result["topics"]), 1)
        entry = result["topics"][0]
        self.assertEqual(entry["topic"], "Agent")
        self.assertEqual(entry["level"], 3)
        self.assertEqual(entry["level_label"], "3/3 三层共振 · 高置信信号")
        self.assertEqual(entry["covered"], ["company", "hn", "arxiv"])
        self.assertEqual(entry["total"], 3)
        self.assertEqual(result["summary"]["triple"], 1)
        self.assertEqual(result["summary"]["double"], 0)
        self.assertEqual(result["summary"]["single"], 0)

    def test_double_resonance_boundary(self):
        items = [
            make_item("Multimodal vision model", "company"),
            make_item("Vision-language study", "arxiv"),
        ]
        result = server.compute_resonance(items, now=FIXED_NOW)
        entry = result["topics"][0]
        self.assertEqual(entry["topic"], "Multimodal")
        self.assertEqual(entry["level"], 2)
        self.assertEqual(entry["level_label"], "2/3 双层共振")
        self.assertEqual(entry["covered"], ["company", "arxiv"])
        self.assertEqual(result["summary"]["double"], 1)
        self.assertEqual(result["summary"]["triple"], 0)

    def test_single_layer_boundary(self):
        result = server.compute_resonance([make_item("CUDA kernel fusion", "company")], now=FIXED_NOW)
        entry = result["topics"][0]
        self.assertEqual(entry["topic"], "Systems/GPU")
        self.assertEqual(entry["level"], 1)
        self.assertEqual(entry["level_label"], "1/3 单源动态")
        self.assertEqual(entry["covered"], ["company"])
        self.assertEqual(result["summary"]["single"], 1)

    def test_layer_counts_and_representatives_are_real(self):
        items = [make_item(f"Agent toolkit {index}", "company") for index in range(5)]
        items.append(make_item("Agent on Hacker News", "hn", score=42))
        result = server.compute_resonance(items, now=FIXED_NOW, per_layer=2)
        entry = result["topics"][0]

        self.assertEqual(entry["layers"]["company"]["count"], 5)
        self.assertEqual(entry["layers"]["hn"]["count"], 1)
        self.assertEqual(entry["layers"]["arxiv"]["count"], 0)
        self.assertEqual(entry["total"], 6)

        representatives = entry["layers"]["company"]["items"]
        self.assertEqual(len(representatives), 2)
        known_links = {item["link"] for item in items}
        for representative in representatives:
            self.assertIn(representative["link"], known_links)
            self.assertTrue(representative["title"])
        self.assertEqual(entry["layers"]["arxiv"]["items"], [])

    def test_hn_representative_prefers_highest_score(self):
        items = [
            make_item("Agent note one", "hn", score=10, comments=2),
            make_item("Agent note two", "hn", score=512, comments=203),
            make_item("Agent note three", "hn", score=50, comments=9),
        ]
        result = server.compute_resonance(items, now=FIXED_NOW, per_layer=1)
        top = result["topics"][0]["layers"]["hn"]["items"][0]
        self.assertEqual(top["title"], "Agent note two")
        self.assertEqual(top["score"], 512)
        self.assertEqual(top["comments"], 203)

    def test_custom_category_does_not_create_a_layer(self):
        items = [make_item("Agent toolkit", "custom")]
        result = server.compute_resonance(items, now=FIXED_NOW)
        self.assertEqual(result["topics"], [])
        self.assertEqual([layer["count"] for layer in result["layers"]], [0, 0, 0])
        self.assertEqual(result["total_items"], 1)

    def test_uncovered_topics_are_omitted(self):
        result = server.compute_resonance([make_item("Agent framework", "hn")], now=FIXED_NOW)
        names = [entry["topic"] for entry in result["topics"]]
        self.assertEqual(names, ["Agent"])
        self.assertNotIn("Systems/GPU", names)

    def test_topics_sorted_by_level_then_total(self):
        items = [
            make_item("Agent one", "company"),
            make_item("Agent two", "hn"),
            make_item("Agent three", "arxiv"),
            make_item("Multimodal one", "company"),
            make_item("Multimodal two", "company"),
            make_item("Multimodal three", "company"),
            make_item("CUDA kernel", "company"),
        ]
        result = server.compute_resonance(items, now=FIXED_NOW)
        levels = [entry["level"] for entry in result["topics"]]
        self.assertEqual(levels, sorted(levels, reverse=True))
        self.assertEqual(result["topics"][0]["topic"], "Agent")
        self.assertEqual(result["topics"][0]["level"], 3)

    def test_resonance_detection_matches_topic_filter(self):
        titles = [
            "Agentic reasoning benchmark released",
            "Open-source inference engine hits new throughput record",
            "GPU kernel fusion for LLM training",
            "Multimodal safety policy for copilot coding",
            "Unrelated headline about bread",
        ]
        for title in titles:
            detected = set(server.resonance_topics(title))
            for topic in server.RESONANCE_TOPICS:
                self.assertEqual(
                    server.matches_topic(title, topic),
                    topic in detected,
                    f"{topic} / {title}",
                )

    def test_empty_input_is_safe(self):
        result = server.compute_resonance([], now=FIXED_NOW)
        self.assertEqual(result["topics"], [])
        self.assertEqual(result["total_items"], 0)
        self.assertEqual([layer["count"] for layer in result["layers"]], [0, 0, 0])
        self.assertEqual(result["summary"], {"triple": 0, "double": 0, "single": 0, "topics": 0, "items": 0})
        self.assertEqual(len(result["pulse"]["days"]), 7)
        self.assertEqual(result["pulse"]["total"], 0)
        self.assertEqual(result["pulse"]["peak_index"], -1)


class PulseTests(unittest.TestCase):
    def setUp(self):
        self.now = FIXED_NOW
        self.today = (self.now // DAY) * DAY

    def test_buckets_cover_last_seven_utc_days(self):
        pairs = [
            (self.today + 3600, self.now),
            (self.today - DAY, self.now),
            (self.today - 6 * DAY, self.now),
            (self.today - 7 * DAY, self.now),
        ]
        pulse = server.pulse_buckets(pairs, self.now)
        self.assertEqual([day["count"] for day in pulse["days"]], [1, 0, 0, 0, 0, 1, 1])
        self.assertEqual(pulse["total"], 3)
        self.assertEqual(pulse["outside_window"], 1)
        self.assertEqual(pulse["peak_index"], 0)
        self.assertEqual(pulse["peak_count"], 1)

        dates = [day["date"] for day in pulse["days"]]
        self.assertEqual(len(dates), 7)
        self.assertEqual(dates[6], server.to_iso(self.today)[:10])
        self.assertEqual(dates[0], server.to_iso(self.today - 6 * DAY)[:10])
        self.assertEqual(len(set(dates)), 7)

    def test_missing_published_falls_back_to_real_fetch_day(self):
        pairs = [
            (None, self.today + 7200),
            (None, self.today - 10 * DAY),
        ]
        pulse = server.pulse_buckets(pairs, self.now)
        self.assertEqual([day["count"] for day in pulse["days"]], [0, 0, 0, 0, 0, 0, 1])
        self.assertEqual(pulse["outside_window"], 1)
        self.assertEqual(pulse["days"][6]["date"], server.to_iso(self.today)[:10])

    def test_future_timestamps_are_not_bucketed(self):
        pulse = server.pulse_buckets([(self.today + DAY + 60, self.now)], self.now)
        self.assertEqual(pulse["total"], 0)
        self.assertEqual(pulse["outside_window"], 1)

    def test_trend_detection(self):
        def pairs_for(values):
            pairs = []
            for index, value in enumerate(values):
                for _ in range(value):
                    pairs.append((self.today - (6 - index) * DAY + 60, self.now))
            return pairs

        surging = server.pulse_buckets(pairs_for([0, 0, 0, 0, 0, 1, 3]), self.now)
        self.assertEqual(surging["trend"], "surging")

        cooling = server.pulse_buckets(pairs_for([5, 5, 5, 5, 5, 0, 0]), self.now)
        self.assertEqual(cooling["trend"], "cooling")

        steady = server.pulse_buckets(pairs_for([2, 2, 2, 2, 2, 2, 2]), self.now)
        self.assertEqual(steady["trend"], "steady")
        self.assertEqual(steady["total"], 14)

    def test_empty_pulse(self):
        pulse = server.pulse_buckets([], self.now)
        self.assertEqual(pulse["total"], 0)
        self.assertEqual(pulse["peak_index"], -1)
        self.assertEqual(pulse["peak_count"], 0)
        self.assertEqual(pulse["trend"], "steady")
        self.assertEqual(pulse["outside_window"], 0)
        self.assertEqual([day["count"] for day in pulse["days"]], [0] * 7)


ARXIV_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Mock arXiv</title>
    <link>https://arxiv.test/</link>
    <item>
      <title>Agentic reasoning benchmark for autonomous tool use</title>
      <link>https://arxiv.test/abs/2612.00001</link>
      <description>Abstract body.</description>
      <pubDate>Thu, 10 Dec 2026 12:00:00 GMT</pubDate>
    </item>
  </channel>
</rss>
"""

ARXIV_SOURCE = {
    "id": "mockarxiv",
    "name": "Mock arXiv",
    "kind": "feed",
    "category": "arxiv",
    "url": "https://mock.test/arxiv.xml",
    "site": "https://arxiv.test/",
}


class ResonanceAggregatorTests(TempAggregatorMixin, unittest.TestCase):
    def test_resonance_is_computed_from_stored_items(self):
        routes = default_routes()
        routes[ARXIV_SOURCE["url"]] = ARXIV_SAMPLE.encode("utf-8")
        sources = [dict(source) for source in TEST_SOURCES] + [dict(ARXIV_SOURCE)]
        aggregator = self.make_aggregator(fetcher=FakeFetcher(routes), sources=sources)
        aggregator.refresh(now=FIXED_NOW)

        result = aggregator.resonance(hours=0, now=FIXED_NOW)
        by_topic = {entry["topic"]: entry for entry in result["topics"]}

        self.assertEqual(by_topic["Agent"]["level"], 3)
        self.assertEqual(by_topic["Agent"]["level_label"], "3/3 三层共振 · 高置信信号")
        self.assertEqual(by_topic["Agent"]["covered"], ["company", "hn", "arxiv"])
        self.assertEqual(result["summary"]["triple"], 1)

        stored_links = {item["link"] for item in aggregator.query_items(limit=400)}
        for entry in result["topics"]:
            self.assertIn(entry["level"], (1, 2, 3))
            self.assertEqual(entry["level"], len(entry["covered"]))
            self.assertEqual(entry["level_label"], server.RESONANCE_LEVEL_LABELS[entry["level"]])
            self.assertEqual(len(entry["pulse"]["days"]), 7)
            for layer in entry["layers"].values():
                self.assertGreaterEqual(layer["count"], len(layer["items"]))
                for representative in layer["items"]:
                    self.assertIn(representative["link"], stored_links)

    def test_matrix_counts_match_topic_filter(self):
        aggregator = self.make_aggregator()
        aggregator.refresh(now=FIXED_NOW)
        result = aggregator.resonance(hours=0, now=FIXED_NOW)
        self.assertTrue(result["topics"])
        for entry in result["topics"]:
            filtered = aggregator.query_items(topic=entry["topic"], limit=600)
            self.assertEqual(len(filtered), entry["total"], entry["topic"])

    def test_resonance_on_empty_database(self):
        aggregator = self.make_aggregator(fetcher=FakeFetcher({}, failures={"https://", "http://"}))
        aggregator.refresh(now=FIXED_NOW)
        result = aggregator.resonance(hours=0, now=FIXED_NOW)

        self.assertEqual(aggregator.count_items(), 0)
        self.assertEqual(result["topics"], [])
        self.assertEqual(result["total_items"], 0)
        self.assertEqual(result["summary"]["topics"], 0)
        self.assertEqual(len(result["pulse"]["days"]), 7)

    def test_topic_filter_scans_full_store(self):
        """话题过滤必须扫描全库，否则点击共振话题后的条数会少于矩阵计数。"""
        aggregator = self.make_aggregator()
        aggregator.refresh(now=FIXED_NOW)

        def stored(title, published_ts):
            return {
                "guid": f"https://mock.test/{title}",
                "title": title,
                "link": f"https://mock.test/{title}",
                "summary": "",
                "author": "",
                "tags": "",
                "published_ts": published_ts,
                "fetched_ts": FIXED_NOW,
                "score": 0,
                "comments": 0,
                "source_id": "mockrss",
                "source_name": "Mock RSS Blog",
                "category": "company",
            }

        filler = [stored(f"Filler headline {index}", FIXED_NOW - index) for index in range(150)]
        older_agents = [stored(f"Agent toolkit {index}", FIXED_NOW - 500 - index) for index in range(5)]
        aggregator._store_items(filler + older_agents)

        titles = {item["title"] for item in aggregator.query_items(topic="Agent", limit=120)}
        for index in range(5):
            self.assertIn(f"Agent toolkit {index}", titles)


# ---------------------------------------------------------------------------
# TLS 上下文与瞬时故障重试
# ---------------------------------------------------------------------------


class _StubResponse:
    """最小化的 urlopen 返回值替身：支持 with 协议、read() 与 headers。"""

    def __init__(self, payload: bytes = b"", encoding: str = ""):
        self._payload = payload
        self.headers = {"Content-Encoding": encoding}

    def read(self) -> bytes:
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class TlsAndRetryTests(unittest.TestCase):
    URL = "https://mock.test/feed.xml"

    def test_ssl_context_ignores_unexpected_eof_but_keeps_verification(self):
        flag = getattr(ssl, "OP_IGNORE_UNEXPECTED_EOF", 0)
        if not flag:
            self.skipTest("当前 Python/OpenSSL 未提供 OP_IGNORE_UNEXPECTED_EOF")
        context = server.build_ssl_context()
        self.assertTrue(context.options & flag)
        # 证书校验必须保持严格，绝不能因为容忍 EOF 而放松
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertIs(server.SSL_CONTEXT, server.SSL_CONTEXT)

    def test_fetch_passes_module_ssl_context_to_urlopen(self):
        stub = _StubResponse(b"<rss/>")
        with mock.patch.object(server.urllib.request, "urlopen", return_value=stub) as opener:
            payload = server.http_fetch(self.URL, timeout=1.0, retries=0)
        self.assertEqual(payload, b"<rss/>")
        self.assertIs(opener.call_args.kwargs["context"], server.SSL_CONTEXT)

    def test_transient_timeout_is_retried_then_succeeds(self):
        error = urllib.error.URLError(socket.timeout("timed out"))
        stub = _StubResponse(b"<rss/>")
        with mock.patch.object(server.urllib.request, "urlopen", side_effect=[error, stub]) as opener:
            with mock.patch.object(server.time, "sleep") as sleeper:
                payload = server.http_fetch(self.URL, timeout=1.0, retries=2)
        self.assertEqual(payload, b"<rss/>")
        self.assertEqual(opener.call_count, 2)
        sleeper.assert_called_once()

    def test_unexpected_eof_is_treated_as_transient(self):
        error = urllib.error.URLError(
            ssl.SSLError("[SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol")
        )
        stub = _StubResponse(b"<rss/>")
        with mock.patch.object(server.urllib.request, "urlopen", side_effect=[error, stub]) as opener:
            with mock.patch.object(server.time, "sleep"):
                self.assertEqual(server.http_fetch(self.URL, timeout=1.0, retries=2), b"<rss/>")
        self.assertEqual(opener.call_count, 2)

    def test_incomplete_read_is_retried(self):
        error = http.client.IncompleteRead(b"partial")
        stub = _StubResponse(b"<rss/>")
        with mock.patch.object(server.urllib.request, "urlopen", side_effect=[error, stub]) as opener:
            with mock.patch.object(server.time, "sleep"):
                self.assertEqual(server.http_fetch(self.URL, timeout=1.0, retries=2), b"<rss/>")
        self.assertEqual(opener.call_count, 2)

    def test_server_error_is_retried(self):
        error = urllib.error.HTTPError(self.URL, 503, "Service Unavailable", {}, None)
        self.addCleanup(error.close)
        stub = _StubResponse(b"ok")
        with mock.patch.object(server.urllib.request, "urlopen", side_effect=[error, stub]) as opener:
            with mock.patch.object(server.time, "sleep"):
                self.assertEqual(server.http_fetch(self.URL, timeout=1.0, retries=2), b"ok")
        self.assertEqual(opener.call_count, 2)

    def test_client_error_is_not_retried(self):
        error = urllib.error.HTTPError(self.URL, 404, "Not Found", {}, None)
        self.addCleanup(error.close)
        with mock.patch.object(server.urllib.request, "urlopen", side_effect=error) as opener:
            with mock.patch.object(server.time, "sleep") as sleeper:
                with self.assertRaises(urllib.error.HTTPError):
                    server.http_fetch(self.URL, timeout=1.0, retries=2)
        self.assertEqual(opener.call_count, 1)
        sleeper.assert_not_called()

    def test_certificate_failure_is_not_retried(self):
        error = urllib.error.URLError(ssl.SSLCertVerificationError("certificate verify failed"))
        with mock.patch.object(server.urllib.request, "urlopen", side_effect=error) as opener:
            with mock.patch.object(server.time, "sleep") as sleeper:
                with self.assertRaises(urllib.error.URLError):
                    server.http_fetch(self.URL, timeout=1.0, retries=2)
        self.assertEqual(opener.call_count, 1)
        sleeper.assert_not_called()

    def test_retries_are_bounded(self):
        error = urllib.error.URLError(socket.timeout("timed out"))
        with mock.patch.object(server.urllib.request, "urlopen", side_effect=error) as opener:
            with mock.patch.object(server.time, "sleep"):
                with self.assertRaises(urllib.error.URLError):
                    server.http_fetch(self.URL, timeout=1.0, retries=2)
        self.assertEqual(opener.call_count, 3)

    def test_transient_classification(self):
        server_error = urllib.error.HTTPError(self.URL, 500, "x", {}, None)
        client_error = urllib.error.HTTPError(self.URL, 404, "x", {}, None)
        self.addCleanup(server_error.close)
        self.addCleanup(client_error.close)
        self.assertTrue(server.is_transient_error(socket.timeout("x")))
        self.assertTrue(server.is_transient_error(ssl.SSLError("EOF")))
        self.assertTrue(server.is_transient_error(http.client.IncompleteRead(b"x")))
        self.assertTrue(server.is_transient_error(server_error))
        self.assertFalse(server.is_transient_error(client_error))
        self.assertFalse(server.is_transient_error(ssl.SSLCertVerificationError("x")))
        self.assertFalse(server.is_transient_error(ValueError("x")))


class BuiltinSourceTests(unittest.TestCase):
    def test_high_value_public_feeds_are_registered(self):
        by_url = {source["url"]: source for source in server.BUILTIN_SOURCES}
        for url in (
            "https://rss.arxiv.org/rss/cs.LG",
            "https://simonwillison.net/atom/everything/",
            "https://news.mit.edu/topic/mitartificial-intelligence2-rss.xml",
            "https://aws.amazon.com/blogs/machine-learning/feed/",
        ):
            self.assertIn(url, by_url, url)
        self.assertEqual(by_url["https://rss.arxiv.org/rss/cs.LG"]["category"], "arxiv")
        self.assertEqual(by_url["https://aws.amazon.com/blogs/machine-learning/feed/"]["category"], "company")
        self.assertIn("blog", server.CATEGORY_LABELS)

    def test_every_builtin_source_is_a_real_public_endpoint(self):
        ids = [source["id"] for source in server.BUILTIN_SOURCES]
        self.assertEqual(len(ids), len(set(ids)))
        for source in server.BUILTIN_SOURCES:
            self.assertTrue(source["name"])
            self.assertIn(source["kind"], ("feed", "hn", "card"))
            if source["kind"] != "card":
                self.assertRegex(source["url"], r"^https://")


# ---------------------------------------------------------------------------
# 刷新汇总：全部成功 / 部分成功 / 全部失败
# ---------------------------------------------------------------------------


class RefreshOutcomeTests(TempAggregatorMixin, unittest.TestCase):
    def test_all_sources_ok(self):
        aggregator = self.make_aggregator()
        summary = aggregator.refresh(now=FIXED_NOW)
        self.assertEqual(summary["outcome"], "ok")
        self.assertEqual(summary["failed_sources"], [])
        self.assertEqual(summary["ok"], 3)
        self.assertEqual(summary["attempted"], 3)
        self.assertEqual(summary["scope"], "all")
        self.assertFalse(summary["offline"])

    def test_partial_success_is_reported_not_treated_as_failure(self):
        fetcher = FakeFetcher(default_routes(), failures={"https://mock.test/rss.xml"})
        aggregator = self.make_aggregator(fetcher=fetcher)
        summary = aggregator.refresh(now=FIXED_NOW)

        self.assertEqual(summary["outcome"], "partial")
        self.assertEqual(summary["failed_sources"], ["Mock RSS Blog"])
        self.assertEqual(summary["ok"], 2)
        self.assertEqual(summary["errors_count"], 1)
        self.assertEqual(summary["attempted"], 3)
        self.assertFalse(summary["offline"])

    def test_total_failure_switches_to_offline_mode(self):
        aggregator = self.make_aggregator(fetcher=FakeFetcher({}, failures={"https://", "http://"}))
        summary = aggregator.refresh(now=FIXED_NOW)
        self.assertEqual(summary["outcome"], "failed")
        self.assertEqual(summary["attempted"], 3)
        self.assertEqual(len(summary["failed_sources"]), 3)
        self.assertTrue(summary["offline"])

    def test_status_exposes_summary_and_auto_refresh_fields(self):
        aggregator = self.make_aggregator()
        aggregator.refresh(now=FIXED_NOW)
        status = aggregator.status()

        summary = status["last_refresh_summary"]
        self.assertEqual(summary["ok"], 3)
        self.assertEqual(summary["errors_count"], 0)
        self.assertEqual(summary["attempted"], 3)
        self.assertEqual(summary["inserted"], 7)
        self.assertEqual(summary["outcome"], "ok")
        self.assertEqual(summary["failed_sources"], [])

        self.assertEqual(status["auto_refresh_minutes"], 0)
        self.assertIsNone(status["next_auto_refresh_ts"])
        self.assertEqual(status["next_auto_refresh_iso"], "")


class SingleSourceRefreshTests(TempAggregatorMixin, unittest.TestCase):
    def test_only_the_targeted_source_is_fetched(self):
        fetcher = FakeFetcher(default_routes())
        aggregator = self.make_aggregator(fetcher=fetcher)
        summary = aggregator.refresh_source("mockrss", now=FIXED_NOW)

        self.assertEqual(summary["scope"], "single")
        self.assertEqual(summary["source_id"], "mockrss")
        self.assertEqual(summary["ok"], 1)
        self.assertEqual(summary["attempted"], 1)
        self.assertEqual(summary["outcome"], "ok")
        self.assertEqual(len(summary["sources"]), 1)
        self.assertEqual(fetcher.calls, ["https://mock.test/rss.xml"])
        self.assertEqual(aggregator.count_items(), 3)

    def test_single_failure_does_not_overwrite_last_full_refresh(self):
        aggregator = self.make_aggregator()
        aggregator.refresh(now=FIXED_NOW)
        full = aggregator.last_refresh

        aggregator.fetcher = FakeFetcher(default_routes(), failures={"https://mock.test/rss.xml"})
        summary = aggregator.refresh_source("mockrss", now=FIXED_NOW + 60)

        self.assertEqual(summary["outcome"], "failed")
        self.assertEqual(summary["failed_sources"], ["Mock RSS Blog"])
        self.assertIs(aggregator.last_refresh, full)

        sources = {source["id"]: source for source in aggregator.sources_status()}
        self.assertEqual(sources["mockrss"]["status"], "error")
        self.assertEqual(sources["mockatom"]["status"], "ok")

    def test_unknown_source_raises(self):
        aggregator = self.make_aggregator()
        with self.assertRaises(KeyError):
            aggregator.refresh_source("nope", now=FIXED_NOW)

    def test_card_source_is_recorded_without_fetching(self):
        fetcher = FakeFetcher(default_routes())
        aggregator = self.make_aggregator(fetcher=fetcher)
        summary = aggregator.refresh_source("mockcard", now=FIXED_NOW)
        self.assertEqual(summary["sources"][0]["status"], "card")
        self.assertEqual(summary["attempted"], 0)
        self.assertEqual(fetcher.calls, [])


class AutoRefreshTests(TempAggregatorMixin, unittest.TestCase):
    def test_zero_minutes_keeps_auto_refresh_disabled(self):
        aggregator = self.make_aggregator()
        refresher = server.AutoRefresher(aggregator, minutes=0)
        refresher.start()
        self.assertEqual(aggregator.auto_refresh_minutes, 0)
        self.assertIsNone(aggregator.next_auto_refresh_ts)

    def test_start_publishes_next_refresh_timestamp(self):
        aggregator = self.make_aggregator()
        refresher = server.AutoRefresher(aggregator, minutes=5)
        self.addCleanup(refresher.stop)
        refresher.start()

        self.assertEqual(aggregator.auto_refresh_minutes, 5)
        self.assertIsNotNone(aggregator.next_auto_refresh_ts)
        status = aggregator.status()
        self.assertEqual(status["auto_refresh_minutes"], 5)
        self.assertGreater(status["next_auto_refresh_ts"], int(time.time()))
        self.assertRegex(status["next_auto_refresh_iso"], r"^\d{4}-\d{2}-\d{2}T")

        refresher.stop()
        self.assertFalse(refresher._thread.is_alive())

    def test_tick_syncs_and_reschedules(self):
        aggregator = self.make_aggregator()
        refresher = server.AutoRefresher(aggregator, minutes=1)
        outcomes = [False, True]
        refresher._stop.wait = lambda timeout: outcomes.pop(0) if outcomes else True

        refresher._run()

        self.assertGreater(aggregator.count_items(), 0)
        self.assertIsNotNone(aggregator.next_auto_refresh_ts)
        self.assertGreater(aggregator.next_auto_refresh_ts, int(time.time()))

    def test_server_wires_scheduler_lifecycle(self):
        aggregator = self.make_aggregator()
        httpd = server.create_server("127.0.0.1", 0, aggregator=aggregator, refresh_minutes=7)
        try:
            httpd.start_scheduler()
            self.assertEqual(aggregator.auto_refresh_minutes, 7)
            self.assertIsNotNone(aggregator.next_auto_refresh_ts)
        finally:
            httpd.server_close()


# ---------------------------------------------------------------------------
# 时间范围过滤
# ---------------------------------------------------------------------------


class TimeRangeFilterTests(TempAggregatorMixin, unittest.TestCase):
    def setUp(self):
        self.aggregator = self.make_aggregator()
        self.aggregator.refresh(now=FIXED_NOW)

    def test_24h_window(self):
        items = self.aggregator.query_items(since_ts=FIXED_NOW - 86400, limit=200)
        self.assertEqual(len(items), 5)
        for item in items:
            self.assertGreaterEqual(item["published_ts"] or item["fetched_ts"], FIXED_NOW - 86400)

    def test_7d_window_is_wider_than_24h(self):
        day = self.aggregator.query_items(since_ts=FIXED_NOW - 86400, limit=200)
        week = self.aggregator.query_items(since_ts=FIXED_NOW - 7 * 86400, limit=200)
        self.assertEqual(len(week), 6)
        self.assertGreater(len(week), len(day))

    def test_future_cutoff_returns_nothing(self):
        self.assertEqual(self.aggregator.query_items(since_ts=FIXED_NOW + 10 ** 6), [])

    def test_window_composes_with_other_filters(self):
        items = self.aggregator.query_items(since_ts=FIXED_NOW - 86400, category="hn", limit=200)
        self.assertEqual(len(items), 2)
        self.assertTrue(all(item["category"] == "hn" for item in items))


# ---------------------------------------------------------------------------
# 自定义信源（聚合层）
# ---------------------------------------------------------------------------


class CustomSourceTests(TempAggregatorMixin, unittest.TestCase):
    def test_add_custom_source_is_listed_and_flagged(self):
        aggregator = self.make_aggregator()
        source = aggregator.add_custom_source("Extra Feed", "https://extra.test/feed.xml")

        self.assertEqual(source["id"], "extra-feed")
        self.assertTrue(source["is_custom"])
        self.assertIn(source["id"], [entry["id"] for entry in aggregator.sources])

        listed = {entry["id"]: entry for entry in aggregator.sources_status()}
        self.assertTrue(listed["extra-feed"]["is_custom"])
        self.assertEqual(listed["extra-feed"]["status"], "pending")
        self.assertFalse(listed["mockrss"]["is_custom"])

    def test_custom_source_survives_restart(self):
        aggregator = self.make_aggregator()
        aggregator.add_custom_source("Extra Feed", "https://extra.test/feed.xml")

        restarted = server.Aggregator(
            db_path=aggregator.db_path, sources=None, fetcher=FakeFetcher(default_routes())
        )
        self.assertIn("extra-feed", [entry["id"] for entry in restarted.sources])

    def test_invalid_input_is_rejected(self):
        aggregator = self.make_aggregator()
        for name, url in (
            ("", "https://extra.test/feed.xml"),
            ("Bad", ""),
            ("Bad", "ftp://extra.test/feed.xml"),
            ("Bad", "not-a-url"),
            ("Bad", "javascript:alert(1)"),
        ):
            with self.assertRaises(ValueError, msg=f"{name!r} / {url!r}"):
                aggregator.add_custom_source(name, url)

    def test_duplicate_names_get_unique_ids(self):
        aggregator = self.make_aggregator()
        first = aggregator.add_custom_source("Extra Feed", "https://a.test/feed.xml")
        second = aggregator.add_custom_source("Extra Feed", "https://b.test/feed.xml")
        self.assertEqual(first["id"], "extra-feed")
        self.assertEqual(second["id"], "extra-feed-2")

    def test_builtin_sources_cannot_be_removed(self):
        aggregator = self.make_aggregator()
        with self.assertRaises(PermissionError):
            aggregator.remove_custom_source("mockrss")
        with self.assertRaises(KeyError):
            aggregator.remove_custom_source("nope")

    def test_removing_custom_source_drops_its_items(self):
        routes = default_routes()
        routes["https://extra.test/feed.xml"] = RSS2_SAMPLE.encode("utf-8")
        aggregator = self.make_aggregator(fetcher=FakeFetcher(routes))
        aggregator.add_custom_source("Extra Feed", "https://extra.test/feed.xml")

        summary = aggregator.refresh_source("extra-feed", now=FIXED_NOW)
        self.assertEqual(summary["ok"], 1)
        self.assertEqual(aggregator.count_items(), 3)

        aggregator.remove_custom_source("extra-feed")
        self.assertEqual(aggregator.count_items(), 0)
        self.assertNotIn("extra-feed", [entry["id"] for entry in aggregator.sources])

    def test_duplicate_url_keeps_first_source_attribution(self):
        """同一条 URL 被多个信源收录时，归属必须保持首次入库的信源。"""
        routes = default_routes()
        routes["https://mirror.test/rss.xml"] = RSS2_SAMPLE.encode("utf-8")
        aggregator = self.make_aggregator(fetcher=FakeFetcher(routes))
        aggregator.refresh(now=FIXED_NOW)
        before = aggregator.count_items()

        aggregator.add_custom_source("Mirror Feed", "https://mirror.test/rss.xml")
        summary = aggregator.refresh_source("mirror-feed", now=FIXED_NOW + 60)
        self.assertEqual(summary["updated"], 3)
        self.assertEqual(summary["inserted"], 0)
        self.assertEqual(aggregator.count_items(), before)

        mirrored = aggregator.query_items(source_id="mockrss", limit=200)
        self.assertEqual(len(mirrored), 3)
        self.assertTrue(all(item["source_name"] == "Mock RSS Blog" for item in mirrored))
        self.assertTrue(all(item["category"] == "company" for item in mirrored))
        self.assertNotIn("custom", aggregator.category_counts())

        aggregator.remove_custom_source("mirror-feed")
        self.assertEqual(aggregator.count_items(), before)


# ---------------------------------------------------------------------------
# HTTP API 与静态前端契约
# ---------------------------------------------------------------------------


class HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="ai-pulse-http-")
        cls.aggregator = server.Aggregator(
            db_path=os.path.join(cls.tmpdir, "http.db"),
            sources=[dict(source) for source in TEST_SOURCES],
            fetcher=FakeFetcher(default_routes()),
        )
        cls.aggregator.refresh(now=FIXED_NOW)
        cls.httpd = server.create_server("127.0.0.1", 0, aggregator=cls.aggregator)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=10) as response:
            return response.status, response.headers, response.read()

    def get_json(self, path):
        status, headers, payload = self.get(path)
        self.assertEqual(status, 200)
        self.assertIn("application/json", headers.get("Content-Type", ""))
        return json.loads(payload.decode("utf-8"))

    def test_api_items(self):
        data = self.get_json("/api/items?limit=50")
        self.assertGreater(data["count"], 0)
        self.assertEqual(len(data["items"]), data["count"])
        self.assertFalse(data["offline"])
        self.assertIn("published_iso", data["items"][0])

    def test_api_items_filters(self):
        data = self.get_json("/api/items?category=hn")
        self.assertTrue(data["items"])
        self.assertTrue(all(item["category"] == "hn" for item in data["items"]))

        searched = self.get_json("/api/items?q=benchmark")
        self.assertEqual(searched["count"], 1)

    def test_api_topics_sources_status(self):
        topics = self.get_json("/api/topics?hours=0")
        self.assertIn("topics", topics)
        self.assertIn("words", topics)

        sources = self.get_json("/api/sources")["sources"]
        self.assertEqual(len(sources), len(TEST_SOURCES))
        self.assertTrue(any(source["status"] == "ok" for source in sources))

        status = self.get_json("/api/status")
        self.assertIn("total_items", status)
        self.assertFalse(status["offline"])

    def test_api_resonance(self):
        data = self.get_json("/api/resonance?hours=0")
        self.assertEqual([layer["key"] for layer in data["layers"]], ["company", "hn", "arxiv"])
        self.assertTrue(data["topics"])
        self.assertIn("generated_iso", data)
        self.assertEqual(len(data["pulse"]["days"]), 7)

        for entry in data["topics"]:
            self.assertIn(entry["level"], (1, 2, 3))
            self.assertEqual(entry["level"], len(entry["covered"]))
            self.assertEqual(entry["level_label"], server.RESONANCE_LEVEL_LABELS[entry["level"]])
            self.assertEqual(len(entry["pulse"]["days"]), 7)
            self.assertEqual(
                entry["total"],
                sum(layer["count"] for layer in entry["layers"].values()),
            )

        summary = data["summary"]
        self.assertEqual(
            summary["triple"] + summary["double"] + summary["single"],
            len(data["topics"]),
        )

    def test_api_resonance_respects_per_layer(self):
        data = self.get_json("/api/resonance?hours=0&per_layer=1")
        for entry in data["topics"]:
            for layer in entry["layers"].values():
                self.assertLessEqual(len(layer["items"]), 1)

    def test_api_briefing_json_and_markdown(self):
        data = self.get_json("/api/briefing")
        self.assertIn("# AI Pulse 每日情报简报", data["markdown"])

        status, headers, payload = self.get("/api/briefing.md")
        self.assertEqual(status, 200)
        self.assertIn("text/markdown", headers.get("Content-Type", ""))
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        self.assertIn("AI Pulse", payload.decode("utf-8"))

    def test_api_state_roundtrip(self):
        items = self.get_json("/api/items?limit=1")["items"]
        guid = items[0]["guid"]
        request = urllib.request.Request(
            self.base + "/api/state",
            data=json.dumps({"guid": guid, "read": True, "favorite": True}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            self.assertEqual(response.status, 200)
            result = json.loads(response.read().decode("utf-8"))
        self.assertTrue(result["read"])
        self.assertTrue(result["favorite"])

        favourites = self.get_json("/api/items?favorite=1")
        self.assertTrue(any(item["guid"] == guid for item in favourites["items"]))

    def test_api_state_requires_guid(self):
        request = urllib.request.Request(
            self.base + "/api/state",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=10)
        try:
            self.assertEqual(ctx.exception.code, 400)
        finally:
            ctx.exception.close()

    def test_api_refresh_triggers_background_refresh(self):
        request = urllib.request.Request(self.base + "/api/refresh", data=b"{}", method="POST")
        with urllib.request.urlopen(request, timeout=10) as response:
            self.assertEqual(response.status, 202)
            payload = json.loads(response.read().decode("utf-8"))
        self.assertTrue(payload["started"])

        deadline = time.time() + 15
        while time.time() < deadline:
            if not self.get_json("/api/status")["refreshing"]:
                break
            time.sleep(0.2)
        self.assertFalse(self.get_json("/api/status")["refreshing"])

    def test_static_frontend_served(self):
        status, headers, payload = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertIn("AI PULSE", payload.decode("utf-8"))

        for path, expected in (("/styles.css", "text/css"), ("/app.js", "javascript"), ("/favicon.svg", "image/svg+xml")):
            status, headers, payload = self.get(path)
            self.assertEqual(status, 200, path)
            self.assertIn(expected, headers.get("Content-Type", ""), path)
            self.assertTrue(payload)

    def test_unknown_api_and_file_return_404(self):
        for path in ("/api/nope", "/nope.txt"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self.get(path)
            try:
                self.assertEqual(ctx.exception.code, 404, path)
            finally:
                ctx.exception.close()

    def test_path_traversal_is_blocked(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            for path in ("/../server.py", "/%2e%2e/server.py", "/..%2fserver.py"):
                connection.request("GET", path)
                response = connection.getresponse()
                body = response.read()
                self.assertIn(response.status, (403, 404), path)
                self.assertNotIn(b"import argparse", body)
                connection.close()
                connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        finally:
            connection.close()

    def test_head_request_has_no_body(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            connection.request("HEAD", "/api/status")
            response = connection.getresponse()
            body = response.read()
            self.assertEqual(response.status, 200)
            self.assertEqual(body, b"")
        finally:
            connection.close()

    def test_items_since_hours_filter(self):
        everything = self.get_json("/api/items?limit=200")
        self.assertEqual(everything["since_hours"], 0)

        recent = self.get_json("/api/items?limit=200&since_hours=24")
        self.assertEqual(recent["since_hours"], 24)
        self.assertLessEqual(recent["count"], everything["count"])
        cutoff = time.time() - 24 * 3600 - 10
        for item in recent["items"]:
            self.assertGreaterEqual(item["published_ts"] or item["fetched_ts"], cutoff)

        week = self.get_json("/api/items?limit=200&since_hours=168")
        self.assertEqual(week["since_hours"], 168)
        self.assertGreaterEqual(week["count"], recent["count"])

    def test_status_reports_auto_refresh_and_summary(self):
        status = self.get_json("/api/status")
        self.assertIn("next_auto_refresh_ts", status)
        self.assertIn("auto_refresh_minutes", status)
        self.assertIn("last_refresh_summary", status)
        self.assertEqual(status["auto_refresh_minutes"], 0)
        summary = status["last_refresh_summary"]
        for key in ("ok", "errors_count", "inserted", "outcome", "failed_sources"):
            self.assertIn(key, summary)


class CustomSourceHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="ai-pulse-custom-")
        cls.aggregator = server.Aggregator(
            db_path=os.path.join(cls.tmpdir, "custom.db"),
            sources=[dict(source) for source in TEST_SOURCES],
            fetcher=FakeFetcher(default_routes()),
        )
        cls.httpd = server.create_server("127.0.0.1", 0, aggregator=cls.aggregator)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def get_json(self, path):
        with urllib.request.urlopen(self.base + path, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))

    def call(self, method, path, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(
            self.base + path,
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read().decode("utf-8"))
            finally:
                exc.close()

    def sources_by_id(self):
        return {source["id"]: source for source in self.get_json("/api/sources")["sources"]}

    def test_add_list_and_delete_custom_source(self):
        status, payload = self.call(
            "POST", "/api/sources", {"name": "Extra Feed", "url": "https://extra.test/feed.xml"}
        )
        self.assertEqual(status, 201)
        source_id = payload["source"]["id"]
        self.assertEqual(source_id, "extra-feed")
        self.assertTrue(payload["source"]["is_custom"])

        listed = self.sources_by_id()
        self.assertTrue(listed[source_id]["is_custom"])
        self.assertEqual(listed[source_id]["url"], "https://extra.test/feed.xml")

        status, payload = self.call("DELETE", "/api/sources?id=" + source_id)
        self.assertEqual(status, 200)
        self.assertEqual(payload["deleted"], source_id)
        self.assertNotIn(source_id, self.sources_by_id())

    def test_add_custom_source_validates_input(self):
        for body in (
            {"name": "", "url": "https://x.test/feed.xml"},
            {"name": "X", "url": ""},
            {"name": "X", "url": "ftp://x.test/feed.xml"},
            {"name": "X", "url": "not-a-url"},
        ):
            status, payload = self.call("POST", "/api/sources", body)
            self.assertEqual(status, 400, body)
            self.assertIn("error", payload)

    def test_builtin_source_cannot_be_deleted(self):
        status, payload = self.call("DELETE", "/api/sources?id=mockrss")
        self.assertEqual(status, 400)
        self.assertIn("error", payload)
        self.assertIn("mockrss", self.sources_by_id())

    def test_deleting_unknown_source_returns_404(self):
        status, payload = self.call("DELETE", "/api/sources?id=nope")
        self.assertEqual(status, 404)
        self.assertIn("error", payload)

    def test_single_source_refresh_endpoint(self):
        status, payload = self.call("POST", "/api/refresh?source_id=mockrss", {})
        self.assertEqual(status, 202)
        self.assertTrue(payload["started"])
        self.assertEqual(payload["scope"], "single")
        self.assertEqual(payload["source_id"], "mockrss")

        deadline = time.time() + 15
        sources = self.sources_by_id()
        while time.time() < deadline and sources["mockrss"]["status"] != "ok":
            time.sleep(0.1)
            sources = self.sources_by_id()
        self.assertEqual(sources["mockrss"]["status"], "ok")
        self.assertEqual(sources["mockrss"]["last_count"], 3)
        self.assertEqual(sources["mockatom"]["status"], "pending")

    def test_refreshing_unknown_source_returns_404(self):
        status, payload = self.call("POST", "/api/refresh?source_id=nope", {})
        self.assertEqual(status, 404)
        self.assertIn("error", payload)


class FrontendContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.public_dir = os.path.join(PROJECT_ROOT, "public")
        cls.index_html = cls.read("index.html")
        cls.styles_css = cls.read("styles.css")
        cls.app_js = cls.read("app.js")
        cls.server_py = cls.read("server.py", base=PROJECT_ROOT)

    @classmethod
    def read(cls, name, base=None):
        path = os.path.join(base or cls.public_dir, name)
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()

    def test_static_files_exist(self):
        for name in ("index.html", "styles.css", "app.js", "favicon.svg"):
            self.assertTrue(os.path.isfile(os.path.join(self.public_dir, name)), name)

    def test_no_unsafe_dom_sinks(self):
        for name, content in (("index.html", self.index_html), ("app.js", self.app_js)):
            for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
                self.assertNotIn(forbidden, content, f"{name} 含有不安全的 DOM 写入：{forbidden}")

    def test_zero_cdn_references(self):
        # 唯一白名单：W3C SVG 命名空间常量（createElementNS 的 DOM API 参数，不会发起任何网络请求）
        allowed = "http://www.w3.org/2000/svg"
        for name, content in (
            ("index.html", self.index_html),
            ("styles.css", self.styles_css),
            ("app.js", self.app_js),
        ):
            scrubbed = content.replace(allowed, "")
            self.assertIsNone(re.search(r"https?://", scrubbed), f"{name} 含有外部地址（违反零 CDN）")
            self.assertNotIn("@import", content, name)
            self.assertNotIn("//cdn", content, name)

    def test_required_element_ids_exist(self):
        used = set(re.findall(r'byId\("([^"]+)"\)', self.app_js))
        self.assertTrue(used)
        for element_id in used:
            self.assertIn(f'id="{element_id}"', self.index_html, f"index.html 缺少 #{element_id}")

    def test_tabs_cover_required_sections(self):
        tabs = set(re.findall(r'data-tab="([^"]+)"', self.index_html))
        self.assertEqual(tabs, {"all", "company", "hn", "arxiv", "fav"})

    def test_theme_switch_is_supported(self):
        self.assertIn('data-theme="sun"', self.index_html)
        self.assertIn('[data-theme="night"]', self.styles_css)
        self.assertIn("Night Pop", self.index_html)

    def test_amber_oscilloscope_palette_is_declared(self):
        for token in ("--page", "--card", "--subtle", "--ink", "--ink-2", "--signal", "--sea", "--alert"):
            self.assertIn(token, self.styles_css, token)
        # 旧荧光柠檬黄彻底下线：不允许再出现任何酸性黄变量或色值
        for legacy in ("--acid", "--mint", "--cobalt", "--coral", "--cream", "#e8ff3a", "#ffe14d"):
            self.assertNotIn(legacy, self.styles_css.lower(), legacy)

    def test_no_hardcoded_absolute_paths(self):
        targets = {
            "server.py": self.server_py,
            "index.html": self.index_html,
            "styles.css": self.styles_css,
            "app.js": self.app_js,
        }
        pattern = re.compile(r"[A-Za-z]:[\\/]{1,2}(Users|Windows|msys64)", re.IGNORECASE)
        for name, content in targets.items():
            self.assertIsNone(pattern.search(content), f"{name} 含有硬编码本机绝对路径")

    def test_server_uses_stdlib_only(self):
        imports = re.findall(r"^\s*(?:import|from)\s+([a-zA-Z_][\w.]*)", self.server_py, re.MULTILINE)
        forbidden = {"requests", "feedparser", "flask", "fastapi", "bs4", "lxml", "aiohttp", "httpx"}
        self.assertTrue(imports)
        self.assertEqual(forbidden.intersection({name.split(".")[0] for name in imports}), set())
        for required in ("http.server", "sqlite3", "urllib.request", "xml.etree.ElementTree"):
            self.assertIn(required, imports, required)

    def test_server_resolves_paths_relative_to_file(self):
        self.assertIn("os.path.dirname(os.path.abspath(__file__))", self.server_py)
        self.assertIn('DEFAULT_PORT = 8098', self.server_py)

    # -- 差异化创新：跨源共振面板 / 脉冲波形 / Canvas 海报 ----------

    def test_resonance_panel_markup_exists(self):
        for element_id in ("radar", "resonance-note", "resonance-summary", "resonance-matrix",
                           "resonance-compare"):
            self.assertIn(f'id="{element_id}"', self.index_html, element_id)
        self.assertIn("跨源共振矩阵", self.index_html)
        self.assertIn("3/3 三层共振", self.app_js)

    def test_frontend_consumes_resonance_api(self):
        self.assertIn('apiGet("/api/resonance', self.app_js)
        self.assertIn("renderResonance", self.app_js)
        self.assertIn('byId("resonance-matrix")', self.app_js)
        self.assertIn("data-res-topic", self.app_js)

    def test_sparkline_is_built_with_svg_dom_api(self):
        self.assertIn("createElementNS", self.app_js)
        for tag in ('svgNode("rect"', 'svgNode("polyline"', 'svgNode("circle"'):
            self.assertIn(tag, self.app_js, tag)
        self.assertIn("pulse-peak", self.app_js)
        self.assertIn("viewBox", self.app_js)
        self.assertIn(".pulse-bar", self.styles_css)
        self.assertIn("stroke-width", self.styles_css)

    def test_poster_export_contract(self):
        self.assertIn('id="poster-canvas"', self.index_html)
        self.assertIn('width="1080"', self.index_html)
        self.assertIn('height="1440"', self.index_html)
        self.assertIn('id="btn-poster"', self.index_html)
        self.assertIn('id="btn-poster-brief"', self.index_html)
        self.assertIn("导出今日波普日报 PNG", self.index_html)

        self.assertIn("width: 1080", self.app_js)
        self.assertIn("height: 1440", self.app_js)
        self.assertIn("toBlob", self.app_js)
        self.assertIn("image/png", self.app_js)
        self.assertIn(".png", self.app_js)
        self.assertIn("exportPoster", self.app_js)

    def test_poster_guards_against_text_overflow(self):
        self.assertIn("measureText", self.app_js)
        self.assertIn("function fitText", self.app_js)
        self.assertIn("fitText(ctx", self.app_js)
        # 海报只使用系统字体，不引用任何外部字体资源
        self.assertIn("Microsoft YaHei", self.app_js)

    def test_svg_namespace_is_the_only_url_literal(self):
        urls = set(re.findall(r"https?://[^\s\"'`)]+", self.app_js))
        self.assertEqual(urls, {"http://www.w3.org/2000/svg"})

    # -- 时效性：新鲜度徽章 / 时间范围 / 自动刷新倒计时 ----------

    def test_freshness_badge_contract(self):
        self.assertIn("function freshnessOf", self.app_js)
        self.assertIn("badge badge-fresh fresh-", self.app_js)
        for level in ("fresh-just", "fresh-hot", "fresh-today", "fresh-yesterday", "fresh-old"):
            self.assertIn(level, self.styles_css, level)
        for label in ("刚刚", "今日", "昨日"):
            self.assertIn(label, self.app_js, label)
        self.assertIn("🔥", self.app_js)

    def test_time_range_filter_contract(self):
        self.assertIn('id="range-chips"', self.index_html)
        self.assertIn('data-range="0"', self.index_html)
        self.assertIn('data-range="24"', self.index_html)
        self.assertIn('data-range="168"', self.index_html)
        self.assertIn("24 小时内", self.index_html)
        self.assertIn("7 天内", self.index_html)
        self.assertIn("since_hours", self.app_js)
        self.assertIn(".range-chip", self.styles_css)

    def test_auto_refresh_freshness_line_contract(self):
        self.assertIn('id="freshness-line"', self.index_html)
        self.assertIn("上次同步：", self.app_js)
        self.assertIn("下次自动刷新", self.app_js)
        self.assertIn("next_auto_refresh_ts", self.app_js)
        self.assertIn("last_refresh_summary", self.app_js)
        self.assertIn(".freshness-line", self.styles_css)

    def test_refresh_outcome_is_tri_state(self):
        for phrase in ("全部成功", "部分成功", "全部失败"):
            self.assertIn(phrase, self.app_js, phrase)
        self.assertIn("function summarizeRefresh", self.app_js)

    def test_single_source_retry_contract(self):
        self.assertIn("function retrySource", self.app_js)
        self.assertIn('setAttribute("data-action", "retry-source")', self.app_js)
        self.assertIn('setAttribute("data-source-id", source.id)', self.app_js)
        self.assertIn('"/api/refresh?source_id="', self.app_js)
        self.assertIn("单独重试", self.app_js)

    def test_custom_source_modal_contract(self):
        for element_id in (
            "source-modal", "source-form", "source-name", "source-url", "source-site",
            "source-error", "source-submit", "source-cancel", "source-modal-close", "btn-add-source",
        ):
            self.assertIn(f'id="{element_id}"', self.index_html, element_id)
        self.assertIn("添加自定义 RSS/Atom 源", self.index_html)
        self.assertIn('apiPost("/api/sources"', self.app_js)
        self.assertIn('apiDelete("/api/sources?id=', self.app_js)
        self.assertIn('setAttribute("data-action", "delete-source")', self.app_js)
        self.assertIn("function openSourceModal", self.app_js)
        self.assertIn(".modal-card", self.styles_css)

    # -- 使用说明 & 反馈弹窗 ----------

    def test_help_modal_markup_and_toggle_contract(self):
        for element_id in ("btn-help", "help-modal", "help-modal-title", "help-modal-close", "help-body"):
            self.assertIn(f'id="{element_id}"', self.index_html, element_id)
        self.assertIn("? 说明 &amp; 反馈", self.index_html)
        self.assertIn('aria-labelledby="help-modal-title"', self.index_html)
        self.assertIn('<div class="modal" id="help-modal" hidden>', self.index_html)

        self.assertIn("function renderHelpModal", self.app_js)
        self.assertIn("function openHelpModal", self.app_js)
        self.assertIn("function closeHelpModal", self.app_js)
        self.assertIn('byId("btn-help").addEventListener("click", openHelpModal)', self.app_js)
        self.assertIn('byId("help-modal-close").addEventListener("click", closeHelpModal)', self.app_js)

        self.assertIn(".modal-card-wide", self.styles_css)
        self.assertIn(".help-link", self.styles_css)

    def test_help_modal_closes_on_escape_and_backdrop(self):
        self.assertIn('event.key === "Escape" && !byId("help-modal").hidden', self.app_js)
        backdrop = self.app_js.split('byId("help-modal").addEventListener("click"', 1)[1]
        self.assertIn("event.target === byId(\"help-modal\")", backdrop)
        self.assertIn("closeHelpModal()", backdrop)

    def test_help_modal_content_contract(self):
        for phrase in (
            "30 秒上手", "跨源共振雷达", "收藏与已读自动落本地", "1080×1440",
            "GitHub Actions 每 6 小时", "开源与定位", "Zhuoyi Xie", "多 Agent",
            "RSS/Atom/HN/arXiv", "零虚构新闻", "反馈与探讨",
        ):
            self.assertIn(phrase, self.app_js, phrase)

    def test_feedback_entry_points_contract(self):
        self.assertIn("github.com/2687386380-afk/ai-pulse/issues", self.app_js)
        self.assertIn("2687386380@qq.com", self.app_js)
        self.assertIn('"mailto:" + FEEDBACK.email', self.app_js)
        self.assertIn("zhuoyixie.com", self.app_js)
        self.assertIn('setAttribute("data-action", "copy-email")', self.app_js)
        self.assertIn("function copyFeedbackEmail", self.app_js)
        self.assertIn("navigator.clipboard", self.app_js)
        self.assertIn('link.rel = "noopener noreferrer"', self.app_js)

    def test_help_modal_works_in_both_modes(self):
        render = self.app_js.split("function renderHelpModal", 1)[1].split("function openHelpModal", 1)[0]
        self.assertNotIn("state.mode", render)
        self.assertNotIn("apiGet(", render)
        self.assertNotIn("apiPost(", render)

        apply_mode = self.app_js.split("function applyMode", 1)[1].split("function init", 1)[0]
        self.assertNotIn("btn-help", apply_mode)

    def test_readme_documents_access_and_feedback_channels(self):
        readme = self.read("README.md", base=PROJECT_ROOT)
        self.assertIn("在线访问", readme)
        self.assertIn("本地运行", readme)
        self.assertIn("反馈渠道", readme)
        self.assertIn("https://github.com/2687386380-afk/ai-pulse/issues", readme)
        self.assertIn("2687386380@qq.com", readme)


PRIVATE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Private</title>
    <link>https://private.test/</link>
    <item>
      <title>Secret agent roadmap</title>
      <link>https://private.test/posts/secret</link>
      <description>Internal only.</description>
      <pubDate>Thu, 10 Dec 2026 12:00:00 GMT</pubDate>
    </item>
  </channel>
</rss>
"""


class SnapshotExportTests(unittest.TestCase):
    """scripts/export_snapshot.py 端到端：mock 源 → 真实聚合 → 合法 snapshot.json。"""

    @classmethod
    def setUpClass(cls):
        path = os.path.join(PROJECT_ROOT, "scripts", "export_snapshot.py")
        spec = importlib.util.spec_from_file_location("ai_pulse_export_snapshot", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        cls.export_module = module

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="ai-pulse-snapshot-test-")
        self.addCleanup(shutil.rmtree, self.tmpdir, ignore_errors=True)
        self.output = os.path.join(self.tmpdir, "public", "data", "snapshot.json")

    def export(self, **kwargs):
        params = {
            "output": self.output,
            "sources": [dict(source) for source in TEST_SOURCES],
            "fetcher": FakeFetcher(default_routes()),
            "now": FIXED_NOW,
        }
        params.update(kwargs)
        return self.export_module.export(**params)

    def read_snapshot(self):
        with open(self.output, "r", encoding="utf-8") as handle:
            return json.load(handle)

    def test_export_writes_a_complete_snapshot(self):
        result = self.export()
        self.assertTrue(os.path.isfile(self.output))
        snapshot = self.read_snapshot()

        for key in ("items", "sources", "resonance", "topics", "generated_at"):
            self.assertIn(key, snapshot, key)
        self.assertEqual(snapshot["generated_at"], server.to_iso(FIXED_NOW))
        self.assertEqual(snapshot["generated_ts"], FIXED_NOW)
        self.assertEqual(result["summary"]["outcome"], "ok")

        allowed = {source["id"] for source in TEST_SOURCES}
        self.assertTrue(snapshot["items"])
        for item in snapshot["items"]:
            self.assertIn(item["source_id"], allowed)
            self.assertTrue(item["title"])
            self.assertTrue(item["link"].startswith("https://"))
            self.assertNotIn("is_read", item)
            self.assertNotIn("is_favorite", item)
        self.assertEqual({source["id"] for source in snapshot["sources"]}, allowed)

        resonance = snapshot["resonance"]
        self.assertTrue(resonance["topics"])
        self.assertEqual(len(resonance["layers"]), 3)
        self.assertEqual(len(resonance["pulse"]["days"]), server.PULSE_DAYS)
        self.assertEqual(resonance["total_items"], len(snapshot["items"]))

        self.assertTrue(snapshot["topics"]["words"])
        self.assertEqual(snapshot["topics"]["total"], len(snapshot["items"]))
        self.assertIn("AI Pulse 每日情报简报", snapshot["briefing"])
        self.assertIn("Agent", snapshot["topic_lexicon"])
        self.assertIn("Systems/GPU", snapshot["topic_lexicon"])

    def test_snapshot_items_come_from_the_real_parsers(self):
        self.export()
        titles = {item["title"] for item in self.read_snapshot()["items"]}
        self.assertIn("Agentic reasoning benchmark released", titles)
        self.assertIn("GPU kernel fusion for LLM training", titles)

    def test_export_drops_custom_sources_and_user_state(self):
        db_path = os.path.join(self.tmpdir, "dirty.db")
        private = {
            "id": "private-blog",
            "name": "My Private Blog",
            "kind": "feed",
            "category": "custom",
            "url": "https://private.test/feed.xml",
            "site": "https://private.test/",
        }
        routes = default_routes()
        routes["https://private.test/feed.xml"] = PRIVATE_RSS.encode("utf-8")
        aggregator = server.Aggregator(
            db_path=db_path,
            sources=[dict(source) for source in TEST_SOURCES] + [private],
            fetcher=FakeFetcher(routes),
        )
        aggregator.refresh(now=FIXED_NOW)
        aggregator.set_state(aggregator.query_items(limit=5)[0]["guid"], read=True, favorite=True)

        self.export(db_path=db_path, refresh=False)
        snapshot = self.read_snapshot()

        self.assertEqual({source["id"] for source in snapshot["sources"]}, {s["id"] for s in TEST_SOURCES})
        self.assertTrue(all(item["source_id"] != "private-blog" for item in snapshot["items"]))
        self.assertTrue(all("is_read" not in item and "is_favorite" not in item for item in snapshot["items"]))
        self.assertNotIn("My Private Blog", json.dumps(snapshot, ensure_ascii=False))
        self.assertNotIn("Secret agent roadmap", json.dumps(snapshot, ensure_ascii=False))

    def test_export_refuses_to_write_an_empty_snapshot(self):
        with self.assertRaises(ValueError):
            self.export(sources=[])
        self.assertFalse(os.path.exists(self.output))

    def test_export_leaves_no_temporary_files(self):
        self.export()
        self.assertEqual(os.listdir(os.path.dirname(self.output)), ["snapshot.json"])

    def test_cli_exits_non_zero_when_there_is_nothing_to_export(self):
        db_path = os.path.join(self.tmpdir, "empty.db")
        server.Aggregator(db_path=db_path, sources=[], fetcher=FakeFetcher())
        code = self.export_module.main(["--output", self.output, "--db", db_path, "--no-refresh"])
        self.assertEqual(code, 1)
        self.assertFalse(os.path.exists(self.output))

    def test_default_output_is_the_static_snapshot_path(self):
        self.assertEqual(
            os.path.normpath(self.export_module.DEFAULT_OUTPUT),
            os.path.normpath(os.path.join(PROJECT_ROOT, "public", "data", "snapshot.json")),
        )


class StaticSnapshotFrontendTests(unittest.TestCase):
    """前端静态快照降级逻辑契约。"""

    @classmethod
    def setUpClass(cls):
        cls.public_dir = os.path.join(PROJECT_ROOT, "public")
        cls.index_html = cls.read("index.html")
        cls.styles_css = cls.read("styles.css")
        cls.app_js = cls.read("app.js")

    @classmethod
    def read(cls, name):
        with open(os.path.join(cls.public_dir, name), "r", encoding="utf-8") as handle:
            return handle.read()

    def test_assets_are_relative_so_static_hosting_resolves_them(self):
        for asset in ("./styles.css", "./app.js", "./favicon.svg"):
            self.assertIn(asset, self.index_html, asset)

    def test_backend_is_probed_before_falling_back_to_the_snapshot(self):
        self.assertIn('apiGet("/api/status")', self.app_js)
        self.assertIn("function detectMode", self.app_js)
        self.assertIn('var SNAPSHOT_URL = "./data/snapshot.json"', self.app_js)
        self.assertIn('state.mode = "static"', self.app_js)

    def test_static_mode_renders_the_full_feature_set(self):
        for token in ("applySnapshot", "filterSnapshotItems", "matchesTopic", "termPresent",
                      "snapshotItems", "renderResonance", "exportPoster", "buildSparkline"):
            self.assertIn(token, self.app_js, token)
        # 收藏 / 已读在静态模式下完全依赖 localStorage
        self.assertIn("writeStorage(STORAGE_KEYS.marks, state.marks)", self.app_js)
        self.assertIn('state.snapshot.topic_lexicon', self.app_js)

    def test_static_mode_status_line_is_explicit(self):
        self.assertIn("静态快照模式 · 更新于 ", self.app_js)
        self.assertIn('id="mode-badge"', self.index_html)
        self.assertIn(".mode-badge", self.styles_css)
        self.assertIn('[data-mode="static"]', self.styles_css)

    def test_static_mode_hides_live_only_controls(self):
        self.assertIn('byId("btn-refresh").hidden = true', self.app_js)
        self.assertIn('byId("btn-add-source").hidden = true', self.app_js)
        self.assertIn('state.mode !== "static"', self.app_js)

    def test_static_mode_never_posts_user_state(self):
        segment = self.app_js.split("function applyMark", 1)[1].split("function findItem", 1)[0]
        self.assertIn('state.mode === "static"', segment)
        self.assertLess(segment.index('state.mode === "static"'), segment.index('apiPost("/api/state"'))


class NightPopFormControlTests(unittest.TestCase):
    """Night Pop 深色模式下表单控件与图形的可读性契约。"""

    @classmethod
    def setUpClass(cls):
        cls.public_dir = os.path.join(PROJECT_ROOT, "public")
        with open(os.path.join(cls.public_dir, "styles.css"), "r", encoding="utf-8") as handle:
            cls.styles_css = handle.read()
        with open(os.path.join(cls.public_dir, "app.js"), "r", encoding="utf-8") as handle:
            cls.app_js = handle.read()

    def test_color_scheme_is_declared_for_both_themes(self):
        self.assertIn("color-scheme: light", self.styles_css)
        self.assertIn("color-scheme: dark", self.styles_css)
        night_block = self.styles_css.split('[data-theme="night"]', 1)[1].split("}", 1)[0]
        self.assertIn("color-scheme: dark", night_block)

    def test_form_controls_take_theme_colors(self):
        for token in (".select option", "::placeholder", "-webkit-autofill", "color-scheme: inherit"):
            self.assertIn(token, self.styles_css, token)

    def test_disabled_buttons_stay_readable(self):
        for token in (".btn:disabled", ".btn-mini:disabled"):
            self.assertIn(token, self.styles_css, token)

    def test_scrollbars_and_modal_follow_the_theme(self):
        self.assertIn("scrollbar-color", self.styles_css)
        self.assertIn("::-webkit-scrollbar-thumb", self.styles_css)
        self.assertIn('[data-theme="night"] .modal', self.styles_css)

    def test_focus_ring_is_visible_in_both_themes(self):
        self.assertIn(":focus-visible", self.styles_css)
        self.assertIn("outline: 2px solid var(--signal)", self.styles_css)

    def test_pulse_axis_and_active_row_keep_contrast(self):
        self.assertIn(".pulse-axis", self.styles_css)
        self.assertIn(".res-row.is-active .pulse-line", self.styles_css)
        self.assertIn("--on-signal-soft", self.styles_css)
        self.assertIn('svgNode("line"', self.app_js)

    def test_alert_backgrounds_use_a_theme_aware_ink(self):
        self.assertIn("--on-alert", self.styles_css)
        self.assertNotIn("background: var(--alert);\n  color: #ffffff;", self.styles_css)


class WorkflowStructureTests(unittest.TestCase):
    """GitHub Actions 定时快照工作流结构校验（纯文本解析，零第三方依赖）。"""

    @classmethod
    def setUpClass(cls):
        path = os.path.join(PROJECT_ROOT, ".github", "workflows", "update-ai-pulse.yml")
        if not os.path.isfile(path):
            raise AssertionError(f"缺少工作流文件：{path}")
        with open(path, "r", encoding="utf-8") as handle:
            cls.workflow = handle.read()

    def test_runs_every_six_hours_and_supports_manual_trigger(self):
        self.assertIn("schedule:", self.workflow)
        self.assertRegex(self.workflow, r'cron:\s*"0 \*/6 \* \* \*"')
        self.assertIn("workflow_dispatch:", self.workflow)

    def test_runs_the_snapshot_export_script(self):
        self.assertIn("python scripts/export_snapshot.py", self.workflow)
        self.assertIn("public/data/snapshot.json", self.workflow)

    def test_commits_only_when_the_snapshot_changed(self):
        self.assertIn("git status --porcelain -- public/data/snapshot.json", self.workflow)
        self.assertIn("git add public/data/snapshot.json", self.workflow)
        self.assertIn("git commit", self.workflow)
        self.assertIn("git push", self.workflow)

    def test_permissions_allow_writing_back_to_the_repository(self):
        self.assertIn("contents: write", self.workflow)

    def test_only_official_actions_are_used(self):
        actions = set(re.findall(r"uses:\s*([\w./-]+)@", self.workflow))
        self.assertTrue(actions)
        for action in actions:
            self.assertTrue(action.startswith("actions/"), action)

    def test_snapshot_script_is_part_of_the_project(self):
        self.assertTrue(os.path.isfile(os.path.join(PROJECT_ROOT, "scripts", "export_snapshot.py")))


# ---------------------------------------------------------------------------
# 解析边界：畸形 XML / 空 Feed / 超长标题
# ---------------------------------------------------------------------------


EMPTY_CHANNEL_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Nothing here</title><link>https://mock.test/</link></channel></rss>
"""

EMPTY_ATOM = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Empty</title><id>tag:mock.test,2026:empty</id></feed>
"""

UNKNOWN_ROOT = """<?xml version="1.0" encoding="UTF-8"?>
<html><body><p>not a feed at all</p></body></html>
"""

NAMESPACED_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:custom="https://mock.test/ns">
  <channel>
    <title>Namespaced</title>
    <link>https://mock.test/</link>
    <item>
      <title>Namespaced agent entry</title>
      <link>https://mock.test/ns/agent</link>
      <custom:creator>Ns Author</custom:creator>
      <pubDate>Thu, 10 Dec 2026 12:00:00 GMT</pubDate>
    </item>
  </channel>
</rss>
"""


class FeedBoundaryTests(unittest.TestCase):
    """畸形与边界输入：解析器必须「要么给出干净条目，要么明确失败」，绝不半真半假。"""

    def setUp(self):
        self.source = TEST_SOURCES[0]

    def test_empty_payload_raises(self):
        for payload in (b"", b"   \n", b"\x00\x01\x02"):
            with self.assertRaises(Exception):
                server.parse_feed(payload, self.source, FIXED_NOW)

    def test_truncated_and_unbalanced_xml_raises(self):
        for payload in (
            MALFORMED_XML,
            b"<rss><channel><item><title>a</title></channel></rss>",
            b'<?xml version="1.0"?><rss version="2.0"><channel><item><title>&bad;</title></item></channel></rss>',
            b"<rss><channel><item><title>unclosed",
        ):
            with self.assertRaises(Exception):
                server.parse_feed(payload, self.source, FIXED_NOW)

    def test_empty_channel_and_empty_atom_return_no_items(self):
        self.assertEqual(server.parse_feed(EMPTY_CHANNEL_RSS.encode("utf-8"), self.source, FIXED_NOW), [])
        self.assertEqual(server.parse_feed(EMPTY_ATOM.encode("utf-8"), TEST_SOURCES[1], FIXED_NOW), [])

    def test_unknown_root_element_is_not_an_error(self):
        # 非 feed 文档不该炸掉整条抓取链路，只是没有条目
        self.assertEqual(server.parse_feed(UNKNOWN_ROOT.encode("utf-8"), self.source, FIXED_NOW), [])

    def test_namespaced_elements_are_still_parsed(self):
        items = server.parse_feed(NAMESPACED_RSS.encode("utf-8"), self.source, FIXED_NOW)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "Namespaced agent entry")
        self.assertEqual(items[0]["author"], "Ns Author")

    def test_blank_title_is_skipped(self):
        xml = """<?xml version="1.0"?><rss version="2.0"><channel>
        <item><title>   </title><link>https://mock.test/blank</link></item>
        <item><title>Real</title><link>https://mock.test/real</link></item>
        </channel></rss>"""
        items = server.parse_feed(xml.encode("utf-8"), self.source, FIXED_NOW)
        self.assertEqual([item["title"] for item in items], ["Real"])

    def test_overlong_title_is_truncated_with_ellipsis(self):
        long_title = "Agent " * 2000
        xml = f"""<?xml version="1.0"?><rss version="2.0"><channel>
        <item><title>{long_title}</title><link>https://mock.test/long</link></item>
        </channel></rss>"""
        item = server.parse_feed(xml.encode("utf-8"), self.source, FIXED_NOW)[0]
        self.assertLessEqual(len(item["title"]), 240 + 3)
        self.assertTrue(item["title"].endswith("..."))

    def test_title_without_spaces_cannot_be_split_but_still_bounded(self):
        # 单个超长 token 没有空格可切，截断后仍必须有界且带省略号
        xml = """<?xml version="1.0"?><rss version="2.0"><channel>
        <item><title>%s</title><link>https://mock.test/token</link></item>
        </channel></rss>""" % ("A" * 5000)
        item = server.parse_feed(xml.encode("utf-8"), self.source, FIXED_NOW)[0]
        self.assertLessEqual(len(item["title"]), 240 + 3)
        self.assertTrue(item["title"].endswith("..."))

    def test_title_at_the_limit_is_kept_verbatim(self):
        title = "B" * 240
        xml = f"""<?xml version="1.0"?><rss version="2.0"><channel>
        <item><title>{title}</title><link>https://mock.test/exact</link></item>
        </channel></rss>"""
        item = server.parse_feed(xml.encode("utf-8"), self.source, FIXED_NOW)[0]
        self.assertEqual(item["title"], title)

    def test_overlong_summary_is_truncated(self):
        xml = """<?xml version="1.0"?><rss version="2.0"><channel>
        <item><title>Summary</title><link>https://mock.test/summary</link>
        <description>%s</description></item>
        </channel></rss>""" % ("word " * 4000)
        item = server.parse_feed(xml.encode("utf-8"), self.source, FIXED_NOW)[0]
        self.assertLessEqual(len(item["summary"]), server.MAX_SUMMARY + 3)

    def test_malformed_feed_is_isolated_by_the_aggregator(self):
        fetcher = FakeFetcher({"https://mock.test/rss.xml": MALFORMED_XML,
                               "https://mock.test/atom.xml": ATOM_SAMPLE.encode("utf-8")})
        aggregator = server.Aggregator(
            db_path=os.path.join(tempfile.mkdtemp(prefix="ai-pulse-boundary-"), "b.db"),
            sources=[dict(source) for source in TEST_SOURCES[:2]],
            fetcher=fetcher,
        )
        try:
            summary = aggregator.refresh(now=FIXED_NOW)
            self.assertEqual(summary["outcome"], "partial")
            self.assertEqual(summary["ok"], 1)
            self.assertEqual(summary["errors_count"], 1)
            self.assertEqual(aggregator.count_items(), 2)
        finally:
            shutil.rmtree(os.path.dirname(aggregator.db_path), ignore_errors=True)


# ---------------------------------------------------------------------------
# OPML 导出
# ---------------------------------------------------------------------------


class OpmlExportTests(unittest.TestCase):
    def parse(self, text):
        return ET.fromstring(text.encode("utf-8"))

    def test_builtin_sources_produce_a_valid_opml_document(self):
        text = server.build_opml(server.BUILTIN_SOURCES, now=FIXED_NOW)
        self.assertTrue(text.startswith('<?xml version="1.0" encoding="UTF-8"?>'))
        root = self.parse(text)
        self.assertEqual(server._local_name(root.tag), "opml")
        self.assertEqual(root.get("version"), "2.0")
        head = [child for child in root if server._local_name(child.tag) == "head"][0]
        self.assertEqual(server._child_text(head, "title"), "AI Pulse 订阅源")
        self.assertEqual(server._child_text(head, "dateCreated"), server.to_iso(FIXED_NOW))

    def test_only_real_feeds_are_exported(self):
        root = self.parse(server.build_opml(server.BUILTIN_SOURCES, now=FIXED_NOW))
        body = [child for child in root if server._local_name(child.tag) == "body"][0]
        outlines = [node for node in body.iter() if server._local_name(node.tag) == "outline" and node.get("xmlUrl")]
        exported = {node.get("xmlUrl") for node in outlines}
        self.assertIn("https://openai.com/news/rss.xml", exported)
        self.assertIn("https://rss.arxiv.org/rss/cs.AI", exported)
        # HN 走 JSON API、官宣卡片没有订阅地址，导出它们只会让阅读器报错
        self.assertNotIn(server.HN_TOP_URL, exported)
        self.assertTrue(all(node.get("type") == "rss" for node in outlines))
        self.assertTrue(all((node.get("text") or "").strip() for node in outlines))

    def test_sources_are_grouped_by_category(self):
        root = self.parse(server.build_opml(server.BUILTIN_SOURCES, now=FIXED_NOW))
        body = [child for child in root if server._local_name(child.tag) == "body"][0]
        folders = {node.get("text") for node in body}
        self.assertIn(server.CATEGORY_LABELS["company"], folders)
        self.assertIn(server.CATEGORY_LABELS["arxiv"], folders)
        self.assertIn(server.CATEGORY_LABELS["blog"], folders)

    def test_special_characters_stay_valid_xml(self):
        source = {
            "id": "tricky",
            "name": 'Tom & "Jerry" <lab>',
            "kind": "feed",
            "category": "custom",
            "url": "https://mock.test/feed.xml?a=1&b=2",
            "site": "https://mock.test/?x=1&y=2",
        }
        root = self.parse(server.build_opml([source], now=FIXED_NOW))
        node = [node for node in root.iter() if server._local_name(node.tag) == "outline" and node.get("xmlUrl")][0]
        self.assertEqual(node.get("text"), 'Tom & "Jerry" <lab>')
        self.assertEqual(node.get("xmlUrl"), "https://mock.test/feed.xml?a=1&b=2")
        self.assertEqual(node.get("htmlUrl"), "https://mock.test/?x=1&y=2")

    def test_empty_source_list_is_still_valid_xml(self):
        root = self.parse(server.build_opml([], now=FIXED_NOW))
        self.assertEqual(server._local_name(root.tag), "opml")
        body = [child for child in root if server._local_name(child.tag) == "body"][0]
        self.assertEqual(list(body), [])


class OpmlHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="ai-pulse-opml-")
        cls.aggregator = server.Aggregator(
            db_path=os.path.join(cls.tmpdir, "opml.db"),
            sources=[dict(source) for source in TEST_SOURCES],
            fetcher=FakeFetcher(default_routes()),
        )
        cls.httpd = server.create_server("127.0.0.1", 0, aggregator=cls.aggregator)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def test_opml_download_is_a_parseable_attachment(self):
        with urllib.request.urlopen(self.base + "/api/export/opml", timeout=10) as response:
            self.assertEqual(response.status, 200)
            self.assertIn("opml", response.headers.get("Content-Type", ""))
            self.assertIn("attachment", response.headers.get("Content-Disposition", ""))
            self.assertIn(".opml", response.headers.get("Content-Disposition", ""))
            payload = response.read()
        root = ET.fromstring(payload.decode("utf-8"))
        self.assertEqual(server._local_name(root.tag), "opml")
        self.assertEqual(root.get("version"), "2.0")
        urls = {node.get("xmlUrl") for node in root.iter() if node.get("xmlUrl")}
        self.assertEqual(urls, {"https://mock.test/rss.xml", "https://mock.test/atom.xml"})


# ---------------------------------------------------------------------------
# 高置信共振过滤 + 批量已读
# ---------------------------------------------------------------------------


class ResonanceFilterTests(TempAggregatorMixin, unittest.TestCase):
    def setUp(self):
        routes = default_routes()
        routes[ARXIV_SOURCE["url"]] = ARXIV_SAMPLE.encode("utf-8")
        self.aggregator = self.make_aggregator(
            fetcher=FakeFetcher(routes),
            sources=[dict(source) for source in TEST_SOURCES] + [dict(ARXIV_SOURCE)],
        )
        self.aggregator.refresh(now=FIXED_NOW)
        self.resonance = self.aggregator.resonance(hours=0, now=FIXED_NOW)

    def test_topic_names_follow_the_level_threshold(self):
        self.assertEqual(
            self.aggregator.resonance_topic_names(min_level=3, now=FIXED_NOW),
            [entry["topic"] for entry in self.resonance["topics"] if entry["level"] == 3],
        )
        self.assertEqual(
            self.aggregator.resonance_topic_names(min_level=2, now=FIXED_NOW),
            [entry["topic"] for entry in self.resonance["topics"] if entry["level"] >= 2],
        )
        self.assertTrue(set(self.aggregator.resonance_topic_names(min_level=3, now=FIXED_NOW))
                        .issubset(set(self.aggregator.resonance_topic_names(min_level=2, now=FIXED_NOW))))

    def test_topics_any_is_an_or_filter(self):
        names = self.aggregator.resonance_topic_names(min_level=2, now=FIXED_NOW)
        self.assertTrue(names)
        combined = self.aggregator.query_items(topics_any=names, limit=400)
        expected = {
            item["guid"]
            for item in self.aggregator.query_items(limit=400)
            if any(server.matches_topic(item["title"], name) for name in names)
        }
        self.assertEqual({item["guid"] for item in combined}, expected)

    def test_topics_any_empty_list_matches_nothing(self):
        self.assertEqual(self.aggregator.query_items(topics_any=[], limit=400), [])

    def test_topics_any_composes_with_other_filters(self):
        names = self.aggregator.resonance_topic_names(min_level=2, now=FIXED_NOW)
        filtered = self.aggregator.query_items(topics_any=names, category="company", limit=400)
        self.assertTrue(filtered)
        self.assertTrue(all(item["category"] == "company" for item in filtered))

    def test_high_confidence_items_are_a_subset_of_all_items(self):
        names = self.aggregator.resonance_topic_names(min_level=2, now=FIXED_NOW)
        every = {item["guid"] for item in self.aggregator.query_items(limit=400)}
        hot = {item["guid"] for item in self.aggregator.query_items(topics_any=names, limit=400)}
        self.assertTrue(hot)
        self.assertTrue(hot.issubset(every))

    def test_single_layer_only_items_are_excluded(self):
        names = self.aggregator.resonance_topic_names(min_level=2, now=FIXED_NOW)
        for item in self.aggregator.query_items(topics_any=names, limit=400):
            self.assertTrue(any(server.matches_topic(item["title"], name) for name in names))


class ResonanceFilterHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="ai-pulse-resfilter-")
        routes = default_routes()
        routes[ARXIV_SOURCE["url"]] = ARXIV_SAMPLE.encode("utf-8")
        cls.aggregator = server.Aggregator(
            db_path=os.path.join(cls.tmpdir, "res.db"),
            sources=[dict(source) for source in TEST_SOURCES] + [dict(ARXIV_SOURCE)],
            fetcher=FakeFetcher(routes),
        )
        cls.aggregator.refresh(now=FIXED_NOW)
        cls.httpd = server.create_server("127.0.0.1", 0, aggregator=cls.aggregator)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def get_json(self, path):
        with urllib.request.urlopen(self.base + path, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_resonance_min_echoes_the_threshold(self):
        self.assertEqual(self.get_json("/api/items?limit=200")["resonance_min"], 0)
        self.assertEqual(self.get_json("/api/items?limit=200&resonance_min=2")["resonance_min"], 2)

    def test_resonance_min_filters_to_high_confidence_items_only(self):
        names = self.aggregator.resonance_topic_names(min_level=2, now=FIXED_NOW)
        data = self.get_json("/api/items?limit=200&resonance_min=2")
        self.assertGreater(data["count"], 0)
        for item in data["items"]:
            self.assertTrue(any(server.matches_topic(item["title"], name) for name in names), item["title"])

    def test_higher_threshold_never_returns_more(self):
        two = self.get_json("/api/items?limit=200&resonance_min=2")
        three = self.get_json("/api/items?limit=200&resonance_min=3")
        self.assertLessEqual(three["count"], two["count"])
        self.assertLessEqual(
            {item["guid"] for item in three["items"]},
            {item["guid"] for item in two["items"]},
        )

    def test_resonance_min_zero_is_a_no_op(self):
        plain = self.get_json("/api/items?limit=200")
        zero = self.get_json("/api/items?limit=200&resonance_min=0")
        self.assertEqual(plain["count"], zero["count"])


class BulkStateTests(TempAggregatorMixin, unittest.TestCase):
    def setUp(self):
        self.aggregator = self.make_aggregator()
        self.aggregator.refresh(now=FIXED_NOW)
        self.items = self.aggregator.query_items(limit=50)

    def test_bulk_marks_every_guid_as_read(self):
        entries = [{"guid": item["guid"], "read": True} for item in self.items]
        result = self.aggregator.set_states(entries)
        self.assertEqual(result["updated"], len(self.items))
        self.assertEqual(len(self.aggregator.query_items(unread_only=True, limit=400)), 0)

    def test_bulk_leaves_favorite_untouched_when_omitted(self):
        guid = self.items[0]["guid"]
        self.aggregator.set_state(guid, favorite=True)
        self.aggregator.set_states([{"guid": guid, "read": True}])
        stored = {item["guid"]: item for item in self.aggregator.query_items(limit=50)}[guid]
        self.assertTrue(stored["is_read"])
        self.assertTrue(stored["is_favorite"])

    def test_bulk_can_set_favorite_only(self):
        guid = self.items[0]["guid"]
        self.aggregator.set_states([{"guid": guid, "favorite": True}])
        stored = {item["guid"]: item for item in self.aggregator.query_items(limit=50)}[guid]
        self.assertFalse(stored["is_read"])
        self.assertTrue(stored["is_favorite"])

    def test_bulk_rejects_invalid_payloads_without_writing(self):
        guid = self.items[0]["guid"]
        invalid = [
            None,
            [],
            {},
            [{"read": True}],
            [{"guid": "   ", "read": True}],
            [{"guid": guid, "read": "yes"}],
            [{"guid": guid, "favorite": 1}],
            ["not-an-object"],
            [{"guid": guid, "read": True}] * (server.BULK_STATE_MAX + 1),
        ]
        for payload in invalid:
            with self.assertRaises(ValueError):
                self.aggregator.set_states(payload)
        self.assertFalse(any(item["is_read"] for item in self.aggregator.query_items(limit=50)))

    def test_bulk_accepts_the_maximum_batch(self):
        entries = [{"guid": item["guid"], "read": True} for item in self.items]
        self.assertEqual(self.aggregator.set_states(entries)["updated"], len(entries))


class BulkStateHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="ai-pulse-bulk-")
        cls.aggregator = server.Aggregator(
            db_path=os.path.join(cls.tmpdir, "bulk.db"),
            sources=[dict(source) for source in TEST_SOURCES],
            fetcher=FakeFetcher(default_routes()),
        )
        cls.aggregator.refresh(now=FIXED_NOW)
        cls.httpd = server.create_server("127.0.0.1", 0, aggregator=cls.aggregator)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def call(self, path, body):
        request = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read().decode("utf-8"))
            finally:
                exc.close()

    def unread_count(self):
        with urllib.request.urlopen(self.base + "/api/items?unread=1&limit=400", timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))["count"]

    def test_bulk_endpoint_marks_a_whole_page_as_read(self):
        with urllib.request.urlopen(self.base + "/api/items?limit=400", timeout=10) as response:
            items = json.loads(response.read().decode("utf-8"))["items"]
        before = self.unread_count()
        status, payload = self.call("/api/state/bulk", {"items": [{"guid": item["guid"], "read": True} for item in items]})
        self.assertEqual(status, 200)
        self.assertEqual(payload["updated"], len(items))
        self.assertEqual(self.unread_count(), before - len(items))

    def test_bulk_endpoint_rejects_bad_payloads(self):
        for body in ({}, {"items": []}, {"items": [{"read": True}]}, {"items": "nope"}):
            status, payload = self.call("/api/state/bulk", body)
            self.assertEqual(status, 400, body)
            self.assertIn("error", payload)


# ---------------------------------------------------------------------------
# 收藏 / 已读备份（严格结构校验 + 容错）
# ---------------------------------------------------------------------------


class MarksBackupTests(TempAggregatorMixin, unittest.TestCase):
    def setUp(self):
        self.aggregator = self.make_aggregator()
        self.aggregator.refresh(now=FIXED_NOW)
        self.items = self.aggregator.query_items(limit=50)

    def test_export_round_trips_through_import(self):
        self.aggregator.set_state(self.items[0]["guid"], read=True, favorite=True)
        self.aggregator.set_state(self.items[1]["guid"], read=True)
        backup = self.aggregator.export_marks()
        self.assertEqual(backup["schema"], server.MARKS_BACKUP_SCHEMA)
        self.assertEqual(backup["marks"][self.items[0]["guid"]], {"read": True, "favorite": True})
        self.assertEqual(backup["marks"][self.items[1]["guid"]], {"read": True, "favorite": False})

        fresh = self.make_aggregator()
        fresh.refresh(now=FIXED_NOW)
        result = fresh.import_marks(backup)
        self.assertEqual(result["imported"], len(backup["marks"]))
        restored = {item["guid"]: item for item in fresh.query_items(limit=50)}
        self.assertTrue(restored[self.items[0]["guid"]]["is_read"])
        self.assertTrue(restored[self.items[0]["guid"]]["is_favorite"])
        self.assertTrue(restored[self.items[1]["guid"]]["is_read"])
        self.assertFalse(restored[self.items[1]["guid"]]["is_favorite"])

    def test_export_is_empty_but_valid_without_any_state(self):
        backup = self.aggregator.export_marks()
        self.assertEqual(backup["marks"], {})
        self.assertEqual(server.validate_marks_backup(backup), {})

    def test_validator_accepts_only_the_documented_shape(self):
        payload = {"schema": server.MARKS_BACKUP_SCHEMA, "marks": {"https://a.test/1": {"read": True, "favorite": False}}}
        self.assertEqual(
            server.validate_marks_backup(payload),
            {"https://a.test/1": {"read": True, "favorite": False}},
        )

    def test_validator_rejects_malformed_payloads(self):
        valid_entry = {"read": True, "favorite": False}
        broken = [
            None,
            [],
            "backup",
            {},
            {"schema": "ai-pulse-marks/0", "marks": {}},
            {"schema": server.MARKS_BACKUP_SCHEMA},
            {"schema": server.MARKS_BACKUP_SCHEMA, "marks": []},
            {"schema": server.MARKS_BACKUP_SCHEMA, "marks": "none"},
            {"schema": server.MARKS_BACKUP_SCHEMA, "marks": {"https://a.test/1": None}},
            {"schema": server.MARKS_BACKUP_SCHEMA, "marks": {"https://a.test/1": []}},
            {"schema": server.MARKS_BACKUP_SCHEMA, "marks": {"https://a.test/1": {"read": 1, "favorite": 0}}},
            {"schema": server.MARKS_BACKUP_SCHEMA, "marks": {"https://a.test/1": {"read": "true", "favorite": False}}},
            {"schema": server.MARKS_BACKUP_SCHEMA, "marks": {"https://a.test/1": {"read": True}}},
            {"schema": server.MARKS_BACKUP_SCHEMA, "marks": {"   ": valid_entry}},
            {"schema": server.MARKS_BACKUP_SCHEMA, "marks": {f"https://a.test/{i}": valid_entry
                                                             for i in range(server.MARKS_BACKUP_MAX_ENTRIES + 1)}},
        ]
        for payload in broken:
            with self.assertRaises(ValueError):
                server.validate_marks_backup(payload)

    def test_import_rejects_malformed_payloads_and_keeps_state(self):
        self.aggregator.set_state(self.items[0]["guid"], read=True, favorite=True)
        before = {item["guid"]: (item["is_read"], item["is_favorite"])
                  for item in self.aggregator.query_items(limit=50)}
        for payload in (
            {"schema": "wrong", "marks": {}},
            {"schema": server.MARKS_BACKUP_SCHEMA, "marks": {"https://a.test/x": {"read": "yes", "favorite": False}}},
            None,
            [],
        ):
            with self.assertRaises(ValueError):
                self.aggregator.import_marks(payload)
        after = {item["guid"]: (item["is_read"], item["is_favorite"])
                 for item in self.aggregator.query_items(limit=50)}
        self.assertEqual(before, after)

    def test_import_is_atomic_when_one_entry_is_broken(self):
        payload = {
            "schema": server.MARKS_BACKUP_SCHEMA,
            "marks": {
                self.items[0]["guid"]: {"read": True, "favorite": True},
                self.items[1]["guid"]: {"read": "nope", "favorite": False},
            },
        }
        with self.assertRaises(ValueError):
            self.aggregator.import_marks(payload)
        self.assertFalse(any(item["is_read"] for item in self.aggregator.query_items(limit=50)))


class MarksBackupHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="ai-pulse-backup-")
        cls.aggregator = server.Aggregator(
            db_path=os.path.join(cls.tmpdir, "backup.db"),
            sources=[dict(source) for source in TEST_SOURCES],
            fetcher=FakeFetcher(default_routes()),
        )
        cls.aggregator.refresh(now=FIXED_NOW)
        cls.httpd = server.create_server("127.0.0.1", 0, aggregator=cls.aggregator)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def post(self, path, raw):
        data = raw if isinstance(raw, bytes) else json.dumps(raw).encode("utf-8")
        request = urllib.request.Request(
            self.base + path,
            data=data,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read().decode("utf-8"))
            finally:
                exc.close()

    def test_backup_download_is_a_valid_document(self):
        with urllib.request.urlopen(self.base + "/api/export/marks.json", timeout=10) as response:
            self.assertEqual(response.status, 200)
            self.assertIn("attachment", response.headers.get("Content-Disposition", ""))
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["schema"], server.MARKS_BACKUP_SCHEMA)
        self.assertIsInstance(payload["marks"], dict)

    def test_import_accepts_a_downloaded_backup(self):
        with urllib.request.urlopen(self.base + "/api/items?limit=2", timeout=10) as response:
            items = json.loads(response.read().decode("utf-8"))["items"]
        backup = {
            "schema": server.MARKS_BACKUP_SCHEMA,
            "marks": {items[0]["guid"]: {"read": True, "favorite": True}},
        }
        status, payload = self.post("/api/state/import", backup)
        self.assertEqual(status, 200)
        self.assertEqual(payload["imported"], 1)

        with urllib.request.urlopen(self.base + "/api/items?favorite=1", timeout=10) as response:
            favourites = json.loads(response.read().decode("utf-8"))["items"]
        self.assertTrue(any(item["guid"] == items[0]["guid"] for item in favourites))

    def test_import_rejects_broken_backups(self):
        for raw in (
            b"not json at all",
            b"[]",
            b"{}",
            json.dumps({"schema": "ai-pulse-marks/0", "marks": {}}).encode("utf-8"),
            json.dumps({"schema": server.MARKS_BACKUP_SCHEMA,
                        "marks": {"https://a.test/x": {"read": 1, "favorite": 0}}}).encode("utf-8"),
        ):
            status, payload = self.post("/api/state/import", raw)
            self.assertEqual(status, 400, raw)
            self.assertIn("error", payload)


# ---------------------------------------------------------------------------
# 前端新能力契约
# ---------------------------------------------------------------------------


class FrontendUpgradeContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.public_dir = os.path.join(PROJECT_ROOT, "public")
        cls.index_html = cls.read("index.html")
        cls.styles_css = cls.read("styles.css")
        cls.app_js = cls.read("app.js")
        cls.server_py = cls.read("server.py", base=PROJECT_ROOT)

    @classmethod
    def read(cls, name, base=None):
        with open(os.path.join(base or cls.public_dir, name), "r", encoding="utf-8") as handle:
            return handle.read()

    def test_resonance_filter_toggle_contract(self):
        self.assertIn('id="resonance-toggle"', self.index_html)
        self.assertIn("仅看高置信共振", self.index_html)
        self.assertIn('byId("resonance-toggle").addEventListener("change"', self.app_js)
        self.assertIn('params.push("resonance_min=" + HIGH_CONFIDENCE_LEVEL)', self.app_js)
        self.assertIn("resonanceOnly", self.app_js)

    def test_mark_all_read_contract(self):
        self.assertIn('id="btn-mark-all-read"', self.index_html)
        self.assertIn("本页全部标为已读", self.index_html)
        self.assertIn("function markAllRead", self.app_js)
        self.assertIn("function applyMarks", self.app_js)
        self.assertIn('apiPost("/api/state/bulk"', self.app_js)

    def test_mark_all_read_is_local_only_in_static_mode(self):
        segment = self.app_js.split("function applyMarks", 1)[1].split("function markAllRead", 1)[0]
        self.assertIn('state.mode === "static"', segment)
        self.assertLess(segment.index('state.mode === "static"'), segment.index('apiPost("/api/state/bulk"'))

    def test_opml_export_contract(self):
        self.assertIn('id="btn-export-opml"', self.index_html)
        self.assertIn("function buildOpml", self.app_js)
        self.assertIn("function exportOpml", self.app_js)
        self.assertIn("function escapeXml", self.app_js)
        self.assertIn('<opml version="2.0">', self.app_js)
        self.assertIn('source.kind !== "feed"', self.app_js)
        self.assertIn(".opml", self.app_js)
        self.assertIn('byId("btn-export-opml").addEventListener("click", exportOpml)', self.app_js)

    def test_backup_contract(self):
        for element_id in ("btn-export-backup", "btn-import-backup", "backup-file"):
            self.assertIn(f'id="{element_id}"', self.index_html, element_id)
        self.assertIn("function buildBackup", self.app_js)
        self.assertIn("function parseBackup", self.app_js)
        self.assertIn("function importBackupFile", self.app_js)
        self.assertIn("function applyBackup", self.app_js)
        self.assertIn("FileReader", self.app_js)
        self.assertIn('apiPost("/api/state/import"', self.app_js)
        self.assertIn("/api/export/marks.json", self.app_js)

    def test_backup_schema_matches_the_server(self):
        self.assertIn(f'MARKS_BACKUP_SCHEMA = "{server.MARKS_BACKUP_SCHEMA}"', self.server_py)
        self.assertIn(f'var BACKUP_SCHEMA = "{server.MARKS_BACKUP_SCHEMA}"', self.app_js)
        self.assertIn(f'var BACKUP_MAX_ENTRIES = {server.MARKS_BACKUP_MAX_ENTRIES};', self.app_js)

    def test_backup_validation_is_strict_in_the_frontend_too(self):
        parse = self.app_js.split("function parseBackup", 1)[1].split("function applyBackup", 1)[0]
        for token in ("JSON.parse", "Array.isArray", "typeof entry.read !== \"boolean\"",
                      "typeof entry.favorite !== \"boolean\"", "throw new Error"):
            self.assertIn(token, parse, token)

    def test_backup_restore_is_local_only_in_static_mode(self):
        segment = self.app_js.split("function applyBackup", 1)[1].split("function importBackupFile", 1)[0]
        self.assertIn('state.mode === "static"', segment)
        self.assertLess(segment.index('state.mode === "static"'), segment.index('apiPost("/api/state/import"'))

    def test_new_controls_keep_the_zero_cdn_and_no_innerhtml_contract(self):
        for name, content in (("index.html", self.index_html), ("app.js", self.app_js)):
            for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
                self.assertNotIn(forbidden, content, f"{name}: {forbidden}")
        scrubbed = self.app_js.replace("http://www.w3.org/2000/svg", "")
        self.assertIsNone(re.search(r"https?://", scrubbed))

    def test_data_panel_styles_exist(self):
        for token in (".data-actions", ".data-hint", ".visually-hidden"):
            self.assertIn(token, self.styles_css, token)


class CompetitiveAuditDocTests(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(PROJECT_ROOT, name), "r", encoding="utf-8") as handle:
            return handle.read()

    def test_audit_document_covers_competitors_and_pain_points(self):
        path = os.path.join(PROJECT_ROOT, "docs", "COMPETITIVE_AUDIT.md")
        self.assertTrue(os.path.isfile(path), path)
        content = self.read(os.path.join("docs", "COMPETITIVE_AUDIT.md"))
        for token in ("TrendRadar", "RSSHub", "TLDR", "Hacker News", "跨源共振", "OPML", "高置信"):
            self.assertIn(token, content, token)

    def test_readme_is_a_cover_page_with_the_public_url(self):
        readme = self.read("README.md")
        self.assertIn("https://2687386380-afk.github.io/ai-pulse/", readme)
        self.assertIn("2 步本地运行", readme)
        self.assertIn("python server.py", readme)

    def test_readme_compares_against_competitors(self):
        readme = self.read("README.md")
        for token in ("TrendRadar", "RSSHub", "TLDR AI", "跨源共振", "OPML"):
            self.assertIn(token, readme, token)

    def test_readme_documents_the_new_capabilities(self):
        readme = self.read("README.md")
        for token in ("仅看高置信共振", "本页全部标为已读", "/api/export/opml",
                      "/api/export/marks.json", "/api/state/bulk", "/api/state/import",
                      "ai-pulse-marks/1", "docs/COMPETITIVE_AUDIT.md"):
            self.assertIn(token, readme, token)


# ---------------------------------------------------------------------------
# 一线 Builders 信源 / Agent Skill / llms.txt
# ---------------------------------------------------------------------------

BUILDER_FEED_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
  <channel>
    <title>Builder Lab</title>
    <link>https://builder.test/</link>
    <item>
      <title>How we ship agent evals in production</title>
      <link>https://builder.test/posts/agent-evals</link>
      <description><![CDATA[<p>Notes from a real <b>agent</b> eval pipeline.</p>]]></description>
      <pubDate>Thu, 10 Dec 2026 09:00:00 GMT</pubDate>
      <dc:creator>Builder</dc:creator>
    </item>
  </channel>
</rss>
"""


class BuilderSourceTests(unittest.TestCase):
    """新增的一线 Builder 信源：注册、前端可见性与解析契约。"""

    @classmethod
    def setUpClass(cls):
        cls.builders = [
            source for source in server.BUILTIN_SOURCES if source.get("category") == "builders"
        ]

    def read_public(self, name):
        with open(os.path.join(PROJECT_ROOT, "public", name), "r", encoding="utf-8") as handle:
            return handle.read()

    def test_verified_builder_feeds_are_registered(self):
        self.assertGreaterEqual(len(self.builders), 3)
        self.assertLessEqual(len(self.builders), 5)
        urls = {source["url"] for source in self.builders}
        for url in (
            "https://www.latent.space/feed",
            "https://lilianweng.github.io/index.xml",
            "https://magazine.sebastianraschka.com/feed",
            "https://eugeneyan.com/rss/",
            "https://www.interconnects.ai/feed",
        ):
            self.assertIn(url, urls, url)

        ids = [source["id"] for source in self.builders]
        self.assertEqual(len(ids), len(set(ids)))
        for source in self.builders:
            self.assertEqual(source["kind"], "feed")
            self.assertRegex(source["url"], r"^https://")
            self.assertRegex(source["site"], r"^https://")
            self.assertTrue(source["name"])

    def test_builder_category_is_labelled_in_server_and_frontend(self):
        self.assertIn("builders", server.CATEGORY_LABELS)
        label = server.CATEGORY_LABELS["builders"]
        self.assertIn(f'builders: "{label}"', self.read_public("app.js"))
        self.assertIn(".badge-builders", self.read_public("styles.css"))

    def test_builder_feed_is_parsed_with_its_own_attribution(self):
        source = self.builders[0]
        items = server.parse_feed(BUILDER_FEED_SAMPLE.encode("utf-8"), source, FIXED_NOW)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["title"], "How we ship agent evals in production")
        self.assertEqual(item["category"], "builders")
        self.assertEqual(item["source_id"], source["id"])
        self.assertEqual(item["source_name"], source["name"])
        self.assertEqual(item["link"], "https://builder.test/posts/agent-evals")
        self.assertEqual(
            item["published_ts"], server.parse_timestamp("Thu, 10 Dec 2026 09:00:00 GMT")
        )
        self.assertNotIn("<b>", item["summary"])

    def test_builder_items_never_create_a_resonance_layer(self):
        items = [make_item("Agent eval pipeline", "builders", published_ts=FIXED_NOW)]
        result = server.compute_resonance(items, now=FIXED_NOW)
        self.assertEqual([layer["key"] for layer in result["layers"]], ["company", "hn", "arxiv"])
        self.assertEqual(result["topics"], [])
        self.assertEqual(result["summary"]["triple"], 0)
        self.assertEqual(result["summary"]["double"], 0)

    def test_briefing_has_a_builder_section(self):
        tmpdir = tempfile.mkdtemp(prefix="ai-pulse-builders-")
        self.addCleanup(shutil.rmtree, tmpdir, ignore_errors=True)
        source = dict(self.builders[0], url="https://mock.test/builders.xml")
        aggregator = server.Aggregator(
            db_path=os.path.join(tmpdir, "test.db"),
            sources=[source],
            fetcher=FakeFetcher({"https://mock.test/builders.xml": BUILDER_FEED_SAMPLE.encode("utf-8")}),
        )
        aggregator.refresh(now=FIXED_NOW)
        markdown = aggregator.briefing_markdown(hours=0)
        self.assertIn(f"## {server.CATEGORY_LABELS['builders']}", markdown)
        self.assertIn("How we ship agent evals in production", markdown)


class AgentSkillTests(unittest.TestCase):
    """skills/ai-pulse/SKILL.md 必须符合 agentskills 开放规范。"""

    @classmethod
    def setUpClass(cls):
        cls.directory = os.path.join(PROJECT_ROOT, "skills", "ai-pulse")
        cls.path = os.path.join(cls.directory, "SKILL.md")
        with open(cls.path, "r", encoding="utf-8") as handle:
            cls.content = handle.read()

    def parse(self):
        match = re.match(r"^---\n(.*?)\n---\n(.*)$", self.content, re.DOTALL)
        self.assertIsNotNone(match, "SKILL.md 必须以 YAML frontmatter 开头")
        fields = {}
        for line in match.group(1).splitlines():
            if not line.strip():
                continue
            key, _, value = line.partition(":")
            fields[key.strip()] = value.strip()
        return fields, match.group(2)

    def test_skill_file_lives_in_a_matching_directory(self):
        self.assertTrue(os.path.isfile(self.path), self.path)
        self.assertEqual(os.path.basename(self.directory), "ai-pulse")

    def test_frontmatter_declares_name_and_description(self):
        fields, _ = self.parse()
        self.assertEqual(fields.get("name"), "ai-pulse")
        self.assertRegex(fields["name"], r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
        self.assertLessEqual(len(fields["name"]), 64)

        description = fields.get("description", "")
        self.assertTrue(description)
        self.assertLessEqual(len(description), 1024)
        self.assertTrue(
            any(trigger in description for trigger in ("要闻", "简报", "情报", "热点")),
            "description 必须写清触发时机",
        )
        self.assertEqual(
            set(fields) - {"name", "description", "license", "allowed-tools", "metadata"},
            set(),
            "frontmatter 含有规范外的字段",
        )

    def test_body_teaches_agents_how_to_consume_the_snapshot(self):
        _, body = self.parse()
        self.assertIn("https://2687386380-afk.github.io/ai-pulse/data/snapshot.json", body)
        self.assertIn("llms.txt", body)
        self.assertIn("curl -sL", body)
        for token in ("官宣", "社区", "论文", "builders", "generated_at", "编造"):
            self.assertIn(token, body, token)

    def test_skill_has_no_hardcoded_machine_paths(self):
        pattern = re.compile(r"[A-Za-z]:[\\/]{1,2}(Users|Windows|msys64)", re.IGNORECASE)
        self.assertIsNone(pattern.search(self.content))


class LlmsTxtExportTests(unittest.TestCase):
    """scripts/export_snapshot.py 每次导出快照时必须同步生成合规的 llms.txt。"""

    @classmethod
    def setUpClass(cls):
        path = os.path.join(PROJECT_ROOT, "scripts", "export_snapshot.py")
        spec = importlib.util.spec_from_file_location("ai_pulse_export_snapshot_llms", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        cls.module = module

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="ai-pulse-llms-")
        self.addCleanup(shutil.rmtree, self.tmpdir, ignore_errors=True)
        self.output = os.path.join(self.tmpdir, "public", "data", "snapshot.json")
        self.llms = os.path.join(self.tmpdir, "public", "llms.txt")

    def run_export(self, **kwargs):
        params = {
            "output": self.output,
            "sources": [dict(source) for source in TEST_SOURCES],
            "fetcher": FakeFetcher(default_routes()),
            "now": FIXED_NOW,
        }
        params.update(kwargs)
        return self.module.export(**params)

    def read(self, path):
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()

    def test_default_path_is_the_site_root(self):
        self.assertEqual(
            os.path.normpath(self.module.default_llms_path(self.module.DEFAULT_OUTPUT)),
            os.path.normpath(os.path.join(PROJECT_ROOT, "public", "llms.txt")),
        )
        self.assertEqual(
            os.path.basename(self.module.default_llms_path(os.path.join(PROJECT_ROOT, "out.json"))),
            "llms.txt",
        )

    def test_export_writes_llms_txt_atomically(self):
        result = self.run_export()
        self.assertEqual(os.path.normpath(result["llms_path"]), os.path.normpath(self.llms))
        self.assertTrue(os.path.isfile(self.llms))
        self.assertFalse(os.path.exists(self.llms + ".tmp"))
        self.assertEqual(os.listdir(os.path.dirname(self.output)), ["snapshot.json"])

    def test_document_follows_the_llmstxt_structure(self):
        self.run_export()
        text = self.read(self.llms)
        lines = text.splitlines()

        self.assertEqual(lines[0], "# AI Pulse")
        self.assertTrue(any(line.startswith("> ") for line in lines[:6]))
        self.assertGreaterEqual(len([line for line in lines if line.startswith("## ")]), 2)

        entries = [line for line in lines if line.startswith("- ")]
        self.assertTrue(entries)
        for entry in entries:
            self.assertRegex(entry, r"^- \[[^\]]+\]\(")
            self.assertRegex(entry, r"\): .+")
            self.assertIn("https://", entry)

        self.assertIn(self.module.SNAPSHOT_URL, text)
        self.assertIn("SKILL.md", text)
        self.assertIn(self.module.SKILL_URL, text)

        with open(self.output, "r", encoding="utf-8") as handle:
            snapshot = json.load(handle)
        top_topic = snapshot["resonance"]["topics"][0]["topic"]
        self.assertIn(top_topic, text)
        self.assertIn(snapshot["generated_at"], text)

    def test_document_carries_no_private_data(self):
        self.run_export()
        text = self.read(self.llms)
        for token in ("is_read", "is_favorite", "user_state", "private.test", "Secret agent roadmap"):
            self.assertNotIn(token, text)

    def test_document_degrades_gracefully_without_topics(self):
        text = self.module.build_llms_txt(
            {"generated_at": server.to_iso(FIXED_NOW), "items": [], "sources": [], "resonance": {"topics": []}}
        )
        self.assertTrue(text.startswith("# AI Pulse"))
        self.assertIn("暂无共振话题", text)

    def test_links_with_parentheses_stay_parseable(self):
        snapshot = {
            "generated_at": server.to_iso(FIXED_NOW),
            "items": [],
            "sources": [],
            "resonance": {
                "topics": [
                    {
                        "topic": "Agent (v2)",
                        "level": 3,
                        "level_label": "3/3 三层共振 · 高置信信号",
                        "layers": {
                            "company": {
                                "count": 1,
                                "items": [
                                    {"title": "Weird [title]", "link": "https://builder.test/a(b)"}
                                ],
                            }
                        },
                    }
                ]
            },
        }
        text = self.module.build_llms_txt(snapshot)
        self.assertIn("(<https://builder.test/a(b)>)", text)
        self.assertIn("Weird (title)", text)

    def test_public_entry_points_are_https_and_keyless(self):
        self.assertTrue(self.module.SNAPSHOT_URL.startswith("https://"))
        self.assertIn("data/snapshot.json", self.module.SNAPSHOT_URL)
        self.assertTrue(self.module.SKILL_URL.startswith("https://"))
        self.assertTrue(self.module.SKILL_URL.endswith("skills/ai-pulse/SKILL.md"))


class PublicLlmsTxtTests(unittest.TestCase):
    """已发布的 public/llms.txt 与 index.html 的 alternate 契约。"""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(PROJECT_ROOT, "public", "llms.txt"), "r", encoding="utf-8") as handle:
            cls.llms_txt = handle.read()
        with open(os.path.join(PROJECT_ROOT, "public", "index.html"), "r", encoding="utf-8") as handle:
            cls.index_html = handle.read()

    def test_published_document_is_valid(self):
        lines = self.llms_txt.splitlines()
        self.assertEqual(lines[0], "# AI Pulse")
        self.assertTrue(any(line.startswith("> ") for line in lines[:6]))
        self.assertGreaterEqual(len([line for line in lines if line.startswith("## ")]), 2)
        self.assertIn("https://2687386380-afk.github.io/ai-pulse/data/snapshot.json", self.llms_txt)
        self.assertIn("skills/ai-pulse/SKILL.md", self.llms_txt)

    def test_index_declares_the_markdown_alternate(self):
        self.assertIn(
            '<link rel="alternate" type="text/markdown" href="./llms.txt">', self.index_html
        )

    def test_alternate_link_stays_relative_and_offline(self):
        head = self.index_html.split("<head>", 1)[1].split("</head>", 1)[0]
        scrubbed = head.replace("http://www.w3.org/2000/svg", "")
        self.assertIsNone(re.search(r"https?://", scrubbed))


if __name__ == "__main__":
    unittest.main(verbosity=2)
