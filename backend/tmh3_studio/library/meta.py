# -*- coding: utf-8 -*-
"""library.meta — split from legacy studio/app.py."""
from __future__ import annotations

import datetime
import json
from typing import Any

from tmh3_studio.core.paths import OUTPUT_DIR

def save_generated_meta(result: dict[str, Any] | None, started_at: float, elapsed: float) -> None:
    """把生成耗时/开始时间写到成品旁 sidecar（同名 .meta.json），供作品详情读取。"""
    if not isinstance(result, dict):
        return
    url = result.get("url") or ""
    name = result.get("name") or ""
    if not url.startswith("/outputs/") or not name:
        return
    rel = url[len("/outputs/"):]
    target = OUTPUT_DIR / rel
    if not target.is_file():
        return
    try:
        meta = {
            "name": name,
            "kind": result.get("kind", ""),
            "start_time_str": datetime.datetime.fromtimestamp(started_at).strftime("%Y - %m - %d  %H:%M") if started_at else "",
            "gen_seconds": round(float(elapsed), 1),
            "size": result.get("size", ""),
            "model": result.get("model", ""),
            "duration": result.get("duration", 0),
            "ratio": result.get("ratio", ""),
            "prompt": result.get("prompt", ""),
            "seed": result.get("seed", ""),
            "steps": result.get("steps", ""),
            "lora": result.get("lora", ""),
        }
        target.with_suffix(target.suffix + ".meta.json").write_text(
            json.dumps(meta, ensure_ascii=False), encoding="utf-8"
        )
    except OSError:
        pass


# ---- 旧名兼容（Phase 1b：跨模块函数改为公开命名，旧的 _ 前缀名保留为别名）----
_save_generated_meta = save_generated_meta
