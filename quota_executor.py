#!/usr/bin/env python3
"""托管执行器：把长任务交给本机 Codex CLI 分步执行，实现锁屏有效的真暂停 / 真续跑。

- 每个步骤一次 `codex exec --json`（或 `exec resume --json`），进程树由守护器持有；
- 额度 <= 阈值：直接终止进程树，不再发出任何请求 = 真暂停、零额度损耗；
- 额度恢复：用同一个 thread_id `exec resume` 从会话断点续跑，不重复已完成工作；
- 全程不依赖桌面 UI 与输入注入，锁屏 / 切窗口 / 换显示器均可用；
- 断点为结构化状态（步骤序号、thread_id、最后消息、每步事件），落盘可查。
"""

import json
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

try:
    import quota_sessions as qses
except Exception:
    qses = None

BASE = Path(__file__).resolve().parent
STATE_DIR = BASE / ".workbuddy" / "quota_guard"
TASKS_FILE = STATE_DIR / "tasks.json"
EVENTS_FILE = STATE_DIR / "task_events.jsonl"
CHECKPOINT_FILE = STATE_DIR / "task_checkpoint.md"
LOG_FILE = STATE_DIR / "executor.log"
CHILD_PID_FILE = STATE_DIR / "exec_child.pid"

CREATE_NO_WINDOW = 0x08000000
RESUME_HINT = (
    "继续刚才被中断的任务。请先核对已完成的文件与结果，再从断点继续，"
    "不要重复已经完成的工作；如果本步骤已经完成，直接说明完成并结束本轮。"
)


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


KNOWN_CODEX = Path(
    r"C:\Program Files\WindowsApps"
    r"\OpenAI.Codex_26.1218.6710.0_x64__2p2nqsd0c76g0\app\resources\codex.exe")
CODEX_CONF = STATE_DIR / "codex_path.txt"


def find_codex():
    """定位 codex.exe。WindowsApps 目录禁止列举，但可以直读已知文件路径。"""
    import os
    # 1) 配置文件 / 环境变量覆盖（版本升级后改这里即可）
    try:
        if CODEX_CONF.exists():
            p = Path(CODEX_CONF.read_text(encoding="utf-8").strip().strip('"'))
            if p.exists():
                return p
    except Exception:
        pass
    env = os.environ.get("QUOTA_CODEX_EXE")
    if env:
        p = Path(env)
        if p.exists():
            return p
    # 2) 已知版本路径
    if KNOWN_CODEX.exists():
        return KNOWN_CODEX
    # 3) 从正在运行的 Codex 桌面端进程取路径（版本更新时自愈）
    try:
        out = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command",
             "(Get-Process codex -ErrorAction SilentlyContinue | "
             "Select-Object -ExpandProperty Path -Unique)"],
            capture_output=True, text=True, timeout=10,
            creationflags=CREATE_NO_WINDOW)
        for line in (out.stdout or "").splitlines():
            p = Path(line.strip())
            if p.exists() and p.name.lower() == "codex.exe":
                return p
    except Exception:
        pass
    return None


