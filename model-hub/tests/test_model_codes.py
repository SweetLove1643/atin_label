"""5 digit model codes: assigned once, unique, never changed or set through the API."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from registry.manager import (
    ensure_model_codes,
    get_model,
    is_model_code,
    list_models,
    register_model,
    update_model,
    write_registry,
)
from service.functions import build_cvat_function_metadata
from tests.test_model_management_api import (
    _auth_headers,
    _create_test_app,
    _make_pt_bytes,
    _upload_and_register,
)


def _record(name: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": name,
        "name": name,
        "framework": "ultralytics",
        "task": "detection",
        "weights": f"{name}.pt",
        "labels": {"0": "person"},
        **extra,
    }


def test_is_model_code():
    assert is_model_code("10000") and is_model_code("99999")
    for value in (None, 12345, "01234", "1234", "123456", "1234a", "１２３４５"):
        assert not is_model_code(value)


def test_old_registry_gets_codes_once(tmp_path: Path):
    registry = tmp_path / "models.json"
    write_registry(
        {
            "models": [
                _record("a"),
                _record("b", code="12345"),
                _record("c", code="12345"),
                _record("d", code="abc"),
            ]
        },
        registry_file=registry,
    )

    assert ensure_model_codes(registry) == 3
    models = list_models(registry_file=registry)
    codes = [m["code"] for m in models]
    assert all(is_model_code(c) for c in codes) and len(set(codes)) == 4
    assert codes[1] == "12345"
    assert [m["weights"] for m in models] == ["a.pt", "b.pt", "c.pt", "d.pt"]

    content = registry.read_bytes()
    assert ensure_model_codes(registry) == 0
    assert registry.read_bytes() == content


def test_register_and_edit_keep_the_code(tmp_path: Path):
    registry = tmp_path / "registry" / "models.json"
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    (models_dir / "a.pt").write_bytes(b"x")
    kwargs = {"registry_file": registry, "models_dir": models_dir}

    code = register_model("a", "a.pt", "ultralytics", "detection", **kwargs)["code"]
    assert is_model_code(code)
    assert register_model("a", "a.pt", "ultralytics", "detection", overwrite=True, **kwargs)[
        "code"
    ] == code
    update_model("a", display_name="Other", description="text", **kwargs)
    assert get_model("a", registry_file=registry)["code"] == code


def test_function_metadata_with_and_without_code():
    assert build_cvat_function_metadata(_record("a", code="54321"))["code"] == "54321"
    assert "code" not in build_cvat_function_metadata(_record("a"))
    interactor = _record("s", framework="sam2", kind="interactor", code="54321")
    assert build_cvat_function_metadata(interactor)["code"] == "54321"


def test_api_keeps_the_code_through_weights_rollback_and_restart(tmp_path: Path):
    def _inspector(weights_path: Path, *, framework: str = "auto", task: str = "auto"):
        return {"framework": "ultralytics", "task": "detection", "labels": {"0": "person"}}

    app, models_dir, registry = _create_test_app(tmp_path, inspector=_inspector)

    with TestClient(app) as client:
        _, record = _upload_and_register(
            client, _make_pt_bytes(b"v1"), project="atin", arch="yolo26", purpose="codes"
        )
        name, code = record["name"], record["code"]
        assert is_model_code(code)

        def codes() -> set[str]:
            listed = client.get("/v1/models", headers=_auth_headers()).json()
            functions = client.get("/v1/functions", headers=_auth_headers()).json()
            return {
                m["code"] for m in (listed["models"] if "models" in listed else listed)
            } | {f["code"] for f in functions["functions"]}

        assert codes() == {code}

        response = client.patch(
            f"/v1/models/{name}",
            headers=_auth_headers(),
            json={"code": "11111", "description": "edited"},
        )
        assert response.status_code in (200, 422), response.text
        assert codes() == {code}

        upload = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("v2.pt", _make_pt_bytes(b"v2"), "application/octet-stream")},
        ).json()
        response = client.post(
            f"/v1/models/{name}/weights",
            headers=_auth_headers(),
            json={"upload_id": upload["upload_id"]},
        )
        assert response.status_code == 200, response.text
        assert codes() == {code}

        response = client.post(f"/v1/models/{name}/rollback", headers=_auth_headers(), json={})
        assert response.status_code == 200, response.text
        assert codes() == {code}

    restarted, _, _ = _create_test_app(tmp_path, inspector=_inspector)
    with TestClient(restarted):
        assert get_model(name, registry_file=registry)["code"] == code


def test_start_stores_codes_for_old_models(tmp_path: Path):
    app, _, registry = _create_test_app(tmp_path)
    write_registry({"models": [_record("a")]}, registry_file=registry)

    with TestClient(app):
        assert is_model_code(get_model("a", registry_file=registry)["code"])
