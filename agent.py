#!/usr/bin/env python3
"""
Minimal Self-Evolving Agent
本质：Agent = 模型 + 一个循环 + 一个文件夹 + 三个工具 (shell, ask, sleep) + 看板
零外部依赖，仅使用 Python 标准库。
"""

import http.client
import json
import os
import select
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from dashboard import AgentState, start_dashboard

BASE_DIR = Path(__file__).resolve().parent
WORKSPACE = BASE_DIR / "workspace"
EVENTS_FILE = BASE_DIR / ".agent_events.jsonl"
MAX_OUTPUT_CHARS = 8000


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


# ---------------------------------------------------------------------------
# Tools (only 3 primitives)
# ---------------------------------------------------------------------------

TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "shell",
            "description": (
                "在 workspace 目录下执行一条 shell 命令。"
                "用于读写文件、检索 notes/ 和 tools/、编写和运行工具脚本、执行任务等。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "要执行的 shell 命令"},
                    "timeout": {"type": "integer", "description": "超时时间（秒），默认 60"},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ask",
            "description": (
                "向人类提问并等待回答。仅在不确定且高风险、缺少人类偏好、或卡住时使用。"
                "提问时给出简短上下文、选项和你的推荐。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {"type": "string", "description": "要问人类的问题"},
                    "options": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "可选的建议选项列表",
                    },
                },
                "required": ["question"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sleep",
            "description": "当前阶段工作完成或暂无待办时休息一段时间，等待下次唤醒或人类新消息。",
            "parameters": {
                "type": "object",
                "properties": {
                    "seconds": {"type": "integer", "description": "休息秒数（建议 30 ~ 3600）"},
                    "reason": {"type": "string", "description": "休息原因或下一步计划"},
                },
                "required": ["seconds", "reason"],
            },
        },
    },
]


def truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return text[:half] + f"\n... [truncated {len(text) - limit} chars] ...\n" + text[-half:]


def has_tty() -> bool:
    try:
        return sys.stdin.isatty()
    except Exception:
        return False


