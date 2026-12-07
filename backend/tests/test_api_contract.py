"""API 契约测试：新后端必须暴露旧版 studio/app.py 的全部路由（MCP 桥接与旧前端依赖它们）。"""
import ast
from pathlib import Path

LEGACY_APP = Path(__file__).resolve().parents[2] / "legacy" / "studio_app_v1.2.0.py"


def _legacy_routes() -> set[tuple[str, str]]:
    tree = ast.parse(LEGACY_APP.read_text(encoding="utf-8"))
    out = set()
    for node in tree.body:
        for dec in getattr(node, "decorator_list", []):
            if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and ast.unparse(dec.func.value) == "app":
                method = dec.func.attr.upper()
                if method in {"GET", "POST", "PUT", "DELETE"}:
                    out.add((method, dec.args[0].value))
    return out


def _new_routes(app) -> set[tuple[str, str]]:
    spec = app.openapi()
    return {(m.upper(), p) for p, ops in spec["paths"].items() for m in ops}


def test_all_legacy_routes_present(client):
    from tmh3_studio.main import app

    missing = _legacy_routes() - _new_routes(app) - {("GET", "/")}
    assert not missing, f"缺失旧版路由: {sorted(missing)}"


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["ok"] is True


def test_workflows_roundtrip(client):
    r = client.get("/api/workflows")
    assert r.status_code == 200
    assert "demo" in r.json()["workflows"]


def test_task_idle(client):
    r = client.get("/api/task")
    assert r.status_code == 200
    assert r.json()["running"] is False


def test_library_and_batch_list(client):
    assert client.get("/api/library").status_code == 200
    assert client.get("/api/batch/list").status_code == 200


def test_ui_state_roundtrip(client):
    r = client.post("/api/ui-state", json={"state": {"tab": "video"}})
    assert r.status_code == 200, r.text
    assert client.get("/api/ui-state").status_code == 200


def test_generate_requires_models_dir(client):
    r = client.post("/api/generate/image", json={"prompt": "一只猫"})
    assert r.status_code == 400
    assert "模型目录" in r.json()["detail"]


def test_unknown_api_is_404_not_spa(client):
    assert client.get("/api/does-not-exist").status_code == 404
