# -*- coding: utf-8 -*-
"""tasks.manager — 任务管理器门面。

Phase 1b 拆分：子进程执行在 tasks.process_runner.ProcessRunner，批次队列在 tasks.batch_queue.BatchQueue；
TaskManager 只负责把两者合体并提供 start_task（单任务包装成单条目批次、结束后 pump 队列）。
对外仍是同一个单例 TASKS，旧的 `TASKS._xxx` 方法名保留为别名。
"""
from __future__ import annotations

import datetime
from pathlib import Path
import sys
import threading
import time
import traceback

from fastapi import HTTPException
from tmh3_studio.core.paths import DEBUG_LOG_FILE, ROOT_DIR
from tmh3_studio.engine.progress import parse_run_params
from tmh3_studio.library.meta import save_generated_meta
from tmh3_studio.tasks.batch_queue import BatchQueue
from tmh3_studio.tasks.materials import BatchSkipped  # noqa: F401  兼容旧导入 `from tasks.manager import BatchSkipped`
from tmh3_studio.tasks.process_runner import ProcessRunner


class TaskManager(BatchQueue, ProcessRunner):
    def __init__(self) -> None:
        self.init_runner()
        self.init_queue()

    def start_task(self, task_type: str, title: str, target_fn, *args, queue_entry: dict | None = None) -> None:
        with self.lock:
            if self.running:
                raise HTTPException(status_code=409, detail=f"当前正在执行任务：{self.title}，请等待完成或先点击停止。")
            self.reset_for_new_task(task_type, title)
            try:
                DEBUG_LOG_FILE.write_text(
                    f"=== TMH3 Studio Debug Log ({datetime.datetime.now().isoformat()}) ===\n",
                    encoding="utf-8",
                )
            except OSError:
                pass
            # 生成类单任务登记进队列（MCP / 本地单次生成都可见）
            if queue_entry is not None and task_type == "generate":
                self.register_single_batch(title, queue_entry)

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
                        run_params = parse_run_params(list(self.history) + _log_lines)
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
                    save_generated_meta(self.last_result, self.started_at, self.last_elapsed_sec)
                    self.log(f"✅ 任务全部完成：{title}")
            except RuntimeError as exc:
                self.last_error = str(exc)
                self.log(f"❌ 任务未完成：{exc}")
                self.log_vram_snapshot()
            except Exception as exc:
                self.last_error = str(exc)
                self.log(f"❌ 程序内部异常：{exc}")
                self.log_vram_snapshot()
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
                        self.save_batch_state()
                # 单卡串行队列：本任务结束后自动启动队列里的下一个
                self.pump_batch()

        threading.Thread(target=wrapper, daemon=True).start()


TASKS = TaskManager()
