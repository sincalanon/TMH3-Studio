"""One-shot splitter: studio/app.py (monolith) -> backend/tmh3_studio/* modules.

Moves top-level definitions verbatim into domain modules, converts @app.* routes to
APIRouter, then resolves cross-module names with pyflakes. Business logic is not edited
here; the few deliberate changes are applied afterwards as normal commits.
"""
import ast, re, subprocess, sys, os
from pathlib import Path
from collections import defaultdict

SRC = Path(sys.argv[1]); OUT = Path(sys.argv[2])
lines = SRC.read_text(encoding="utf-8").splitlines(keepends=True)
tree = ast.parse("".join(lines))

M = {}
def put(mod, *names):
    for n in names: M[n] = mod
put("core/paths", "STUDIO_DIR","ROOT_DIR","BIN_DIR","TELA_EXE","OUTPUT_DIR","CONFIG_FILE","WORKFLOWS_FILE",
    "USERDATA_DIR","UI_STATE_FILE","ANSI_RE","HUD_UP_RE","HUD_HIDE_CURSOR","HUD_SHOW_CURSOR","HUD_EL",
    "DEBUG_LOG_FILE","BATCH_DIR","THUMB_DIR")
put("core/config","load_workflows","save_workflows","_machine_fingerprint","load_config","save_config")
put("core/system","refresh_windows_path","set_persistent_env_models","find_tool","REQUIRED_CUDA_DLLS",
    "discover_nvidia_cuda_bin_dirs","inject_nvidia_cuda_paths","check_cuda_runtime_details","check_cublas_installed",
    "inspect_nvidia_driver","get_host_ram_gb","compute_vram_budget_flags","list_windows_drives","vram_snapshot_lines",
    "_cpu_usage_percent")
put("system/service","_PERF_CACHE","_PERF_CACHE_TS","_PERF_CACHE_TTL","collect_performance","clean_generated_cache")
put("engine/doctor","run_tela_doctor")
put("engine/progress","_parse_run_params","_PROGRESS_STAGE_RANGES","_PROGRESS_STEP_RE","_PROGRESS_PCT_RE",
    "_PROGRESS_BLOCK_RE","_PROGRESS_BLOCK_WEIGHT","_parse_tela_progress")
put("library/meta","_save_generated_meta")
put("tasks/manager","TaskManager","BatchSkipped","TASKS")
put("tasks/materials","_missing_material_paths","_req_material_paths","_assert_materials_present")
put("tasks/runner","_run_batch_generation","_batch_job_kind","_request_source","_result_file_exists","_batch_public_state")
put("library/media","probe_media_file")
put("library/router","_THUMB_LOCK","_thumb_ffmpeg","api_thumb","_prewarm_gallery_thumbs","api_upload_file",
    "_find_prompt_for_output","_aspect_label","api_gallery","api_library","_WORK_INFO_CACHE","_WORK_INFO_LOCK",
    "api_work_info","api_gallery_delete","api_open_folder")
put("engine/flags","align32","seconds_to_h3_frames","resolve_auto_checkpoint_and_lora","select_quant_and_lora_flags",
    "parse_extra_cli_args","IMAGE_SIZE_MAP","_TELA_RENDER_HELP_CACHE","_get_tela_render_help","_write_utf8_prompt_file")
put("engine/swap_prompt","_COMPLETE_PROMPT_RE","_SWAP_WRAP_HEAD","_SWAP_WRAP_MID","_is_complete_prompt",
    "_build_swap_prompt","_unwrap_nested_swap_prompt","_is_video_path","GUIDE_MP_CARTOON","_resolve_guide_mp","_is_audio_path")
put("engine/workers","_worker_gen_image","_worker_gen_video","_worker_gen_swap")
put("schemas","ComfySetupReq","NewbieSetupReq","NewbieBootstrapReq","DownloadReq","QuantizeReq","SettingsReq",
    "LlmTestReq","LlmModelsReq","AnalyzeMediaReq","AiWritePromptReq","PolishPromptReq","LoraSpec","ImageGenReq",
    "VideoGenReq","SwapGenReq","UiStateReq","DeleteGalleryReq","WorkflowSaveReq","WorkflowDeleteReq",
    "WorkflowResolveReq","BatchJobReq","BatchSubmitReq")
put("settings/router","api_get_ui_state","api_save_ui_state","api_save_settings")
put("mcp/service","MCP_BRIDGE_URL","MCP_BRIDGE_SCRIPT","MCP_BRIDGE_LOG","MCP_AUTOSTART_SCRIPT","MCP_RUN_NAME",
    "_mcp_log_tail","_mcp_bridge_pid","_mcp_last_activity","_mcp_autostart_read")
put("mcp/router","api_mcp_status","api_mcp_open_log","api_mcp_stop","api_mcp_restart","api_mcp_autostart_get","api_mcp_autostart_set")
put("system/router","api_status","api_performance","api_cache_clean","api_models_unload","api_diag","api_logs_full","api_logs_stream")
put("tasks/router","api_task_state","api_task_cancel","api_gen_image","api_gen_video","api_gen_swap","api_batch_submit",
    "api_batch_status","api_batch_list","api_batch_cancel","api_batch_retry","api_batch_item_delete")
