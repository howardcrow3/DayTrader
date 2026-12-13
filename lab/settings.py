"""Settings for the lab: lab/lab.toml plus environment variables (from .env)."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

LAB_DIR = Path(__file__).resolve().parent
ROOT = LAB_DIR.parent


def load_env(path: Path | None = None) -> None:
    """KEY=VALUE lines from .env; the real environment wins."""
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


@dataclass
class Settings:
    data_dir: Path
    bucket: str | None
    prefix: str
    history_start: str
    alpaca_key: str | None
    alpaca_secret: str | None
    sec_user_agent: str | None
    keep_local: bool = True
    raw: dict = field(default_factory=dict)


def load(config: Path | None = None) -> Settings:
    load_env()
    with open(config or LAB_DIR / "lab.toml", "rb") as f:
        raw = tomllib.load(f)
    data_dir = Path(os.environ.get("LAB_DATA_DIR", raw["store"].get("data_dir", "data/lab")))
    if not data_dir.is_absolute():
        data_dir = ROOT / data_dir
    return Settings(
        data_dir=data_dir,
        bucket=os.environ.get("LAB_S3_BUCKET") or raw["store"].get("bucket") or None,
        prefix=os.environ.get("LAB_S3_PREFIX", raw["store"].get("prefix", "lab")),
        history_start=raw["data"].get("history_start", "2016-01-01"),
        alpaca_key=os.environ.get("ALPACA_KEY_ID"),
        alpaca_secret=os.environ.get("ALPACA_SECRET_KEY"),
        sec_user_agent=os.environ.get("SEC_USER_AGENT"),
        keep_local=os.environ.get("LAB_KEEP_LOCAL", str(raw["store"].get("keep_local", True))).lower()
        not in ("0", "false", "no"),
        raw=raw,
    )
