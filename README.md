<div align="center">

# AI PULSE

### 全球顶尖公司 AI 要闻 · 最火话题情报台

**三层跨源共振 · 7 天脉冲波形 · 今日日报 PNG 一键导出**

[![在线访问](https://img.shields.io/badge/在线访问-2687386380--afk.github.io%2Fai--pulse-C97A10?style=for-the-badge&labelColor=111418)](https://2687386380-afk.github.io/ai-pulse/)
[![纯标准库](https://img.shields.io/badge/后端-纯%20Python%20标准库-1D5A8A?style=for-the-badge&labelColor=111418)](https://github.com/2687386380-afk/ai-pulse)
[![零 CDN](https://img.shields.io/badge/前端-零%20CDN%20·%20零%20innerHTML-4E5661?style=for-the-badge&labelColor=111418)](https://github.com/2687386380-afk/ai-pulse)
[![测试](https://img.shields.io/badge/测试-255%20项全绿-C83E32?style=for-the-badge&labelColor=111418)](https://github.com/2687386380-afk/ai-pulse)

### 🌐 在线访问：<https://2687386380-afk.github.io/ai-pulse/>

公网版由 GitHub Actions 每 6 小时自动抓取更新，**零服务器费**，无需本地安装。

</div>

---

一个零依赖、零 API Key 的实时 AI 情报台：并发聚合**全球顶尖 AI 公司官方 RSS/Atom**、**Hacker News 最火 AI 讨论**与 **arXiv 每日最新论文**，落库 SQLite，提供「现代科技纸媒 × 琥珀示波器」前端（Press Daylight 浅色 / Oscilloscope Dark 深色双主题）。

- 端口：`8098` ｜ 技术栈：纯 Python 标准库（`http.server` + `sqlite3` + `urllib.request` + `xml.etree.ElementTree`）+ 纯静态零 CDN 前端
- 无任何 pip / npm / CDN 依赖，无硬编码本机路径
- **不编造**：每条要闻都带真实来源、真实原文链接、真实发布时间

## 2 步本地运行

```bash
# 1. 启动（纯标准库，无需安装任何依赖）
python server.py

# 2. 打开浏览器
# http://127.0.0.1:8098
```

常用参数：

```bash
python server.py --port 8098 --refresh-interval 30   # 端口与后台自动刷新间隔（分钟，0 关闭）
python server.py --no-refresh                        # 启动时不立即抓取，只读本地缓存
python server.py --once                              # 只抓取一次并打印 JSON 结果后退出
python server.py --verbose                           # 打印访问与刷新日志
```

环境变量：`AI_PULSE_PORT`、`AI_PULSE_HOST`、`AI_PULSE_DB`、`AI_PULSE_REFRESH_MINUTES`、`AI_PULSE_EXTRA_FEEDS`。

## 反馈渠道

- 页面顶栏「`? 说明 & 反馈`」按钮随时可打开说明与反馈入口
- [GitHub Issues](https://github.com/2687386380-afk/ai-pulse/issues)
- 邮件交流 <mailto:2687386380@qq.com>（`2687386380@qq.com`）

## 与同类工具的差异

| 能力 | AI Pulse | TrendRadar | RSSHub | TLDR AI | HN 客户端 |
| --- | :---: | :---: | :---: | :---: | :---: |
| 跨源置信度判定（官宣 / 社区 / 论文三层共振） | ✅ | ❌ | ❌ | ❌ | ❌ |
| 7 天话题脉冲波形 | ✅ | ❌ | ❌ | ❌ | ❌ |
| 一键导出日报海报（PNG） | ✅ | ❌ | ❌ | ❌ | ❌ |
| 零服务器费（GitHub Pages 静态双模式） | ✅ | ❌ | ❌ | ✅ | ❌ |
| OPML 导出，与任意 RSS 阅读器互通 | ✅ | ❌ | ✅ | ❌ | ❌ |
| 收藏 / 已读备份与严格校验恢复 | ✅ | ❌ | ❌ | ❌ | ❌ |
| 一键「仅看高置信共振 + 本页全部已读」 | ✅ | ❌ | ❌ | ❌ | ❌ |
| 零 API Key、零第三方依赖 | ✅ | ✅ | ✅ | — | ✅ |

完整审计见 [`docs/COMPETITIVE_AUDIT.md`](docs/COMPETITIVE_AUDIT.md)。

## 核心功能

- **并发聚合**：线程池并发拉取全部 RSS/Atom 与 HN Top Stories，RSS 2.0 与 Atom 双格式解析。
- **信号 vs 噪声 · 跨源共振矩阵**（`/api/resonance`）：对 Agent / Reasoning / Inference / Multimodal / Open-Source / Coding / Safety / Systems-GPU 八个核心技术话题，统计它们在**三个互相独立的信号层**——顶尖公司官宣、Hacker News 工程师社区、arXiv 学术前沿——的真实覆盖情况，自动判定共振等级：`3/3 三层共振 · 高置信信号` / `2/3 双层共振` / `1/3 单源动态`，并给出每层最具代表性的真实条目。点击任一话题即可过滤新闻流并并排对比三层观点。
- **1 分钟扫完最硬核信号**：勾选「仅看高置信共振（≥2 层）」只留至少两层交叉验证过的话题（`/api/items?resonance_min=2`），再用「本页全部标为已读」一键清场（`POST /api/state/bulk`），不陷进信息过载。
- **7 天话题脉冲波形**：按真实 `published_at`（无发布时间的条目归入其真实抓取日，绝不伪造历史日期）做 UTC 自然日分桶，纯 SVG 绘制细腻琥珀示波折线 + 基准刻度线并高亮峰值点，直观呈现哪些话题正在飙升。
- **一键导出今日日报海报**：原生 `<canvas>` 将今日 Top 3 共振信号、最火热词、三层真实统计数与生成时间戳渲染成 1080×1440 科技简报风 PNG（炭黑报头 + 冷灰白报刊纸 + 琥珀示波信号条），文本按实测宽度截断加省略号，严格防止溢出。
- **OPML 订阅源导出**：一键把内置信源导出为标准 OPML 2.0（`GET /api/export/opml`），按分类分文件夹，可直接导入 Reeder / NetNewsWire / Feedly 等任意 RSS 阅读器。
- **收藏 / 已读备份与恢复**：`GET /api/export/marks.json` 导出、`POST /api/state/import` 恢复，schema 为 `ai-pulse-marks/1`；**严格结构校验**，schema 不匹配、`marks` 非对象、`read` / `favorite` 非布尔、guid 为空、条目超限都会整体拒绝（HTTP 400），绝不部分导入。
- **今日最火话题**：基于最近抓取的真实标题做词频统计，输出归一话题榜（Agent / Reasoning / Open-Source / Inference / Benchmark / Multimodal / Safety / LLM / GPU / RAG …）与原始热词云，点击任意热词即时过滤新闻流。
- **分区与筛选**：全部动态 / 顶尖公司官宣 / HN 最火热议 / arXiv 前沿论文 / 我的收藏；支持按公司筛选、按时间或热度排序、关键词搜索（按 `/` 聚焦）、只看未读、只看高置信共振，以及一键「仅看 24 小时内 / 仅看 7 天内」。
- **时效新鲜度徽章**：每张新闻卡片按真实发布时间打上 `🔥 刚刚` / `🔥 N 小时前` / `今日` / `昨日` / `N 天前` 徽章，突发消息一眼可辨。
- **后台自动刷新**：守护线程默认每 30 分钟自动同步一次（`--refresh-interval` 或 `AI_PULSE_REFRESH_MINUTES` 可调，0 关闭），顶栏实时显示「上次同步：X 分钟前 · 下次自动刷新倒计时」。
- **今日简报**：一键复制或下载 Markdown（`/api/briefing.md`）。
- **信源健康**：每个信源显示状态灯、上次成功时间、本次拉取条数、累计条数或失败原因，并支持单独重试与删除自定义源。
- **双主题**：浅色「Press Daylight · 科技报刊」/ 深色「Oscilloscope Dark · 暗房雷达室」一键切换，顶部电报条（极暗石墨 + 琥珀时间戳标签）滚动播报最新抓取到的真实头条。深色主题显式声明 `color-scheme: dark`，表单控件、下拉选项、占位符、禁用态、弹窗遮罩、滚动条与脉冲波形坐标轴全部取主题色，杜绝系统白底与低对比度文字。
- **双模式运行**：本地实时后端优先；纯静态托管自动降级到 `./data/snapshot.json` 快照，顶栏显示「静态快照模式 · 更新于 YYYY-MM-DD HH:MM UTC」。**共振过滤、批量已读、OPML 导出与备份恢复在两种模式下全部可用。**

## 零成本部署到 GitHub Pages + 自动定时更新

前端是**双模式自适应**的：优先请求本地后端 `/api/...`；一旦检测到纯静态托管
（`/api/status` 返回 404 或不可用，例如 GitHub Pages），就自动无缝降级读取 `./data/snapshot.json`，
完整渲染新闻流、三层共振矩阵、7 天脉冲波形、热词过滤、高置信共振过滤、批量已读、OPML 导出、收藏备份恢复（`localStorage`）与今日日报 PNG 导出，
并在顶栏显示「静态快照模式 · 更新于 YYYY-MM-DD HH:MM UTC」。

### 一次性设置

1. 把仓库推送到 GitHub。
2. 仓库 Settings → Pages → Build and deployment → Source 选择 **GitHub Actions**。
3. Settings → Actions → General → Workflow permissions 选择 **Read and write permissions**
   （定时任务需要把新快照提交回仓库）。

### 自动更新

`.github/workflows/update-ai-pulse.yml` 每 6 小时（`cron: "0 */6 * * *"`）自动运行：

1. `python scripts/export_snapshot.py` 在一次性临时 SQLite 上并发抓取全部内置真实信源，导出
   `public/data/snapshot.json`（只含内置信源与公开字段，不含本地自定义信源，也不含已读 / 收藏状态）。
2. 快照有变更才提交回仓库，无变更直接跳过，不产生空提交。
3. 把 `public/` 打包发布到 GitHub Pages。

也可以在 Actions 页面点 **Run workflow** 手动触发一次。

### 本地导出快照

```bash
python scripts/export_snapshot.py                     # 写入 public/data/snapshot.json 与 public/llms.txt
python scripts/export_snapshot.py --output out.json   # 指定输出路径
python scripts/export_snapshot.py --limit 400         # 条目上限（默认 400）
python scripts/export_snapshot.py --llms-output x.txt # 指定 llms.txt 输出路径
```

全部信源不可达时脚本以非零码退出且不写盘，绝不会用空快照覆盖线上站点。

## 内置真实信源

| 分类 | 信源 | 地址 |
| --- | --- | --- |
| 顶尖公司官宣 | OpenAI | `https://openai.com/news/rss.xml` |
| 顶尖公司官宣 | Google DeepMind | `https://deepmind.google/blog/rss.xml` |
| 顶尖公司官宣 | Google AI Blog | `https://blog.google/technology/ai/rss/` |
| 顶尖公司官宣 | Hugging Face | `https://huggingface.co/blog/feed.xml` |
| 顶尖公司官宣 | Microsoft Research | `https://www.microsoft.com/en-us/research/feed/` |
| 顶尖公司官宣 | NVIDIA Blog | `https://blogs.nvidia.com/feed/` |
| 顶尖公司官宣 | Anthropic | 官方无标准 RSS，展示官方直达卡片 `https://www.anthropic.com/news` |
| 顶尖公司官宣 | Meta AI | 官方无标准 RSS，展示官方直达卡片 `https://ai.meta.com/blog/` |
| 顶尖公司官宣 | AWS Machine Learning Blog | `https://aws.amazon.com/blogs/machine-learning/feed/` |
| AI 博客 · 高校动态 | Simon Willison's Weblog | `https://simonwillison.net/atom/everything/` |
| AI 博客 · 高校动态 | MIT News AI | `https://news.mit.edu/topic/mitartificial-intelligence2-rss.xml` |
| 一线 Builders · 深度播客 | Latent Space | `https://www.latent.space/feed` |
| 一线 Builders · 深度播客 | Lil'Log (Lilian Weng) | `https://lilianweng.github.io/index.xml` |
| 一线 Builders · 深度播客 | Ahead of AI (Sebastian Raschka) | `https://magazine.sebastianraschka.com/feed` |
| 一线 Builders · 深度播客 | Eugene Yan | `https://eugeneyan.com/rss/` |
| 一线 Builders · 深度播客 | Interconnects (Nathan Lambert) | `https://www.interconnects.ai/feed` |
| HN 最火热议 | Hacker News | `https://hacker-news.firebaseio.com/v0/topstories.json` + item API |
| arXiv 前沿论文 | arXiv cs.AI / cs.CL / cs.SE / cs.LG | `https://rss.arxiv.org/rss/cs.AI` 等 |

「一线 Builders · 深度播客」是独立于三层共振的第四类视角：一线 AI Builder 的工程博客与深度技术播客，全部为本机实测可直连、无需 API Key 的公开 RSS/Atom。它们在前端「全部动态」与信源下拉框中可见，并单独成节出现在今日简报里。

Hacker News 抓取 Top Stories 前 150 条，用 AI 关键词过滤器（LLM / Agent / GPU / OpenAI / Anthropic / DeepSeek / Gemini / CUDA / 推理 / 评测 …）提取 AI 相关讨论，并保留真实 `score`（赞）与 `descendants`（评论数）。

**单源失败绝不拖垮全局**：任一信源超时、返回非法 XML 或被网络拦截时，只会在「信源健康」面板亮红灯并显示失败原因，其余信源照常入库。刷新结果按三态如实汇报——「全部成功」「部分成功（9/14 个信源已更新，新增 X 条，N 个信源不可达）」「全部失败（离线缓存模式）」，单个信源不可达不会再误导成整站刷新失败；每个信源健康卡都带「单独重试」按钮（`POST /api/refresh?source_id=<id>`）。

**网络韧性**：TLS 上下文启用 `OP_IGNORE_UNEXPECTED_EOF`（兼容 OpenSSL 3 把对端未发 close_notify 的断开误判为协议违规），证书链与主机名校验保持严格不变；瞬时超时 / EOF / 响应截断 / 5xx 按短退避最多重试 2 次，4xx 与证书校验失败属于永久错误立即失败。

## 数据真实性

- 严禁编造：每条要闻都带真实来源标签、真实原文链接、真实发布时间（RFC 822 / ISO 8601 统一归一为 UTC）、真实摘要与抓取时间戳。
- 解析不到发布时间时显示「发布时间未知」，绝不用当前时间冒充。
- URL 归一化后去重（剥离 `utm_*` 等跟踪参数与尾部斜杠），重复抓取只更新热度与抓取时间。
- 摘要仅做 HTML 标签剥离、实体解码与空白压缩，不改写语义。

## 扩展自定义 RSS

方式一（推荐）：在网页「信源健康」面板点击「+ 添加自定义 RSS/Atom 源」，填入名称与地址即可，源会持久化到 SQLite（`sources.is_custom = 1`）并立即抓取；卡片上的「删除」按钮可连同其条目一并移除。内置信源不可删除。

方式二：项目根目录新建 `custom_sources.json`

```json
[
  { "name": "My AI Blog", "url": "https://example.com/feed.xml", "category": "custom" }
]
```

方式三：环境变量（`名称|地址`，多个用 `;` 分隔）

```bash
AI_PULSE_EXTRA_FEEDS="My Blog|https://example.com/feed.xml;Another|https://example.org/atom.xml" python server.py
```

自定义信源会出现在「信源健康」面板与信源下拉框中，分类默认 `custom`，并会一并写进 OPML 导出。方式二、三修改后重启服务生效。

同一条 URL 被多个信源同时收录时，条目归属保持**首次入库**的信源，只刷新内容，不改写来源与分类。

## HTTP API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/items` | 参数 `category` / `source` / `q` / `topic` / `sort=time\|hot` / `unread=1` / `favorite=1` / `since_hours` / `resonance_min=2\|3` / `limit` |
| GET | `/api/topics` | 话题榜与热词云，参数 `hours`（默认 72） |
| GET | `/api/resonance` | 跨源共振矩阵 + 7 天脉冲，参数 `hours`（默认 168，0 表示全库）与 `per_layer`（每层代表条目数，默认 3） |
| GET | `/api/sources` | 信源健康状态 |
| GET | `/api/status` | 刷新状态、条目统计、是否离线、`auto_refresh_minutes` / `next_auto_refresh_ts` / `last_refresh_summary` |
| GET | `/api/briefing` | 简报 Markdown（JSON） |
| GET | `/api/briefing.md` | 简报 Markdown（附件下载） |
| GET | `/api/export/opml` | 订阅源 OPML 2.0（附件下载） |
| GET | `/api/export/marks.json` | 收藏 / 已读备份（附件下载） |
| POST | `/api/refresh` | 触发后台并发刷新；带 `?source_id=<id>` 时只刷新该信源 |
| POST | `/api/sources` | `{"name": "...", "url": "...", "site": "..."}` 新增自定义源 |
| DELETE | `/api/sources?id=<id>` | 删除自定义源（内置源返回 400） |
| POST | `/api/state` | `{"guid": "...", "read": true, "favorite": false}` |
| POST | `/api/state/bulk` | `{"items": [{"guid": "...", "read": true}]}` 批量状态（单次上限 500 条，先整体校验再落库） |
| POST | `/api/state/import` | 恢复备份文档，结构非法返回 400 且库内状态不变 |

## AI Agent 直接调用（`SKILL.md` & `llms.txt`）

AI Pulse 是 Agent-Native 双栖站点：人类看前端，Agent 直接读同一份真实数据，**零 API Key、零登录、零私人数据**。

- **实时 JSON 快照**：<https://2687386380-afk.github.io/ai-pulse/data/snapshot.json>（含 `items` / `sources` / `resonance` / `topics` / `briefing` / `topic_lexicon`）
- **`llms.txt`**（遵循 [llmstxt.org](https://llmstxt.org/) 标准）：<https://2687386380-afk.github.io/ai-pulse/llms.txt>，每次导出快照时由 `scripts/export_snapshot.py` 同步原子生成，包含站点说明、快照入口、`SKILL.md` 入口与当前 Top 高置信共振话题摘要；`public/index.html` 的 `<head>` 里也声明了 `<link rel="alternate" type="text/markdown" href="./llms.txt">`。
- **Agent Skill**：[`skills/ai-pulse/SKILL.md`](skills/ai-pulse/SKILL.md)，遵循 `agentskills/agentskills` 开放规范（YAML frontmatter `name` / `description`），教任意 Coding Agent 如何拉取快照、按三层共振（官宣 / 社区 / 论文）筛出高置信信号、补上一线 Builder 观点并生成当日简报。

### 接入方式

Claude Code / Cursor / Codex / Antigravity 等任意支持 Agent Skills 的 Coding Agent：把 `skills/ai-pulse/` 复制进各自的 skills 目录（目录名必须与 frontmatter 的 `name: ai-pulse` 一致），重启 Agent 后即可通过自然语言触发。

```bash
cp -r skills/ai-pulse ~/.claude/skills/ai-pulse
```

不装 Skill 也能直接用：让 Agent 读 `llms.txt` 或直接拉快照。

```bash
curl -sL https://2687386380-afk.github.io/ai-pulse/data/snapshot.json -o ai-pulse.json
```

> 快照地址可能 301 跳转到站点自定义域名，抓取时务必跟随重定向（`curl -sL`）。

Agent 侧纪律写在 `SKILL.md` 里：只引用快照中真实存在的标题 / 链接 / 时间，绝不编造；先看 `generated_at` 判断时效，滞后如实说明。

## 测试

```bash
python -m unittest discover -s tests -v
```

测试完全离线：RSS 2.0、Atom、HN API 全部通过可注入的 fetcher 模拟，HTTP 用例在临时端口启动真实服务，覆盖解析器与边界输入（空 Feed、畸形 XML、超长标题 / 摘要截断、命名空间元素）、时间归一化、AI 话题过滤、热词统计、去重入库、单源容错、Markdown 简报导出、跨源共振三层判定（3/3、2/3、1/3 边界与空库容错）、7 天脉冲分桶统计、TLS 上下文与瞬时故障重试、单源刷新、刷新三态汇总、时间范围过滤、高置信共振过滤、批量已读、OPML 导出 XML 合法性、收藏备份容错、自定义源增删 API、一线 Builder 信源注册与解析、`SKILL.md` frontmatter 规范、`llms.txt` 结构与自动生成，以及前端静态契约（零 CDN、零不安全 DOM 写入、无硬编码路径、海报与脉冲面板契约）。

## 目录结构

```
server.py                              后端：抓取 / 解析 / SQLite / HTTP API
scripts/export_snapshot.py             静态快照 + llms.txt 导出（GitHub Actions 定时调用）
skills/ai-pulse/SKILL.md               Agent Skill（agentskills 规范，零 API Key 接入）
.github/workflows/update-ai-pulse.yml  每 6 小时抓取 + 提交快照 + 发布 Pages
docs/COMPETITIVE_AUDIT.md              竞品对标与真实痛点审计
public/index.html                      前端骨架
public/styles.css                      Pop Newsroom 视觉系统（Sun Pop / Night Pop）
public/app.js                          前端逻辑（零依赖，本地后端 / 静态快照双模式）
public/favicon.svg                     图标
public/data/snapshot.json              静态快照（由导出脚本生成，Actions 自动更新）
public/llms.txt                        llmstxt.org 标准索引（随快照同步生成）
tests/test_ai_pulse.py                 离线自动化测试
data/ai_pulse.db                       运行时生成的 SQLite 缓存（自动创建）
```
