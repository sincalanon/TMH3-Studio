"""Phase 1b 收尾：TaskManager 拆成 ProcessRunner（子进程）+ BatchQueue（批次），跨模块 `_` 函数改公开名、旧名保留别名。"""
import importlib
import json

import pytest

from tmh3_studio.tasks.batch_queue import BatchQueue
from tmh3_studio.tasks.manager import TASKS, TaskManager
from tmh3_studio.tasks.process_runner import ProcessRunner

RENAMED_FUNCS = json.loads("""{"_annotate_tela_recommended": "annotate_tela_recommended", "_apply_workflow_to_req": "apply_workflow_to_req", "_assert_materials_present": "assert_materials_present", "_batch_job_kind": "batch_job_kind", "_batch_public_state": "batch_public_state", "_build_swap_prompt": "build_swap_prompt", "_check_one_release": "check_one_release", "_clean_model_output": "clean_model_output", "_cpu_usage_percent": "cpu_usage_percent", "_detect_tela_version": "detect_tela_version_text", "_ensure_upload_path": "ensure_upload_path", "_extract_llm_content": "extract_llm_content", "_get_tela_render_help": "get_tela_render_help", "_github_token": "github_token", "_image_to_data_uri": "image_to_data_uri", "_is_audio_path": "is_audio_path", "_is_complete_prompt": "is_complete_prompt", "_is_video_path": "is_video_path", "_llm_chat_url": "llm_chat_url", "_llm_configured": "llm_configured", "_llm_headers": "llm_headers", "_llm_is_local": "llm_is_local", "_llm_models_url": "llm_models_url", "_machine_fingerprint": "machine_fingerprint", "_mcp_autostart_read": "mcp_autostart_read", "_mcp_bridge_pid": "mcp_bridge_pid", "_mcp_last_activity": "mcp_last_activity", "_mcp_log_tail": "mcp_log_tail", "_missing_material_paths": "missing_material_paths", "_parse_llm_json": "parse_llm_json", "_parse_run_params": "parse_run_params", "_parse_tela_progress": "parse_tela_progress", "_req_material_paths": "req_material_paths", "_request_source": "request_source", "_resolve_comfy_models_dir": "resolve_comfy_models_dir", "_resolve_guide_mp": "resolve_guide_mp", "_save_generated_meta": "save_generated_meta", "_spark_supported": "spark_supported", "_try_copy_cublas_from_paths": "try_copy_cublas_from_paths", "_unwrap_nested_swap_prompt": "unwrap_nested_swap_prompt", "_video_frames_to_data_uri": "video_frames_to_data_uri", "_vision_error": "vision_error", "_worker_download_models": "worker_download_models", "_worker_fix_all_env": "worker_fix_all_env", "_worker_fix_cublas": "worker_fix_cublas", "_worker_fix_ffmpeg": "worker_fix_ffmpeg", "_worker_gen_image": "worker_gen_image", "_worker_gen_swap": "worker_gen_swap", "_worker_gen_video": "worker_gen_video", "_worker_quantize_int4": "worker_quantize_int4", "_workflow_resolve_payload": "workflow_resolve_payload", "_write_utf8_prompt_file": "write_utf8_prompt_file", "_worker_gen_extend": "worker_gen_extend"}""")
RENAMED_METHODS = json.loads("""{"_new_batch_id": "new_batch_id", "_new_job_id": "new_job_id", "_remember_ids": "remember_ids", "_set_job_progress": "set_job_progress", "_register_single_batch": "register_single_batch", "_save_batch_state": "save_batch_state", "_load_batch_state_from_disk": "load_batch_state_from_disk", "_load_batch_history_from_disk": "load_batch_history_from_disk", "_pump_batch": "pump_batch", "_batch_job_worker": "run_batch_job", "_batch_cancel": "batch_cancel", "_batch_retry": "batch_retry", "_batch_delete_item": "batch_delete_item", "_require_batch_runner": "require_batch_runner", "_broadcast": "broadcast", "_log_vram_snapshot": "log_vram_snapshot"}""")
MODULE_OF = {
    "_machine_fingerprint": "tmh3_studio.core.config",
    "_cpu_usage_percent": "tmh3_studio.core.system",
    "_get_tela_render_help": "tmh3_studio.engine.flags",
    "_write_utf8_prompt_file": "tmh3_studio.engine.flags",
    "_parse_run_params": "tmh3_studio.engine.progress",
    "_parse_tela_progress": "tmh3_studio.engine.progress",
    "_build_swap_prompt": "tmh3_studio.engine.swap_prompt",
    "_is_audio_path": "tmh3_studio.engine.swap_prompt",
    "_is_complete_prompt": "tmh3_studio.engine.swap_prompt",
    "_is_video_path": "tmh3_studio.engine.swap_prompt",
    "_resolve_guide_mp": "tmh3_studio.engine.swap_prompt",
    "_unwrap_nested_swap_prompt": "tmh3_studio.engine.swap_prompt",
    "_worker_gen_image": "tmh3_studio.engine.workers",
    "_worker_gen_swap": "tmh3_studio.engine.workers",
    "_worker_gen_video": "tmh3_studio.engine.workers",
    "_worker_gen_extend": "tmh3_studio.engine.workers",
    "_save_generated_meta": "tmh3_studio.library.meta",
    "_clean_model_output": "tmh3_studio.llm.service",
    "_ensure_upload_path": "tmh3_studio.llm.service",
    "_extract_llm_content": "tmh3_studio.llm.service",
    "_image_to_data_uri": "tmh3_studio.llm.service",
    "_llm_chat_url": "tmh3_studio.llm.service",
    "_llm_configured": "tmh3_studio.llm.service",
    "_llm_headers": "tmh3_studio.llm.service",
    "_llm_is_local": "tmh3_studio.llm.service",
    "_llm_models_url": "tmh3_studio.llm.service",
    "_parse_llm_json": "tmh3_studio.llm.service",
    "_video_frames_to_data_uri": "tmh3_studio.llm.service",
    "_vision_error": "tmh3_studio.llm.service",
    "_mcp_autostart_read": "tmh3_studio.mcp.service",
    "_mcp_bridge_pid": "tmh3_studio.mcp.service",
    "_mcp_last_activity": "tmh3_studio.mcp.service",
    "_mcp_log_tail": "tmh3_studio.mcp.service",
    "_resolve_comfy_models_dir": "tmh3_studio.setup.service",
    "_try_copy_cublas_from_paths": "tmh3_studio.setup.service",
    "_worker_download_models": "tmh3_studio.setup.service",
    "_worker_fix_all_env": "tmh3_studio.setup.service",
    "_worker_fix_cublas": "tmh3_studio.setup.service",
    "_worker_fix_ffmpeg": "tmh3_studio.setup.service",
    "_worker_quantize_int4": "tmh3_studio.setup.service",
    "_assert_materials_present": "tmh3_studio.tasks.materials",
    "_missing_material_paths": "tmh3_studio.tasks.materials",
    "_req_material_paths": "tmh3_studio.tasks.materials",
    "_batch_job_kind": "tmh3_studio.tasks.runner",
    "_batch_public_state": "tmh3_studio.tasks.runner",
    "_request_source": "tmh3_studio.tasks.runner",
    "_annotate_tela_recommended": "tmh3_studio.updates.service",
    "_check_one_release": "tmh3_studio.updates.service",
    "_detect_tela_version": "tmh3_studio.updates.service",
    "_github_token": "tmh3_studio.updates.service",
    "_spark_supported": "tmh3_studio.updates.service",
    "_apply_workflow_to_req": "tmh3_studio.workflows.service",
    "_workflow_resolve_payload": "tmh3_studio.workflows.service"
}