put("updates/service","CLIENT_VERSION","UPDATE_REPO","LOCAL_VERSION","UPDATE_API","TELA_REPO","TELA_API",
    "_TELA_VERSION_CACHE","_UPDATE_CACHE","_UPDATE_TTL","_ver_tuple","_github_token","_detect_tela_version",
    "_spark_supported","_check_one_release")
put("updates/router","api_local_versions","api_check_update")
put("setup/service","_resolve_comfy_models_dir","_try_copy_cublas_from_paths","_local_ai_search_roots","_worker_fix_cublas",
    "_download_file_stream","_worker_fix_ffmpeg","_worker_fix_all_env","_ensure_download_sdks","_worker_download_models",
    "_worker_quantize_int4")
put("setup/router","api_pick_folder","api_setup_comfyui","api_setup_newbie","api_fix_cublas","api_fix_ffmpeg",
    "api_fix_all_env","api_download_models","api_oneclick_bootstrap","api_quantize_int4")
put("llm/service","_llm_is_local","_llm_configured","_llm_chat_url","_llm_models_url","_llm_headers","_extract_llm_content",
    "_parse_llm_json","_ensure_upload_path","_image_to_data_uri","_video_frames_to_data_uri","_VISION_MODEL_HINT",
    "_vision_error","_clean_model_output")
put("llm/router","api_llm_test","api_llm_models","api_analyze_media","api_ai_write_prompt","api_polish_prompt")
put("workflows/service","_workflow_resolve_payload","_apply_workflow_to_req")
put("workflows/router","api_workflows_list","api_workflows_save","api_workflows_delete","api_workflows_resolve")
put("legacy_main","app","index_page","_find_free_port","_open_app_window","main")

def node_name(n):
    if hasattr(n, "name"): return n.name
    if isinstance(n, ast.Assign): return ast.unparse(n.targets[0])
    if isinstance(n, ast.AnnAssign): return ast.unparse(n.target)
    return None

HEADER_END = 48  # stdlib/fastapi/studio imports end here
header_imports = "".join(lines[3:36])  # from __future__ ... import requests
chunks = defaultdict(list)
prev_end = HEADER_END
seen_tela_exe = False
for n in tree.body:
    if n.lineno <= HEADER_END:
        continue
    start = prev_end  # 0-based index of line after previous node
    end = n.end_lineno
    text = "".join(lines[start:end])
    prev_end = end
    name = node_name(n)
    if name == "TELA_EXE":
        if seen_tela_exe:  # duplicate Windows-only redefinition at old L2720 -> drop
            continue
        seen_tela_exe = True
    if name in M:
        mod = M[name]
    else:
        src = ast.unparse(n)
        if "THUMB_DIR.mkdir" in src or "BIN_DIR.mkdir" in src or src.startswith("for sub in"):
            mod = "core/paths"
        elif "app.mount" in src:
            mod = "legacy_main"
        elif "_TELA_VERSION_CACHE" in src:
            mod = "updates/service"
        elif src.startswith("if __name__"):
            mod = "legacy_main"
        else:
            raise SystemExit(f"unmapped node L{n.lineno}: {src[:80]}")
    if mod.endswith("router"):
        text = re.sub(r"^@app\.on_event\([^)]*\)\n", "", text, flags=re.M)
        text = re.sub(r"^@app\.", "@router.", text, flags=re.M)
    chunks[mod].append(text)

PKG = OUT / "tmh3_studio"
for mod, parts in chunks.items():
    p = PKG / (mod + ".py")
    p.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(parts)
    head = f'# -*- coding: utf-8 -*-\n"""{mod.replace("/", ".")} — split from legacy studio/app.py."""\n' + header_imports
    head = head.replace("from __future__ import annotations\n", "from __future__ import annotations\n", 1)
    if mod.endswith("router"):
        head += "from fastapi import APIRouter\n\nrouter = APIRouter()\n"
    p.write_text(head + "\n" + body.lstrip("\n"), encoding="utf-8")
    init = p.parent / "__init__.py"
    if not init.exists(): init.write_text("")
(PKG / "__init__.py").write_text('"""TMH3 Studio backend (UI + orchestration layer over the tela CLI)."""\n')

# symbol table: name -> module dotted path
symtab = {}
for name, mod in M.items():
    symtab[name] = "tmh3_studio." + mod.replace("/", ".")
symtab["MODEL_CATALOG"] = symtab["flatten_subfolders_with_hardlinks"] = symtab["scan_models_directory"] = "tmh3_studio.engine.model_registry"
for n in ("ensure_visual_purity","format_h3_ref_prompt_auto","has_cjk_outside_dialogue","validate_h3_prompt"):
    symtab[n] = "tmh3_studio.engine.h3_prompt_format"
import json; (OUT / "symtab.json").write_text(json.dumps(symtab, indent=0))
print("modules:", sorted(chunks))
