# -*- coding: utf-8 -*-
"""library.media — split from legacy studio/app.py."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
from typing import Any

from tela_studio.core.system import find_tool

# ==============================================================================
# Helper Functions for Media Probing & Prompt Assembly
# ==============================================================================
def probe_media_file(file_path: Path) -> dict[str, Any]:
    ffprobe = find_tool("ffprobe")
    res: dict[str, Any] = {
        "width": 0,
        "height": 0,
        "duration": 0.0,
        "fps": 24.0,
        "has_audio": False,
        "suggested_size": "736x1312",
    }
    if not ffprobe or not file_path.is_file():
        return res
    try:
        proc = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(file_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        data = json.loads(proc.stdout or "{}")
        for st in data.get("streams", []):
            ctype = st.get("codec_type")
            if ctype == "video" and res["width"] == 0:
                res["width"] = int(st.get("width") or 0)
                res["height"] = int(st.get("height") or 0)
                r_fps = st.get("r_frame_rate", "24/1")
                if "/" in r_fps:
                    num, den = r_fps.split("/", 1)
                    if float(den) > 0:
                        res["fps"] = round(float(num) / float(den), 2)
            elif ctype == "audio":
                res["has_audio"] = True
        dur = data.get("format", {}).get("duration")
        if dur:
            res["duration"] = round(float(dur), 2)

        w, h = res["width"], res["height"]
        if w > 0 and h > 0:
            ratio = w / h
            if ratio >= 1.35:
                res["suggested_size"] = "1280x704"
            elif ratio <= 0.75:
                res["suggested_size"] = "736x1312"
            elif ratio < 0.92:
                res["suggested_size"] = "736x1024"
            else:
                res["suggested_size"] = "1024x1024"
    except Exception:
        pass
    return res