def test_task_manager_composes_both():
    assert TaskManager.__mro__[1:3] == (BatchQueue, ProcessRunner)
    assert isinstance(TASKS, BatchQueue) and isinstance(TASKS, ProcessRunner)
    # 队列覆盖了 runner 的进度钩子
    assert TaskManager.set_job_progress is BatchQueue.set_job_progress


@pytest.mark.parametrize("old,new", sorted(RENAMED_METHODS.items()))
def test_old_method_names_still_work(old, new):
    assert getattr(TaskManager, old) is getattr(TaskManager, new)


@pytest.mark.parametrize("old,new", sorted(RENAMED_FUNCS.items()))
def test_old_function_names_are_aliases(old, new):
    mod = importlib.import_module(MODULE_OF[old])
    assert getattr(mod, old) is getattr(mod, new)


def test_process_runner_standalone_logs_and_hud():
    r = ProcessRunner()
    r.init_runner()
    r.log("hello")
    r.update_hud_status("step 3/6")
    assert r.history and r.history[-1].endswith("hello")
    assert r.progress_text == "step 3/6"
    r.reset_for_new_task("generate", "t")
    assert r.running and r.title == "t" and not r.history


def test_batch_lock_public_alias():
    assert TASKS.batch_lock is TASKS._batch_lock
