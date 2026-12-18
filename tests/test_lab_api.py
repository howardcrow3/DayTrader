import json

from fastapi.testclient import TestClient

from dashboard.app import create_app
from dashboard.config import load_config
from dashboard.db import Store


def test_lab_ledger_is_served_read_only(tmp_path, monkeypatch):
    path = tmp_path / "public.json"
    monkeypatch.setenv("LAB_LEDGER_FILE", str(path))
    monkeypatch.delenv("LAB_API_TOKEN", raising=False)
    api = TestClient(create_app(load_config(), Store(tmp_path / "t.db"), background=False))
    assert api.get("/api/lab").status_code == 403           # no token configured: nobody gets in
    monkeypatch.setenv("LAB_API_TOKEN", "s3cret")
    assert api.get("/api/lab", headers={"X-Lab-Token": "wrong"}).status_code == 403
    api.headers.update({"X-Lab-Token": "s3cret"})
    assert api.get("/api/lab").status_code == 404           # nothing written yet
    path.write_text(json.dumps({"summary": "# Lab ledger", "entries": [{"card": "H-0001", "verdict": "KILL"}]}))
    out = api.get("/api/lab").json()
    assert out["summary"] == "# Lab ledger" and out["entries"][0]["verdict"] == "KILL"
    assert api.post("/api/lab").status_code == 405           # nothing can be written through it
