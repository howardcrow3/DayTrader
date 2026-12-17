"""Settings for the lake: lake/lake.toml plus environment variables (shared .env with the lab)."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from lab.settings import load_env
from lab.store import Store

LAKE_DIR = Path(__file__).resolve().parent
ROOT = LAKE_DIR.parent
LICENCES = ("open", "attribution", "personal", "display")


@dataclass
class Settings:
    data_dir: Path
    bucket: str | None
    prefix: str
    keep_local: bool
    dashboard_db: Path
    alpaca_key: str | None = None
    alpaca_secret: str | None = None
    sec_user_agent: str | None = None
    raw: dict = field(default_factory=dict)


def _path(p: str | Path) -> Path:
    p = Path(p)
    return p if p.is_absolute() else ROOT / p


def load(config: Path | None = None) -> Settings:
    load_env()
    with open(config or LAKE_DIR / "lake.toml", "rb") as f:
        raw = tomllib.load(f)
    st = raw.get("store", {})
    return Settings(
        data_dir=_path(os.environ.get("LAKE_DATA_DIR", st.get("data_dir", "data/lake"))),
        bucket=os.environ.get("LAB_S3_BUCKET") or st.get("bucket") or None,
        prefix=os.environ.get("LAKE_S3_PREFIX", st.get("prefix", "lake")),
        keep_local=os.environ.get("LAB_KEEP_LOCAL", "1").lower() not in ("0", "false", "no"),
        dashboard_db=_path(os.environ.get("DASHBOARD_DB", raw.get("news", {}).get("dashboard_db", "data/dashboard.db"))),
        alpaca_key=os.environ.get("ALPACA_KEY_ID"),
        alpaca_secret=os.environ.get("ALPACA_SECRET_KEY"),
        sec_user_agent=os.environ.get("SEC_USER_AGENT"),
        raw=raw,
    )


def store(s: Settings) -> Store:
    return Store(s.data_dir, s.bucket, s.prefix, keep_local=s.keep_local)


def lab_store() -> Store:
    """The lab's store (same bucket, `lab/` prefix): the delisted-name fill bars live there."""
    from lab import settings as lab_settings
    from lab.store import from_settings
    return from_settings(lab_settings.load())