def tool_shell(state: AgentState, command: str, timeout: int = 60) -> str:
    state.set_status("running_tool", f"$ {command}")
    print(f"\n\033[36m$ {command}\033[0m", flush=True)
    try:
        proc = subprocess.run(
            command,
            shell=True,
            cwd=WORKSPACE,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        out = ""
        if proc.stdout:
            out += proc.stdout
        if proc.stderr:
            out += ("\n[stderr]\n" if out else "[stderr]\n") + proc.stderr
        out = truncate(out.strip() or "(no output)")
        preview = out if len(out) <= 400 else out[:400] + "..."
        print(f"\033[90m(exit={proc.returncode}) {preview}\033[0m", flush=True)
        state.add_event("tool_shell", f"$ {command} (exit={proc.returncode})", out[:2000])
        return f"exit_code: {proc.returncode}\n{out}"
    except subprocess.TimeoutExpired:
        msg = f"Command timed out after {timeout}s"
        print(f"\033[31m({msg})\033[0m", flush=True)
        state.add_event("error", f"$ {command} 超时", msg)
        return f"exit_code: -1\n{msg}"
    except Exception as e:
        state.add_event("error", f"$ {command} 异常", str(e))
        return f"exit_code: -1\nError: {e}"


def tool_ask(state: AgentState, question: str, options: list = None) -> str:
    """支持在看板或终端任意一处回答。"""
    state.start_question(question, options)
    opt_text = ("\n选项:\n" + "\n".join(f"- {o}" for o in options)) if options else ""
    state.add_event("tool_ask", "向你提问", question + opt_text)

    print("\n\033[33m" + "=" * 60)
    print("[Agent 提问]（可在看板或此处直接回答）")
    print(question)
    if options:
        print("\n参考选项:")
        for i, opt in enumerate(options, 1):
            print(f"  {i}. {opt}")
    print("=" * 60 + "\033[0m", flush=True)

    tty = has_tty()
    if tty:
        sys.stdout.write("\033[32m你的回答 > \033[0m")
        sys.stdout.flush()

    while True:
        ans = state.wait_answer(timeout=0.3)
        if ans is not None:
            print(f"\n\033[32m[收到看板回答] {ans}\033[0m", flush=True)
            state.add_event("human_answer", "收到你的回答", ans)
            return ans or "(用户未输入内容)"
        if tty:
            try:
                ready, _, _ = select.select([sys.stdin], [], [], 0.2)
            except (OSError, ValueError):
                ready = []
            if ready:
                line = sys.stdin.readline()
                if line:
                    ans = line.strip()
                    state.submit_answer(ans)
                    state.add_event("human_answer", "收到你的回答", ans)
                    return ans or "(用户未输入内容)"


def wait_or_interrupt(state: AgentState, seconds: int, reason: str) -> str:
    """休眠指定秒数；期间可在看板或终端随时发消息唤醒。"""
    seconds = max(5, int(seconds))
    state.set_sleeping(seconds, reason)
    state.add_event("sleep", f"休眠 {seconds}s", reason)
    print(
        f"\n\033[35m[休眠 {seconds}s] {reason}\n"
        f"提示: 在看板或终端输入消息可立即唤醒，Ctrl+C 退出。\033[0m",
        flush=True,
    )
    deadline = time.time() + seconds
    tty = has_tty()
    while True:
        queued = state.pop_message()
        if queued:
            return queued
        remaining = deadline - time.time()
        if remaining <= 0:
            return ""
        if state.wait_wake(timeout=min(0.4, remaining)):
            queued = state.pop_message()
            if queued:
                return queued
        if tty:
            try:
                ready, _, _ = select.select([sys.stdin], [], [], 0.1)
            except (OSError, ValueError):
                ready = []
            if ready:
                line = sys.stdin.readline()
                if line:
                    msg = line.strip() or "(用户手动唤醒)"
                    state.add_event("user_message", "收到你的新消息", msg)
                    return msg


# ---------------------------------------------------------------------------
# LLM Client (OpenAI-compatible, zero dependencies)
# ---------------------------------------------------------------------------

def call_llm(messages: list) -> dict:
    api_key = os.getenv("LLM_API_KEY", "").strip()
    base_url = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1").rstrip("/")
    model = os.getenv("LLM_MODEL", "deepseek-flash").strip()

    if not api_key:
        raise RuntimeError("未设置 LLM_API_KEY。请在 .env 中配置。")

    url = f"{base_url}/chat/completions"
    payload = {
        "model": model,
        "messages": messages,
        "tools": TOOLS_SCHEMA,
        "tool_choice": "auto",
    }
    body_bytes = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        "Connection": "close",
    }

    last_err = None
    for attempt in range(4):
        req = urllib.request.Request(url, data=body_bytes, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return data["choices"][0]["message"]
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            if e.code in (429, 500, 502, 503, 504) and attempt < 3:
                wait = 2 ** (attempt + 1)
                print(f"\033[33m[LLM] HTTP {e.code}，{wait}s 后重试 ({attempt + 1}/3)...\033[0m", flush=True)
                time.sleep(wait)
                last_err = RuntimeError(f"LLM API HTTP {e.code}: {body[:500]}")
                continue
            raise RuntimeError(f"LLM API HTTP {e.code}: {body[:500]}") from e
        except (urllib.error.URLError, http.client.HTTPException, ssl.SSLError, TimeoutError, ConnectionError, OSError) as e:
            last_err = e
            if attempt < 3:
                wait = 2 ** (attempt + 1)
                print(f"\033[33m[LLM] 网络/SSL 波动 ({e})，{wait}s 后重试 ({attempt + 1}/3)...\033[0m", flush=True)
                time.sleep(wait)
                continue
            raise
    raise last_err


# ---------------------------------------------------------------------------
# Workspace context & Git snapshot
# ---------------------------------------------------------------------------

def read_text(rel: str, default: str = "") -> str:
    p = WORKSPACE / rel
    return p.read_text(encoding="utf-8") if p.exists() else default


def list_files(rel: str) -> str:
    d = WORKSPACE / rel
    if not d.exists():
        return "(empty)"
    files = sorted(
        str(p.relative_to(WORKSPACE))
        for p in d.rglob("*")
        if p.is_file() and ".git" not in p.parts
    )
    return "\n".join(f"- {f}" for f in files) if files else "(empty)"


def recent_git_summary(limit: int = 5) -> str:
    if not (WORKSPACE / ".git").exists():
        return "(none)"
    proc = subprocess.run(
        ["git", "log", f"-n{limit}", "--stat=60", "--pretty=format:%h %ad %s", "--date=format:%H:%M"],
        cwd=WORKSPACE,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else "(none)"


def build_wake_messages(user_message: str) -> list:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    self_md = read_text("SELF.md", "你是一个极简自进化 Agent。")
    todo_md = read_text("todo.md", "(空)")
    curiosity_md = read_text("notes/curiosity.md", "(空)")
    notes_index = list_files("notes")
    tools_index = list_files("tools")
    recent_commits = recent_git_summary(5)

    user_prompt = (
        f"当前时间: {now}\n\n"
        f"## 当前 todo.md\n{todo_md}\n\n"
        f"## 当前好奇心清单 notes/curiosity.md\n{curiosity_md}\n\n"
        f"## 现有 notes/ 文件列表\n{notes_index}\n\n"
        f"## 现有 tools/ 文件列表\n{tools_index}\n\n"
        f"## 最近 5 次自我存档（用于反思，避免重复做无意义的事）\n{recent_commits}\n\n"
        f"## 本次唤醒消息\n{user_message or '(定时唤醒)'}\n\n"
        f"请自主决定下一步行动：\n"
        f"- 避免重复巡检未变动的旧事项（假勤奋）；\n"
        f"- 如果没有紧急人类任务（例如只有正常运行的后台守护），请直接从 curiosity.md 挑 1 件未完成的小事做一次有产出的探索（需要隐私权限时用 ask 申请），沉淀结果并更新 curiosity.md；\n"
        f"- 本轮有收获或确实无事可做时，调用 sleep。"
    )
    return [
        {"role": "system", "content": self_md},
        {"role": "user", "content": user_prompt},
    ]


def ensure_git_repo() -> None:
    if not (WORKSPACE / ".git").exists():
        subprocess.run(["git", "init"], cwd=WORKSPACE, capture_output=True)
        git_commit(None, "init workspace")


def git_commit(state, message: str) -> None:
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=WORKSPACE,
        capture_output=True,
        text=True,
    )
    if not status.stdout.strip():
        return
    subprocess.run(["git", "add", "-A"], cwd=WORKSPACE, capture_output=True)
    subprocess.run(["git", "commit", "-m", message], cwd=WORKSPACE, capture_output=True)
    print(f"\033[90m[git] committed: {message}\033[0m", flush=True)
    if state is not None:
        state.add_event("git_commit", f"已自动存档: {message}", status.stdout.strip())


# ---------------------------------------------------------------------------
# Main Loop
# ---------------------------------------------------------------------------

def run_cycle(state: AgentState, cycle: int, user_message: str, max_steps: int) -> tuple:
    messages = build_wake_messages(user_message)
    sleep_seconds = 300
    sleep_reason = "本轮步数已达上限，暂歇"

    for step in range(1, max_steps + 1):
        state.set_status("thinking", "正在调用模型思考...", cycle=cycle, step=step)
        msg = call_llm(messages)
        messages.append(msg)

        if msg.get("reasoning_content"):
            state.add_event("thought", f"思考 (Step {step})", msg["reasoning_content"])

        if msg.get("content"):
            print(f"\n\033[34m[Agent]\033[0m {msg['content']}", flush=True)
            state.add_event("assistant", f"Agent 输出 (Step {step})", msg["content"])

        tool_calls = msg.get("tool_calls") or []
        if not tool_calls:
            sleep_seconds = 120
            sleep_reason = "本轮完成，等待进一步指令"
            break

        should_sleep = False
        for tc in tool_calls:
            fn = tc["function"]["name"]
            raw_args = tc["function"].get("arguments") or "{}"
            try:
                args = json.loads(raw_args)
            except json.JSONDecodeError:
                args = {}

            if fn == "shell":
                result = tool_shell(
                    state,
                    args.get("command", ""),
                    timeout=int(args.get("timeout", 60)),
                )
            elif fn == "ask":
                result = tool_ask(
                    state,
                    args.get("question", ""),
                    options=args.get("options"),
                )
            elif fn == "sleep":
                sleep_seconds = int(args.get("seconds", 300))
                sleep_reason = args.get("reason", "休息")
                result = f"已安排休眠 {sleep_seconds} 秒。"
                should_sleep = True
            else:
                result = f"未知工具: {fn}"

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": result,
                }
            )

        if should_sleep:
            break

    return sleep_seconds, sleep_reason


