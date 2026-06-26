# Info Collector

一个本地信息聚合站，用来每天抓取 AI/科技相关信息，生成一份可回看的本地日报。

## 当前版本

- Hugging Face Daily Papers 采集
- RSS 采集
- X/Twitter 用户 timeline 采集，使用 `X_BEARER_TOKEN`
- IMAP newsletter 采集，适合 Gmail app password 或其他邮箱
- 手动导入链接/文本
- SQLite 去重、搜索、历史日报
- OpenAI 摘要，可在没有 API key 时退回本地规则摘要
- FastAPI 本地 Web UI
- APScheduler 每日定时任务
- X/Twitter 账号池每周自动轮换，目标持续跟踪 50 个账号
- macOS 本地通知
- 默认每天中国时间 21:00 生成日报并通知

## 快速开始

```bash
uv sync --extra dev
uv run python -m info_collector.cli init-config
uv run python -m info_collector.cli init-db
uv run python -m info_collector.cli run
uv run python -m info_collector.cli serve
```

打开：

```text
http://127.0.0.1:8123
```

## 在另一台 Mac 上运行

```bash
git clone https://github.com/lakers2/info-collector.git
cd info-collector
uv sync --extra dev
cp config.example.toml config.toml
uv run python -m info_collector.cli init-db
```

在 `config.toml` 里打开需要的来源，例如 `x_ai.enabled = true`，然后配置环境变量：

```bash
export OPENAI_API_KEY="..."
export X_BEARER_TOKEN="..."
```

启动本地网站：

```bash
uv run python -m info_collector.cli serve --host 127.0.0.1 --port 8123
```

如果希望 Mac Mini 长期自动运行，建议把下面命令做成 `launchd` 任务：

```bash
cd /path/to/info_collector
uv run python -m info_collector.cli run
```

当前项目的站内调度器只有在网站进程运行时才会触发。若 Mac Mini 会睡眠，建议用 `launchd` 加系统唤醒/常开设置。

## 配置

复制 `config.example.toml` 后编辑 `config.toml`。

日报定时任务使用独立调度时区：

```toml
[schedule]
enabled = true
daily_time = "21:00"
timezone = "Asia/Shanghai"
```

常用环境变量：

```bash
export OPENAI_API_KEY="..."
export X_BEARER_TOKEN="..."
export NEWSLETTER_EMAIL="you@example.com"
export NEWSLETTER_APP_PASSWORD="..."
```

第一版建议先启用：

- `hf_papers`
- `x_ai`
- 1 个 RSS 源（可选）
- 手动导入

等稳定后再加 IMAP newsletter。

## 常用命令

```bash
uv run python -m info_collector.cli collect   # 只采集
uv run python -m info_collector.cli report    # 只生成今天日报
uv run python -m info_collector.cli run       # 采集并生成日报
uv run python -m info_collector.cli rotate-accounts  # 执行每周账号轮换
uv run python -m info_collector.cli serve     # 启动本地站点
```

## X/Twitter 账号池

账号状态分为 `active`、`candidate`、`paused`。每日采集只跟踪 `active`，目标数量由
`twitter_rotation.target_active` 控制，默认 50 个。

每周轮换任务会：

- 从已采集的 AI 推文 mentions 里发现候选账号。
- 按最近 30 天有效条目数、互动热度和发现次数给账号打分。
- 将候选账号补入 active，直到达到目标数量。
- 每周最多替换 `weekly_swap_limit` 个低信号账号。

默认时间是每周一 `07:45`，也可以在 Web UI 的“账号池”页手动执行。

## 数据位置

- SQLite：`data/info_collector.sqlite3`
- Markdown 日报：`reports/YYYY-MM-DD.md`
- 配置：`config.toml`

## 设计取舍

微信第一版不接入。X 走官方 API，避免依赖容易失效的网页抓取。邮件先走 IMAP，后续可以替换成 Gmail API/OAuth。整个系统先保证“每天能稳定生成一份可读日报”，再逐步增强来源和推荐质量。
