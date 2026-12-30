<div align="center">

# Minimal Agent

**`Agent = Model + 1 Loop + 1 Folder + 3 Tools (shell, ask, sleep)`**

A zero-dependency, self-evolving apprentice agent built in **~486 lines of pure Python** and a **64-line `SELF.md`**, complete with a built-in real-time web dashboard.

[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Dependencies](https://img.shields.io/badge/dependencies-0%20(stdlib%20only)-3fb950?style=flat-square)](#quick-start)
[![Core LOC](https://img.shields.io/badge/core-~486%20lines-58a6ff?style=flat-square)](./agent.py)
[![API](https://img.shields.io/badge/API-OpenAI%20Compatible-bc8cff?style=flat-square)](#provider-examples)
[![License: MIT](https://img.shields.io/badge/license-MIT-e3b341?style=flat-square)](./LICENSE)

[Philosophy](#why-minimal-agent) · [Architecture](#architecture) · [24h Field Report](#what-happened-in-24-hours) · [Quick Start](#quick-start) · [Dashboard](#built-in-dashboard) · [Configuration](#configuration) · [中文文档](#中文文档)

</div>

---

## Why Minimal Agent?

Most agent frameworks spend tens of thousands of lines rebuilding orchestration graphs, memory pipelines, and tool registries—things modern reasoning models can already do naturally if you give them a clean workspace.

**Minimal Agent** strips an autonomous agent down to its irreducible essence:

- **Zero dependencies** — Pure Python standard library (`urllib`, `subprocess`, `http.server`). No `pip install`, no Docker, no vector DB.
- **Files as memory** — Knowledge lives in plain Markdown (`workspace/notes/`), searched with `grep`. Human-readable and human-editable.
- **Self-written tools** — When a task repeats, the agent writes, tests, and refactors its own scripts in `workspace/tools/`.
- **Apprentice learning** — Only calls `ask` when uncertain and high-risk. Once you answer, it distills the rule into `notes/` and handles similar cases automatically next time.
- **Always-on with curiosity** — Runs in a continuous wake/sleep loop, exploring `notes/curiosity.md` when idle while respecting privacy boundaries in `notes/permissions.md`.
- **Anti-busywork reflection** — Every wake cycle injects the last 5 git commits so the agent can spot repetitive loops and stop wasting tokens.
- **Git-backed evolution** — Every cycle ends with an automatic `git commit` inside `workspace/`. Inspect every diff or `git revert` anytime.

---

## Architecture

### The Wake Loop

```mermaid
flowchart LR
    T["Wake Trigger<br/>Timer / Dashboard / Message"] --> C["Build Context<br/>SELF.md + todo.md + curiosity.md<br/>+ file index + last 5 git commits"]
    C --> M["Reasoning LLM<br/>(Any OpenAI-Compatible API)"]
    M --> S["shell<br/>Read/Write, grep,<br/>build & run tools"]
    M --> A["ask<br/>Ask human with options<br/>when uncertain / risky"]
    M --> SL["sleep<br/>Rest N seconds<br/>(instantly interruptible)"]
    S --> M
    A --> M
    SL --> G["Auto git commit<br/>Snapshot workspace/"]
    G -.-> T
```

### The Solidification Ladder

Knowledge naturally climbs from expensive human guidance to fast, deterministic code:

| Stage | Trigger | Mechanism | Speed & Cost |
|---|---|---|---|
| **1. Ask** | First time & uncertain / risky | Calls `ask(question, options)` | Slow, needs human |
| **2. Rule** | Second time (similar pattern) | Reads distilled rule from `notes/` | Medium (LLM reasoning) |
| **3. Tool** | Repetitive or error-prone task | Writes & self-tests script in `tools/` | Fast, cheap, deterministic |

### Project Layout

```text
minimal-agent/
├── agent.py                  # ~486-line core: wake loop, 3 tools, retries, auto git commit
├── dashboard.py              # Zero-dependency local Web UI (live feed, Q&A, editor, git diffs)
├── .env.example              # Environment configuration template
└── workspace/                # The agent's git-versioned brain & body
    ├── SELF.md               # Behavioral soul (7 principles — editable by both human & agent)
    ├── todo.md               # Shared task list & long-term goals
    ├── notes/
    │   ├── curiosity.md      # Self-driven exploration queue
    │   ├── permissions.md    # Approved / denied privacy boundaries
    │   └── README.md         # Memory conventions
    └── tools/
        └── README.md         # Self-built & self-tested scripts
```

### Only 3 Primitives

| Tool | Purpose |
|---|---|
| `shell(command, timeout)` | Execute commands inside `workspace/` (read/write files, search with `grep`, write & test scripts) |
| `ask(question, options)` | Pause and ask the human via dashboard or terminal with context and suggested options |
| `sleep(seconds, reason)` | End the current cycle and rest until the timer expires or the human sends a new message |

---

## What Happened in 24 Hours?

In a real run starting from **486 lines of `agent.py` + 64 lines of `SELF.md`**, the agent autonomously grew **3,198 lines of tool scripts** and **297 lines of structured notes** in under 24 hours:

| Observed Behavior | What the Agent Did on Its Own |
|---|---|
| **Environment awareness** | Detected macOS Python 3.9.6 on Cycle #1 and wrote a note to avoid Python 3.10+ syntax in future scripts |
| **Learning from feedback** | After hearing "I can't see the output file", it built a desktop delivery script and recorded the preference permanently |
| **Tool creation & self-testing** | Built Markdown-to-DOCX converters, background watchers, health checks, and a local voice assistant—each with `--selftest` |
| **Privacy restraint** | When exploring installed CLI tools, it explicitly restricted queries to `--visibility public` and logged permission boundaries |
| **Self-reflection** | Spotted itself polling an unchanged service too frequently, switched to longer sleep intervals, and logged the lesson |

---

## Quick Start

### Prerequisites
- **Python 3.9+**
- **Git**
- Any OpenAI-compatible LLM API supporting Tool Calling (DeepSeek, OpenAI, OpenRouter, Ollama, etc.)

### 1. Clone & Configure

```bash
git clone https://github.com/wwch123/minimal-agent.git
cd minimal-agent
cp .env.example .env
```

### 2. Edit `.env`

```env
LLM_API_KEY=your-api-key-here
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_MODEL=deepseek-flash
AGENT_MAX_STEPS=25
DASHBOARD_PORT=8765
```

### 3. Run

```bash
python3 agent.py
```

Or pass an initial instruction right away:

```bash
python3 agent.py "Explore this machine safely, record what tools are available, and introduce yourself."
```

Then open **http://127.0.0.1:8765** in your browser.

---

## Provider Examples

Minimal Agent speaks standard OpenAI Chat Completions (`/chat/completions`) with zero SDK lock-in:

<details>
<summary><strong>DeepSeek</strong> (Official API)</summary>

```env
LLM_API_KEY=sk-...
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_MODEL=deepseek-flash
```
</details>

<details>
<summary><strong>OpenAI</strong></summary>

```env
LLM_API_KEY=sk-...
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4o
```
</details>

<details>
<summary><strong>OpenRouter</strong> (Claude / Gemini / Llama / etc.)</summary>

```env
LLM_API_KEY=sk-or-...
LLM_BASE_URL=https://openrouter.ai/api/v1
LLM_MODEL=anthropic/claude-sonnet-4
```
</details>

<details>
<summary><strong>Local Ollama</strong> (100% offline)</summary>

```env
LLM_API_KEY=ollama
LLM_BASE_URL=http://127.0.0.1:11434/v1
LLM_MODEL=qwen2.5:14b
```
</details>

---

## Built-in Dashboard

Running `agent.py` automatically starts a zero-dependency local web dashboard at `http://127.0.0.1:8765`:

| Feature | Description |
|---|---|
| **Live Status & Controls** | Breathing status badge (`Thinking`, `Running`, `Waiting`, `Sleeping` countdown), **Wake Now** and **Pause / Resume** buttons |
| **Filterable Activity Feed** | Filter by *All / Key Dialogue / Shell / Thoughts*; verbose reasoning & shell outputs collapse cleanly without breaking scroll position |
| **Interactive Q&A** | When the agent calls `ask`, a highlighted prompt card appears with one-click option buttons + browser tab alert (`🔔`) |
| **Brain Inspector & Editor** | Rendered Markdown view for `todo.md`, `SELF.md`, `notes/`, and `tools/` with file search and **inline Edit → Save** |
| **Evolution Diff Viewer** | Click any automatic `git commit` in the history panel to expand its colorized diff |

---

## Configuration

| Variable | Default | Description |
|---|---|---|
| `LLM_API_KEY` | *(required)* | API key for your LLM provider |
| `LLM_BASE_URL` | `https://api.deepseek.com/v1` | OpenAI-compatible API base URL |
| `LLM_MODEL` | `deepseek-flash` | Model ID supporting function / tool calling |
| `AGENT_MAX_STEPS` | `25` | Safety cap on tool-calling steps per wake cycle |
| `DASHBOARD_PORT` | `8765` | Local port for the web dashboard |

---

## Customizing Your Agent

Because almost no behavior is hardcoded in Python, shaping your agent is as simple as editing Markdown files inside `workspace/`:

- **Change how it thinks & behaves** → Edit `workspace/SELF.md` (takes effect automatically on the next wake cycle—no restart needed).
- **Seed what it explores when idle** → Add questions or topics to `workspace/notes/curiosity.md`.
- **Grant or revoke access** → Update `workspace/notes/permissions.md`.
- **Roll back a bad self-modification** → Run `git -C workspace log --oneline` and `git -C workspace revert <hash>`.

---

## Safety & Privacy

> **Important:** `agent.py` executes real shell commands on your machine. Run it only in an environment you trust.

Built-in safeguards:
1. **Explicit permission etiquette** (`SELF.md` + `notes/permissions.md`): Read-only public/workspace exploration is allowed; touching private user directories, modifying files outside `workspace/`, or sending external messages requires asking first via `ask`.
2. **Hard red lines**: Never read or transmit secrets, keys, tokens, `~/.ssh`, `.env`, or keychains; never delete `.git`.
3. **Full auditability & rollback**: Every cycle is logged to `.agent_events.jsonl` and committed to `workspace/.git`.

---

## 中文文档

<details>
<summary><strong>点击展开完整中文说明</strong></summary>

### 设计理念

> **Agent = 模型 + 一个循环 + 一个文件夹 + 三个工具（`shell`、`ask`、`sleep`）**

与其用几万行代码给 Agent 搭复杂的编排框架、向量库和工具注册表，不如把这些能力交还给现代推理模型本身。整个核心仅 **~486 行零依赖 Python** + **64 行 `SELF.md`**，外加一个同样零依赖的本地 Web 看板：

- **零外部依赖**：纯 Python 标准库，无需 `pip install`，开箱即跑。
- **文件即记忆**：经验、偏好、教训全存成 `workspace/notes/` 下的 Markdown，用 `grep` 检索，人类随时可读可改。
- **固化阶梯（问人 → 规则 → 工具）**：
  1. 第一次不确定且高风险 → 用 `ask` 带选项问人；
  2. 收到回答后提炼规则写入 `notes/` → 下次自动复用；
  3. 高频重复任务 → 在 `tools/` 自己写脚本并跑通自测，彻底自动化。
- **持续在线与主动探索**：空闲时结合 `notes/curiosity.md` 主动探索本机能力与外部世界；涉及隐私目录或外部修改前先用 `ask` 礼貌申请权限并记录在 `notes/permissions.md`。
- **自我反思与拒绝“假勤奋”**：每次唤醒自动注入最近 5 次 git 存档摘要，让它能识别并叫停无意义的重复巡检。
- **每轮自动存档**：每次唤醒结束自动 `git commit`，看板里点击任意提交可直接看彩色 Diff，改坏随时 `git revert`。

### 快速开始

```bash
git clone https://github.com/wwch123/minimal-agent.git
cd minimal-agent
cp .env.example .env
# 在 .env 中填入任意 OpenAI 兼容接口的 API Key / Base URL / Model
python3 agent.py
```

启动后打开浏览器访问 **http://127.0.0.1:8765**，即可在看板中实时观察思考过程、回答提问、下发任务、在线编辑 `SELF.md` / `todo.md` 以及查看每次进化的 Git Diff。

</details>

---

## License

[MIT](./LICENSE)
