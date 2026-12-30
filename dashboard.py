"""
Minimal Web Dashboard for Self-Evolving Agent (v2).
纯 Python 标准库，单页内嵌前端：
- 实时状态 + 呼吸灯 + 休眠倒计时 + 一键唤醒 / 暂停恢复
- 可筛选、可折叠、不重置滚动条的实时活动流
- 大脑透视（Markdown 渲染 + 在线编辑保存 + 文件搜索）
- Git 进化历史（点击查看具体 Diff）
- 提问高亮卡片 + 浏览器标签页提醒
"""

import json
import queue
import re
import subprocess
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


class AgentState:
    """线程安全的共享状态与人机交互通道。"""

    def __init__(self, workspace: Path, events_file: Path, model: str) -> None:
        self.workspace = workspace
        self.events_file = events_file
        self.model = model
        self.lock = threading.Lock()

        self.status = "starting"
        self.cycle = 0
        self.step = 0
        self.current_action = ""
        self.sleep_until = 0.0
        self.sleep_reason = ""
        self.paused = False

        # 待回答的问题
        self.pending_question = None
        self._answer_event = threading.Event()
        self._answer_value = ""

        # 用户主动发来的消息（可打断休眠）
        self._inbox: "queue.Queue[str]" = queue.Queue()
        self._wake_event = threading.Event()

        self._next_event_id = 1
        self.events = self._load_recent_events()

    def _load_recent_events(self) -> list:
        if not self.events_file.exists():
            return []
        lines = self.events_file.read_text(encoding="utf-8", errors="replace").splitlines()
        items = []
        for line in lines[-150:]:
            try:
                ev = json.loads(line)
                ev.setdefault("id", self._next_event_id)
                self._next_event_id = max(self._next_event_id + 1, int(ev["id"]) + 1)
                items.append(ev)
            except (json.JSONDecodeError, ValueError):
                continue
        return items

    def add_event(self, kind: str, title: str, detail: str = "", meta: dict = None) -> None:
        with self.lock:
            ev_id = self._next_event_id
            self._next_event_id += 1
            ev = {
                "id": ev_id,
                "ts": datetime.now().strftime("%H:%M:%S"),
                "kind": kind,
                "title": title,
                "detail": detail,
                "meta": meta or {},
            }
            self.events.append(ev)
            if len(self.events) > 250:
                self.events = self.events[-250:]
        try:
            with self.events_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def set_status(self, status: str, action: str = "", cycle: int = None, step: int = None) -> None:
        with self.lock:
            self.status = status
            self.current_action = action
            if cycle is not None:
                self.cycle = cycle
            if step is not None:
                self.step = step
            if status != "sleeping":
                self.sleep_until = 0.0
                self.sleep_reason = ""

    def set_sleeping(self, seconds: int, reason: str) -> None:
        with self.lock:
            self.status = "sleeping"
            self.current_action = reason
            self.sleep_until = time.time() + seconds
            self.sleep_reason = reason

    # --- 暂停 / 恢复 / 立即唤醒 ---

    def set_paused(self, paused: bool) -> None:
        with self.lock:
            self.paused = paused
            if paused:
                self.status = "paused"
                self.current_action = "已被你暂停"
            else:
                self._wake_event.set()
        self.add_event("system", "已暂停 Agent" if paused else "已恢复 Agent 运行")

    def is_paused(self) -> bool:
        with self.lock:
            return self.paused

    def wake_now(self, note: str = "(用户在看板点击立即唤醒)") -> None:
        with self.lock:
            self.paused = False
        self._inbox.put(note)
        self._wake_event.set()
        self.add_event("system", "手动唤醒", note)

    # --- 提问 / 回答 ---

    def start_question(self, question: str, options: list = None) -> None:
        with self.lock:
            self.status = "waiting_human"
            self.current_action = "等待你的回答"
            self.pending_question = {
                "question": question,
                "options": options or [],
                "asked_at": datetime.now().strftime("%H:%M:%S"),
            }
            self._answer_value = ""
            self._answer_event.clear()

    def submit_answer(self, answer: str) -> bool:
        with self.lock:
            if self.pending_question is None:
                return False
            self._answer_value = answer
            self.pending_question = None
            self._answer_event.set()
            return True

    def wait_answer(self, timeout: float = 0.5):
        if self._answer_event.wait(timeout=timeout):
            with self.lock:
                return self._answer_value
        return None

    # --- 用户随时发消息 / 唤醒 ---

    def push_message(self, msg: str) -> None:
        with self.lock:
            self.paused = False
        self._inbox.put(msg)
        self._wake_event.set()
        self.add_event("user_message", "收到你的新消息", msg)

    def pop_message(self) -> str:
        try:
            return self._inbox.get_nowait()
        except queue.Empty:
            return ""

    def wait_wake(self, timeout: float = 0.5) -> bool:
        fired = self._wake_event.wait(timeout=timeout)
        if fired:
            self._wake_event.clear()
        return fired

    # --- 读取 / 写入 workspace ---

    def _safe_path(self, rel: str) -> Path:
        ws = self.workspace.resolve()
        target = (ws / rel).resolve()
        if target != ws and not str(target).startswith(str(ws) + "/"):
            raise PermissionError("path out of workspace")
        if ".git" in target.parts:
            raise PermissionError("cannot access .git")
        return target

    def _read_rel(self, rel: str) -> str:
        p = self.workspace / rel
        return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""

    def _list_rel(self, rel: str) -> list:
        d = self.workspace / rel
        if not d.exists():
            return []
        items = []
        for p in sorted(d.rglob("*")):
            if p.is_file() and ".git" not in p.parts:
                try:
                    st = p.stat()
                    items.append(
                        {
                            "path": str(p.relative_to(self.workspace)),
                            "size": st.st_size,
                            "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%m-%d %H:%M"),
                        }
                    )
                except OSError:
                    continue
        return items

    def _git_log(self, limit: int = 20) -> list:
        if not (self.workspace / ".git").exists():
            return []
        proc = subprocess.run(
            [
                "git",
                "log",
                f"-n{limit}",
                "--stat=60",
                "--pretty=format:COMMIT|%h|%ad|%s",
                "--date=format:%m-%d %H:%M",
            ],
            cwd=self.workspace,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            return []
        commits = []
        cur = None
        for line in proc.stdout.splitlines():
            if line.startswith("COMMIT|"):
                parts = line.split("|", 3)
                cur = {"hash": parts[1], "time": parts[2], "msg": parts[3], "stat": ""}
                commits.append(cur)
            elif cur is not None and line.strip():
                cur["stat"] += line.strip() + "\n"
        return commits

    def git_show(self, commit_hash: str) -> str:
        if not re.fullmatch(r"[0-9a-fA-F]{4,40}", commit_hash):
            raise ValueError("invalid commit hash")
        proc = subprocess.run(
            ["git", "show", "--stat", "--patch", "-U2", commit_hash],
            cwd=self.workspace,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise FileNotFoundError(commit_hash)
        out = proc.stdout
        if len(out) > 20000:
            out = out[:20000] + "\n... [diff truncated] ..."
        return out

    def snapshot(self) -> dict:
        with self.lock:
            now = time.time()
            sleep_remaining = max(0, int(self.sleep_until - now)) if self.status == "sleeping" else 0
            data = {
                "status": self.status,
                "paused": self.paused,
                "cycle": self.cycle,
                "step": self.step,
                "model": self.model,
                "current_action": self.current_action,
                "sleep_remaining": sleep_remaining,
                "sleep_reason": self.sleep_reason,
                "pending_question": self.pending_question,
                "events": list(self.events[-150:]),
            }
        data["todo"] = self._read_rel("todo.md")
        data["self_md"] = self._read_rel("SELF.md")
        data["notes"] = self._list_rel("notes")
        data["tools"] = self._list_rel("tools")
        data["git_log"] = self._git_log()
        return data

    def read_workspace_file(self, rel: str) -> str:
        target = self._safe_path(rel)
        if not target.is_file():
            raise FileNotFoundError(rel)
        return target.read_text(encoding="utf-8", errors="replace")

    def write_workspace_file(self, rel: str, content: str) -> None:
        target = self._safe_path(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        self.add_event("system", f"你在看板编辑了 {rel}")


DASHBOARD_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Minimal Agent 看板</title>
<style>
  :root {
    --bg: #0b0f14; --panel: #121821; --panel-2: #171f2b; --border: #253041;
    --text: #e6edf3; --muted: #8b9bb0; --accent: #58a6ff; --accent-dim: rgba(88,166,255,0.14);
    --green: #3fb950; --yellow: #e3b341; --red: #f85149; --purple: #bc8cff; --pink: #f778ba;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; background: var(--bg); color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", sans-serif;
    font-size: 13.5px; line-height: 1.55;
  }
  ::-webkit-scrollbar { width: 7px; height: 7px; }
  ::-webkit-scrollbar-track { background: transparent; }
  ::-webkit-scrollbar-thumb { background: #2b3648; border-radius: 99px; }
  ::-webkit-scrollbar-thumb:hover { background: #3b4a62; }

  header {
    display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px;
    padding: 10px 18px; border-bottom: 1px solid var(--border);
    background: rgba(18, 24, 33, 0.92); backdrop-filter: blur(10px);
    position: sticky; top: 0; z-index: 20;
  }
  .h-left { display: flex; align-items: center; gap: 12px; }
  .brand { font-weight: 700; font-size: 15px; letter-spacing: 0.2px; display: flex; align-items: center; gap: 8px; }
  .logo {
    width: 24px; height: 24px; border-radius: 7px;
    background: linear-gradient(135deg, #58a6ff, #bc8cff);
    display: inline-flex; align-items: center; justify-content: center; font-size: 13px; color: #0b0f14; font-weight: 800;
  }
  .badge {
    display: inline-flex; align-items: center; gap: 7px;
    padding: 4px 11px; border-radius: 999px; font-size: 12px; font-weight: 600;
    background: var(--panel-2); border: 1px solid var(--border);
  }
  .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--muted); }
  @keyframes pulse { 0%,100% { opacity: 1; transform: scale(1); } 50% { opacity: 0.45; transform: scale(0.85); } }
  .st-thinking .dot, .st-running_tool .dot { background: var(--green); box-shadow: 0 0 8px var(--green); animation: pulse 1.4s infinite; }
  .st-waiting_human .dot { background: var(--yellow); box-shadow: 0 0 8px var(--yellow); animation: pulse 1s infinite; }
  .st-sleeping .dot { background: var(--purple); }
  .st-paused .dot { background: var(--muted); }
  .st-error .dot { background: var(--red); }

  .h-mid { color: var(--muted); font-size: 12px; display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
  .stat-pill {
    background: var(--panel-2); border: 1px solid var(--border);
    padding: 2px 9px; border-radius: 999px; font-size: 11.5px; color: #b8c4d4;
  }
  .h-right { display: flex; align-items: center; gap: 8px; }
  .btn {
    background: var(--panel-2); color: var(--text); border: 1px solid var(--border);
    padding: 5px 11px; border-radius: 7px; cursor: pointer; font-size: 12px; font-weight: 600;
    transition: all 0.15s;
  }
  .btn:hover { border-color: var(--accent); color: var(--accent); }
  .btn.primary { background: var(--accent); color: #0b0f14; border-color: var(--accent); }
  .btn.primary:hover { opacity: 0.9; color: #0b0f14; }
  .btn.warn { border-color: rgba(227,179,65,0.5); color: var(--yellow); }
  .btn.warn:hover { background: rgba(227,179,65,0.12); }

  .layout {
    display: grid; grid-template-columns: 1.45fr 1fr; gap: 14px;
    padding: 14px 18px; height: calc(100vh - 55px);
  }
  @media (max-width: 980px) { .layout { grid-template-columns: 1fr; height: auto; } }

  .col { display: flex; flex-direction: column; gap: 14px; min-height: 0; }
  .card {
    background: var(--panel); border: 1px solid var(--border); border-radius: 12px;
    display: flex; flex-direction: column; min-height: 0; overflow: hidden;
  }
  .card-head {
    padding: 9px 14px; border-bottom: 1px solid var(--border); background: rgba(23,31,43,0.55);
    font-weight: 600; font-size: 13px; display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap;
  }
  .card-body { padding: 12px 14px; overflow-y: auto; flex: 1; }

  /* 提问高亮卡片 */
  .ask-box {
    border: 1px solid var(--yellow); background: linear-gradient(180deg, rgba(227,179,65,0.13), rgba(227,179,65,0.05));
    border-radius: 12px; padding: 14px; display: none; box-shadow: 0 0 24px rgba(227,179,65,0.12);
  }
  .ask-box.show { display: block; }
  .ask-title { color: var(--yellow); font-weight: 700; margin-bottom: 6px; display: flex; justify-content: space-between; }
  .ask-options { display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0; }
  .opt-btn {
    background: var(--panel); color: var(--text); border: 1px solid rgba(227,179,65,0.45);
    padding: 6px 12px; border-radius: 7px; cursor: pointer; font-size: 12.5px; transition: all 0.15s;
  }
  .opt-btn:hover { background: rgba(227,179,65,0.18); border-color: var(--yellow); color: #fff; }

  /* 筛选条 */
  .filters { display: flex; gap: 4px; flex-wrap: wrap; }
  .f-pill {
    background: transparent; color: var(--muted); border: 1px solid transparent;
    padding: 2px 8px; border-radius: 6px; cursor: pointer; font-size: 11.5px; font-weight: 600;
  }
  .f-pill:hover { color: var(--text); }
  .f-pill.active { background: var(--accent-dim); color: var(--accent); border-color: rgba(88,166,255,0.3); }

  /* 事件卡片 */
  .ev {
    border-radius: 8px; margin-bottom: 8px; border: 1px solid #1d2635;
    border-left: 3px solid var(--border); background: #0e141c; overflow: hidden;
  }
  .ev-head {
    display: flex; justify-content: space-between; align-items: center; gap: 8px;
    padding: 7px 11px; font-size: 12px; color: var(--muted); user-select: none;
  }
  .ev.collapsible .ev-head { cursor: pointer; }
  .ev.collapsible .ev-head:hover { background: rgba(255,255,255,0.03); }
  .ev-title-wrap { display: flex; align-items: center; gap: 7px; min-width: 0; }
  .ev-tag {
    font-size: 10.5px; padding: 1px 6px; border-radius: 4px; font-weight: 700; flex-shrink: 0;
    background: #1c2433; color: var(--muted);
  }
  .ev-title {
    font-weight: 600; color: var(--text); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .ev-preview {
    color: var(--muted); font-size: 11.5px; margin-left: 4px;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 340px;
  }
  .ev-ts { font-family: ui-monospace, Menlo, monospace; font-size: 11px; flex-shrink: 0; }
  .ev-detail {
    padding: 8px 11px 10px; border-top: 1px solid #1a2230;
    white-space: pre-wrap; word-break: break-word;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 12px; color: #c9d1d9; margin: 0; max-height: 280px; overflow-y: auto;
  }
  .ev.collapsed .ev-detail { display: none; }
  .ev-assistant .ev-detail, .ev-user_message .ev-detail, .ev-human_answer .ev-detail, .ev-tool_ask .ev-detail {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; font-size: 13px; color: var(--text);
  }

  .ev-thought { border-left-color: #4b5563; }
  .ev-thought .ev-tag { background: rgba(139,155,176,0.14); color: #9aa7b8; }
  .ev-assistant { border-left-color: var(--accent); background: rgba(88,166,255,0.06); }
  .ev-assistant .ev-tag { background: var(--accent-dim); color: var(--accent); }
  .ev-tool_shell { border-left-color: var(--green); }
  .ev-tool_shell .ev-tag { background: rgba(63,185,80,0.15); color: var(--green); }
  .ev-tool_ask, .ev-human_answer { border-left-color: var(--yellow); background: rgba(227,179,65,0.06); }
  .ev-tool_ask .ev-tag, .ev-human_answer .ev-tag { background: rgba(227,179,65,0.18); color: var(--yellow); }
  .ev-sleep { border-left-color: var(--purple); }
  .ev-sleep .ev-tag { background: rgba(188,140,255,0.16); color: var(--purple); }
  .ev-error { border-left-color: var(--red); background: rgba(248,81,73,0.08); }
  .ev-error .ev-tag { background: rgba(248,81,73,0.2); color: var(--red); }
  .ev-user_message { border-left-color: var(--pink); background: rgba(247,120,186,0.07); }
  .ev-user_message .ev-tag { background: rgba(247,120,186,0.18); color: var(--pink); }
  .ev-git_commit, .ev-system { border-left-color: #303c4f; opacity: 0.85; }

  /* 输入条 */
  .input-row { display: flex; gap: 8px; padding: 10px 12px; border-top: 1px solid var(--border); background: #0d1219; }
  input[type=text], textarea {
    flex: 1; background: var(--panel-2); color: var(--text); border: 1px solid var(--border);
    border-radius: 7px; padding: 8px 11px; font-size: 13px; outline: none; font-family: inherit;
  }
  input[type=text]:focus, textarea:focus { border-color: var(--accent); }

  /* 右侧 Tabs & Markdown 渲染 */
  .tabs { display: flex; gap: 4px; }
  .tab {
    background: transparent; color: var(--muted); border: none; padding: 4px 10px;
    border-radius: 6px; cursor: pointer; font-size: 12px; font-weight: 600;
  }
  .tab:hover { color: var(--text); }
  .tab.active { background: var(--accent-dim); color: var(--accent); }

  .md h1, .md h2, .md h3 { margin: 12px 0 6px; color: #f0f6fc; line-height: 1.3; }
  .md h1 { font-size: 16px; border-bottom: 1px solid var(--border); padding-bottom: 4px; }
  .md h2 { font-size: 14px; color: var(--accent); }
  .md h3 { font-size: 13px; color: #c9d1d9; }
  .md p { margin: 5px 0; }
  .md ul { margin: 4px 0 8px; padding-left: 18px; }
  .md li { margin: 3px 0; }
  .md code { background: #1c2433; padding: 1px 5px; border-radius: 4px; font-family: ui-monospace, Menlo, monospace; font-size: 12px; color: #a5d6ff; }
  .md pre { background: #0b0f14; border: 1px solid var(--border); border-radius: 7px; padding: 9px 11px; overflow-x: auto; font-size: 12px; }
  .md pre code { background: none; padding: 0; color: #c9d1d9; }
  .todo-done { color: var(--muted); text-decoration: line-through; }
  .chk { display: inline-block; width: 14px; font-weight: 700; margin-right: 4px; }
  .chk-on { color: var(--green); }
  .chk-off { color: var(--yellow); }

  pre.code-view {
    margin: 0; white-space: pre-wrap; word-break: break-word;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; color: #c9d1d9;
  }
  .editor-area {
    width: 100%; height: 100%; min-height: 280px; resize: none;
    font-family: ui-monospace, Menlo, monospace; font-size: 12.5px; line-height: 1.5;
  }

  .file-search { width: 100%; margin-bottom: 8px; padding: 6px 10px !important; font-size: 12px !important; }
  .file-list { display: flex; flex-direction: column; gap: 6px; }
  .file-item {
    display: flex; justify-content: space-between; align-items: center; gap: 8px;
    padding: 7px 10px; border-radius: 7px; background: #0e141c; border: 1px solid var(--border);
    cursor: pointer; font-family: ui-monospace, Menlo, monospace; font-size: 12px;
  }
  .file-item:hover { border-color: var(--accent); color: var(--accent); }
  .file-meta { color: var(--muted); font-size: 11px; flex-shrink: 0; }

  /* Git commits */
  .commit { padding: 7px 8px; border-radius: 7px; border-bottom: 1px solid #1a2230; font-size: 12px; cursor: pointer; }
  .commit:hover { background: rgba(255,255,255,0.03); }
  .commit-top { display: flex; justify-content: space-between; gap: 8px; }
  .commit-hash { color: var(--accent); font-family: monospace; margin-right: 6px; }
  .commit-time { color: var(--muted); font-size: 11px; flex-shrink: 0; }
  .commit-stat { color: var(--muted); font-family: monospace; font-size: 11px; white-space: pre-wrap; margin-top: 2px; }
  .commit-diff {
    margin-top: 8px; padding: 8px; background: #0b0f14; border: 1px solid var(--border); border-radius: 6px;
    font-family: ui-monospace, Menlo, monospace; font-size: 11px; white-space: pre-wrap; overflow-x: auto; max-height: 260px; overflow-y: auto;
  }
  .diff-add { color: var(--green); }
  .diff-del { color: var(--red); }
  .diff-hunk { color: var(--accent); }
</style>
</head>
<body>
<header>
  <div class="h-left">
    <div class="brand"><span class="logo">A</span><span>Minimal Agent</span></div>
    <span id="statusBadge" class="badge"><span class="dot"></span><span id="statusText">连接中...</span></span>
  </div>
  <div class="h-mid">
    <span id="metaModel" class="stat-pill">Model: -</span>
    <span id="metaCycle" class="stat-pill">Cycle #0</span>
    <span id="metaStats" class="stat-pill">笔记 0 · 工具 0</span>
    <span id="metaAction" style="max-width:260px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;"></span>
  </div>
  <div class="h-right">
    <button id="wakeBtn" class="btn" onclick="controlAgent('wake')" title="立即唤醒 Agent">立即唤醒</button>
    <button id="pauseBtn" class="btn warn" onclick="togglePause()" title="暂停或恢复自主循环">暂停</button>
  </div>
</header>

<div class="layout">
  <!-- 左列：提问 + 实时活动流 + 发消息 -->
  <div class="col">
    <div id="askBox" class="ask-box">
      <div class="ask-title">
        <span>Agent 正在等你回答</span>
        <span id="askTime" style="font-size:11.5px;font-weight:400;opacity:0.85;"></span>
      </div>
      <div id="askQuestion" style="white-space: pre-wrap; margin-bottom: 6px;"></div>
      <div id="askOptions" class="ask-options"></div>
      <div style="display:flex;gap:8px;margin-top:8px;">
        <input id="askInput" type="text" placeholder="输入你的回答，按回车提交..." />
        <button class="btn primary" onclick="sendAnswer()">提交回答</button>
      </div>
    </div>

    <div class="card" style="flex:1;">
      <div class="card-head">
        <div style="display:flex;align-items:center;gap:10px;">
          <span>实时活动流</span>
          <div class="filters">
            <button class="f-pill active" data-filter="all" onclick="setFilter('all')">全部</button>
            <button class="f-pill" data-filter="key" onclick="setFilter('key')">关键对话</button>
            <button class="f-pill" data-filter="shell" onclick="setFilter('shell')">命令</button>
            <button class="f-pill" data-filter="thought" onclick="setFilter('thought')">思考</button>
          </div>
        </div>
        <span id="evCount" style="color:var(--muted);font-weight:400;font-size:12px;">0 条</span>
      </div>
      <div id="feed" class="card-body"></div>
      <div class="input-row">
        <input id="msgInput" type="text" placeholder="给 Agent 发指令或聊天（休眠中会立即唤醒）..." />
        <button class="btn primary" onclick="sendMessage()">发送</button>
      </div>
    </div>
  </div>

  <!-- 右列：大脑状态（Todo / Notes / Tools / SELF）+ Git 进化记录 -->
  <div class="col">
    <div class="card" style="flex:1.15;">
      <div class="card-head">
        <div class="tabs">
          <button class="tab active" data-tab="todo" onclick="switchTab('todo')">todo.md</button>
          <button class="tab" data-tab="notes" onclick="switchTab('notes')">notes/</button>
          <button class="tab" data-tab="tools" onclick="switchTab('tools')">tools/</button>
          <button class="tab" data-tab="self" onclick="switchTab('self')">SELF.md</button>
        </div>
        <div style="display:flex;align-items:center;gap:6px;">
          <button id="editBtn" class="btn" style="padding:2px 8px;font-size:11.5px;" onclick="toggleEdit()">编辑</button>
          <button id="saveBtn" class="btn primary" style="display:none;padding:2px 8px;font-size:11.5px;" onclick="saveEdit()">保存</button>
          <button id="cancelBtn" class="btn" style="display:none;padding:2px 8px;font-size:11.5px;" onclick="cancelEdit()">取消</button>
          <span id="fileBack" style="display:none;cursor:pointer;color:var(--accent);font-size:12px;" onclick="closeFile()">← 返回</span>
        </div>
      </div>
      <div id="brainBody" class="card-body"></div>
    </div>

    <div class="card" style="flex:0.75;">
      <div class="card-head">
        <span>进化记录（点击查看 Diff）</span>
        <span id="gitCount" style="color:var(--muted);font-weight:400;font-size:12px;"></span>
      </div>
      <div id="gitBody" class="card-body"></div>
    </div>
  </div>
</div>

<script>
const STATUS_LABELS = {
  starting: '启动中', thinking: '思考中', running_tool: '执行命令',
  waiting_human: '等你回答', sleeping: '休眠中', paused: '已暂停', error: '出错重试'
};
const KIND_TAGS = {
  thought: '思考', assistant: '回复', tool_shell: 'Shell',
  tool_ask: '提问', human_answer: '回答', user_message: '你',
  sleep: '休眠', git_commit: '存档', error: '错误', system: '系统'
};
const COLLAPSIBLE_KINDS = new Set(['thought', 'tool_shell', 'git_commit']);

let lastState = null;
let activeTab = 'todo';
let activeFilter = 'all';
let viewingFile = null;
let viewingContent = '';
let isEditing = false;
let fileFilterText = '';

const expandedEvents = new Set();
const renderedEventIds = new Set();
let lastBrainKey = '';
let lastGitHash = '';
const expandedCommits = new Set();
const commitDiffCache = {};

function esc(s) {
  return String(s || '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
}

function fmtSize(n) {
  return n < 1024 ? n + 'B' : (n / 1024).toFixed(1) + 'KB';
}

// 轻量 Markdown 渲染（零依赖）
function renderMarkdown(md) {
  const lines = String(md || '').split('\n');
  let html = '', inCode = false, inUl = false;
  const inline = s => esc(s)
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');

  for (const raw of lines) {
    if (raw.trim().startsWith('```')) {
      if (inUl) { html += '</ul>'; inUl = false; }
      html += inCode ? '</code></pre>' : '<pre><code>';
      inCode = !inCode;
      continue;
    }
    if (inCode) { html += esc(raw) + '\n'; continue; }
    const line = raw;
    if (/^###\s+/.test(line)) { if (inUl) { html += '</ul>'; inUl = false; } html += `<h3>${inline(line.slice(4))}</h3>`; }
    else if (/^##\s+/.test(line)) { if (inUl) { html += '</ul>'; inUl = false; } html += `<h2>${inline(line.slice(3))}</h2>`; }
    else if (/^#\s+/.test(line)) { if (inUl) { html += '</ul>'; inUl = false; } html += `<h1>${inline(line.slice(2))}</h1>`; }
    else if (/^\s*[-*]\s+\[([ xX])\]\s+/.test(line)) {
      if (!inUl) { html += '<ul style="list-style:none;padding-left:4px;">'; inUl = true; }
      const m = line.match(/^\s*[-*]\s+\[([ xX])\]\s+(.*)$/);
      const done = m[1].toLowerCase() === 'x';
      html += `<li class="${done ? 'todo-done' : ''}"><span class="chk ${done ? 'chk-on' : 'chk-off'}">${done ? '✓' : '○'}</span>${inline(m[2])}</li>`;
    } else if (/^\s*[-*]\s+/.test(line)) {
      if (!inUl) { html += '<ul>'; inUl = true; }
      html += `<li>${inline(line.replace(/^\s*[-*]\s+/, ''))}</li>`;
    } else if (line.trim() === '') {
      if (inUl) { html += '</ul>'; inUl = false; }
    } else {
      if (inUl) { html += '</ul>'; inUl = false; }
      html += `<p>${inline(line)}</p>`;
    }
  }
  if (inUl) html += '</ul>';
  if (inCode) html += '</code></pre>';
  return `<div class="md">${html || '<span style="color:var(--muted)">(空)</span>'}</div>`;
}

// --- 事件流 ---

function matchesFilter(kind) {
  if (activeFilter === 'all') return true;
  if (activeFilter === 'key') return ['assistant', 'tool_ask', 'human_answer', 'user_message', 'error', 'sleep'].includes(kind);
  if (activeFilter === 'shell') return kind === 'tool_shell';
  if (activeFilter === 'thought') return kind === 'thought';
  return true;
}

function setFilter(f) {
  activeFilter = f;
  document.querySelectorAll('.f-pill').forEach(el => el.classList.toggle('active', el.dataset.filter === f));
  renderedEventIds.clear();
  document.getElementById('feed').innerHTML = '';
  if (lastState) renderEvents(lastState.events || [], true);
}

function toggleEvent(id) {
  const el = document.getElementById('ev-' + id);
  if (!el) return;
  if (expandedEvents.has(id)) {
    expandedEvents.delete(id);
    el.classList.add('collapsed');
  } else {
    expandedEvents.add(id);
    el.classList.remove('collapsed');
  }
}

function renderEvents(evs, forceScroll) {
  const feed = document.getElementById('feed');
  const atBottom = forceScroll || (feed.scrollHeight - feed.scrollTop - feed.clientHeight < 70);
  const filtered = evs.filter(e => matchesFilter(e.kind));
  document.getElementById('evCount').textContent = `${filtered.length} 条`;

  let added = false;
  for (const e of filtered) {
    const id = e.id || (e.ts + '-' + e.title);
    if (renderedEventIds.has(id)) continue;
    renderedEventIds.add(id);
    added = true;

    const collapsible = COLLAPSIBLE_KINDS.has(e.kind) && Boolean(e.detail);
    const collapsed = collapsible && !expandedEvents.has(id);
    const preview = collapsed ? (e.detail.split('\n')[0] || '').slice(0, 70) : '';

    const div = document.createElement('div');
    div.id = 'ev-' + id;
    div.className = `ev ev-${e.kind}${collapsible ? ' collapsible' : ''}${collapsed ? ' collapsed' : ''}`;
    div.innerHTML = `
      <div class="ev-head" ${collapsible ? `onclick="toggleEvent('${esc(id)}')"` : ''}>
        <div class="ev-title-wrap">
          <span class="ev-tag">${esc(KIND_TAGS[e.kind] || e.kind)}</span>
          <span class="ev-title">${esc(e.title)}</span>
          ${preview ? `<span class="ev-preview">${esc(preview)}</span>` : ''}
        </div>
        <span class="ev-ts">${esc(e.ts)}</span>
      </div>
      ${e.detail ? `<pre class="ev-detail">${esc(e.detail)}</pre>` : ''}
    `;
    feed.appendChild(div);
  }
  if (added && atBottom) feed.scrollTop = feed.scrollHeight;
}

// --- 右侧大脑视图（只在变化时重绘，绝不跳滚动条）---

function currentEditablePath() {
  if (viewingFile) return viewingFile;
  if (activeTab === 'todo') return 'todo.md';
  if (activeTab === 'self') return 'SELF.md';
  return null;
}

function updateBrainButtons() {
  const editable = Boolean(currentEditablePath());
  document.getElementById('editBtn').style.display = (editable && !isEditing) ? 'inline-block' : 'none';
  document.getElementById('saveBtn').style.display = isEditing ? 'inline-block' : 'none';
  document.getElementById('cancelBtn').style.display = isEditing ? 'inline-block' : 'none';
  document.getElementById('fileBack').style.display = (viewingFile && !isEditing) ? 'inline' : 'none';
}

function switchTab(t) {
  isEditing = false;
  activeTab = t;
  viewingFile = null;
  lastBrainKey = '';
  document.querySelectorAll('.tab').forEach(el => el.classList.toggle('active', el.dataset.tab === t));
  renderBrain(true);
}

function closeFile() {
  isEditing = false;
  viewingFile = null;
  lastBrainKey = '';
  renderBrain(true);
}

async function openFile(path) {
  const res = await fetch('/api/file?path=' + encodeURIComponent(path));
  if (!res.ok) return;
  const data = await res.json();
  isEditing = false;
  viewingFile = path;
  viewingContent = data.content;
  lastBrainKey = '';
  renderBrain(true);
}

function toggleEdit() {
  const path = currentEditablePath();
  if (!path || !lastState) return;
  isEditing = true;
  const content = viewingFile ? viewingContent : (activeTab === 'todo' ? lastState.todo : lastState.self_md);
  updateBrainButtons();
  document.getElementById('brainBody').innerHTML = `<textarea id="editorBox" class="editor-area">${esc(content)}</textarea>`;
}

function cancelEdit() {
  isEditing = false;
  lastBrainKey = '';
  renderBrain(true);
}

async function saveEdit() {
  const path = currentEditablePath();
  const box = document.getElementById('editorBox');
  if (!path || !box) return;
  const content = box.value;
  const res = await fetch('/api/file', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({path, content})
  });
  if (res.ok) {
    if (viewingFile) viewingContent = content;
    isEditing = false;
    lastBrainKey = '';
    poll();
  }
}

function renderBrain(force) {
  if (!lastState || isEditing) return;
  updateBrainButtons();
  const box = document.getElementById('brainBody');

  if (viewingFile) {
    const key = 'file:' + viewingFile + ':' + viewingContent.length;
    if (!force && key === lastBrainKey) return;
    lastBrainKey = key;
    const isMd = viewingFile.endsWith('.md');
    box.innerHTML = `<div style="color:var(--accent);margin-bottom:8px;font-family:monospace;font-size:12px;">${esc(viewingFile)}</div>`
      + (isMd ? renderMarkdown(viewingContent) : `<pre class="code-view">${esc(viewingContent)}</pre>`);
    return;
  }

  if (activeTab === 'todo' || activeTab === 'self') {
    const text = activeTab === 'todo' ? lastState.todo : lastState.self_md;
    const key = activeTab + ':' + text;
    if (!force && key === lastBrainKey) return;
    lastBrainKey = key;
    box.innerHTML = renderMarkdown(text);
    return;
  }

  const list = (lastState[activeTab] || []).filter(item =>
    !fileFilterText || item.path.toLowerCase().includes(fileFilterText.toLowerCase())
  );
  const key = activeTab + ':' + fileFilterText + ':' + list.map(i => i.path + i.size + i.mtime).join('|');
  if (!force && key === lastBrainKey) return;
  lastBrainKey = key;

  const listHtml = list.length ? list.map(f => `
    <div class="file-item" onclick="openFile('${esc(f.path)}')">
      <span>${esc(f.path)}</span>
      <span class="file-meta">${fmtSize(f.size)} · ${esc(f.mtime)}</span>
    </div>
  `).join('') : '<div style="color:var(--muted);">暂无匹配文件</div>';

  box.innerHTML = `
    <input class="file-search" type="text" placeholder="搜索 ${activeTab}/ 文件..." value="${esc(fileFilterText)}"
      oninput="fileFilterText=this.value; renderBrain(true);" />
    <div class="file-list">${listHtml}</div>
  `;
  const searchEl = box.querySelector('.file-search');
  if (searchEl && fileFilterText) { searchEl.focus(); searchEl.setSelectionRange(fileFilterText.length, fileFilterText.length); }
}

// --- Git 历史 + 点击看 Diff ---

function colorDiff(text) {
  return esc(text).split('\n').map(line => {
    if (line.startsWith('+') && !line.startsWith('+++')) return `<span class="diff-add">${line}</span>`;
    if (line.startsWith('-') && !line.startsWith('---')) return `<span class="diff-del">${line}</span>`;
    if (line.startsWith('@@')) return `<span class="diff-hunk">${line}</span>`;
    return line;
  }).join('\n');
}

async function toggleCommit(hash) {
  if (expandedCommits.has(hash)) {
    expandedCommits.delete(hash);
    renderGit(true);
    return;
  }
  expandedCommits.add(hash);
  if (!commitDiffCache[hash]) {
    commitDiffCache[hash] = '加载 Diff 中...';
    renderGit(true);
    const res = await fetch('/api/commit?hash=' + encodeURIComponent(hash));
    commitDiffCache[hash] = res.ok ? (await res.json()).diff : '加载失败';
  }
  renderGit(true);
}

function renderGit(force) {
  if (!lastState) return;
  const commits = lastState.git_log || [];
  const headHash = commits.length ? commits[0].hash + ':' + commits.length : 'empty';
  if (!force && headHash === lastGitHash) return;
  lastGitHash = headHash;

  document.getElementById('gitCount').textContent = `${commits.length} 次提交`;
  const gitBody = document.getElementById('gitBody');
  gitBody.innerHTML = commits.length ? commits.map(c => `
    <div class="commit" onclick="toggleCommit('${esc(c.hash)}')">
      <div class="commit-top">
        <span><span class="commit-hash">${esc(c.hash)}</span>${esc(c.msg)}</span>
        <span class="commit-time">${esc(c.time)}</span>
      </div>
      ${c.stat ? `<div class="commit-stat">${esc(c.stat.trim())}</div>` : ''}
      ${expandedCommits.has(c.hash) ? `<div class="commit-diff" onclick="event.stopPropagation()">${colorDiff(commitDiffCache[c.hash] || '')}</div>` : ''}
    </div>
  `).join('') : '<div style="color:var(--muted);">暂无提交记录</div>';
}

// --- 主状态刷新 ---

function renderState(s) {
  lastState = s;
  const badge = document.getElementById('statusBadge');
  badge.className = 'badge st-' + s.status;
  let stText = STATUS_LABELS[s.status] || s.status;
  if (s.status === 'sleeping') stText += ` · ${s.sleep_remaining}s`;
  document.getElementById('statusText').textContent = stText;

  document.getElementById('metaModel').textContent = s.model;
  document.getElementById('metaCycle').textContent = `Cycle #${s.cycle} · Step ${s.step}`;
  document.getElementById('metaStats').textContent = `笔记 ${(s.notes||[]).length} · 工具 ${(s.tools||[]).length}`;
  document.getElementById('metaAction').textContent = s.current_action || '';

  const pauseBtn = document.getElementById('pauseBtn');
  pauseBtn.textContent = s.paused ? '恢复运行' : '暂停';
  pauseBtn.className = s.paused ? 'btn primary' : 'btn warn';

  // 标签页标题提醒
  document.title = s.pending_question ? '🔔 [等你回答] Minimal Agent 看板' : 'Minimal Agent 看板';

  // 提问卡片
  const askBox = document.getElementById('askBox');
  if (s.pending_question) {
    askBox.classList.add('show');
    document.getElementById('askTime').textContent = s.pending_question.asked_at || '';
    document.getElementById('askQuestion').textContent = s.pending_question.question;
    const opts = s.pending_question.options || [];
    document.getElementById('askOptions').innerHTML = opts.map(o =>
      `<button class="opt-btn" onclick="sendAnswer('${esc(o).replace(/'/g, "\\'")}')">${esc(o)}</button>`
    ).join('');
  } else {
    askBox.classList.remove('show');
  }

  renderEvents(s.events || [], false);
  renderBrain(false);
  renderGit(false);
}

// --- 交互 ---

async function controlAgent(action) {
  await fetch('/api/control', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({action})
  });
  poll();
}

function togglePause() {
  if (!lastState) return;
  controlAgent(lastState.paused ? 'resume' : 'pause');
}

async function sendAnswer(val) {
  const input = document.getElementById('askInput');
  const text = (val !== undefined ? val : input.value).trim();
  if (!text) return;
  await fetch('/api/answer', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({answer: text})
  });
  input.value = '';
  poll();
}

async function sendMessage() {
  const input = document.getElementById('msgInput');
  const text = input.value.trim();
  if (!text) return;
  await fetch('/api/message', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({message: text})
  });
  input.value = '';
  poll();
}

document.getElementById('askInput').addEventListener('keydown', e => { if (e.key === 'Enter') sendAnswer(); });
document.getElementById('msgInput').addEventListener('keydown', e => { if (e.key === 'Enter') sendMessage(); });

async function poll() {
  try {
    const res = await fetch('/api/state');
    if (res.ok) renderState(await res.json());
  } catch (e) {}
}
poll();
setInterval(poll, 1200);
</script>
</body>
</html>
"""


def start_dashboard(state: AgentState, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _send_json(self, obj: dict, code: int = 200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path == "/":
                body = DASHBOARD_HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif parsed.path == "/api/state":
                self._send_json(state.snapshot())
            elif parsed.path == "/api/file":
                q = parse_qs(parsed.query)
                rel = (q.get("path") or [""])[0]
                try:
                    content = state.read_workspace_file(rel)
                    self._send_json({"path": rel, "content": content})
                except (FileNotFoundError, PermissionError):
                    self._send_json({"error": "file not found"}, 404)
            elif parsed.path == "/api/commit":
                q = parse_qs(parsed.query)
                h = (q.get("hash") or [""])[0]
                try:
                    diff = state.git_show(h)
                    self._send_json({"hash": h, "diff": diff})
                except (FileNotFoundError, ValueError):
                    self._send_json({"error": "commit not found"}, 404)
            else:
                self._send_json({"error": "not found"}, 404)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8", errors="replace") if length else "{}"
            try:
                body = json.loads(raw)
            except json.JSONDecodeError:
                body = {}

            if self.path == "/api/answer":
                ans = str(body.get("answer", "")).strip()
                ok = state.submit_answer(ans) if ans else False
                self._send_json({"ok": ok})
            elif self.path == "/api/message":
                msg = str(body.get("message", "")).strip()
                if msg:
                    state.push_message(msg)
                self._send_json({"ok": bool(msg)})
            elif self.path == "/api/control":
                action = str(body.get("action", "")).strip()
                if action == "wake":
                    state.wake_now()
                    self._send_json({"ok": True})
                elif action == "pause":
                    state.set_paused(True)
                    self._send_json({"ok": True})
                elif action == "resume":
                    state.set_paused(False)
                    self._send_json({"ok": True})
                else:
                    self._send_json({"error": "unknown action"}, 400)
            elif self.path == "/api/file":
                rel = str(body.get("path", "")).strip()
                content = str(body.get("content", ""))
                try:
                    state.write_workspace_file(rel, content)
                    self._send_json({"ok": True})
                except PermissionError:
                    self._send_json({"error": "forbidden"}, 403)
            else:
                self._send_json({"error": "not found"}, 404)

    class ReusableHTTPServer(ThreadingHTTPServer):
        allow_reuse_address = True

    server = ReusableHTTPServer((host, port), Handler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server
