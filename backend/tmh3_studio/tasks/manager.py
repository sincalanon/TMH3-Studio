# -*- coding: utf-8 -*-
"""tasks.manager — split from legacy studio/app.py."""
from __future__ import annotations

from collections import deque
import datetime
import io
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
from typing import Any, Callable

from fastapi import HTTPException
from tmh3_studio.core.paths import ANSI_RE, BATCH_DIR, BIN_DIR, DEBUG_LOG_FILE, HUD_EL, HUD_HIDE_CURSOR, HUD_SHOW_CURSOR, HUD_UP_RE, ROOT_DIR
from tmh3_studio.core.system import vram_snapshot_lines
from tmh3_studio.engine.progress import _parse_run_params, _parse_tela_progress
from tmh3_studio.library.meta import _save_generated_meta
from tmh3_studio.tasks.materials import BatchSkipped, _missing_material_paths

class TaskManager:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.running = False
        self.task_type = ""
        self.title = ""
        self.progress_text = ""
        self.last_result: dict[str, Any] | None = None
        self.last_error: str = ""
        self.proc: subprocess.Popen[str] | None = None
        self.cancel_flag = False
        self.history: deque[str] = deque(maxlen=2000)
        self._raw_tail: deque[str] = deque(maxlen=80)   # 引擎原始输出尾部（含被 HUD 吞掉的行），失败时落日志
        self.hud_lines: list[str] = []
        self.hud_status: str = ""
        self.subscribers: list[queue.Queue[dict[str, Any]]] = []
        self.started_at: float = 0.0          # 任务触发时刻（点击生成那一刻）
        self.last_elapsed_sec: float = 0.0    # 从触发到成品完成的总耗时（秒）
        # ---- 批量队列：单 GPU 串行，当前任务结束后自动 pump 下一个 ----
        self.pending: deque[dict[str, Any]] = deque()   # 待执行任务队列
        self.batch_state: dict[str, Any] | None = None  # 当前批次状态
        self.batch_history: dict[str, dict[str, Any]] = {}  # batch_id -> 状态快照
        self._active_batch_job: str = ""                 # 当前正在执行的 batch job id
        self._batch_lock = threading.RLock()             # 批次状态专用锁（可重入）
        self._job_seq: int = 0                           # 全局单调递增任务序号，保证任务 ID 绝对唯一
        self._issued_ids: set[str] = set()               # 已发放过的任务 ID（含历史），用于兜底去重

    # ---- 依赖注入：批量任务真正的生成入口 ------------------------------
    # 旧版直接调用模块级 _run_batch_generation，导致「队列 ↔ 生成 worker」循环依赖。
    # 现在由 main.create_app() 在启动时注入 tasks.runner.run_batch_generation。
    batch_runner: Callable[[dict[str, Any]], dict[str, Any]] | None = None

    def _require_batch_runner(self) -> Callable[[dict[str, Any]], dict[str, Any]]:
        if self.batch_runner is None:
            raise RuntimeError("batch_runner 未注入（请通过 create_app() 启动后端）")
        return self.batch_runner

    def _new_batch_id(self) -> str:
        """批次号 B<月日_时分秒>_<pid 后三位>；同一秒内再建批次时加 -2、-3…，避免覆盖历史批次。

        以前只精确到秒：同一秒里先后两次提交（例如本地生成紧接着 MCP 提交）会拿到同一个批次号，
        后者把前者的历史记录和磁盘 json 整个覆盖掉。
        """
        base = datetime.datetime.now().strftime("B%m%d_%H%M%S") + f"_{os.getpid() % 1000:03d}"
        cur = (self.batch_state or {}).get("batch_id", "")
        bid, n = base, 2
        while bid in self.batch_history or bid == cur or (BATCH_DIR / f"{bid}.json").is_file():
            bid, n = f"{base}-{n}", n + 1
        return bid

    def _new_job_id(self) -> str:
        """生成全局唯一任务 ID：Q<时分秒微秒>_<递增序号>。

        不用「批次号+秒级时间戳+序号」是因为同一秒内对同一任务连续重试会生成重复 ID，
        导致停止单任务时按 ID 匹配误伤其他同 ID 任务。这里用实例级递增序号保证唯一。
        """
        with self._batch_lock:
            self._job_seq += 1
            while True:
                stamp = datetime.datetime.now().strftime("%H%M%S%f")[:12]
                jid = f"Q{stamp}_{self._job_seq:06d}"
                if jid not in self._issued_ids:
                    self._issued_ids.add(jid)
                    return jid

    def _remember_ids(self, ids: list[str]) -> None:
        """把已存在的历史任务 ID 登记进已发放集合，避免新任务 ID 与之冲突。"""
        with self._batch_lock:
            self._issued_ids.update(i for i in ids if i)

    def _set_job_progress(self, pct: int, stage: str = "") -> None:
        """把解析出的引擎进度写入当前活跃任务（单调递增，只改内存不落盘）。

        前端轮询 /api/batch/status 读的是内存状态；进度是瞬时信息，重启后无意义，
        因此不写盘，避免高频 IO 拖慢引擎输出流的读取。
        """
        jid = self._active_batch_job
        if not jid or not self.batch_state:
            return
        with self._batch_lock:
            for it in self.batch_state.get("items", []):
                if it.get("id") != jid or it.get("status") != "running":
                    continue
                pct = max(0, min(99, int(pct)))
                if pct > int(it.get("progress") or 0):
                    it["progress"] = pct
                    if stage:
                        it["progress_stage"] = stage
                return

    def _broadcast(self, payload: dict[str, Any]) -> None:
        for q in list(self.subscribers):
            try:
                q.put_nowait(payload)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except Exception:
                    pass

    def _log_vram_snapshot(self) -> None:
        """任务失败时把当时的显存占用写进日志，直接定位是谁抢了显存。"""
        try:
            for ln in vram_snapshot_lines():
                self.log(f"[显存快照] {ln}")
        except Exception:
            pass

    def update_hud(self, lines: list[str]) -> None:
        self.hud_lines = list(lines)
        # Extract the stage/progress line (usually contains step / encode / decode / calibrate / done) for top banner
        best_pct, best_stage = 0, ""
        banner_set = False
        for raw_ln in lines:
            plain = ANSI_RE.sub("", raw_ln).replace("▀", "").strip()
            if not plain:
                continue
            # 关键：tela 的 OOM / preflight 错误也混在 HUD 行里，必须落日志
            low = plain.lower()
            if any(k in low for k in ("out of memory", "preflight", "tela: gpu", "insufficient", "no vram", "oom", "vram", "top processes")):
                if plain not in self._raw_tail:
                    self._raw_tail.append(plain)
                    self.log(plain)
            if not banner_set and any(k in plain for k in ("step ", "encode", "decode", "calibrate", "done ", "loading")):
                self.progress_text = plain[:140]
                banner_set = True
            # 同一屏 HUD 可能同时含已完成阶段（满格）与当前阶段（部分填充），
            # 取最大进度值，保证进度只前进不倒退。
            pct, stage = _parse_tela_progress(plain)
            if pct > best_pct:
                best_pct, best_stage = pct, stage
        if best_pct:
            self._set_job_progress(best_pct, best_stage)
        self._broadcast({"hud_lines": self.hud_lines})

    def update_hud_status(self, raw_line: str) -> None:
        self.hud_status = raw_line
        plain = ANSI_RE.sub("", raw_line).strip()
        if plain:
            self.progress_text = plain[:140]
            # 关键：tela 把 OOM / preflight 错误也走 HUD 状态行，必须落日志（去重避免刷屏）
            low = plain.lower()
            if any(k in low for k in ("out of memory", "preflight", "tela: gpu", "insufficient", "no vram", "oom")):
                if plain not in self._raw_tail:
                    self._raw_tail.append(plain)
                    self.log(plain)
            pct, stage = _parse_tela_progress(plain)
            if pct:
                self._set_job_progress(pct, stage)
        self._broadcast({"hud_status": self.hud_status})

    def log(self, msg: str, is_progress_cr: bool = False, preserve_ansi: bool = False) -> None:
        clean = ANSI_RE.sub("", msg).rstrip("\r\n")
        if not clean.strip():
            return
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        prefix = f"[{ts}] [进度] " if is_progress_cr else f"[{ts}] "
        line = f"{prefix}{clean}"
        self.history.append(line)
        self.progress_text = clean[:140]
        # 回车覆盖的进度行常带 "N%" / "done N/M"，解析成数值供队列进度条显示
        pct, stage = _parse_tela_progress(clean)
        if pct:
            self._set_job_progress(pct, stage)
        try:
            with open(DEBUG_LOG_FILE, "a", encoding="utf-8") as lf:
                lf.write(line + "\n")
        except OSError:
            pass
        payload: dict[str, Any] = {"line": line}
        if preserve_ansi and "\x1b[" in msg:
            payload["ansi"] = f"{prefix}{msg.rstrip(chr(13) + chr(10))}"
        self._broadcast(payload)

    def _register_single_batch(self, title: str, entry: dict[str, Any]) -> None:
        """把一次单任务生成包装成单条目批次写入 batch_state。

        调用时已持有 self.lock。这样 MCP / 本地触发的单次生成也能在
        「当前队列」实时显示进度，完成后归档到「历史任务」。
        """
        with self._batch_lock:
            jid = self._new_job_id()
            bid = self._new_batch_id()
            item = {
                "id": jid, "index": 1,
                "label": entry.get("label") or title,
                "kind": entry.get("kind", "video"),
                "source": entry.get("source", "local"),
                "status": "running",
                "payload": entry.get("payload", {}),
                "params": entry.get("params", {}),
                "started_at": time.time(), "progress": 0,
                "progress_stage": "启动中",
            }
            st = {
                "batch_id": bid, "status": "running", "on_error": "continue",
                "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "finished_at": "", "items": [item], "single_task": True,
            }
            self.batch_state = st
            self._active_batch_job = jid
            self._save_batch_state()

    def start_task(self, task_type: str, title: str, target_fn, *args, queue_entry: dict | None = None) -> None:
        with self.lock:
            if self.running:
                raise HTTPException(status_code=409, detail=f"当前正在执行任务：{self.title}，请等待完成或先点击停止。")
            self.running = True
            self.task_type = task_type
            self.title = title
            self.started_at = time.time()
            self.last_elapsed_sec = 0.0
            self.progress_text = "正在启动..."
            self.last_error = ""
            self.last_result = None
            self.cancel_flag = False
            self.history.clear()
            self._raw_tail.clear()
            self.hud_lines = []
            self.hud_status = ""
            self._broadcast({"clear_hud": True})
            try:
                DEBUG_LOG_FILE.write_text(
                    f"=== TMH3 Studio Debug Log ({datetime.datetime.now().isoformat()}) ===\n",
                    encoding="utf-8",
                )
            except OSError:
                pass
            # 生成类单任务登记进队列（MCP / 本地单次生成都可见）
            if queue_entry is not None and task_type == "generate":
                self._register_single_batch(title, queue_entry)

        def wrapper() -> None:
            self.log(f"▶ 开始任务：{title} (类型={task_type})")
            self.log(f"[调试信息] Python={sys.executable} | 工作目录={ROOT_DIR}")
            # seed=-1 表示随机：在提交前确定一个真实种子并回写请求，
            # 这样引擎用确定值渲染、日志与作品元数据也能记录到真实 seed（而非 -1）。
            resolved_seed = None
            try:
                _req0 = args[0] if args else None
                if _req0 is not None and getattr(_req0, "seed", None) == -1:
                    import random as _rnd
                    resolved_seed = _rnd.randint(1, 2_147_483_647)
                    _req0.seed = resolved_seed
                    self.log(f"🎲 随机种子已确定：{resolved_seed}")
            except Exception:
                pass
            try:
                res = target_fn(*args)
                if self.cancel_flag:
                    self.last_error = "任务已手动取消"
                    self.log("⏹ 任务已由用户手动取消。")
                else:
                    # 从触发点击到成品完成的总耗时（写入结果供详情展示）
                    self.last_elapsed_sec = round(time.time() - self.started_at, 1) if self.started_at else 0.0
                    self.log(f"⏱ 本次生成总耗时：{self.last_elapsed_sec} 秒（从点击触发到成品完成）")
                    self.last_result = res or {"ok": True}
                    if isinstance(self.last_result, dict):
                        self.last_result["gen_seconds"] = self.last_elapsed_sec
                        self.last_result["start_time_str"] = datetime.datetime.fromtimestamp(self.started_at).strftime("%Y - %m - %d  %H:%M") if self.started_at else ""
                        # 从本次请求参数提取真实数据，供作品详情切换时各作品显示各自的规格/参数
                        req = args[0] if args else None
                        if req is not None:
                            ck = getattr(req, "checkpoint", "auto")
                            self.last_result["model"] = ck if ck and ck != "auto" else ""
                            sz = getattr(req, "size", "") or self.last_result.get("size", "")
                            self.last_result["size"] = sz
                            secs = getattr(req, "seconds", 0)
                            if secs:
                                self.last_result["duration"] = secs
                            if getattr(req, "aspect", ""):
                                self.last_result["ratio"] = req.aspect
                            # 优先用 worker 实际提交给引擎的提示词（可能已按 H3 六段规范格式化），
                            # 让作品详情展示真正的规范提示词，而不是用户原始自由格式输入。
                            self.last_result["prompt"] = (
                                self.last_result.get("prompt")
                                or getattr(req, "prompt", "")
                                or ""
                            )
                            # 用户显式 seed/steps 优先（seed 已在提交前把 -1 替换为确定值）
                            if getattr(req, "seed", None) not in (None, "", -1):
                                self.last_result["seed"] = req.seed
                            if getattr(req, "steps", None):
                                self.last_result["steps"] = req.steps
                            if getattr(req, "lora", "") and req.lora not in ("auto", "none"):
                                self.last_result["lora"] = req.lora
                    # 从本次任务日志里解析真实执行的 checkpoint / seed / steps / lora（覆盖 auto 情况）
                    try:
                        # HUD 状态行（如 done 6/6 = 真实采样步数）只写进 debug 文件、不进 history，
                        # 必须把日志文件的行一并纳入解析，否则 steps 恒为空。
                        _log_lines = []
                        try:
                            with open(DEBUG_LOG_FILE, "r", encoding="utf-8", errors="replace") as _lf:
                                _log_lines = _lf.read().splitlines()
                        except Exception:
                            pass
                        run_params = _parse_run_params(list(self.history) + _log_lines)
                        for k in ("seed", "steps", "lora"):
                            if run_params.get(k) not in (None, "", -1):
                                self.last_result[k] = run_params[k]
                        # 主模型名：用引擎实际执行的 checkpoint（去 .safetensors 后缀），不再写死 MiniMax H3
                        if run_params.get("checkpoint"):
                            self.last_result["model"] = Path(run_params["checkpoint"]).name.replace(".safetensors", "")
                        # seed：随机时提交前已确定真实值，日志解析到的 -1 不覆盖
                        if resolved_seed is not None and str(self.last_result.get("seed", "")) in ("", "-1"):
                            self.last_result["seed"] = resolved_seed
                    except Exception:
                        pass
                    # 把耗时/开始时间/规格参数持久化到作品旁 sidecar，供 gallery 详情读取
                    _save_generated_meta(self.last_result, self.started_at, self.last_elapsed_sec)
                    self.log(f"✅ 任务全部完成：{title}")
            except RuntimeError as exc:
                self.last_error = str(exc)
                self.log(f"❌ 任务未完成：{exc}")
                self._log_vram_snapshot()
            except Exception as exc:
                self.last_error = str(exc)
                self.log(f"❌ 程序内部异常：{exc}")
                self._log_vram_snapshot()
                for tb_line in traceback.format_exc().splitlines():
                    if tb_line.strip():
                        self.log(f"  [Traceback] {tb_line}")
            finally:
                with self.lock:
                    self.proc = None
                    self.running = False
                # 单任务批次：把最终结果回填到当前队列条目并落盘归档
                with self._batch_lock:
                    st = self.batch_state
                    jid = self._active_batch_job
                    if st and jid and st.get("single_task"):
                        for it in st.get("items", []):
                            if it.get("id") != jid:
                                continue
                            it["status"] = "cancelled" if self.cancel_flag else ("done" if not self.last_error else "failed")
                            it["finished_at"] = time.time()
                            it["elapsed"] = self.last_elapsed_sec
                            it["result"] = self.last_result
                            it["error"] = self.last_error
                            it["progress"] = 100 if it.get("status") == "done" else int(it.get("progress") or 0)
                            if it.get("status") == "done":
                                it["progress_stage"] = "完成"
                            break
                        self._active_batch_job = ""
                        self._save_batch_state()
                # 单卡串行队列：本任务结束后自动启动队列里的下一个
                self._pump_batch()

        threading.Thread(target=wrapper, daemon=True).start()

    # ---- 批量队列核心 -------------------------------------------------
    def _save_batch_state(self) -> None:
        """把当前批次状态落盘，供中台重启后查询。"""
        with self._batch_lock:
            st = self.batch_state
            if not st:
                return
            self.batch_history[st["batch_id"]] = st
            try:
                BATCH_DIR.mkdir(parents=True, exist_ok=True)
                (BATCH_DIR / f"{st['batch_id']}.json").write_text(
                    json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8"
                )
            except OSError:
                pass

    def _load_batch_state_from_disk(self, batch_id: str) -> dict[str, Any] | None:
        """从 outputs/batches/{batch_id}.json 读取历史批次快照（重启后仍可用）。"""
        if not batch_id:
            return None
        # 防目录穿越：只接受纯文件名
        if "/" in batch_id or "\\" in batch_id or ".." in batch_id:
            return None
        p = BATCH_DIR / f"{batch_id}.json"
        if not p.is_file():
            return None
        try:
            st = json.loads(p.read_text(encoding="utf-8"))
            return st if isinstance(st, dict) else None
        except (OSError, ValueError):
            return None

    def _load_batch_history_from_disk(self) -> int:
        """启动时把所有落盘批次灌进内存历史（含重启前的最后一次快照）。返回载入条数。"""
        if not BATCH_DIR.is_dir():
            return 0
        n = 0
        with self._batch_lock:
            for p in BATCH_DIR.glob("*.json"):
                try:
                    st = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if not isinstance(st, dict):
                    continue
                bid = str(st.get("batch_id") or p.stem)
                # 当前正在执行的批次由 _save_batch_state 负责，不覆盖
                if bid == (self.batch_state or {}).get("batch_id", ""):
                    continue
                self.batch_history[bid] = st
                # 登记历史任务 ID，避免新生成的 Q 系列 ID 与旧数据撞号
                self._remember_ids([str(it.get("id", "")) for it in st.get("items", [])])
                n += 1
        return n

    def _pump_batch(self) -> None:
        """从队列取下一个任务提交。只在中台空闲时调用，保证单 GPU 串行。"""
        while True:
            with self.lock:
                if self.running:
                    return
                if not self.pending:
                    # 队列清空：标记批次结束（拼接任务已在队列里执行完）
                    with self._batch_lock:
                        st = self.batch_state
                        if st and st.get("status") == "running":
                            st["status"] = "done"
                            st["finished_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                            self._save_batch_state()
                    return
                job = self.pending.popleft()
                if not job.get("cancelled"):
                    break
            # 跳过已取消的，继续取
        with self.lock:
            self.running = True
            self.task_type = "generate"
            self.title = f"批量任务 {job.get('index', '?')} · {job.get('label') or '未命名'}"
            self.started_at = time.time()
            self.last_elapsed_sec = 0.0
            self.progress_text = "正在启动..."
            self.last_error = ""
            self.last_result = None
            self.cancel_flag = False
            self.history.clear()
            self._raw_tail.clear()
            self.hud_lines = []
            self.hud_status = ""
            self._broadcast({"clear_hud": True})
            self._active_batch_job = job.get("id", "")
        # 用同一套生成 worker，不复制生成逻辑
        threading.Thread(target=self._batch_job_worker, args=(job,), daemon=True).start()

    def _batch_job_worker(self, job: dict[str, Any]) -> None:
        """包装批量任务：设置当前 job 状态 → 复用真实生成流程 → 记录结果 → pump 下一个。"""
        jid = job.get("id", "")
        with self._batch_lock:
            if self.batch_state:
                for it in self.batch_state.get("items", []):
                    if it.get("id") == jid:
                        it["status"] = "running"
                        it["started_at"] = time.time()
                        it["progress"] = 0
                        it["progress_stage"] = "启动中"
                        break
                self._save_batch_state()
        try:
            # 复用中台正式生成入口的全部逻辑（参数展开/提示词转换/中文拦截/引擎调用）
            result = self._require_batch_runner()(job)
            with self.lock:
                if self.cancel_flag:
                    self.last_error = "任务已手动取消"
                    status = "cancelled"
                else:
                    status = "done"
                    self.last_result = result
                    self.last_elapsed_sec = round(time.time() - self.started_at, 1)
                    if isinstance(result, dict):
                        self.last_result["gen_seconds"] = self.last_elapsed_sec
            self.log(f"✅ 批量任务完成：{job.get('label') or jid}")
        except BatchSkipped as exc:
            with self.lock:
                status = "cancelled" if self.cancel_flag else "failed"
                self.last_error = str(exc)
            self.log(f"❌ 批量任务被拦截：{exc}")
        except Exception as exc:
            with self.lock:
                status = "cancelled" if self.cancel_flag else "failed"
                self.last_error = str(exc)
            self.log(f"❌ 批量任务失败：{exc}")
            for tb_line in traceback.format_exc().splitlines():
                if tb_line.strip():
                    self.log(f"  [Traceback] {tb_line}")
        finally:
            with self._batch_lock:
                if self.batch_state:
                    for it in self.batch_state.get("items", []):
                        if it.get("id") == jid:
                            it["status"] = status
                            it["finished_at"] = time.time()
                            it["elapsed"] = self.last_elapsed_sec
                            it["result"] = self.last_result
                            it["error"] = self.last_error
                            it["progress"] = 100 if status == "done" else int(it.get("progress") or 0)
                            if status == "done":
                                it["progress_stage"] = "完成"
                            break
                self._active_batch_job = ""
                self._save_batch_state()
            with self.lock:
                self.running = False
                self.proc = None
            self._pump_batch()

    def _batch_cancel(self, job_id: str = "") -> dict[str, Any]:
        """取消单个排队任务（job_id）或整批（job_id 为空）。当前运行中的任务走 cancel()。"""
        cancelled: list[str] = []
        with self._batch_lock:
            st = self.batch_state
            if not st:
                return {"ok": False, "message": "当前没有批次"}
            for it in st.get("items", []):
                if it.get("status") not in ("waiting", "queued", "running", "failed", "done", "cancelled"):
                    continue
                if job_id and it.get("id") != job_id:
                    continue
                if it.get("status") in ("done", "failed", "cancelled"):
                    if job_id:
                        # 已完成的任务只标记，不重复排队
                        continue
                    if it.get("status") == "done":
                        continue
                if it.get("id") == self._active_batch_job:
                    self.cancel_flag = True
                    it["status"] = "cancelled"
                    cancelled.append(it["id"])
                    continue
                it["status"] = "cancelled"
                it["cancelled"] = True
                cancelled.append(it["id"])
            # 从 pending 队列移除被取消的任务
            keep = deque()
            while self.pending:
                p = self.pending.popleft()
                if not p.get("cancelled") and p.get("id") not in cancelled:
                    keep.append(p)
            self.pending = keep
            if not job_id:
                st["status"] = "cancelled"
            self._save_batch_state()
        return {"ok": True, "cancelled": cancelled, "batch_id": st.get("batch_id", "")}

    def _batch_retry(self, job_ids: list[str], source: str = "unknown") -> dict[str, Any]:
        """复制指定任务的参数，生成【新任务】重新排队；原任务状态/进度/产物保持不变。
        源任务可来自当前批次，也可来自历史批次（内存或落盘）。"""
        created: list[str] = []
        idset = set(job_ids or [])
        if not idset:
            return {"ok": False, "message": "未指定要重试的任务"}
        with self._batch_lock:
            # 1) 定位源任务：当前批次 → 内存历史 → 磁盘（按 id 前缀猜批次）
            sources: list[dict[str, Any]] = []
            seen: set[str] = set()

            def collect(st: dict[str, Any] | None) -> None:
                if not st:
                    return
                for it in st.get("items", []):
                    iid = str(it.get("id", ""))
                    if iid in idset and iid not in seen:
                        seen.add(iid)
                        sources.append(it)

            collect(self.batch_state)
            for bid, st in sorted(self.batch_history.items(), reverse=True):
                collect(st)
                if len(seen) == len(idset):
                    break
            if len(seen) < len(idset):
                for iid in idset:
                    if iid in seen:
                        continue
                    guess_bid = iid.rsplit("_j", 1)[0] if "_j" in iid else iid.rsplit("_r", 1)[0]
                    collect(self._load_batch_state_from_disk(guess_bid))
            if not sources:
                return {"ok": False, "message": "未找到要重试的任务"}

            # 素材缺失的源任务直接拒绝重试（不生成注定失败的新任务），其余仍可重试
            blocked: list[str] = []
            for src in sources:
                miss = _missing_material_paths(list((src.get("payload") or {}).get("refs") or []))
                if miss:
                    blocked.append(f"{src.get('label') or src.get('id', '')}：" + "；".join(miss))
            if blocked:
                return {"ok": False, "message": "素材缺失，无法重试：" + " | ".join(blocked) + "。请重新上传或在原路径放回文件后再试。"}

            # 2) 目标批次：当前有活动批次就追加，否则新建一个批次承载重试任务
            cur = self.batch_state
            is_active = bool(cur) and (
                cur.get("status") == "running" or bool(self.pending) or bool(self._active_batch_job)
            )
            if is_active:
                target = cur
            else:
                new_bid = self._new_batch_id()
                target = {
                    "batch_id": new_bid, "status": "running", "on_error": "continue",
                    "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "finished_at": "", "items": [],
                }
            target_bid = str(target["batch_id"])
            base_idx = max([int(it.get("index", 0) or 0) for it in target.get("items", [])] or [0])
            existing_labels = {str(x.get("label", "")) for x in target.get("items", [])}
            for n, src in enumerate(sources, 1):
                # 全局唯一 ID：同一次/不同次重试、与正在运行的任务都不会撞号
                new_id = self._new_job_id()
                new_index = base_idx + n
                # 深拷贝参数，避免新任务与原任务共享可变对象
                payload = json.loads(json.dumps(src.get("payload", {}), ensure_ascii=False))
                params = json.loads(json.dumps(src.get("params", {}), ensure_ascii=False))
                src_label = str(src.get("label") or f"任务 {src.get('index', n)}")
                # 去掉历史重试后缀再重新编号，避免「xxx·重试·重试」
                base_label = re.sub(r"\s*·\s*重试(?:\s*#\d+)?$", "", src_label)
                candidate = f"{base_label} · 重试"
                retry_seq = 1
                while candidate in existing_labels and retry_seq < 99:
                    retry_seq += 1
                    candidate = f"{base_label} · 重试 #{retry_seq}"
                existing_labels.add(candidate)
                new_entry = {
                    "id": new_id, "index": new_index, "label": candidate,
                    "kind": src.get("kind", "video"), "status": "waiting",
                    "source": source,  # 归给触发本次重试的一方，而非源任务
                    "payload": payload, "params": params,
                    "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "retry_of": src.get("id", ""),
                }
                target.setdefault("items", []).append(new_entry)
                self.pending.append({
                    "id": new_id, "index": new_index, "label": candidate,
                    "kind": new_entry["kind"], "payload": payload, "cancelled": False,
                })
                created.append(new_id)
            target["status"] = "running"
            self.batch_state = target
            self._save_batch_state()
        self._pump_batch()
        return {"ok": True, "retried": created, "new_task_ids": created,
                "batch_id": target_bid, "note": "已复制参数生成新任务排队，原任务未改动"}

    def _batch_delete_item(self, job_id: str, batch_id: str = "") -> dict[str, Any]:
        """从队列/历史批次中移除单个任务记录（不删磁盘上的源文件）。
        batch_id 为空表示当前批次；指定时只操作对应历史批次。"""
        if not job_id:
            return {"ok": False, "message": "未指定任务"}
        with self._batch_lock:
            cur_bid = (self.batch_state or {}).get("batch_id", "")
            is_current = (not batch_id) or (batch_id == cur_bid)
            st = self.batch_state if is_current else self.batch_history.get(batch_id)
            if not st and not is_current:
                st = self._load_batch_state_from_disk(batch_id)
            if not st:
                return {"ok": False, "message": "未找到批次"}
            items = st.get("items", [])
            target = next((it for it in items if str(it.get("id", "")) == job_id), None)
            if not target:
                return {"ok": False, "message": "任务不存在或已删除"}
            # 运行中的任务：先取消，避免删除后 worker 继续落盘
            if job_id == self._active_batch_job:
                self.cancel_flag = True
                target["status"] = "cancelled"
            # 从待执行队列移除
            keep = deque()
            while self.pending:
                p = self.pending.popleft()
                if str(p.get("id", "")) != job_id:
                    keep.append(p)
            self.pending = keep
            st["items"] = [it for it in items if str(it.get("id", "")) != job_id]
            bid = str(st.get("batch_id", ""))
            if is_current:
                self._save_batch_state()
            else:
                self.batch_history[bid] = st
                try:
                    BATCH_DIR.mkdir(parents=True, exist_ok=True)
                    (BATCH_DIR / f"{bid}.json").write_text(
                        json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8"
                    )
                except OSError:
                    pass
            return {"ok": True, "job_id": job_id, "batch_id": bid,
                    "message": "已从队列移除，源文件未删除"}

    def run_cmd(
        self,
        cmd: list[str],
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        capture_tela_hud: bool = False,
    ) -> int:
        if self.cancel_flag:
            raise RuntimeError("任务已取消")
        work_cwd = cwd or BIN_DIR
        cmd_display = " ".join(f'"{c}"' if (" " in c and not c.startswith('"')) else c for c in cmd)
        self.log(f"[CMD] {cmd_display}")
        if env:
            env_summary = ", ".join(f"{k}={v}" for k, v in env.items() if v != "")
            if env_summary:
                self.log(f"[ENV] {env_summary}")

        merged_env = dict(os.environ)
        merged_env["PYTHONUNBUFFERED"] = "1"
        merged_env["PYTHONIOENCODING"] = "utf-8"
        merged_env["NO_COLOR"] = "1"
        merged_env["PIP_PROGRESS_BAR"] = "on"
        merged_env["TQDM_MININTERVAL"] = "1.0"
        if env:
            for k, v in env.items():
                if v == "":
                    merged_env.pop(k, None)
                else:
                    merged_env[k] = v

        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        if capture_tela_hud:
            proc = subprocess.Popen(
                cmd,
                cwd=str(work_cwd),
                env=merged_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
                creationflags=creationflags,
            )
            assert proc.stdout is not None
            stream = io.TextIOWrapper(proc.stdout, encoding="utf-8", errors="replace", newline="")
        else:
            proc = subprocess.Popen(
                cmd,
                cwd=str(work_cwd),
                env=merged_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creationflags,
            )
            assert proc.stdout is not None
            stream = proc.stdout
        with self.lock:
            self.proc = proc

        buf = ""
        last_cr_emit = 0.0
        in_hud = False
        hud_rows: list[str] = []
        hud_expected_rows = 0
        last_hud_emit = 0.0
        while True:
            ch = stream.read(1)
            if not ch:
                if hud_rows:
                    self.update_hud(hud_rows)
                    hud_rows = []
                if buf.strip():
                    self._raw_tail.append(ANSI_RE.sub("", buf).strip())
                    self.log(buf, preserve_ansi=capture_tela_hud)
                break

            if capture_tela_hud:
                if ch == "\n":
                    line = buf
                    buf = ""
                    if HUD_HIDE_CURSOR in line:
                        in_hud = True
                        hud_rows = []
                        hud_expected_rows = 0
                        self.update_hud_status("")
                        line = line.replace(HUD_HIDE_CURSOR, "")
                    m_up = HUD_UP_RE.search(line)
                    if m_up:
                        if hud_rows:
                            self.update_hud(hud_rows)
                        in_hud = True
                        hud_expected_rows = int(m_up.group(1))
                        hud_rows = []
                        line = HUD_UP_RE.sub("", line).lstrip("\r")
                        if not line:
                            continue
                    has_show = HUD_SHOW_CURSOR in line
                    if has_show:
                        line = line.replace(HUD_SHOW_CURSOR, "")

                    if in_hud and (HUD_EL in line or "▀" in line):
                        row = line.replace(HUD_EL, "").rstrip("\r")
                        _row_clean = ANSI_RE.sub("", row).strip()
                        if _row_clean and "▀" not in _row_clean:
                            self._raw_tail.append(_row_clean)
                        hud_rows.append(row)
                        now = time.monotonic()
                        if hud_expected_rows > 0:
                            if len(hud_rows) >= hud_expected_rows:
                                self.update_hud(hud_rows)
                                last_hud_emit = now
                        elif now - last_hud_emit >= 0.08:
                            self.update_hud(hud_rows)
                            last_hud_emit = now
                    else:
                        if in_hud:
                            if hud_rows:
                                self.update_hud(hud_rows)
                            in_hud = False
                        clean_chunk = line.replace(HUD_EL, "")
                        if clean_chunk.strip():
                            self._raw_tail.append(ANSI_RE.sub("", clean_chunk).strip())
                            self.log(clean_chunk, preserve_ansi=True)

                    if has_show:
                        if hud_rows:
                            self.update_hud(hud_rows)
                        in_hud = False
                        self.update_hud_status("")
                elif ch == "\r":
                    m_up = HUD_UP_RE.search(buf)
                    if m_up:
                        if hud_rows:
                            self.update_hud(hud_rows)
                        in_hud = True
                        hud_expected_rows = int(m_up.group(1))
                        hud_rows = []
                        buf = ""
                    elif HUD_SHOW_CURSOR in buf:
                        if hud_rows:
                            self.update_hud(hud_rows)
                        in_hud = False
                        self.update_hud_status("")
                        buf = ""
                    elif not in_hud and HUD_EL in buf:
                        status_txt = ANSI_RE.sub("", buf.replace(HUD_EL, "")).strip()
                        # tela 的 OOM / 错误提示也用 ESC[K 状态行发出，必须落日志，否则失败时看不到原因
                        if status_txt and any(k in status_txt.lower() for k in ("tela:", "error", "fail", "out of memory", "vram", "memory", "oom", "preflight", "cannot", "insufficient")):
                            self._raw_tail.append(status_txt)
                            self.log(status_txt)
                        self.update_hud_status(status_txt if status_txt else "")
                        buf = ""
                    else:
                        # Either leading \r before a status line, or Windows CRLF \r before \n — keep buf!
                        pass
                else:
                    buf += ch
                    if buf.endswith(HUD_HIDE_CURSOR):
                        in_hud = True
                        hud_rows = []
                        hud_expected_rows = 0
                        self.update_hud_status("")
                        buf = buf[:-len(HUD_HIDE_CURSOR)]
                    elif buf.endswith(HUD_SHOW_CURSOR):
                        if hud_rows:
                            self.update_hud(hud_rows)
                        in_hud = False
                        self.update_hud_status("")
                        buf = buf[:-len(HUD_SHOW_CURSOR)]
                    elif not in_hud and buf.endswith(HUD_EL):
                        # Immediate flush for single-line boot/calibrate status ending with ESC[K
                        status_txt = ANSI_RE.sub("", buf[:-len(HUD_EL)]).strip()
                        if status_txt and any(k in status_txt.lower() for k in ("tela:", "error", "fail", "out of memory", "vram", "memory", "oom", "preflight", "cannot", "insufficient")):
                            self._raw_tail.append(status_txt)
                            self.log(status_txt)
                        self.update_hud_status(status_txt if status_txt else "")
                        buf = ""
            else:
                if ch == "\n":
                    if buf.strip():
                        self._raw_tail.append(ANSI_RE.sub("", buf).strip())
                        self.log(buf, is_progress_cr=False)
                    buf = ""
                elif ch == "\r":
                    now = time.monotonic()
                    if buf.strip() and (now - last_cr_emit >= 0.9 or "100%" in buf):
                        self.log(buf, is_progress_cr=True)
                        last_cr_emit = now
                    buf = ""
                else:
                    buf += ch

            if self.cancel_flag and proc.poll() is None:
                proc.terminate()
                break

        if capture_tela_hud and self.hud_lines:
            # Record a compact plain-text summary of the final HUD stats into latest_debug.log
            summary_parts = [
                ANSI_RE.sub("", ln).replace("▀", "").strip()
                for ln in self.hud_lines
            ]
            summary_parts = [s for s in summary_parts if s]
            if summary_parts:
                try:
                    with open(DEBUG_LOG_FILE, "a", encoding="utf-8") as lf:
                        lf.write("[TELA HUD SUMMARY]\n" + "\n".join(summary_parts) + "\n")
                except OSError:
                    pass

        rc = proc.wait()
        self.log(f"[EXIT] 子进程退出码: {rc}")
        if rc != 0:
            # 失败时把引擎原始输出尾部强制落到日志，避免 preview/HUD 模式吞掉真实错误
            err_keywords = ("error", "fail", "exception", "traceback", "out of memory", "cuda", "vram", "invalid", "denied", "cannot", "unable", "no space", "oom")
            err_lines = [ln for ln in self._raw_tail if any(k in ln.lower() for k in err_keywords)]
            if err_lines:
                for ln in err_lines[-12:]:
                    self.log(f"[引擎错误] {ln}")
            elif self._raw_tail:
                tail_lines = [ln for ln in self._raw_tail if ln][-15:]
                self.log("[引擎输出尾部（退出码非0，未匹配到关键词）]")
                for ln in tail_lines:
                    self.log(f"[引擎] {ln}")
            else:
                self.log("[引擎错误] 子进程未输出任何内容即退出，通常是启动阶段失败（显存不足/参数非法/引擎崩溃）")
        with self.lock:
            self.proc = None
        return rc

    def last_tela_error(self) -> str:
        # 优先取明确标记的引擎错误行（失败兜底捕获）
        for line in reversed(self.history):
            if "[引擎错误]" in line:
                return line.split("[引擎错误]", 1)[1].strip()
        for line in reversed(self.history):
            if "tela:" in line:
                return line.split("tela:", 1)[1].strip()
        # 最后从原始尾部找带关键词的行
        err_keywords = ("error", "fail", "exception", "out of memory", "cuda", "vram", "invalid", "oom")
        for line in reversed(list(self._raw_tail)):
            if any(k in line.lower() for k in err_keywords):
                return line
        return ""

    def cancel(self) -> None:
        self.cancel_flag = True
        with self.lock:
            if self.proc and self.proc.poll() is None:
                try:
                    self.proc.terminate()
                except Exception:
                    pass




TASKS = TaskManager()