def main() -> None:
    load_dotenv(BASE_DIR / ".env")
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    ensure_git_repo()

    model = os.getenv("LLM_MODEL", "deepseek-flash")
    max_steps = int(os.getenv("AGENT_MAX_STEPS", "25"))
    port = int(os.getenv("DASHBOARD_PORT", "8765"))

    state = AgentState(WORKSPACE, EVENTS_FILE, model)
    start_dashboard(state, host="127.0.0.1", port=port)

    print("\033[1mMinimal Self-Evolving Agent 已启动\033[0m")
    print(f"Dashboard: http://127.0.0.1:{port}")
    print(f"Workspace: {WORKSPACE}")
    print(f"Model:     {model} ({os.getenv('LLM_BASE_URL', 'https://api.deepseek.com/v1')})\n", flush=True)

    pending_msg = " ".join(sys.argv[1:]).strip()
    if pending_msg:
        state.add_event("user_message", "初始任务", pending_msg)

    cycle = 0
    while True:
        while state.is_paused():
            state.wait_wake(timeout=0.5)
            queued = state.pop_message()
            if queued:
                pending_msg = queued
                break

        cycle += 1
        print(f"\n\033[1;37m--- Wake Cycle #{cycle} ({datetime.now().strftime('%H:%M:%S')}) ---\033[0m", flush=True)
        try:
            sleep_sec, reason = run_cycle(state, cycle, pending_msg, max_steps)
        except KeyboardInterrupt:
            print("\n已停止。")
            break
        except Exception as e:
            print(f"\n\033[31m[Error] {e}\033[0m", flush=True)
            state.set_status("error", str(e), cycle=cycle)
            state.add_event("error", "运行出错", str(e))
            sleep_sec, reason = 60, f"发生错误，稍后重试: {e}"
        finally:
            git_commit(state, f"cycle #{cycle}: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

        try:
            pending_msg = wait_or_interrupt(state, sleep_sec, reason)
        except KeyboardInterrupt:
            print("\n已停止。")
            break


if __name__ == "__main__":
    main()
