# Minimal Agent

> **Agent = Model + 1 Loop + 1 Folder + 3 Tools (`shell`, `ask`, `sleep`)**

A zero-dependency, self-evolving apprentice agent built in **~486 lines of pure Python** and a **64-line `SELF.md`**—plus a built-in zero-dependency web dashboard.

No LangChain. No heavy orchestration frameworks. No vector database required. Just give a strong LLM a loop, a git-versioned folder, three primitives, and curiosity.

---

## Core Philosophy

Most agent frameworks over-engineer what modern reasoning models can already do natively:

| Capability | How Minimal Agent Does It |
|---|---|
| **Memory** | Plain Markdown files in `workspace/notes/`, searched with `grep` |
| **Tool Creation & Evolution** | The agent writes, tests, and refactors its own scripts in `workspace/tools/` |
| **Human-in-the-Loop Learning** | Only calls `ask` when uncertain & high-risk, then saves your answer as a reusable rule in `notes/` |
| **Always-On & Curiosity** | Runs in a continuous wake/sleep loop, exploring `notes/curiosity.md` when idle |
| **Self-Reflection** | Sees its last 5 git commits on every wake-up to avoid "fake busywork" and repetitive loops |
| **Safety & Rollback** | Every cycle ends with an automatic `git commit` inside `workspace/`—inspect diffs or `git revert` anytime |

### The Solidification Ladder
1. **1st time (uncertain)** → Ask the human (`ask`)
2. **2nd time (similar)** → Look up `notes/` and solve it automatically
3. **Nth time (repetitive)** → Build & self-test a reusable script in `tools/`

---

## Architecture

```text
minimal-agent/
├── agent.py              # ~486-line core: wake loop, 3 tools, retries, auto git commit
├── dashboard.py          # Zero-dependency local Web UI (live feed, Q&A, file editor, git diffs)
├── .env.example          # OpenAI-compatible API configuration
└── workspace/            # The agent's git-versioned brain & body
    ├── SELF.md           # Behavioral soul (apprentice rules, curiosity, privacy, reflection)
    ├── todo.md           # Shared task list (editable by both human and agent)
    ├── notes/            # Long-term memory, preferences, curiosity.md, permissions.md
    └── tools/            # Self-written & self-tested scripts
```

### Only 3 Primitives
- **`shell`**: Run commands in `workspace/` (read/write files, search notes, build & execute tools).
- **`ask`**: Ask the human with context + options when uncertain or requesting privacy permissions.
- **`sleep`**: Rest for N seconds when done (instantly interruptible via the dashboard or terminal).

---

## Quick Start

Requires **Python 3.9+** and `git`. Zero `pip install` needed.

```bash
git clone https://github.com/wwch123/minimal-agent.git
cd minimal-agent
cp .env.example .env
```

Edit `.env` with any OpenAI-compatible API (DeepSeek, OpenAI, OpenRouter, Ollama, etc.):

```env
LLM_API_KEY=your-api-key
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_MODEL=deepseek-flash
AGENT_MAX_STEPS=25
DASHBOARD_PORT=8765
```

Run:

```bash
python3 agent.py
```

Or start with an initial goal:

```bash
python3 agent.py "Explore this machine safely and introduce yourself"
```

Open the built-in dashboard at **http://127.0.0.1:8765**:
- Watch live status, reasoning traces, shell commands, and outputs (filterable & collapsible)
- Answer `ask` prompts directly with one-click option buttons
- Send new instructions anytime (wakes the agent immediately if sleeping)
- Browse & live-edit `todo.md`, `SELF.md`, `notes/`, and `tools/`
- Click any git commit to inspect the exact diff of how the agent evolved

---

## Safety & Privacy

- `agent.py` executes shell commands directly on your machine—run it in an environment you trust.
- `workspace/SELF.md` and `workspace/notes/permissions.md` define clear boundaries (asking before touching private folders or external writes, never reading credentials/keys).
- Every wake cycle is snapshotted via `git commit` inside `workspace/`.

---

## 中文简介

> **Agent = 模型 + 一个循环 + 一个文件夹 + 三个工具（`shell`、`ask`、`sleep`）**

零外部依赖（纯 Python 标准库），核心仅约 486 行代码 + 64 行 `SELF.md`，内置本地 Web 看板：

- **不确定才问，问过就记住**：高风险或缺少偏好时用 `ask` 带选项提问，收到回答后提炼规则写入 `notes/`，下次自动复用。
- **固化阶梯**：问人 → 规则笔记（`notes/`）→ 自建工具脚本（`tools/`），不断把高频工作自动化。
- **持续在线与主动探索**：空闲时结合 `notes/curiosity.md` 探索环境与外部世界，并在 `notes/permissions.md` 中遵守隐私与权限边界。
- **自我反思与可回滚**：每次唤醒自带最近 5 次 git 存档摘要避免“假勤奋”，每轮自动 `git commit`，随时可看 diff 或回滚。

快速启动：复制 `.env.example` 为 `.env` 填入任意 OpenAI 兼容接口配置，运行 `python3 agent.py`，打开 `http://127.0.0.1:8765` 即可。

## License

MIT