class Executor:
    """线程安全的托管任务执行器；GUI 与监测线程共用同一实例。"""

    def __init__(self, on_log=None, on_event=None):
        self.lock = threading.RLock()
        self.on_log = on_log or (lambda msg: None)
        self.on_event = on_event or (lambda kind, msg: None)
        self.codex = find_codex()
        self.tasks = []
        self.proc = None          # 当前 RUNNING 任务的 Popen
        self.reader_thread = None
        self._stderr = {}         # task_id -> 最近一次执行的 stderr（用于识别会话占用等错误）
        self._load()

    # ---------- 持久化 ----------
    def _load(self):
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        try:
            if TASKS_FILE.exists():
                self.tasks = json.loads(TASKS_FILE.read_text(encoding="utf-8")).get("tasks", [])
        except Exception:
            self.tasks = []
        # 上次运行时可能残留 RUNNING 状态（界面被强杀），统一降级为 PAUSED 等待续跑
        changed = False
        for t in self.tasks:
            if t.get("status") == "RUNNING":
                t["status"] = "PAUSED"
                t["paused_at"] = now()
                t["pause_reason"] = "守护器重启，任务转为待续跑"
                changed = True
            t.pop("pid", None)
        if changed:
            self._save()
        self._reap_orphan()

    def _reap_orphan(self):
        """清理上次界面被强杀后残留的 codex exec 进程（否则会继续消耗额度）。"""
        try:
            pid = int(CHILD_PID_FILE.read_text(encoding="utf-8").strip())
        except Exception:
            return
        try:
            out = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command",
                 f"(Get-CimInstance Win32_Process -Filter \"ProcessId={pid}\").CommandLine"],
                capture_output=True, text=True, timeout=10,
                creationflags=CREATE_NO_WINDOW)
            cmdline = (out.stdout or "").lower().replace('"', " ")
            # 只清理 `codex.exe exec ...` / `exec resume ...`，绝不误伤桌面端 app-server / exec-server
            if "codex" in cmdline and " exec " in cmdline and "exec-server" not in cmdline:
                self._kill_tree(pid)
                self.log(f"已清理上次残留的托管执行进程 (pid={pid})")
        except Exception:
            pass
        try:
            CHILD_PID_FILE.unlink()
        except Exception:
            pass

    def _save(self):
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = TASKS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"tasks": self.tasks}, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(TASKS_FILE)

    def log(self, msg):
        line = f"[{now()}] {msg}"
        try:
            with LOG_FILE.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass
        self.on_log(msg)

    def _emit(self, task, kind, text=""):
        row = {"ts": time.time(), "time": now(), "task_id": task["id"],
               "task": task["name"], "kind": kind, "text": str(text)[:800]}
        try:
            with EVENTS_FILE.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception:
            pass
        self.on_event(kind, str(text)[:300])

    # ---------- 任务管理 ----------
    def list_tasks(self):
        with self.lock:
            return [dict(t) for t in self.tasks]

    def add_task(self, name, steps, cwd=None):
        steps = [s.strip() for s in str(steps).splitlines() if s.strip()]
        if not steps:
            return None, "请至少填写一个步骤"
        with self.lock:
            task = {
                "id": f"t_{int(time.time() * 1000)}",
                "name": (name or "未命名任务").strip()[:60],
                "steps": steps,
                "step_index": 0,
                "cwd": str(cwd or BASE),
                "status": "QUEUED",
                "thread_id": None,
                "last_message": "",
                "turns": 0,
                "created_at": now(),
                "started_at": None,
                "paused_at": None,
                "finished_at": None,
                "pause_reason": "",
            }
            self.tasks.append(task)
            self._save()
            self.log(f"已登记任务：{task['name']}（{len(steps)} 步）")
            self._emit(task, "QUEUED", f"{len(steps)} 步已登记")
            return task["id"], None

    def add_session_task(self, thread_id, name=None, hint=None):
        """直接托管一个已有的 Codex/GPT 聊天，无需填写步骤与工作目录。"""
        thread_id = str(thread_id or "").strip()
        if not thread_id:
            return None, "请先选择一个聊天"
        info = qses.get_session(thread_id) if qses else {"id": thread_id, "name": "", "cwd": ""}
        with self.lock:
            for t in self.tasks:
                if t.get("thread_id") == thread_id and t.get("status") in ("QUEUED", "RUNNING", "PAUSED"):
                    return None, f"聊天「{t['name']}」已在托管队列中"
            prompt = (hint or "继续这个聊天中未完成的任务。先核对已完成的文件与结果，"
                      "再从断点继续，不要重复已完成的工作；如果本轮任务已完成，直接说明并结束。").strip()
            task = {
                "id": f"t_{int(time.time() * 1000)}",
                "name": (name or info.get("name") or "Codex 聊天").strip()[:60],
                "mode": "session",
                "steps": [prompt],
                "step_index": 0,
                "cwd": (info.get("cwd") or str(BASE)),
                "status": "QUEUED",
                "thread_id": thread_id,
                "last_message": "",
                "turns": 0,
                "created_at": now(),
                "started_at": None,
                "paused_at": None,
                "finished_at": None,
                "pause_reason": "",
            }
            self.tasks.append(task)
            self._save()
            self.log(f"已托管聊天：{task['name']}（{thread_id[:13]}）")
            self._emit(task, "QUEUED", "从已有聊天直接托管，等待额度执行")
            return task["id"], None

    def remove_task(self, task_id):
        with self.lock:
            t = self._find(task_id)
            if t is None:
                return False
            if t.get("status") == "RUNNING":
                self._kill_current()
            self.tasks = [x for x in self.tasks if x["id"] != task_id]
            self._save()
            self.log(f"已移除任务：{t['name']}")
            return True

    def _find(self, task_id):
        return next((t for t in self.tasks if t["id"] == task_id), None)

    def running_task(self):
        with self.lock:
            return next((t for t in self.tasks if t.get("status") == "RUNNING"), None)

    # ---------- 进程控制 ----------
    def _kill_tree(self, pid):
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=12, creationflags=CREATE_NO_WINDOW)
            return True
        except Exception as exc:
            self.log(f"终止进程树失败: {type(exc).__name__}: {exc}")
            return False

    def _kill_current(self):
        if self.proc is None:
            return False
        pid = self.proc.pid
        try:
            self.proc.terminate()
        except Exception:
            pass
        ok = self._kill_tree(pid)
        try:
            self.proc.wait(timeout=8)
        except Exception:
            pass
        self.proc = None
        try:
            CHILD_PID_FILE.unlink()
        except Exception:
            pass
        return ok

    def _build_cmd(self, task, resume):
        if self.codex is None:
            return None
        prompt = task["steps"][task["step_index"]]
        # approval_policy=never：无人值守托管，不能等人工审批（否则命令被直接拒绝）
        base = [str(self.codex), "exec"]
        if task.get("mode") == "session" and task.get("thread_id"):
            return base + ["resume", "-c", 'approval_policy="never"',
                           "--json", "--all", "--skip-git-repo-check",
                           task["thread_id"], prompt]
        if resume and task.get("thread_id"):
            return base + ["resume", "-c", 'approval_policy="never"',
                           "--json", "--all", "--skip-git-repo-check",
                           task["thread_id"], RESUME_HINT + "\n\n本步骤目标：" + prompt]
        return base + ["-c", 'approval_policy="never"', "--json", "--skip-git-repo-check",
                       "-C", task["cwd"], prompt]

    def _spawn(self, task, resume=False):
        cmd = self._build_cmd(task, resume)
        if cmd is None:
            self.log("未找到 codex.exe，无法启动托管任务")
            return False
        try:
            self.proc = subprocess.Popen(
                cmd, cwd=task["cwd"], stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=CREATE_NO_WINDOW)
        except Exception as exc:
            self.log(f"启动任务失败: {type(exc).__name__}: {exc}")
            task["status"] = "FAILED"
            self._save()
            return False
        task["status"] = "RUNNING"
        task["paused_at"] = None
        task["pause_reason"] = ""
        task.pop("retry_delay", None)
        task.pop("retry_at", None)
        try:
            CHILD_PID_FILE.write_text(str(self.proc.pid), encoding="utf-8")
        except Exception:
            pass
        if task["started_at"] is None:
            task["started_at"] = now()
        self._save()
        self.reader_thread = threading.Thread(
            target=self._read_output, args=(task["id"], self.proc), daemon=True)
        self.reader_thread.start()
        self.log(f"任务「{task['name']}」第 {task['step_index'] + 1}/{len(task['steps'])} 步已启动"
                 + ("（从会话断点续跑）" if resume else ""))
        self._emit(task, "START", f"步骤 {task['step_index'] + 1}/{len(task['steps'])}")
        return True

    def _read_output(self, task_id, proc):
        """逐行解析 codex exec --json 的 JSONL 事件。"""
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                with self.lock:
                    t = self._find(task_id)
                    if t is None:
                        return
                    kind = ev.get("type")
                    if kind == "thread.started":
                        t["thread_id"] = ev.get("thread_id") or t.get("thread_id")
                        self._save()
                    elif kind == "item.completed":
                        item = ev.get("item") or {}
                        if item.get("type") == "agent_message":
                            t["last_message"] = (item.get("text") or "")[:500]
                            self._emit(t, "MESSAGE", t["last_message"])
                        else:
                            self._emit(t, "ITEM", f"{item.get('type')} {str(item.get('text', ''))[:120]}")
                    elif kind == "turn.completed":
                        t["turns"] = t.get("turns", 0) + 1
                        usage = ev.get("usage") or {}
                        self._emit(t, "TURN", f"输出 {usage.get('output_tokens', 0)} tokens")
                        self._save()
                    elif kind in ("turn.failed", "error"):
                        self._emit(t, "ERROR", str(ev.get("error") or ev.get("message") or ev)[:300])
        except Exception as exc:
            self.log(f"读取任务输出异常: {type(exc).__name__}: {exc}")
        finally:
            try:
                err = (proc.stderr.read() or "").strip()
                if err:
                    with self.lock:
                        self._stderr[task_id] = err[:4000]
                        t = self._find(task_id)
                        if t is not None:
                            t["last_error"] = err[:600]
                    self.log(f"任务 stderr: {err[:300]}")
            except Exception:
                pass

    # ---------- 状态推进 ----------
    def tick(self, can_run=True):
        """每轮监测调用：回收已结束的进程、推进步骤与队列。"""
        with self.lock:
            running = next((t for t in self.tasks if t.get("status") == "RUNNING"), None)
            if running is not None and self.proc is not None:
                rc = self.proc.poll()
                if rc is not None:
                    reader = self.reader_thread
                    if reader is not None and reader.is_alive():
                        reader.join(timeout=2)
                    self.proc = None
                    try:
                        CHILD_PID_FILE.unlink()
                    except Exception:
                        pass
                    if rc == 0:
                        running["step_index"] += 1
                        running["last_error"] = ""
                        self._emit(running, "STEP_DONE",
                                   f"步骤 {running['step_index']}/{len(running['steps'])} 完成")
                        if running["step_index"] >= len(running["steps"]):
                            running["status"] = "DONE"
                            running["finished_at"] = now()
                            self.log(f"任务「{running['name']}」全部完成")
                            self._emit(running, "DONE", "全部步骤完成")
                        else:
                            running["status"] = "QUEUED"
                            self.log(f"任务「{running['name']}」准备下一步")
                    else:
                        err = self._stderr.get(running["id"], "")
                        conflict = ("already has an active writer" in err
                                    or "thread-store conflict" in err)
                        if conflict:
                            # 桌面端仍持有该聊天的写入锁，CLI 无法 resume；
                            # 不判永久失败，改为等待并自动重试，或让用户点「新会话执行」绕开占用。
                            running["status"] = "WAITING"
                            running["finished_at"] = None
                            running["pause_reason"] = "桌面端占用该聊天，关闭该聊天后自动重试（或点「新会话执行」）"
                            delay = min(180.0, float(running.get("retry_delay") or 25) * 1.6)
                            running["retry_delay"] = delay
                            running["retry_at"] = time.time() + delay
                            self.log(
                                f"任务「{running['name']}」暂无法接管：桌面端仍占用该聊天，"
                                "请关闭桌面端里的这个聊天，守护器会自动重试；也可点「新会话执行」")
                            self._emit(running, "CONFLICT", running["pause_reason"])
                        else:
                            running["status"] = "FAILED"
                            running["finished_at"] = now()
                            self.log(f"任务「{running['name']}」异常退出（rc={rc}）：{err[:180]}")
                            self._emit(running, "FAILED", f"退出码 {rc} · {err[:120]}")
                    self._save()

            if not can_run:
                return
            if any(t.get("status") == "RUNNING" for t in self.tasks):
                return
            # 会话被桌面端占用时，等待到 retry_at 后自动重试
            now_ts = time.time()
            for t in self.tasks:
                if t.get("status") == "WAITING" and float(t.get("retry_at") or 0) <= now_ts:
                    t["status"] = "QUEUED"
                    t["pause_reason"] = ""
                    t.pop("retry_at", None)
                    self._save()
                    self.log(f"重试接管聊天：「{t['name']}」")
            # 优先续跑被额度暂停的任务，其次按登记顺序启动排队（含刚完成一步的）任务
            nxt = next((t for t in self.tasks
                        if t.get("status") == "PAUSED" and "手动" not in t.get("pause_reason", "")), None)
            if nxt is None:
                nxt = next((t for t in self.tasks if t.get("status") == "QUEUED"), None)
            if nxt is None:
                return
            self._spawn(nxt, resume=bool(nxt.get("thread_id")))

    def pause_all(self, reason="额度触及暂停线"):
        """真暂停：终止进程树，不再发出任何请求。"""
        with self.lock:
            running = next((t for t in self.tasks if t.get("status") == "RUNNING"), None)
            if running is None:
                return False
            self._kill_current()
            running["status"] = "PAUSED"
            running["paused_at"] = now()
            running["pause_reason"] = reason
            self._save()
            self.write_checkpoint(running, reason)
            self.log(f"真暂停：已终止「{running['name']}」的执行进程（不再消耗额度）")
            self._emit(running, "PAUSE", reason)
            return True

    def resume_all(self):
        """真续跑：从会话断点恢复（tick 会负责实际拉起进程）。"""
        with self.lock:
            paused = [t for t in self.tasks
                      if t.get("status") == "PAUSED" and "手动" not in t.get("pause_reason", "")]
            if not paused:
                return False
            for t in paused:
                t["status"] = "QUEUED"
                t["pause_reason"] = ""
            self._save()
            self.log(f"额度恢复，{len(paused)} 个托管任务转入待续跑（tick 自动拉起）")
            return True

    def start(self, task_id=None):
        with self.lock:
            t = self._find(task_id) if task_id else None
            if t is None:
                t = next((x for x in self.tasks
                          if x.get("status") in ("QUEUED", "PAUSED", "WAITING", "FAILED")), None)
            if t is None or t.get("status") not in ("QUEUED", "PAUSED", "WAITING", "FAILED"):
                return False, "没有可启动的任务"
            if any(x.get("status") == "RUNNING" for x in self.tasks):
                return False, "已有任务在执行，请先暂停"
            t["status"] = "QUEUED"
            t["pause_reason"] = ""
            t.pop("retry_at", None)
            self._save()
            return self._spawn(t, resume=bool(t.get("thread_id"))), None

    def detach_session(self, task_id):
        """把被桌面端占用的会话任务拆成独立 CLI 新会话执行，绕开写入锁冲突。"""
        with self.lock:
            t = self._find(task_id)
            if t is None:
                return None, "任务不存在"
            if t.get("mode") != "session" or not t.get("thread_id"):
                return None, "这不是直接托管的聊天任务"
            prompt = (qses.get_session_prompt(t["thread_id"]) if qses else "") or t["steps"][0]
            t["mode"] = "fresh"
            t["thread_id"] = None
            t["steps"] = [prompt]
            t["step_index"] = 0
            t["status"] = "QUEUED"
            t["pause_reason"] = ""
            t["finished_at"] = None
            t["last_error"] = ""
            t.pop("retry_at", None)
            self._save()
            self.log(f"任务「{t['name']}」改为独立新会话执行（绕开桌面端占用）")
            self._emit(t, "DETACH", "已拆为新会话，使用原聊天诉求与附件路径")
            return prompt, None

    def pause(self, task_id=None):
        with self.lock:
            t = self._find(task_id) if task_id else self.running_task()
            if t is None or t.get("status") != "RUNNING":
                return False
            self._kill_current()
            t["status"] = "PAUSED"
            t["paused_at"] = now()
            t["pause_reason"] = "手动暂停"
            self._save()
            self.write_checkpoint(t, "手动暂停")
            self.log(f"手动暂停：「{t['name']}」执行进程已终止")
            self._emit(t, "PAUSE", "手动暂停")
            return True

    def write_checkpoint(self, task, reason):
        """结构化断点：每完成一步就落盘，任意进程接手都能续上。"""
        lines = [
            "# 托管任务断点", "",
            f"- 时间：{now()}",
            f"- 原因：{reason}",
            f"- 任务：{task['name']}（{task['id']}）",
            f"- 会话 thread_id：`{task.get('thread_id') or '尚未创建'}`",
            f"- 工作目录：`{task['cwd']}`",
            f"- 步骤进度：{task['step_index']}/{len(task['steps'])}"
            f"（当前待执行第 {task['step_index'] + 1} 步）",
            f"- 已完成轮次：{task.get('turns', 0)}",
            f"- 最后一条回复：{(task.get('last_message') or '（无）')[:400]}",
            "", "## 步骤清单", "",
        ]
        for i, s in enumerate(task["steps"]):
            mark = "✅" if i < task["step_index"] else ("▶️" if i == task["step_index"] else "⬜")
            lines.append(f"{i + 1}. {mark} {s[:300]}")
        lines += ["", "## 续跑方式", "",
                  "守护器在额度恢复后自动执行 `codex exec resume --json <thread_id> <续跑提示>`，"
                  "从同一会话的断点接着跑，不重复已完成的工作。"]
        try:
            CHECKPOINT_FILE.write_text("\n".join(lines), encoding="utf-8")
        except Exception:
            pass

    def shutdown(self):
        with self.lock:
            running = next((t for t in self.tasks if t.get("status") == "RUNNING"), None)
            if running is not None:
                self.pause_all("守护器退出，任务转为待续跑（不会丢失会话）")
