# -*- coding: utf-8 -*-
"""tasks.process_runner — 子进程执行器（Phase 1b 从 TaskManager 拆出）。

负责「一次只跑一个 tela 子进程」这件事：运行状态、日志与 HUD、实时推送（SSE 订阅者）、
启动 / 取消子进程、提取引擎报错。批次与排队见 tasks.batch_queue；两者在 tasks.manager.TaskManager 合体。
"""
from __future__ import annotations

from collections import deque
import datetime
import io
import os
from pathlib import Path
import queue
import subprocess
import threading
import time
from typing import Any

from tmh3_studio.core.paths import ANSI_RE, BIN_DIR, DEBUG_LOG_FILE, HUD_EL, HUD_HIDE_CURSOR, HUD_SHOW_CURSOR, HUD_UP_RE
from tmh3_studio.core.system import vram_snapshot_lines
from tmh3_studio.engine.progress import parse_tela_progress


class ProcessRunner:
    def init_runner(self) -> None:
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

    def reset_for_new_task(self, task_type: str, title: str) -> None:
        """开始新任务前清空运行状态（调用方持有 self.lock）。"""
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
        self.broadcast({"clear_hud": True})

    def set_job_progress(self, pct: int, stage: str = "") -> None:
        """进度钩子：单独使用 ProcessRunner 时无队列可写；BatchQueue 覆盖它。"""

    def broadcast(self, payload: dict[str, Any]) -> None:
        for q in list(self.subscribers):
            try:
                q.put_nowait(payload)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except Exception:
                    pass

    def log_vram_snapshot(self) -> None:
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
            pct, stage = parse_tela_progress(plain)
            if pct > best_pct:
                best_pct, best_stage = pct, stage
        if best_pct:
            self.set_job_progress(best_pct, best_stage)
        self.broadcast({"hud_lines": self.hud_lines})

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
            pct, stage = parse_tela_progress(plain)
            if pct:
                self.set_job_progress(pct, stage)
        self.broadcast({"hud_status": self.hud_status})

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
        pct, stage = parse_tela_progress(clean)
        if pct:
            self.set_job_progress(pct, stage)
        try:
            with open(DEBUG_LOG_FILE, "a", encoding="utf-8") as lf:
                lf.write(line + "\n")
        except OSError:
            pass
        payload: dict[str, Any] = {"line": line}
        if preserve_ansi and "\x1b[" in msg:
            payload["ansi"] = f"{prefix}{msg.rstrip(chr(13) + chr(10))}"
        self.broadcast(payload)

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

    _broadcast = broadcast
    _log_vram_snapshot = log_vram_snapshot
