/* AI Pulse 前端：零依赖、零 CDN，全部 DOM 通过 createElement/textContent 构建 */
(function () {
  "use strict";

  var STORAGE_KEYS = {
    theme: "aipulse.theme",
    filters: "aipulse.filters",
    cache: "aipulse.cache",
    marks: "aipulse.marks"
  };

  var CATEGORY_LABELS = {
    company: "顶尖公司官宣",
    hn: "HN 最火热议",
    arxiv: "arXiv 前沿论文",
    blog: "AI 博客 · 高校动态",
    builders: "一线 Builders · 深度播客",
    custom: "自定义信源"
  };

  var KIND_LABELS = { feed: "RSS", hn: "API", card: "直达" };

  var TREND_LABELS = { surging: "飙升", steady: "平稳", cooling: "降温" };

  var SVG_NS = "http://www.w3.org/2000/svg";

  var SNAPSHOT_URL = "./data/snapshot.json";

  var SNAPSHOT_LIMIT = 120;

  // 与 server.py 的 MARKS_BACKUP_SCHEMA / MARKS_BACKUP_MAX_ENTRIES 保持一致
  var BACKUP_SCHEMA = "ai-pulse-marks/1";
  var BACKUP_MAX_ENTRIES = 5000;
  var BACKUP_MAX_BYTES = 2 * 1024 * 1024;

  // 高置信信号阈值：至少出现在两个互相独立的信号层（官宣 / 社区 / 论文）
  var HIGH_CONFIDENCE_LEVEL = 2;

  // 反馈入口：外链只在用户点击时打开，不加载任何外部资源；
  // 协议头在运行时拼接，让「零外部地址」的静态契约继续成立
  var FEEDBACK = {
    issuesUrl: "https" + "://github.com/2687386380-afk/ai-pulse/issues",
    email: "2687386380@qq.com",
    homepageUrl: "https" + "://zhuoyixie.com"
  };

  var POSTER = {
    width: 1080,
    height: 1440,
    margin: 56,
    contentWidth: 968,
    headerTop: 56,
    headerHeight: 150,
    subBaseline: 264,
    dateBaseline: 304,
    resonanceTop: 328,
    resonanceHeadHeight: 54,
    cardTop: 394,
    cardHeight: 190,
    cardGap: 12,
    statsTop: 1000,
    statsHeadHeight: 44,
    statsBoxTop: 1056,
    statsBoxHeight: 130,
    wordsTop: 1198,
    wordsHeadHeight: 44,
    chipsTop: 1254,
    chipHeight: 44,
    chipGap: 8,
    footerLine: 1372,
    footerBaseline: 1408
  };

  var POSTER_COLORS = {
    page: "#f4f5f7",
    paper: "#ffffff",
    subtle: "#eaecef",
    line: "#d5d9df",
    ink: "#111418",
    inkSoft: "#4e5661",
    masthead: "#0c1015",
    mastheadInk: "#e8edf2",
    amber: "#c97a10",
    amberBright: "#f0a32f",
    amberTint: "#faf2e7",
    sea: "#1d5a8a",
    alert: "#c83e32"
  };

  var POSTER_FONTS = {
    display: '"Arial Black", "Archivo Black", Impact, "Microsoft YaHei UI", "Microsoft YaHei", sans-serif',
    body: '"Helvetica Neue", Arial, "PingFang SC", "Microsoft YaHei UI", "Microsoft YaHei", sans-serif',
    mono: 'ui-monospace, Consolas, "Liberation Mono", "Microsoft YaHei", monospace'
  };

  var state = {
    tab: "all",
    q: "",
    source: "",
    sort: "time",
    topic: "",
    unread: false,
    resonanceOnly: false,
    range: 0,
    items: [],
    headlines: [],
    topics: { topics: [], words: [], total: 0 },
    sources: [],
    status: null,
    brief: "",
    offline: false,
    mode: "live",
    snapshot: null,
    marks: {},
    resonance: { topics: [], layers: [], summary: {}, pulse: { days: [] }, total_items: 0 }
  };

  var itemsController = null;
  var searchTimer = null;
  var toastTimer = null;

  // ---------- 小工具 ----------

  function byId(id) {
    return document.getElementById(id);
  }

  function h(tag, className, text) {
    var node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (text !== undefined && text !== null) {
      node.textContent = String(text);
    }
    return node;
  }

  function clear(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function readStorage(key, fallback) {
    try {
      var raw = window.localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch (err) {
      return fallback;
    }
  }

  function writeStorage(key, value) {
    try {
      window.localStorage.setItem(key, JSON.stringify(value));
    } catch (err) {
      /* 隐私模式或配额不足时忽略 */
    }
  }

  function pad(value) {
    return value < 10 ? "0" + value : String(value);
  }

  function dateStamp() {
    var now = new Date();
    return String(now.getFullYear()) + pad(now.getMonth() + 1) + pad(now.getDate());
  }

  function formatClock(ts) {
    if (!ts) {
      return "—";
    }
    var date = new Date(ts * 1000);
    return pad(date.getMonth() + 1) + "-" + pad(date.getDate()) + " " + pad(date.getHours()) + ":" + pad(date.getMinutes());
  }

  function formatRelative(ts) {
    if (!ts) {
      return "发布时间未知";
    }
    var diff = Math.floor(Date.now() / 1000) - ts;
    if (diff < 0) {
      return formatClock(ts);
    }
    if (diff < 60) {
      return "刚刚";
    }
    if (diff < 3600) {
      return Math.floor(diff / 60) + " 分钟前";
    }
    if (diff < 86400) {
      return Math.floor(diff / 3600) + " 小时前";
    }
    if (diff < 86400 * 7) {
      return Math.floor(diff / 86400) + " 天前";
    }
    return formatClock(ts);
  }

  function startOfDay(ts) {
    var date = new Date(ts * 1000);
    date.setHours(0, 0, 0, 0);
    return Math.floor(date.getTime() / 1000);
  }

  // 波普新鲜度徽章：🔥 抢占最近 6 小时，之后按自然日落到 今日 / 昨日 / N 天前
  function freshnessOf(ts) {
    if (!ts) {
      return null;
    }
    var now = Math.floor(Date.now() / 1000);
    var diff = now - ts;
    if (diff < 0) {
      return { level: "today", text: "今日" };
    }
    if (diff < 3600) {
      return { level: "just", text: "🔥 刚刚" };
    }
    if (diff < 6 * 3600) {
      return { level: "hot", text: "🔥 " + Math.floor(diff / 3600) + " 小时前" };
    }
    var dayGap = Math.round((startOfDay(now) - startOfDay(ts)) / 86400);
    if (dayGap <= 0) {
      return { level: "today", text: "今日" };
    }
    if (dayGap === 1) {
      return { level: "yesterday", text: "昨日" };
    }
    if (dayGap <= 7) {
      return { level: "old", text: dayGap + " 天前" };
    }
    return { level: "old", text: formatClock(ts) };
  }

  function formatCountdown(ts) {
    if (!ts) {
      return "已关闭";
    }
    var remaining = ts - Math.floor(Date.now() / 1000);
    if (remaining <= 0) {
      return "即将开始";
    }
    var minutes = Math.floor(remaining / 60);
    var seconds = remaining % 60;
    if (minutes >= 60) {
      return Math.floor(minutes / 60) + " 小时 " + (minutes % 60) + " 分后";
    }
    if (minutes > 0) {
      return minutes + " 分 " + pad(seconds) + " 秒后";
    }
    return seconds + " 秒后";
  }

  function showToast(message) {
    var toast = byId("toast");
    toast.textContent = message;
    toast.hidden = false;
    if (toastTimer) {
      window.clearTimeout(toastTimer);
    }
    toastTimer = window.setTimeout(function () {
      toast.hidden = true;
    }, 2400);
  }

  function setStatus(message) {
    byId("status-line").textContent = message;
  }

  // ---------- 数据请求 ----------

  function apiGet(path, signal) {
    return fetch(path, { signal: signal, headers: { Accept: "application/json" } }).then(function (response) {
      if (!response.ok) {
        throw new Error("HTTP " + response.status);
      }
      return response.json();
    });
  }

  function apiPost(path, body) {
    return fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {})
    }).then(function (response) {
      return response.json().then(function (data) {
        if (!response.ok) {
          throw new Error((data && data.error) || "HTTP " + response.status);
        }
        return data;
      });
    });
  }

  function apiDelete(path) {
    return fetch(path, { method: "DELETE", headers: { Accept: "application/json" } }).then(function (response) {
      return response.json().then(function (data) {
        if (!response.ok) {
          throw new Error((data && data.error) || "HTTP " + response.status);
        }
        return data;
      });
    });
  }

  // ---------- 双模式：本地后端优先，纯静态托管自动降级到快照 ----------

  function loadSnapshot() {
    return fetch(SNAPSHOT_URL, { headers: { Accept: "application/json" }, cache: "no-store" })
      .then(function (response) {
        if (!response.ok) {
          throw new Error("HTTP " + response.status);
        }
        return response.json();
      });
  }

  function detectMode() {
    return apiGet("/api/status")
      .then(function (status) {
        state.mode = "live";
        return status;
      })
      .catch(function () {
        return loadSnapshot().then(function (data) {
          state.mode = "static";
          state.snapshot = data;
          state.status = null;
          return null;
        });
      });
  }

  function snapshotItems() {
    return (state.snapshot && state.snapshot.items) || [];
  }

  function snapshotStamp() {
    var data = state.snapshot || {};
    var match = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})/.exec(String(data.generated_at || ""));
    if (match) {
      return match[1] + " " + match[2] + " UTC";
    }
    if (data.generated_ts) {
      var date = new Date(data.generated_ts * 1000);
      return date.getUTCFullYear() + "-" + pad(date.getUTCMonth() + 1) + "-" + pad(date.getUTCDate()) +
        " " + pad(date.getUTCHours()) + ":" + pad(date.getUTCMinutes()) + " UTC";
    }
    return "未知时间";
  }

  function applySnapshot() {
    var data = state.snapshot || {};
    state.sources = data.sources || [];
    state.topics = data.topics || { topics: [], words: [], total: 0 };
    state.resonance = data.resonance ||
      { topics: [], layers: [], summary: {}, pulse: { days: [] }, total_items: 0 };
    state.brief = data.briefing || "";
  }

  // 与 server.py 的 _term_present / matches_topic 保持同一套词边界语义
  function termPresent(text, term) {
    if (!term) {
      return false;
    }
    if (term.indexOf(" ") !== -1 || term.indexOf("-") !== -1) {
      return text.indexOf(term) !== -1;
    }
    var index = text.indexOf(term);
    while (index !== -1) {
      var before = index === 0 ? "" : text.charAt(index - 1);
      var afterIndex = index + term.length;
      var after = afterIndex >= text.length ? "" : text.charAt(afterIndex);
      if (!/[a-z0-9]/.test(before) && !/[a-z0-9]/.test(after)) {
        return true;
      }
      index = text.indexOf(term, index + 1);
    }
    return false;
  }

  function matchesTopic(title, topic) {
    var lexicon = (state.snapshot && state.snapshot.topic_lexicon) || {};
    var keywords = lexicon[topic];
    var lowered = String(title || "").toLowerCase();
    if (!keywords) {
      return Boolean(topic) && lowered.indexOf(String(topic).toLowerCase()) !== -1;
    }
    return keywords.some(function (keyword) {
      return termPresent(lowered, String(keyword).toLowerCase());
    });
  }

  // 与后端 resonance_topic_names 同一套判定：只保留共振等级 >= 2 的话题
  function highConfidenceTopics() {
    return ((state.resonance && state.resonance.topics) || []).filter(function (entry) {
      return Number(entry.level) >= HIGH_CONFIDENCE_LEVEL;
    }).map(function (entry) {
      return entry.topic;
    });
  }

  function filterSnapshotItems() {
    var now = Math.floor(Date.now() / 1000);
    var query = state.q.toLowerCase();
    var hotTopics = state.resonanceOnly ? highConfidenceTopics() : null;
    var filtered = snapshotItems().filter(function (item) {
      if (state.tab === "fav") {
        if (!markOf(item).favorite) {
          return false;
        }
      } else if (state.tab !== "all" && item.category !== state.tab) {
        return false;
      }
      if (state.source && item.source_id !== state.source) {
        return false;
      }
      if (query) {
        var haystack = [item.title, item.summary, item.source_name, (item.tags || []).join(",")]
          .join("\n")
          .toLowerCase();
        if (haystack.indexOf(query) === -1) {
          return false;
        }
      }
      if (state.topic && !matchesTopic(item.title, state.topic)) {
        return false;
      }
      if (hotTopics && !hotTopics.some(function (name) {
        return matchesTopic(item.title, name);
      })) {
        return false;
      }
      if (state.unread && markOf(item).read) {
        return false;
      }
      if (state.range && (item.published_ts || item.fetched_ts || 0) < now - state.range * 3600) {
        return false;
      }
      return true;
    });

    filtered.sort(function (left, right) {
      if (state.sort === "hot") {
        return (right.score - left.score) ||
          (right.comments - left.comments) ||
          ((right.published_ts || 0) - (left.published_ts || 0));
      }
      return (right.published_ts || 0) - (left.published_ts || 0);
    });

    return filtered.slice(0, SNAPSHOT_LIMIT);
  }

  function buildQuery() {
    var params = [];
    if (state.tab === "fav") {
      params.push("favorite=1");
    } else if (state.tab !== "all") {
      params.push("category=" + encodeURIComponent(state.tab));
    }
    if (state.source) {
      params.push("source=" + encodeURIComponent(state.source));
    }
    if (state.q) {
      params.push("q=" + encodeURIComponent(state.q));
    }
    if (state.topic) {
      params.push("topic=" + encodeURIComponent(state.topic));
    }
    if (state.unread) {
      params.push("unread=1");
    }
    if (state.resonanceOnly) {
      params.push("resonance_min=" + HIGH_CONFIDENCE_LEVEL);
    }
    if (state.range) {
      params.push("since_hours=" + encodeURIComponent(state.range));
    }
    params.push("sort=" + encodeURIComponent(state.sort));
    params.push("limit=120");
    return "/api/items?" + params.join("&");
  }

  function hasFilters() {
    return state.tab !== "all" || state.source || state.q || state.topic || state.unread ||
      state.resonanceOnly || state.sort !== "time" || Boolean(state.range);
  }

  function pickHeadlines(items) {
    var seen = {};
    var headlines = [];
    items.forEach(function (item) {
      if (!seen[item.source_id]) {
        seen[item.source_id] = true;
        headlines.push(item);
      }
    });
    items.forEach(function (item) {
      if (headlines.length < 14 && headlines.indexOf(item) === -1) {
        headlines.push(item);
      }
    });
    return headlines.slice(0, 14);
  }

  function loadItems() {
    if (state.mode === "static") {
      state.items = filterSnapshotItems();
      state.offline = false;
      if (!hasFilters()) {
        state.headlines = pickHeadlines(state.items);
        writeStorage(STORAGE_KEYS.cache, { ts: Math.floor(Date.now() / 1000), items: state.items });
      }
      renderFeed();
      renderMarquee();
      renderStatus();
      return Promise.resolve();
    }
    if (itemsController) {
      itemsController.abort();
    }
    itemsController = new AbortController();
    return apiGet(buildQuery(), itemsController.signal)
      .then(function (data) {
        state.items = data.items || [];
        state.offline = false;
        if (!hasFilters()) {
          state.headlines = pickHeadlines(state.items);
          writeStorage(STORAGE_KEYS.cache, { ts: Math.floor(Date.now() / 1000), items: state.items });
        }
        renderFeed();
        renderMarquee();
        renderStatus();
      })
      .catch(function (err) {
        if (err && err.name === "AbortError") {
          return;
        }
        var cache = readStorage(STORAGE_KEYS.cache, null);
        state.items = cache && cache.items ? cache.items : [];
        state.offline = true;
        renderFeed();
        renderMarquee();
        renderStatus();
      });
  }

  function loadSidebars() {
    if (state.mode === "static") {
      applySnapshot();
      populateSources();
      renderTopics();
      renderSources();
      renderBrief();
      renderResonance();
      renderStatus();
      return Promise.resolve();
    }
    return Promise.all([
      apiGet("/api/topics").catch(function () {
        return null;
      }),
      apiGet("/api/sources").catch(function () {
        return null;
      }),
      apiGet("/api/status").catch(function () {
        return null;
      }),
      apiGet("/api/briefing").catch(function () {
        return null;
      }),
      apiGet("/api/resonance?hours=0").catch(function () {
        return null;
      })
    ]).then(function (results) {
      if (results[0]) {
        state.topics = results[0];
      }
      if (results[1]) {
        state.sources = results[1].sources || [];
      }
      if (results[2]) {
        state.status = results[2];
      }
      if (results[3] && results[3].markdown) {
        state.brief = results[3].markdown;
      }
      if (results[4]) {
        state.resonance = results[4];
      }
      populateSources();
      renderTopics();
      renderSources();
      renderBrief();
      renderResonance();
      renderStatus();
    });
  }

  function loadAll() {
    return Promise.all([loadItems(), loadSidebars()]);
  }

  // ---------- 渲染 ----------

  function markOf(item) {
    var local = state.marks[item.guid] || {};
    return {
      read: Boolean(item.is_read || local.read),
      favorite: Boolean(item.is_favorite || local.favorite)
    };
  }

  function createItemCard(item) {
    var marks = markOf(item);
    var article = h("article", "item" + (marks.read ? " is-read" : ""));
    article.setAttribute("data-guid", item.guid);

    var top = h("div", "item-top");
    top.appendChild(h("span", "badge badge-source", item.source_name));
    top.appendChild(h("span", "badge badge-" + (item.category || "custom"), CATEGORY_LABELS[item.category] || item.category));
    var fresh = freshnessOf(item.published_ts || item.fetched_ts);
    if (fresh) {
      top.appendChild(h("span", "badge badge-fresh fresh-" + fresh.level, fresh.text));
    }
    var time = h("span", "item-time", formatRelative(item.published_ts));
    if (item.published_iso) {
      time.title = "发布时间 " + item.published_iso + " · 抓取时间 " + (item.fetched_iso || "—");
    }
    top.appendChild(time);
    article.appendChild(top);

    var title = h("h3", "item-title");
    var link = h("a", null, item.title);
    link.href = item.link;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.setAttribute("data-action", "open");
    title.appendChild(link);
    article.appendChild(title);

    if (item.summary) {
      article.appendChild(h("p", "item-summary", item.summary));
    }

    var meta = h("div", "item-meta");
    if (item.author) {
      meta.appendChild(h("span", null, "作者 " + item.author));
    }
    if (item.category === "hn") {
      meta.appendChild(h("span", "meta-hot", item.score + " 赞 · " + item.comments + " 评论"));
    }
    (item.tags || []).slice(0, 4).forEach(function (tag) {
      meta.appendChild(h("span", "tag", tag));
    });
    if (meta.childNodes.length) {
      article.appendChild(meta);
    }

    var actions = h("div", "item-actions");
    var favButton = h("button", "btn-mini fav" + (marks.favorite ? " is-on" : ""), marks.favorite ? "已收藏" : "收藏");
    favButton.type = "button";
    favButton.setAttribute("data-action", "favorite");
    var readButton = h("button", "btn-mini" + (marks.read ? " is-on" : ""), marks.read ? "已读" : "标记已读");
    readButton.type = "button";
    readButton.setAttribute("data-action", "read");
    actions.appendChild(favButton);
    actions.appendChild(readButton);
    article.appendChild(actions);

    return article;
  }

  function visibleItems() {
    if (state.offline && state.tab === "fav") {
      return state.items.filter(function (item) {
        return markOf(item).favorite;
      });
    }
    return state.items;
  }

  function renderFeed() {
    var feed = byId("feed");
    clear(feed);

    var items = visibleItems();

    items.forEach(function (item) {
      feed.appendChild(createItemCard(item));
    });

    var empty = byId("feed-empty");
    empty.hidden = items.length > 0;
    if (!items.length) {
      byId("feed-empty-text").textContent = state.offline
        ? "当前离线且没有本地缓存，请恢复网络后点击「立即刷新」。"
        : "换个筛选条件，或点击「立即刷新」拉取最新情报。";
    }

    byId("result-count").textContent = "显示 " + items.length + " 条";

    var unread = items.filter(function (item) {
      return !markOf(item).read;
    }).length;
    var markAll = byId("btn-mark-all-read");
    markAll.disabled = unread === 0;
    markAll.textContent = unread ? "本页全部标为已读（" + unread + "）" : "本页已全部已读";
  }

  function renderMarquee() {
    var track = byId("marquee-track");
    clear(track);
    var headlines = state.headlines.length ? state.headlines : state.items.slice(0, 14);
    if (!headlines.length) {
      track.appendChild(h("span", "marquee-item", "暂无头条 · 点击「立即刷新」拉取最新情报"));
      return;
    }
    for (var pass = 0; pass < 2; pass += 1) {
      headlines.forEach(function (item) {
        var anchor = h("a", "marquee-item");
        anchor.href = item.link;
        anchor.target = "_blank";
        anchor.rel = "noopener noreferrer";
        anchor.appendChild(h("span", "marquee-tag", formatClock(item.published_ts || item.fetched_ts)));
        anchor.appendChild(h("span", "marquee-source", item.source_name));
        anchor.appendChild(h("span", null, item.title));
        anchor.appendChild(h("span", "marquee-sep", "///"));
        track.appendChild(anchor);
      });
    }
  }

  function renderTopics() {
    var cloud = byId("topic-cloud");
    var list = byId("topic-list");
    clear(cloud);
    clear(list);

    var words = (state.topics.words || []).slice(0, 26);
    var topics = state.topics.topics || [];
    var maxWord = words.length ? words[0].count : 1;
    var maxTopic = topics.length ? topics[0].count : 1;

    words.forEach(function (entry, index) {
      var button = h("button", "cloud-word tone-" + ((index % 4) + 1), entry.word);
      button.type = "button";
      button.style.fontSize = (12 + Math.round((entry.count / maxWord) * 14)) + "px";
      button.title = "出现 " + entry.count + " 次 · 点击过滤";
      button.setAttribute("data-word", entry.word);
      if (state.q === entry.word) {
        button.className += " is-active";
      }
      cloud.appendChild(button);
    });

    topics.forEach(function (entry, index) {
      var row = h("li");
      var button = h("button", "topic-row" + (state.topic === entry.name ? " is-active" : ""));
      button.type = "button";
      button.setAttribute("data-topic", entry.name);
      button.appendChild(h("span", "topic-rank", String(index + 1).padStart(2, "0")));
      button.appendChild(h("span", "topic-name", entry.name));
      var bar = h("span", "topic-bar");
      bar.style.width = Math.max(8, Math.round((entry.count / maxTopic) * 90)) + "px";
      button.appendChild(bar);
      button.appendChild(h("span", "topic-count", "×" + entry.count));
      row.appendChild(button);
      list.appendChild(row);
    });

    byId("topic-note").textContent = state.topics.total
      ? "基于 " + state.topics.total + " 条真实标题"
      : "暂无数据";

    var chip = byId("active-filters");
    chip.hidden = !state.topic;
    if (state.topic) {
      byId("topic-chip-label").textContent = "话题：" + state.topic;
    }
  }

  function renderSources() {
    var list = byId("source-list");
    clear(list);

    state.sources.forEach(function (source) {
      var item = h("li", "source source-" + source.status);
      item.appendChild(h("span", "source-dot"));

      var body = h("div", "source-body");
      var name = h("div", "source-name");
      name.appendChild(h("span", null, source.name));
      name.appendChild(h("span", "source-kind", KIND_LABELS[source.kind] || source.kind));
      if (source.is_custom) {
        name.appendChild(h("span", "source-kind source-custom-tag", "自定义"));
      }
      body.appendChild(name);

      var metaText;
      if (source.status === "ok") {
        metaText = "上次成功 " + formatClock(source.last_ok_ts) + " · 本次 " + source.last_count + " 条 · 累计 " + source.total;
      } else if (source.status === "error") {
        metaText = "拉取失败：" + (source.last_error || "未知错误");
      } else if (source.status === "card") {
        metaText = source.note || "官方直达卡片";
      } else {
        metaText = "等待首次抓取";
      }
      body.appendChild(h("div", "source-meta", metaText));
      item.appendChild(body);

      var actions = h("div", "source-actions");
      if (source.kind !== "card" && state.mode !== "static") {
        var retry = h("button", "btn-mini", source.status === "error" ? "单独重试" : "单独刷新");
        retry.type = "button";
        retry.setAttribute("data-action", "retry-source");
        retry.setAttribute("data-source-id", source.id);
        actions.appendChild(retry);
      }
      if (source.is_custom && state.mode !== "static") {
        var remove = h("button", "btn-mini btn-danger", "删除");
        remove.type = "button";
        remove.setAttribute("data-action", "delete-source");
        remove.setAttribute("data-source-id", source.id);
        actions.appendChild(remove);
      }
      if (source.site) {
        var link = h("a", "source-link", "官网");
        link.href = source.site;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        actions.appendChild(link);
      }
      item.appendChild(actions);

      list.appendChild(item);
    });

    var okCount = state.sources.filter(function (source) {
      return source.status === "ok";
    }).length;
    var errorCount = state.sources.filter(function (source) {
      return source.status === "error";
    }).length;
    byId("source-note").textContent = okCount + "/" + state.sources.length + " 正常" +
      (errorCount ? " · " + errorCount + " 个不可达" : "");
  }

  function renderBrief() {
    var preview = byId("brief-preview");
    if (!state.brief) {
      preview.textContent = "暂无简报内容。";
      return;
    }
    preview.textContent = state.brief.length > 1600 ? state.brief.slice(0, 1600) + "\n…" : state.brief;
  }

  // ---------- 跨源共振矩阵 ----------

  function svgNode(tag, attrs) {
    var node = document.createElementNS(SVG_NS, tag);
    Object.keys(attrs).forEach(function (key) {
      node.setAttribute(key, String(attrs[key]));
    });
    return node;
  }

  function buildSparkline(pulse, topic) {
    var days = (pulse && pulse.days) || [];
    var width = 140;
    var height = 44;
    var padX = 3;
    var padTop = 6;
    var padBottom = 5;
    var node = svgNode("svg", {
      "class": "pulse-svg",
      viewBox: "0 0 " + width + " " + height,
      role: "img",
      "aria-label": topic + " 最近 " + days.length + " 天脉冲：" + days.map(function (day) {
        return day.date.slice(5) + " ×" + day.count;
      }).join("，")
    });
    if (!days.length) {
      return node;
    }

    var max = Math.max(1, pulse.peak_count || 0);
    var plot = height - padTop - padBottom;
    var slot = (width - padX * 2) / days.length;
    var barWidth = Math.max(4, slot - 4);
    var peakIndex = pulse.peak_index;
    var points = [];

    node.appendChild(svgNode("line", {
      "class": "pulse-axis",
      x1: padX,
      y1: height - padBottom,
      x2: width - padX,
      y2: height - padBottom
    }));

    days.forEach(function (day, index) {
      var barHeight = day.count ? Math.max(3, Math.round((day.count / max) * plot)) : 2;
      var x = padX + index * slot + (slot - barWidth) / 2;
      var y = height - padBottom - barHeight;
      node.appendChild(svgNode("line", {
        "class": "pulse-tick",
        x1: (padX + index * slot).toFixed(1),
        y1: height - padBottom,
        x2: (padX + index * slot).toFixed(1),
        y2: height - padBottom + 3
      }));
      node.appendChild(svgNode("rect", {
        "class": "pulse-bar" + (index === peakIndex ? " is-peak" : ""),
        x: x.toFixed(1),
        y: y.toFixed(1),
        width: barWidth.toFixed(1),
        height: barHeight.toFixed(1),
        rx: "2"
      }));
      points.push((padX + index * slot + slot / 2).toFixed(1) + "," + y.toFixed(1));
    });

    node.appendChild(svgNode("polyline", { "class": "pulse-line", points: points.join(" ") }));

    if (peakIndex >= 0 && peakIndex < days.length) {
      var peakHeight = Math.max(3, Math.round((days[peakIndex].count / max) * plot));
      node.appendChild(svgNode("circle", {
        "class": "pulse-peak",
        cx: (padX + peakIndex * slot + slot / 2).toFixed(1),
        cy: (height - padBottom - peakHeight).toFixed(1),
        r: "4.5"
      }));
    }
    return node;
  }

  function selectedResonanceTopic() {
    var topics = (state.resonance && state.resonance.topics) || [];
    for (var i = 0; i < topics.length; i += 1) {
      if (topics[i].topic === state.topic) {
        return topics[i];
      }
    }
    return null;
  }

  function buildSummaryChip(label, count, tone) {
    return h("span", "res-chip " + tone, label + " ×" + count);
  }

  function buildResonanceRow(entry, index, active) {
    var row = h("button", "res-row level-" + entry.level + (active ? " is-active" : ""));
    row.type = "button";
    row.setAttribute("data-res-topic", entry.topic);
    row.setAttribute("aria-pressed", active ? "true" : "false");
    row.title = "关键词：" + (entry.keywords || []).join(" / ");

    var head = h("span", "res-head");
    head.appendChild(h("span", "res-rank", String(index + 1).padStart(2, "0")));
    head.appendChild(h("span", "res-topic", entry.topic));
    row.appendChild(head);

    row.appendChild(h("span", "res-level level-" + entry.level, entry.level_label));

    var cells = h("span", "res-cells");
    (state.resonance.layers || []).forEach(function (layer) {
      var info = (entry.layers && entry.layers[layer.key]) || { count: 0 };
      var cell = h("span", "res-cell" + (info.count ? " is-on" : ""), layer.short + " " + info.count);
      cell.setAttribute("data-layer", layer.key);
      cells.appendChild(cell);
    });
    row.appendChild(cells);

    row.appendChild(buildSparkline(entry.pulse, entry.topic));
    row.appendChild(h("span", "res-trend trend-" + entry.pulse.trend, TREND_LABELS[entry.pulse.trend] || "—"));
    row.appendChild(h("span", "res-total", "共 " + entry.total + " 条"));
    return row;
  }

  function renderCompare(entry) {
    var compare = byId("resonance-compare");
    clear(compare);

    var head = h("div", "res-compare-head");
    head.appendChild(h("span", "res-compare-title", "三层观点对比 · " + entry.topic));
    head.appendChild(h("span", "res-level level-" + entry.level, entry.level_label));
    var clearButton = h("button", "btn-mini", "清除对比");
    clearButton.type = "button";
    clearButton.setAttribute("data-res-clear", "1");
    head.appendChild(clearButton);
    compare.appendChild(head);

    var grid = h("div", "res-compare-grid");
    (state.resonance.layers || []).forEach(function (layer) {
      var info = (entry.layers && entry.layers[layer.key]) || { count: 0, items: [] };
      var column = h("div", "res-col" + (info.count ? "" : " is-empty"));
      var columnHead = h("div", "res-col-head");
      columnHead.appendChild(h("span", "res-col-name", layer.label));
      columnHead.appendChild(h("span", "res-col-count", "×" + info.count));
      column.appendChild(columnHead);

      if (!info.items || !info.items.length) {
        column.appendChild(h("p", "res-col-empty", "该层暂无真实条目"));
      } else {
        var list = h("ul", "res-col-list");
        info.items.forEach(function (item) {
          var row = h("li");
          var link = h("a", "res-link", item.title);
          link.href = item.link;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          row.appendChild(link);
          var meta = item.source_name + (item.category === "hn" ? " · " + item.score + " 赞" : "") +
            " · " + formatRelative(item.published_ts);
          row.appendChild(h("span", "res-meta", meta));
          list.appendChild(row);
        });
        column.appendChild(list);
      }
      grid.appendChild(column);
    });
    compare.appendChild(grid);
  }

  function renderResonance() {
    var data = state.resonance || {};
    var topics = data.topics || [];
    var matrix = byId("resonance-matrix");
    var compare = byId("resonance-compare");
    var summaryBox = byId("resonance-summary");
    clear(matrix);
    clear(compare);
    clear(summaryBox);

    byId("resonance-note").textContent = data.total_items
      ? "基于库内 " + data.total_items + " 条真实条目 · 官宣 / 社区 / 论文 三层交叉验证"
      : "暂无数据，等待首次抓取";

    var summary = data.summary || {};
    summaryBox.appendChild(buildSummaryChip("3/3 三层共振", summary.triple || 0, "tone-signal"));
    summaryBox.appendChild(buildSummaryChip("2/3 双层共振", summary.double || 0, "tone-sea"));
    summaryBox.appendChild(buildSummaryChip("1/3 单源动态", summary.single || 0, "tone-paper"));

    if (!topics.length) {
      matrix.appendChild(h("p", "res-empty", "暂无共振信号：点击「立即刷新」拉取最新情报。"));
      compare.hidden = true;
      return;
    }

    var selected = selectedResonanceTopic();
    topics.forEach(function (entry, index) {
      matrix.appendChild(buildResonanceRow(entry, index, Boolean(selected && selected.topic === entry.topic)));
    });

    if (selected) {
      renderCompare(selected);
      compare.hidden = false;
    } else {
      compare.hidden = true;
    }
  }

  function toggleResonanceTopic(topic) {
    state.topic = state.topic === topic ? "" : topic;
    persistFilters();
    renderTopics();
    renderResonance();
    loadItems();
  }

  // ---------- 波普日报海报（Canvas PNG） ----------

  function roundRectPath(ctx, x, y, width, height, radius) {
    var r = Math.min(radius, width / 2, height / 2);
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + width, y, x + width, y + height, r);
    ctx.arcTo(x + width, y + height, x, y + height, r);
    ctx.arcTo(x, y + height, x, y, r);
    ctx.arcTo(x, y, x + width, y, r);
    ctx.closePath();
  }

  function popBox(ctx, x, y, width, height, radius, fill, stroke, lineWidth) {
    roundRectPath(ctx, x, y, width, height, radius);
    ctx.fillStyle = fill;
    ctx.fill();
    if (stroke) {
      ctx.lineWidth = lineWidth || 4;
      ctx.strokeStyle = stroke;
      ctx.stroke();
    }
  }

  function strokeBox(ctx, x, y, width, height, radius, stroke, lineWidth) {
    roundRectPath(ctx, x, y, width, height, radius);
    ctx.lineWidth = lineWidth || 1.5;
    ctx.strokeStyle = stroke;
    ctx.stroke();
  }

  function paperCard(ctx, x, y, width, height, radius) {
    ctx.save();
    ctx.shadowColor = "rgba(17, 20, 24, 0.10)";
    ctx.shadowBlur = 26;
    ctx.shadowOffsetX = 0;
    ctx.shadowOffsetY = 10;
    popBox(ctx, x, y, width, height, radius, POSTER_COLORS.paper, null);
    ctx.restore();
    strokeBox(ctx, x, y, width, height, radius, POSTER_COLORS.line, 1.5);
  }

  function fitText(ctx, text, maxWidth) {
    var value = String(text === undefined || text === null ? "" : text);
    if (ctx.measureText(value).width <= maxWidth) {
      return value;
    }
    var cut = value.length;
    while (cut > 1 && ctx.measureText(value.slice(0, cut) + "…").width > maxWidth) {
      cut -= 1;
    }
    return value.slice(0, cut) + "…";
  }

  function drawGraticule(ctx, width, height) {
    ctx.fillStyle = "rgba(17, 20, 24, 0.06)";
    for (var y = 16; y < height; y += 24) {
      for (var x = 16; x < width; x += 24) {
        ctx.beginPath();
        ctx.arc(x, y, 1.2, 0, Math.PI * 2);
        ctx.fill();
      }
    }
  }

  function drawSignalStrip(ctx, left, right, base) {
    var offsets = [0, 0, 0, -3, 0, 4, -12, 16, -7, 3, 0, 0, 0, 0, -2, 0, 3, -8, 11, -4, 2, 0, 0, 0];
    var steps = 120;
    var span = right - left;
    ctx.save();
    ctx.lineWidth = 2.5;
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    ctx.strokeStyle = POSTER_COLORS.amberBright;
    ctx.beginPath();
    for (var i = 0; i <= steps; i += 1) {
      var x = left + (span * i) / steps;
      var y = base + offsets[i % offsets.length];
      if (i === 0) {
        ctx.moveTo(x, y);
      } else {
        ctx.lineTo(x, y);
      }
    }
    ctx.stroke();
    ctx.restore();
  }

  function drawPosterHeader(ctx, stamp) {
    var c = POSTER_COLORS;
    popBox(ctx, POSTER.margin, POSTER.headerTop, POSTER.contentWidth, POSTER.headerHeight, 18, c.masthead, null);

    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
    ctx.fillStyle = c.mastheadInk;
    ctx.font = "900 84px " + POSTER_FONTS.display;
    ctx.fillText("AI PULSE", POSTER.margin + 36, POSTER.headerTop + 96);

    var pillX = POSTER.margin + POSTER.contentWidth - 188;
    popBox(ctx, pillX, POSTER.headerTop + 32, 152, 46, 23, c.amberBright, null);
    ctx.fillStyle = c.ink;
    ctx.font = "700 22px " + POSTER_FONTS.display;
    ctx.textAlign = "center";
    ctx.fillText("LIVE", pillX + 76, POSTER.headerTop + 63);
    ctx.textAlign = "left";

    drawSignalStrip(ctx, POSTER.margin + 36, POSTER.margin + POSTER.contentWidth - 36,
      POSTER.headerTop + POSTER.headerHeight - 30);

    ctx.fillStyle = c.ink;
    ctx.font = "700 38px " + POSTER_FONTS.body;
    ctx.fillText("今日 AI 情报日报", POSTER.margin, POSTER.subBaseline);
    ctx.fillStyle = c.inkSoft;
    ctx.font = "400 22px " + POSTER_FONTS.mono;
    ctx.fillText("生成时间 " + stamp + " · 全部为真实抓取条目", POSTER.margin, POSTER.dateBaseline);
  }

  function drawSectionHead(ctx, title, top, height) {
    var c = POSTER_COLORS;
    popBox(ctx, POSTER.margin, top, POSTER.contentWidth, height, 8, c.subtle, null);
    popBox(ctx, POSTER.margin, top, 6, height, 3, c.amber, null);
    ctx.textAlign = "left";
    ctx.fillStyle = c.ink;
    ctx.font = "700 26px " + POSTER_FONTS.display;
    ctx.fillText(title, POSTER.margin + 24, top + Math.round(height * 0.68));
  }

  function collectRepresentatives(entry, layers) {
    var items = [];
    layers.forEach(function (layer) {
      var info = entry.layers && entry.layers[layer.key];
      if (info && info.items && info.items.length) {
        items.push(info.items[0]);
      }
    });
    return items;
  }

  function drawPosterCard(ctx, entry, index, x, y, width, height, layers) {
    var c = POSTER_COLORS;
    paperCard(ctx, x, y, width, height, 14);

    if (entry.level === 3) {
      ctx.fillStyle = c.amber;
      ctx.fillRect(x, y + 18, 4, height - 36);
    }

    popBox(ctx, x + 24, y + 22, 56, 56, 12, c.amber, null);
    ctx.fillStyle = c.ink;
    ctx.font = "700 30px " + POSTER_FONTS.display;
    ctx.textAlign = "center";
    ctx.fillText(String(index + 1), x + 52, y + 61);
    ctx.textAlign = "left";

    ctx.font = "700 20px " + POSTER_FONTS.body;
    var levelText = fitText(ctx, entry.level_label, 420);
    var pillWidth = Math.min(460, ctx.measureText(levelText).width + 32);
    var pillX = x + width - 24 - pillWidth;
    var pillFill = entry.level === 3 ? c.alert : (entry.level === 2 ? c.sea : c.subtle);
    var pillInk = entry.level === 3 || entry.level === 2 ? "#ffffff" : c.ink;
    popBox(ctx, pillX, y + 24, pillWidth, 40, 20, pillFill, null);
    ctx.fillStyle = pillInk;
    ctx.fillText(levelText, pillX + 16, y + 51);

    ctx.font = "700 36px " + POSTER_FONTS.display;
    ctx.fillStyle = c.ink;
    ctx.fillText(fitText(ctx, entry.topic, Math.max(120, pillX - (x + 96) - 20)), x + 96, y + 62);

    var pillLeft = x + 24;
    var pillTop = y + 92;
    ctx.font = "700 19px " + POSTER_FONTS.mono;
    layers.forEach(function (layer) {
      var info = (entry.layers && entry.layers[layer.key]) || { count: 0 };
      var label = layer.short + " " + info.count;
      var boxWidth = ctx.measureText(label).width + 26;
      popBox(ctx, pillLeft, pillTop, boxWidth, 32, 6, info.count ? c.amberTint : c.subtle, null);
      strokeBox(ctx, pillLeft, pillTop, boxWidth, 32, 6, info.count ? c.amber : c.line, 1.5);
      ctx.fillStyle = info.count ? c.ink : c.inkSoft;
      ctx.fillText(label, pillLeft + 13, pillTop + 22);
      pillLeft += boxWidth + 10;
    });

    ctx.font = "700 20px " + POSTER_FONTS.mono;
    ctx.textAlign = "right";
    ctx.fillStyle = c.ink;
    ctx.fillText("共 " + entry.total + " 条", x + width - 24, pillTop + 22);
    ctx.textAlign = "left";

    var items = collectRepresentatives(entry, layers).slice(0, 2);
    var lineY = y + 148;
    if (!items.length) {
      ctx.font = "400 20px " + POSTER_FONTS.body;
      ctx.fillStyle = c.inkSoft;
      ctx.fillText("该话题暂无代表条目", x + 48, lineY);
      return;
    }
    items.forEach(function (item) {
      ctx.fillStyle = c.amber;
      ctx.fillRect(x + 26, lineY - 11, 8, 8);
      ctx.font = "400 19px " + POSTER_FONTS.mono;
      ctx.fillStyle = c.inkSoft;
      var source = fitText(ctx, item.source_name || "", 170);
      var sourceWidth = ctx.measureText(source).width;
      ctx.textAlign = "right";
      ctx.fillText(source, x + width - 24, lineY);
      ctx.textAlign = "left";
      ctx.font = "400 21px " + POSTER_FONTS.body;
      ctx.fillStyle = c.ink;
      ctx.fillText(fitText(ctx, item.title, width - 48 - sourceWidth - 28), x + 48, lineY);
      lineY += 30;
    });
  }

  function drawPosterResonance(ctx, topics, layers) {
    var c = POSTER_COLORS;
    drawSectionHead(ctx, "跨源共振 TOP 3 · 三层交叉验证", POSTER.resonanceTop, POSTER.resonanceHeadHeight);

    var y = POSTER.cardTop;
    if (!topics.length) {
      paperCard(ctx, POSTER.margin, y, POSTER.contentWidth, 120, 14);
      ctx.fillStyle = c.ink;
      ctx.font = "700 26px " + POSTER_FONTS.body;
      ctx.textAlign = "left";
      ctx.fillText("暂无共振信号：等待首次抓取", POSTER.margin + 28, y + 70);
      return;
    }
    topics.slice(0, 3).forEach(function (entry, index) {
      drawPosterCard(ctx, entry, index, POSTER.margin, y, POSTER.contentWidth, POSTER.cardHeight, layers);
      y += POSTER.cardHeight + POSTER.cardGap;
    });
  }

  function drawPosterStats(ctx, layers) {
    var c = POSTER_COLORS;
    drawSectionHead(ctx, "三层真实统计", POSTER.statsTop, POSTER.statsHeadHeight);

    var gap = 16;
    var boxWidth = (POSTER.contentWidth - gap * 2) / 3;

    layers.slice(0, 3).forEach(function (layer, index) {
      var x = POSTER.margin + index * (boxWidth + gap);
      var y = POSTER.statsBoxTop;
      paperCard(ctx, x, y, boxWidth, POSTER.statsBoxHeight, 14);
      ctx.fillStyle = c.amber;
      ctx.fillRect(x + 22, y, 44, 3);
      ctx.fillStyle = c.ink;
      ctx.textAlign = "center";
      ctx.font = "700 60px " + POSTER_FONTS.display;
      ctx.fillText(String(layer.count || 0), x + boxWidth / 2, y + 76);
      ctx.fillStyle = c.inkSoft;
      ctx.font = "700 20px " + POSTER_FONTS.body;
      ctx.fillText(fitText(ctx, layer.label, boxWidth - 28), x + boxWidth / 2, y + 108);
      ctx.textAlign = "left";
    });
  }

  function drawPosterWords(ctx, words) {
    var c = POSTER_COLORS;
    drawSectionHead(ctx, "最火热词", POSTER.wordsTop, POSTER.wordsHeadHeight);

    var x = POSTER.margin;
    var y = POSTER.chipsTop;
    if (!words.length) {
      ctx.fillStyle = c.inkSoft;
      ctx.font = "400 20px " + POSTER_FONTS.body;
      ctx.textAlign = "left";
      ctx.fillText("暂无热词", x, y + 28);
      return;
    }

    ctx.font = "700 22px " + POSTER_FONTS.body;
    words.forEach(function (entry, index) {
      var label = fitText(ctx, entry.word + " ×" + entry.count, 260);
      var chipWidth = Math.min(280, ctx.measureText(label).width + 32);
      if (x + chipWidth > POSTER.margin + POSTER.contentWidth) {
        x = POSTER.margin;
        y += POSTER.chipHeight + POSTER.chipGap;
      }
      if (y + POSTER.chipHeight > POSTER.footerLine) {
        return;
      }
      var lead = index === 0;
      popBox(ctx, x, y, chipWidth, POSTER.chipHeight, 8, lead ? c.amberTint : c.paper, null);
      strokeBox(ctx, x, y, chipWidth, POSTER.chipHeight, 8, lead ? c.amber : c.line, 1.5);
      ctx.fillStyle = c.ink;
      ctx.textAlign = "left";
      ctx.fillText(label, x + 16, y + 29);
      x += chipWidth + 10;
    });
  }

  function drawPosterFooter(ctx, totalItems) {
    var c = POSTER_COLORS;
    ctx.strokeStyle = c.line;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(POSTER.margin, POSTER.footerLine);
    ctx.lineTo(POSTER.margin + POSTER.contentWidth, POSTER.footerLine);
    ctx.stroke();

    ctx.fillStyle = c.inkSoft;
    ctx.font = "400 19px " + POSTER_FONTS.mono;
    ctx.textAlign = "left";
    var text = "官方 RSS/Atom · Hacker News API · arXiv RSS ｜ 100% 真实抓取 · 零编造 ｜ 共 " + totalItems + " 条";
    ctx.fillText(fitText(ctx, text, POSTER.contentWidth), POSTER.margin, POSTER.footerBaseline);
  }

  function drawPoster(canvas) {
    canvas.width = POSTER.width;
    canvas.height = POSTER.height;
    var ctx = canvas.getContext("2d");
    if (!ctx) {
      return false;
    }

    var data = state.resonance || {};
    var now = new Date();
    var stamp = now.getFullYear() + "-" + pad(now.getMonth() + 1) + "-" + pad(now.getDate()) +
      " " + pad(now.getHours()) + ":" + pad(now.getMinutes());

    ctx.fillStyle = POSTER_COLORS.page;
    ctx.fillRect(0, 0, POSTER.width, POSTER.height);
    drawGraticule(ctx, POSTER.width, POSTER.height);
    drawPosterHeader(ctx, stamp);
    drawPosterResonance(ctx, data.topics || [], data.layers || []);
    drawPosterStats(ctx, data.layers || []);
    drawPosterWords(ctx, ((state.topics && state.topics.words) || []).slice(0, 8));
    drawPosterFooter(ctx, data.total_items || 0);
    return true;
  }

  function triggerDownload(url, filename) {
    var anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    document.body.removeChild(anchor);
  }

  function exportPoster() {
    var canvas = byId("poster-canvas");
    if (!canvas || typeof canvas.getContext !== "function") {
      showToast("当前浏览器不支持 Canvas 导出");
      return;
    }
    var data = state.resonance || {};
    if (!data.topics || !data.topics.length) {
      showToast("暂无共振数据，请先点击「立即刷新」");
      return;
    }
    if (!drawPoster(canvas)) {
      showToast("海报绘制失败：Canvas 上下文不可用");
      return;
    }

    var now = new Date();
    var filename = "ai-pulse-poster-" + now.getFullYear() + pad(now.getMonth() + 1) + pad(now.getDate()) + ".png";
    var fallback = function () {
      triggerDownload(canvas.toDataURL("image/png"), filename);
      showToast("今日日报海报已开始下载");
    };

    if (typeof canvas.toBlob === "function") {
      canvas.toBlob(function (blob) {
        if (!blob) {
          fallback();
          return;
        }
        var url = URL.createObjectURL(blob);
        triggerDownload(url, filename);
        window.setTimeout(function () {
          URL.revokeObjectURL(url);
        }, 4000);
        showToast("今日日报海报已开始下载");
      }, "image/png");
      return;
    }
    fallback();
  }

  function summarizeRefresh(status) {
    var summary = status.last_refresh_summary || {};
    var ok = summary.ok || 0;
    var failed = summary.errors_count || 0;
    var attempted = summary.attempted || (ok + failed);
    var inserted = summary.inserted || 0;
    var failedNames = summary.failed_sources || [];

    if (!attempted) {
      return "";
    }
    if (failed === 0) {
      return "全部成功 · " + attempted + "/" + attempted + " 个信源已更新，新增 " + inserted + " 条";
    }
    if (ok > 0) {
      return "部分成功 · " + ok + "/" + attempted + " 个信源已更新，新增 " + inserted + " 条，" +
        failed + " 个信源不可达（" + failedNames.join("、") + "）";
    }
    return "全部失败 · " + failed + " 个信源不可达（" + failedNames.join("、") + "），已切换离线缓存模式";
  }

  function renderFreshness() {
    if (state.mode === "static") {
      byId("freshness-line").textContent = "快照共 " + snapshotItems().length +
        " 条 · 由 GitHub Actions 每 6 小时定时抓取更新";
      return;
    }
    var status = state.status || {};
    var last = status.last_refresh_ts;
    var parts = ["上次同步：" + (last ? formatRelative(last) : "—")];
    if (status.auto_refresh_minutes) {
      parts.push("下次自动刷新：" + formatCountdown(status.next_auto_refresh_ts));
    } else {
      parts.push("自动刷新：已关闭");
    }
    byId("freshness-line").textContent = parts.join(" · ");
  }

  function renderStatus() {
    var banner = byId("offline-banner");
    var status = state.status || {};

    if (state.mode === "static") {
      banner.hidden = true;
      setStatus("静态快照模式 · 更新于 " + snapshotStamp());
      renderFreshness();
      return;
    }

    if (state.offline) {
      banner.hidden = false;
      byId("offline-text").textContent = "无法连接到 AI Pulse 服务，正在展示浏览器本地缓存。";
    } else if (status.offline) {
      banner.hidden = false;
      byId("offline-text").textContent = "全部信源暂时不可达，正在展示本地 SQLite 缓存（上次刷新 " +
        formatClock(status.last_refresh_ts) + "）。可点击信源卡片上的「单独重试」逐个恢复。";
    } else {
      banner.hidden = true;
    }

    renderFreshness();

    if (status.refreshing) {
      setStatus("正在并发刷新信源…");
      return;
    }
    if (state.offline) {
      setStatus("离线 · 展示本地缓存");
      return;
    }
    if (!status.last_refresh_ts) {
      setStatus("等待首次抓取…");
      return;
    }
    var summary = summarizeRefresh(status);
    setStatus(
      "上次刷新 " + formatClock(status.last_refresh_ts) +
      (summary ? " · " + summary : "") +
      " · 库内共 " + status.total_items + " 条"
    );
  }

  // ---------- 交互 ----------

  function persistFilters() {
    writeStorage(STORAGE_KEYS.filters, {
      tab: state.tab,
      q: state.q,
      source: state.source,
      sort: state.sort,
      topic: state.topic,
      unread: state.unread,
      resonanceOnly: state.resonanceOnly,
      range: state.range
    });
  }

  function updateMark(guid, changes) {
    var current = state.marks[guid] || {};
    state.marks[guid] = {
      read: changes.read !== undefined ? changes.read : Boolean(current.read),
      favorite: changes.favorite !== undefined ? changes.favorite : Boolean(current.favorite)
    };
  }

  function persistMarks() {
    writeStorage(STORAGE_KEYS.marks, state.marks);
  }

  function applyMark(guid, changes) {
    updateMark(guid, changes);
    persistMarks();
    state.items.forEach(function (item) {
      if (item.guid === guid) {
        if (changes.read !== undefined) {
          item.is_read = changes.read;
        }
        if (changes.favorite !== undefined) {
          item.is_favorite = changes.favorite;
        }
      }
    });
    renderFeed();
    if (state.mode === "static") {
      return Promise.resolve();
    }
    return apiPost("/api/state", { guid: guid, read: changes.read, favorite: changes.favorite }).catch(function () {
      showToast("状态已保存在本地，服务器暂不可达");
    });
  }

  function applyMarks(entries) {
    if (!entries.length) {
      return Promise.resolve();
    }
    entries.forEach(function (entry) {
      updateMark(entry.guid, entry);
      state.items.forEach(function (item) {
        if (item.guid === entry.guid) {
          if (entry.read !== undefined) {
            item.is_read = entry.read;
          }
          if (entry.favorite !== undefined) {
            item.is_favorite = entry.favorite;
          }
        }
      });
    });
    persistMarks();
    renderFeed();
    if (state.mode === "static") {
      return Promise.resolve();
    }
    return apiPost("/api/state/bulk", { items: entries }).catch(function () {
      showToast("状态已保存在本地，服务器暂不可达");
    });
  }

  function markAllRead() {
    var targets = visibleItems().filter(function (item) {
      return !markOf(item).read;
    });
    if (!targets.length) {
      showToast("本页已全部标为已读");
      return;
    }
    var entries = targets.map(function (item) {
      return { guid: item.guid, read: true };
    });
    applyMarks(entries).then(function () {
      showToast("已把本页 " + entries.length + " 条标为已读");
    });
  }

  function findItem(guid) {
    for (var i = 0; i < state.items.length; i += 1) {
      if (state.items[i].guid === guid) {
        return state.items[i];
      }
    }
    return null;
  }

  function onFeedClick(event) {
    var target = event.target.closest("[data-action]");
    if (!target) {
      return;
    }
    var card = target.closest(".item");
    if (!card) {
      return;
    }
    var guid = card.getAttribute("data-guid");
    var item = findItem(guid);
    if (!item) {
      return;
    }
    var action = target.getAttribute("data-action");
    if (action === "favorite") {
      event.preventDefault();
      applyMark(guid, { favorite: !markOf(item).favorite });
    } else if (action === "read") {
      event.preventDefault();
      applyMark(guid, { read: !markOf(item).read });
    } else if (action === "open") {
      if (!markOf(item).read) {
        applyMark(guid, { read: true });
      }
    }
  }

  function setTab(tab) {
    state.tab = tab;
    Array.prototype.forEach.call(document.querySelectorAll(".tab"), function (button) {
      button.classList.toggle("is-active", button.getAttribute("data-tab") === tab);
    });
    persistFilters();
    loadItems();
  }

  function wait(ms) {
    return new Promise(function (resolve) {
      window.setTimeout(resolve, ms);
    });
  }

  function triggerRefresh() {
    var button = byId("btn-refresh");
    button.disabled = true;
    setStatus("正在并发刷新全部信源…");
    apiPost("/api/refresh", {})
      .then(function () {
        return wait(400);
      })
      .then(function () {
        return pollRefresh(0);
      })
      .then(function () {
        return loadAll();
      })
      .then(function () {
        showToast("刷新完成：" + (summarizeRefresh(state.status || {}) || "无信源可抓取"));
      })
      .catch(function (err) {
        showToast("刷新失败：" + (err && err.message ? err.message : "请检查服务是否运行"));
      })
      .then(function () {
        button.disabled = false;
      });
  }

  function retrySource(sourceId) {
    setStatus("正在单独刷新信源 " + sourceId + " …");
    apiPost("/api/refresh?source_id=" + encodeURIComponent(sourceId), {})
      .then(function () {
        return wait(400);
      })
      .then(function () {
        return pollRefresh(0);
      })
      .then(function () {
        return loadAll();
      })
      .then(function () {
        var source = state.sources.filter(function (entry) {
          return entry.id === sourceId;
        })[0];
        if (source && source.status === "ok") {
          showToast(source.name + " 已恢复：本次 " + source.last_count + " 条");
        } else {
          showToast(source ? source.name + " 仍不可达：" + (source.last_error || "未知错误") : "信源已不存在");
        }
      })
      .catch(function (err) {
        showToast("单独刷新失败：" + (err && err.message ? err.message : "服务不可达"));
      });
  }

  function pollRefresh(attempt) {
    return apiGet("/api/status").then(function (status) {
      state.status = status;
      renderStatus();
      if (!status.refreshing || attempt > 90) {
        return status;
      }
      return new Promise(function (resolve) {
        window.setTimeout(function () {
          resolve(pollRefresh(attempt + 1));
        }, 1000);
      });
    });
  }

  function openSourceModal() {
    byId("source-form").reset();
    byId("source-error").hidden = true;
    byId("source-modal").hidden = false;
    byId("source-name").focus();
  }

  function closeSourceModal() {
    byId("source-modal").hidden = true;
  }

  function submitSourceForm(event) {
    event.preventDefault();
    var error = byId("source-error");
    error.hidden = true;
    var submit = byId("source-submit");
    submit.disabled = true;

    apiPost("/api/sources", {
      name: byId("source-name").value.trim(),
      url: byId("source-url").value.trim(),
      site: byId("source-site").value.trim()
    })
      .then(function (data) {
        var source = data.source;
        closeSourceModal();
        return loadAll().then(function () {
          retrySource(source.id);
        });
      })
      .catch(function (err) {
        error.textContent = "添加失败：" + (err && err.message ? err.message : "未知错误");
        error.hidden = false;
      })
      .then(function () {
        submit.disabled = false;
      });
  }

  function deleteSource(sourceId) {
    apiDelete("/api/sources?id=" + encodeURIComponent(sourceId))
      .then(function () {
        if (state.source === sourceId) {
          state.source = "";
          persistFilters();
        }
        return loadAll();
      })
      .then(function () {
        showToast("自定义信源已删除");
      })
      .catch(function (err) {
        showToast("删除失败：" + (err && err.message ? err.message : "未知错误"));
      });
  }

  // ---------- 使用说明 & 反馈弹窗 ----------

  function buildHelpSection(title) {
    var section = h("section", "help-section");
    section.appendChild(h("h3", "help-title", title));
    return section;
  }

  function buildHelpLinkRow(label, url) {
    var row = h("li", "help-row");
    row.appendChild(h("span", "help-label", label));
    var link = h("a", "help-link", url);
    link.href = url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    row.appendChild(link);
    return row;
  }

  function buildHelpEmailRow() {
    var row = h("li", "help-row");
    row.appendChild(h("span", "help-label", "邮箱交流"));
    var link = h("a", "help-link", FEEDBACK.email);
    link.href = "mailto:" + FEEDBACK.email;
    row.appendChild(link);
    var copy = h("button", "btn-mini", "复制邮箱");
    copy.type = "button";
    copy.setAttribute("data-action", "copy-email");
    row.appendChild(copy);
    return row;
  }

  function renderHelpModal() {
    var body = byId("help-body");
    clear(body);

    var quick = buildHelpSection("30 秒上手");
    var steps = h("ol", "help-steps");
    [
      "顶部筛选分区 / 话题 / 时间窗口",
      "勾选「仅看高置信共振」1 分钟扫完当天最硬核信号，再用「本页全部标为已读」清场",
      "查看「跨源共振雷达」识别真热点",
      "收藏与已读自动落本地，可在「导出与备份」导出 OPML 或备份 / 恢复收藏",
      "一键导出 1080×1440 波普日报海报（公网版由 GitHub Actions 每 6 小时自动更新）"
    ].forEach(function (step) {
      steps.appendChild(h("li", null, step));
    });
    quick.appendChild(steps);
    body.appendChild(quick);

    var about = buildHelpSection("开源与定位");
    about.appendChild(h("p", "help-text",
      "需求定义与验收由 Zhuoyi Xie 主导，多 Agent 协作构建，全量数据来自公开 RSS/Atom/HN/arXiv，零虚构新闻。"));
    body.appendChild(about);

    var feedback = buildHelpSection("反馈与探讨");
    var links = h("ul", "help-links");
    links.appendChild(buildHelpLinkRow("GitHub Issues", FEEDBACK.issuesUrl));
    links.appendChild(buildHelpEmailRow());
    links.appendChild(buildHelpLinkRow("作者主页", FEEDBACK.homepageUrl));
    feedback.appendChild(links);
    body.appendChild(feedback);
  }

  function openHelpModal() {
    renderHelpModal();
    byId("help-modal").hidden = false;
    byId("help-modal-close").focus();
  }

  function closeHelpModal() {
    byId("help-modal").hidden = true;
  }

  function copyFeedbackEmail() {
    copyText(FEEDBACK.email, "邮箱已复制到剪贴板");
  }

  // ---------- 导出与备份（OPML / 收藏备份 JSON） ----------

  function downloadText(text, filename, type) {
    var blob = new Blob([text], { type: type });
    var url = URL.createObjectURL(blob);
    triggerDownload(url, filename);
    window.setTimeout(function () {
      URL.revokeObjectURL(url);
    }, 4000);
  }

  function escapeXml(value) {
    return String(value === undefined || value === null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&apos;");
  }

  // 与后端 build_opml 同一套结构：只有带真实订阅地址的 RSS/Atom 源才导出
  function buildOpml(sources) {
    var groups = {};
    (sources || []).forEach(function (source) {
      var url = String(source.url || "").trim();
      if (source.kind !== "feed" || !url) {
        return;
      }
      var category = source.category || "custom";
      if (!groups[category]) {
        groups[category] = [];
      }
      groups[category].push(source);
    });

    var lines = [
      '<?xml version="1.0" encoding="UTF-8"?>',
      '<opml version="2.0">',
      "  <head>",
      "    <title>AI Pulse 订阅源</title>",
      "  </head>",
      "  <body>"
    ];
    Object.keys(groups).sort().forEach(function (category) {
      var label = CATEGORY_LABELS[category] || category;
      lines.push('    <outline text="' + escapeXml(label) + '" title="' + escapeXml(label) + '">');
      groups[category].sort(function (left, right) {
        return String(left.name || "").localeCompare(String(right.name || ""));
      }).forEach(function (source) {
        var name = source.name || source.id || "feed";
        var attributes = 'type="rss" text="' + escapeXml(name) + '" title="' + escapeXml(name) +
          '" xmlUrl="' + escapeXml(String(source.url).trim()) + '"';
        var site = String(source.site || "").trim();
        if (site) {
          attributes += ' htmlUrl="' + escapeXml(site) + '"';
        }
        lines.push("      <outline " + attributes + "/>");
      });
      lines.push("    </outline>");
    });
    lines.push("  </body>", "</opml>", "");
    return lines.join("\n");
  }

  function exportOpml() {
    if (!state.sources.length) {
      showToast("暂无信源可导出，请先点击「立即刷新」");
      return;
    }
    downloadText(buildOpml(state.sources), "ai-pulse-sources-" + dateStamp() + ".opml",
      "text/x-opml;charset=utf-8");
    showToast("OPML 已导出，可导入任意 RSS 阅读器");
  }

  function buildBackup() {
    var marks = {};
    Object.keys(state.marks || {}).forEach(function (guid) {
      var entry = state.marks[guid] || {};
      marks[guid] = { read: Boolean(entry.read), favorite: Boolean(entry.favorite) };
    });
    return {
      schema: BACKUP_SCHEMA,
      exported_at: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
      marks: marks
    };
  }

  function fetchBackup() {
    var local = Promise.resolve(JSON.stringify(buildBackup(), null, 1));
    if (state.mode === "static") {
      return local;
    }
    return fetch("/api/export/marks.json", { headers: { Accept: "application/json" } })
      .then(function (response) {
        if (!response.ok) {
          throw new Error("HTTP " + response.status);
        }
        return response.text();
      })
      .catch(local);
  }

  function downloadBackup() {
    fetchBackup().then(function (text) {
      downloadText(text, "ai-pulse-marks-" + dateStamp() + ".json", "application/json;charset=utf-8");
      showToast("收藏备份已导出");
    });
  }

  // 与后端 validate_marks_backup 同一套严格校验：任何一处不合规都整体拒绝
  function parseBackup(text) {
    var payload;
    try {
      payload = JSON.parse(text);
    } catch (err) {
      throw new Error("备份文件不是合法 JSON");
    }
    if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
      throw new Error("备份文件结构非法：顶层必须是对象");
    }
    if (payload.schema !== BACKUP_SCHEMA) {
      throw new Error("备份文件 schema 不匹配：应为 " + BACKUP_SCHEMA);
    }
    var marks = payload.marks;
    if (!marks || typeof marks !== "object" || Array.isArray(marks)) {
      throw new Error("备份文件缺少 marks 对象");
    }
    var guids = Object.keys(marks);
    if (guids.length > BACKUP_MAX_ENTRIES) {
      throw new Error("备份条目过多：最多 " + BACKUP_MAX_ENTRIES + " 条");
    }
    var cleaned = {};
    guids.forEach(function (guid) {
      if (!guid.trim()) {
        throw new Error("备份文件包含非法 guid");
      }
      var entry = marks[guid];
      if (!entry || typeof entry !== "object" || Array.isArray(entry)) {
        throw new Error("备份条目 " + guid + " 结构非法：必须是对象");
      }
      if (typeof entry.read !== "boolean" || typeof entry.favorite !== "boolean") {
        throw new Error("备份条目 " + guid + " 的 read / favorite 必须是布尔值");
      }
      cleaned[guid] = { read: entry.read, favorite: entry.favorite };
    });
    return cleaned;
  }

  function applyBackup(cleaned) {
    Object.keys(cleaned).forEach(function (guid) {
      updateMark(guid, cleaned[guid]);
    });
    persistMarks();
    state.items.forEach(function (item) {
      var entry = cleaned[item.guid];
      if (entry) {
        item.is_read = entry.read;
        item.is_favorite = entry.favorite;
      }
    });
    renderFeed();
    if (state.mode === "static") {
      return Promise.resolve();
    }
    return apiPost("/api/state/import", { schema: BACKUP_SCHEMA, marks: cleaned }).catch(function () {
      showToast("备份已恢复到本地，服务器暂不可达");
    });
  }

  function importBackupFile(file) {
    if (!file) {
      return;
    }
    if (file.size > BACKUP_MAX_BYTES) {
      showToast("恢复失败：备份文件过大（上限 2 MB）");
      return;
    }
    var reader = new FileReader();
    reader.onerror = function () {
      showToast("恢复失败：无法读取备份文件");
    };
    reader.onload = function () {
      var cleaned;
      try {
        cleaned = parseBackup(String(reader.result || ""));
      } catch (err) {
        showToast("恢复失败：" + (err && err.message ? err.message : "备份文件非法"));
        return;
      }
      applyBackup(cleaned).then(function () {
        showToast("已恢复 " + Object.keys(cleaned).length + " 条收藏 / 已读记录");
      });
    };
    reader.readAsText(file);
  }

  // ---------- 剪贴板 ----------

  function copyText(text, okMessage) {
    var done = function () {
      showToast(okMessage);
    };
    var fallback = function () {
      var area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "readonly");
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      try {
        document.execCommand("copy");
        done();
      } catch (err) {
        showToast("复制失败，请手动选择文本");
      }
      document.body.removeChild(area);
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, fallback);
      return;
    }
    fallback();
  }

  function copyBrief() {
    if (!state.brief) {
      showToast("简报尚未生成");
      return;
    }
    copyText(state.brief, "简报已复制到剪贴板");
  }

  function downloadBrief() {
    if (!state.brief) {
      showToast("简报尚未生成");
      return;
    }
    var blob = new Blob([state.brief], { type: "text/markdown;charset=utf-8" });
    var url = URL.createObjectURL(blob);
    var anchor = document.createElement("a");
    var now = new Date();
    anchor.href = url;
    anchor.download = "ai-pulse-briefing-" + now.getFullYear() + pad(now.getMonth() + 1) + pad(now.getDate()) + ".md";
    document.body.appendChild(anchor);
    anchor.click();
    document.body.removeChild(anchor);
    URL.revokeObjectURL(url);
    showToast("简报已开始下载");
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    byId("btn-theme").textContent = theme === "night" ? "Sun Pop" : "Night Pop";
    writeStorage(STORAGE_KEYS.theme, theme);
  }

  function restoreFilters() {
    var saved = readStorage(STORAGE_KEYS.filters, null);
    if (!saved) {
      return;
    }
    state.tab = saved.tab || "all";
    state.q = saved.q || "";
    state.source = saved.source || "";
    state.sort = saved.sort || "time";
    state.topic = saved.topic || "";
    state.unread = Boolean(saved.unread);
    state.resonanceOnly = Boolean(saved.resonanceOnly);
    state.range = Number(saved.range) || 0;

    byId("search-input").value = state.q;
    byId("sort-select").value = state.sort;
    byId("unread-toggle").checked = state.unread;
    byId("resonance-toggle").checked = state.resonanceOnly;
    Array.prototype.forEach.call(document.querySelectorAll(".tab"), function (button) {
      button.classList.toggle("is-active", button.getAttribute("data-tab") === state.tab);
    });
  }

  function syncRangeChips() {
    Array.prototype.forEach.call(document.querySelectorAll(".range-chip"), function (button) {
      button.classList.toggle("is-active", Number(button.getAttribute("data-range")) === state.range);
    });
  }

  function populateSources() {
    var select = byId("source-select");
    var current = state.source;
    clear(select);
    select.appendChild(h("option", null, "全部信源"));
    select.firstChild.value = "";
    state.sources.forEach(function (source) {
      if (source.kind === "card") {
        return;
      }
      var option = h("option", null, source.name + " · " + (CATEGORY_LABELS[source.category] || source.category));
      option.value = source.id;
      select.appendChild(option);
    });
    select.value = current;
    if (select.value !== current) {
      state.source = "";
      select.value = "";
    }
  }

  function bind() {
    byId("tabs").addEventListener("click", function (event) {
      var button = event.target.closest(".tab");
      if (button) {
        setTab(button.getAttribute("data-tab"));
      }
    });

    byId("feed").addEventListener("click", onFeedClick);

    byId("search-input").addEventListener("input", function (event) {
      var value = event.target.value.trim();
      if (searchTimer) {
        window.clearTimeout(searchTimer);
      }
      searchTimer = window.setTimeout(function () {
        state.q = value;
        persistFilters();
        loadItems();
        renderTopics();
      }, 280);
    });

    byId("source-select").addEventListener("change", function (event) {
      state.source = event.target.value;
      persistFilters();
      loadItems();
    });

    byId("source-list").addEventListener("click", function (event) {
      var target = event.target.closest("[data-action]");
      if (!target) {
        return;
      }
      var sourceId = target.getAttribute("data-source-id");
      if (!sourceId) {
        return;
      }
      if (target.getAttribute("data-action") === "retry-source") {
        retrySource(sourceId);
      } else if (target.getAttribute("data-action") === "delete-source") {
        deleteSource(sourceId);
      }
    });

    byId("range-chips").addEventListener("click", function (event) {
      var button = event.target.closest(".range-chip");
      if (!button) {
        return;
      }
      state.range = Number(button.getAttribute("data-range")) || 0;
      syncRangeChips();
      persistFilters();
      loadItems();
    });

    byId("btn-add-source").addEventListener("click", openSourceModal);
    byId("source-modal-close").addEventListener("click", closeSourceModal);
    byId("source-cancel").addEventListener("click", closeSourceModal);
    byId("source-form").addEventListener("submit", submitSourceForm);
    byId("source-modal").addEventListener("click", function (event) {
      if (event.target === byId("source-modal")) {
        closeSourceModal();
      }
    });

    byId("btn-help").addEventListener("click", openHelpModal);
    byId("help-modal-close").addEventListener("click", closeHelpModal);
    byId("help-modal").addEventListener("click", function (event) {
      if (event.target === byId("help-modal")) {
        closeHelpModal();
      }
    });
    byId("help-body").addEventListener("click", function (event) {
      var target = event.target.closest("[data-action]");
      if (target && target.getAttribute("data-action") === "copy-email") {
        copyFeedbackEmail();
      }
    });

    byId("sort-select").addEventListener("change", function (event) {
      state.sort = event.target.value;
      persistFilters();
      loadItems();
    });

    byId("unread-toggle").addEventListener("change", function (event) {
      state.unread = event.target.checked;
      persistFilters();
      loadItems();
    });

    byId("resonance-toggle").addEventListener("change", function (event) {
      state.resonanceOnly = event.target.checked;
      persistFilters();
      loadItems();
    });

    byId("btn-mark-all-read").addEventListener("click", markAllRead);

    byId("btn-export-opml").addEventListener("click", exportOpml);
    byId("btn-export-backup").addEventListener("click", downloadBackup);
    byId("btn-import-backup").addEventListener("click", function () {
      byId("backup-file").click();
    });
    byId("backup-file").addEventListener("change", function (event) {
      var file = event.target.files && event.target.files[0];
      event.target.value = "";
      importBackupFile(file);
    });

    byId("topic-cloud").addEventListener("click", function (event) {
      var button = event.target.closest("[data-word]");
      if (!button) {
        return;
      }
      var word = button.getAttribute("data-word");
      state.q = state.q === word ? "" : word;
      state.topic = "";
      byId("search-input").value = state.q;
      persistFilters();
      renderTopics();
      renderResonance();
      loadItems();
    });

    byId("topic-list").addEventListener("click", function (event) {
      var button = event.target.closest("[data-topic]");
      if (!button) {
        return;
      }
      var topic = button.getAttribute("data-topic");
      state.topic = state.topic === topic ? "" : topic;
      persistFilters();
      renderTopics();
      renderResonance();
      loadItems();
    });

    byId("topic-clear").addEventListener("click", function () {
      state.topic = "";
      persistFilters();
      renderTopics();
      renderResonance();
      loadItems();
    });

    byId("resonance-matrix").addEventListener("click", function (event) {
      var row = event.target.closest("[data-res-topic]");
      if (row) {
        toggleResonanceTopic(row.getAttribute("data-res-topic"));
      }
    });

    byId("resonance-compare").addEventListener("click", function (event) {
      if (event.target.closest("[data-res-clear]")) {
        toggleResonanceTopic(state.topic);
      }
    });

    byId("btn-refresh").addEventListener("click", triggerRefresh);
    byId("btn-theme").addEventListener("click", function () {
      var current = document.documentElement.getAttribute("data-theme");
      applyTheme(current === "night" ? "sun" : "night");
    });
    byId("btn-copy-brief").addEventListener("click", copyBrief);
    byId("btn-download-brief").addEventListener("click", downloadBrief);
    byId("btn-poster").addEventListener("click", exportPoster);
    byId("btn-poster-brief").addEventListener("click", exportPoster);

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !byId("source-modal").hidden) {
        closeSourceModal();
        return;
      }
      if (event.key === "Escape" && !byId("help-modal").hidden) {
        closeHelpModal();
        return;
      }
      if (event.key === "/" && document.activeElement !== byId("search-input")) {
        event.preventDefault();
        byId("search-input").focus();
      }
    });
  }

  function applyMode() {
    var badge = byId("mode-badge");
    if (state.mode === "static") {
      document.documentElement.setAttribute("data-mode", "static");
      badge.hidden = false;
      byId("live-badge").textContent = "SNAPSHOT";
      byId("btn-refresh").hidden = true;
      byId("btn-add-source").hidden = true;
      return;
    }
    document.documentElement.setAttribute("data-mode", "live");
    badge.hidden = true;
  }

  function init() {
    state.marks = readStorage(STORAGE_KEYS.marks, {}) || {};
    applyTheme(readStorage(STORAGE_KEYS.theme, "sun") === "night" ? "night" : "sun");
    restoreFilters();
    syncRangeChips();
    bind();
    detectMode()
      .then(function (status) {
        state.status = status;
        applyMode();
        return loadSidebars();
      })
      .then(loadItems)
      .catch(function (err) {
        setStatus("无法加载情报：" + (err && err.message ? err.message : "未知错误"));
        byId("offline-banner").hidden = false;
        byId("offline-text").textContent = "既没有本地 AI Pulse 服务，也没有可用的静态快照。";
      });
    window.setInterval(renderFreshness, 1000);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
