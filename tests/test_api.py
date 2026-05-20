from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from webcam_upscale.api import create_app


def test_api_root_and_sources(root_dir: Path, tmp_path: Path) -> None:
    app = create_app(project_root=root_dir, output_root=tmp_path / "output")
    client = TestClient(app)

    root_response = client.get("/")
    assert root_response.status_code == 200
    assert "WebcamUpscale" in root_response.text

    sources_response = client.get("/api/sources")
    assert sources_response.status_code == 200
    payload = sources_response.json()
    assert "files" in payload
    assert "directories" in payload

    models_response = client.get("/api/models")
    assert models_response.status_code == 200
    models_payload = models_response.json()
    assert "FSR_COMPAT" in models_payload["upscale_methods"]
    assert "SHADER_ONLY" in models_payload["pipeline_modes"]
    assert any(entry["runtime"] == "OPENGL_GLSL" for entry in models_payload["shader_runtimes"])
    assert any(entry["runtime"] == "VULKAN_WGPU" for entry in models_payload["shader_runtimes"])
    assert any(entry["method"] == "FSR_COMPAT" for entry in models_payload["shader_backends"])


def test_api_run_pipeline(root_dir: Path, synthetic_directory: Path, tmp_path: Path) -> None:
    app = create_app(project_root=root_dir, output_root=tmp_path / "output")
    client = TestClient(app)

    run_response = client.post(
        "/api/pipeline/run",
        json={
            "mode": "TEMPORAL_ONLY",
            "source": {
                "type": "DIRECTORY",
                "directory_path": str(synthetic_directory),
                "max_frames": 4,
                "connection_timeout_sec": 10.0,
            },
            "accumulation": {"strategy": "MEAN", "frame_count": 4, "noise_estimation": "NONE"},
            "upscale": {"method": "BICUBIC", "scale_factor": 2, "device": "CPU"},
            "motion_threshold": 0.02,
            "motion_method": "MAE",
            "min_overlap_ratio": 0.5,
            "static_pixel_threshold": 0.05,
        },
    )
    assert run_response.status_code == 200
    run_id = run_response.json()["run_id"]

    for _ in range(50):
        result_response = client.get(f"/api/results/{run_id}")
        payload = result_response.json()
        if payload["status"] == "completed":
            break
        time.sleep(0.1)
    else:
        raise AssertionError("Pipeline run did not complete in time")

    assert payload["metrics"]["brisque"] is not None
    assert payload["stage_images"]["upscaled"].endswith("/image/upscaled")


def test_api_capture_preview_url_is_routable(root_dir: Path, synthetic_directory: Path, tmp_path: Path) -> None:
    app = create_app(project_root=root_dir, output_root=tmp_path / "output")
    client = TestClient(app)

    response = client.post(
        "/api/capture",
        json={
            "type": "DIRECTORY",
            "directory_path": str(synthetic_directory),
            "max_frames": 1,
            "connection_timeout_sec": 10.0,
        },
    )
    assert response.status_code == 200
    preview_url = response.json()["preview_url"]

    preview_response = client.get(preview_url)
    assert preview_response.status_code == 200
