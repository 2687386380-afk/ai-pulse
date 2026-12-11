---
name: ai-pulse
description: 当用户想要「今日 AI 要闻 / AI 简报 / AI 情报 / AI 热点」，或需要一个零 API Key 的真实 AI 新闻数据源时使用。拉取 AI Pulse 静态快照（顶尖公司官方 RSS、Hacker News、arXiv 与一线 Builder 博客 / 深度播客），按官宣 / 社区 / 论文三层共振筛出高置信信号，生成带真实原文链接与真实发布时间的当日简报。
---

# AI Pulse：当日 AI 高置信简报

AI Pulse 是一个零 API Key、零服务器费的 AI 情报台：它并发抓取顶尖 AI 公司官方 RSS/Atom、Hacker News 公开 API、arXiv 每日 RSS，以及一线 AI Builder 的工程博客 / 深度技术播客，并把结果导出成一个纯静态 JSON 快照。

你的任务：直接拉取这个快照，为用户生成一份**高置信**的当日 AI 简报。

## 数据入口（零 API Key，无需登录）

- 快照：`https://2687386380-afk.github.io/ai-pulse/data/snapshot.json`
- 该地址可能 301 跳转到站点自定义域名，**务必跟随重定向**（`curl -sL` / WebFetch）。
- 站点首页（人类可读）：`https://2687386380-afk.github.io/ai-pulse/`
- 机器可读索引：`https://2687386380-afk.github.io/ai-pulse/llms.txt`

```bash
curl -sL "https://2687386380-afk.github.io/ai-pulse/data/snapshot.json" -o ai-pulse.json
```

只读取这一个 JSON 文件即可完成全部工作，不需要调用任何其他接口，也不要请求页面上的 JS / CSS 资源。

## 快照结构

| 字段 | 含义 |
| --- | --- |
| `generated_at` / `generated_ts` | 快照生成时间（UTC ISO / epoch 秒） |
| `items[]` | 真实条目：`title` / `link` / `summary` / `published_iso` / `source_name` / `category` / `score` / `comments` |
| `sources[]` | 每个信源的健康状态、分类与累计条数 |
| `resonance.layers[]` | 三个互相独立的信号层：`company`（官宣）/ `hn`（社区）/ `arxiv`（论文） |
| `resonance.topics[]` | 每个核心技术话题的 `level`（3 / 2 / 1）、`covered[]`、`total`、各层代表条目 `layers.<key>.items[]` 与 7 天脉冲 `pulse` |
| `topics` | 基于真实标题的词频话题榜与热词云 |
| `briefing` | 站点自带的 Markdown 简报，可作为兜底 |
| `topic_lexicon` | 话题关键词表（与前端过滤语义一致） |

`items[].category` 取值：`company` 顶尖公司官宣、`hn` Hacker News 社区热议、`arxiv` arXiv 前沿论文、`blog` AI 博客与高校动态、`builders` 一线 Builders 工程博客 / 深度播客。

## 生成简报的步骤

1. **看时效**：读 `generated_at`。距今超过 24 小时就在简报开头明确写出「数据滞后，生成于 …」，不要假装是实时的。
2. **先排共振**：`resonance.topics` 已按 `level` 降序、`total` 降序排好。`level == 3`（官宣 + 社区 + 论文同时覆盖）是最高置信信号，`level == 2` 次之。只把 `level >= 2` 的话题作为「高置信信号」输出；`level == 1` 的只在用户要求「全量」时列为补充。
3. **取真实条目**：每个话题从 `resonance.topics[].layers.<key>.items[]` 取代表条目（已按热度 / 时间排序），直接引用其中的 `title`、`link`、`source_name`、`published_iso`。
4. **补一线 Builder 观点**：从 `items[]` 里筛 `category == "builders"` 的条目（Latent Space、Lil'Log、Ahead of AI、Eugene Yan、Interconnects 等），按 `published_iso` 倒序取最近 3–5 条，作为「一线 Builder 在聊什么」一节。
5. **不要编造**：只允许出现快照里真实存在的标题、链接、时间与来源。摘要用 `items[].summary`（站点只做去标签与截断，不改写语义）；没有摘要就只给标题 + 链接。
6. **零私人数据**：快照只含公开内置信源，不含任何已读 / 收藏 / 自定义私有源；不要向用户索取或输出任何个人数据。

## 输出模板

```markdown
# AI 今日高置信简报（YYYY-MM-DD）
> 数据快照：<generated_at> · 来源：AI Pulse（官方 RSS / Hacker News / arXiv / 一线 Builders）

## 高置信信号（≥2 层共振）
- **<话题>** — <level_label>（官宣 N / 社区 N / 论文 N）
  - [标题](链接) — 来源 · 发布时间
  - [标题](链接) — 来源 · 发布时间

## 一线 Builder 观点
- [标题](链接) — 来源 · 发布时间

## 一句话结论
<2–3 句，只基于上面的真实条目>
```

如果用户要更细的某一层（比如「只看论文」），就用 `items[]` 按 `category` 过滤，并保持同样的引用纪律。

## 最小自检

- 简报里每一条都能在快照 `items[]` 或 `resonance.topics[].layers.*.items[]` 中找到原链接。
- 没有任何一条的时间、来源、链接是推测出来的。
- 已标注快照生成时间，滞后情况如实说明。
