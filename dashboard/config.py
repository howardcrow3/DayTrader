"""Loads config.toml and .env."""
from __future__ import annotations

import os
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env(path: Path | None = None) -> None:
    """Minimal .env loader: KEY=VALUE lines; existing environment wins."""
    path = path or ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        if value:
            os.environ.setdefault(key.strip(), value)


def load_config(path: Path | None = None) -> dict:
    path = path or Path(os.environ.get("DASHBOARD_CONFIG", ROOT / "config.toml"))
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    cfg.setdefault("server", {})
    cfg.setdefault("refresh", {})
    cfg.setdefault("quotes", {})
    cfg.setdefault("markets", [])
    cfg.setdefault("macro", [])
    cfg.setdefault("news", {})
    cfg.setdefault("calendar", {})
    return cfg


def database_path(cfg: dict) -> Path:
    p = Path(os.environ.get("DASHBOARD_DB", cfg["server"].get("database", "data/dashboard.db")))
    if not p.is_absolute():
        p = ROOT / p
    p.parent.mkdir(parents=True, exist_ok=True)
    return p
