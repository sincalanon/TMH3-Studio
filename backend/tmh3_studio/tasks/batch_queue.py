# -*- coding: utf-8 -*-
"""tasks.batch_queue — 批次队列（Phase 1b 从 TaskManager 拆出）。

单 GPU 串行：批次状态、任务 / 批次编号、落盘与历史、取消 / 重试 / 移除、当前任务结束后 pump 下一个。
真正执行一条任务时复用 ProcessRunner 的状态与日志（两者在 tasks.manager.TaskManager 合体）。
"""
from __future__ import annotations

from collections import deque
import datetime
import json
import os
import re
import threading
import time
import traceback
from typing import Any, Callable

from tmh3_studio.core.paths import BATCH_DIR
from tmh3_studio.tasks.materials import BatchSkipped, missing_material_paths


class BatchQueue:
    # ---- 依赖注入：批量任务真正的生成入口 ------------------------------
    # 旧版直接调用模块级 _run_batch_generation，导致「队列 ↔ 生成 worker」循环依赖。
    # 现在由 main.create_app() 在启动时注入 tasks.runner.run_batch_generation。
    batch_runner: Callable[[dict[str, Any]], dict[str, Any]] | None = None

    def init_queue(self) -> None:
        self.pending: deque[dict[str, Any]] = deque()   # 待执行任务队列
        self.batch_state: dict[str, Any] | None = None  # 当前批次状态
        self.batch_history: dict[str, dict[str, Any]] = {}  # batch_id -> 状态快照
        self._active_batch_job: str = ""                 # 当前正在执行的 batch job id
        self._batch_lock = threading.RLock()             # 批次状态专用锁（可重入）
        self._job_seq: int = 0                           # 全局单调递增任务序号，保证任务 ID 绝对唯一
        self._issued_ids: set[str] = set()               # 已发放过的任务 ID（含历史），用于兜底去重

    @property
    def batch_lock(self) -> threading.RLock:
        return self._batch_lock

    @property
    def active_batch_job(self) -> str:
        return self._active_batch_job

    def require_batch_runner(self) -> Callable[[dict[str, Any]], dict[str, Any]]:
        if self.batch_runner is None:
            raise RuntimeError("batch_runner 未注入（请通过 create_app() 启动后端）")
        return self.batch_runner

    def new_batch_id(self) -> str:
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

    def new_job_id(self) -> str:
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

    def remember_ids(self, ids: list[str]) -> None:
        """把已存在的历史任务 ID 登记进已发放集合，避免新任务 ID 与之冲突。"""
        with self._batch_lock:
            self._issued_ids.update(i for i in ids if i)

    def set_job_progress(self, pct: int, stage: str = "") -> None:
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

    def register_single_batch(self, title: str, entry: dict[str, Any]) -> None:
        """把一次单任务生成包装成单条目批次写入 batch_state。

        调用时已持有 self.lock。这样 MCP / 本地触发的单次生成也能在
        「当前队列」实时显示进度，完成后归档到「历史任务」。
        """
        with self._batch_lock:
            jid = self.new_job_id()
            bid = self.new_batch_id()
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
            self.save_batch_state()

    def save_batch_state(self) -> None:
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

    def load_batch_state_from_disk(self, batch_id: str) -> dict[str, Any] | None:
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

    def load_batch_history_from_disk(self) -> int:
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
                self.remember_ids([str(it.get("id", "")) for it in st.get("items", [])])
                n += 1
        return n

    def pump_batch(self) -> None:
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
                            self.save_batch_state()
                    return
                job = self.pending.popleft()
                if not job.get("cancelled"):
                    break
            # 跳过已取消的，继续取
        with self.lock:
            self.reset_for_new_task("generate", f"批量任务 {job.get('index', '?')} · {job.get('label') or '未命名'}")
            self._active_batch_job = job.get("id", "")
        # 用同一套生成 worker，不复制生成逻辑
        threading.Thread(target=self.run_batch_job, args=(job,), daemon=True).start()

    def run_batch_job(self, job: dict[str, Any]) -> None:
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
                self.save_batch_state()
        try:
            # 复用中台正式生成入口的全部逻辑（参数展开/提示词转换/中文拦截/引擎调用）
            result = self.require_batch_runner()(job)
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
                self.save_batch_state()
            with self.lock:
                self.running = False
                self.proc = None
            self.pump_batch()

    def batch_cancel(self, job_id: str = "") -> dict[str, Any]:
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
            self.save_batch_state()
        return {"ok": True, "cancelled": cancelled, "batch_id": st.get("batch_id", "")}

    def batch_retry(self, job_ids: list[str], source: str = "unknown") -> dict[str, Any]:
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
                    collect(self.load_batch_state_from_disk(guess_bid))
            if not sources:
                return {"ok": False, "message": "未找到要重试的任务"}

            # 素材缺失的源任务直接拒绝重试（不生成注定失败的新任务），其余仍可重试
            blocked: list[str] = []
            for src in sources:
                miss = missing_material_paths(list((src.get("payload") or {}).get("refs") or []))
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
                new_bid = self.new_batch_id()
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
                new_id = self.new_job_id()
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
            self.save_batch_state()
        self.pump_batch()
        return {"ok": True, "retried": created, "new_task_ids": created,
                "batch_id": target_bid, "note": "已复制参数生成新任务排队，原任务未改动"}

    def batch_delete_item(self, job_id: str, batch_id: str = "") -> dict[str, Any]:
        """从队列/历史批次中移除单个任务记录（不删磁盘上的源文件）。
        batch_id 为空表示当前批次；指定时只操作对应历史批次。"""
        if not job_id:
            return {"ok": False, "message": "未指定任务"}
        with self._batch_lock:
            cur_bid = (self.batch_state or {}).get("batch_id", "")
            is_current = (not batch_id) or (batch_id == cur_bid)
            st = self.batch_state if is_current else self.batch_history.get(batch_id)
            if not st and not is_current:
                st = self.load_batch_state_from_disk(batch_id)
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
                self.save_batch_state()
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

    _new_batch_id = new_batch_id
    _new_job_id = new_job_id
    _remember_ids = remember_ids
    _set_job_progress = set_job_progress
    _register_single_batch = register_single_batch
    _save_batch_state = save_batch_state
    _load_batch_state_from_disk = load_batch_state_from_disk
    _load_batch_history_from_disk = load_batch_history_from_disk
    _pump_batch = pump_batch
    _batch_job_worker = run_batch_job
    _batch_cancel = batch_cancel
    _batch_retry = batch_retry
    _batch_delete_item = batch_delete_item
    _require_batch_runner = require_batch_runner
