"""Parquet and JSON storage: a local folder mirrored to S3.

Keys are relative paths such as "bars/alpaca/2016.parquet". Writes go to the
local folder and, when a bucket is configured, to s3://bucket/prefix/key.
Reads use the local copy and fall back to S3, so a rebuilt server re-downloads
nothing from the data vendors.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pandas as pd


class Store:
    def __init__(self, root: Path, bucket: str | None = None, prefix: str = "lab", client=None,
                 keep_local: bool = True):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.bucket = bucket
        # With a bucket and keep_local off, nothing is kept on disk: small servers.
        self.keep_local = keep_local or not bucket
        self.prefix = prefix.strip("/")
        self._s3 = client
        if bucket and client is None:
            import boto3  # only needed with a bucket
            self._s3 = boto3.client("s3")

    # -- paths -------------------------------------------------------------
    def _local(self, key: str) -> Path:
        p = self.root / key
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def _s3key(self, key: str) -> str:
        return f"{self.prefix}/{key}" if self.prefix else key

    # -- bytes -------------------------------------------------------------
    def put_bytes(self, key: str, data: bytes) -> None:
        if self.keep_local:
            self._local(key).write_bytes(data)
        if self.bucket:
            self._s3.put_object(Bucket=self.bucket, Key=self._s3key(key), Body=data)

    def get_bytes(self, key: str) -> bytes | None:
        p = self.root / key
        if p.exists():
            return p.read_bytes()
        if self.bucket:
            try:
                obj = self._s3.get_object(Bucket=self.bucket, Key=self._s3key(key))
            except self._s3.exceptions.NoSuchKey:
                return None
            data = obj["Body"].read()
            if self.keep_local:
                self._local(key).write_bytes(data)
            return data
        return None

    def exists(self, key: str) -> bool:
        if (self.root / key).exists():
            return True
        if not self.bucket:
            return False
        try:
            self._s3.head_object(Bucket=self.bucket, Key=self._s3key(key))
            return True
        except Exception as e:  # botocore ClientError 404, or the test double's NoSuchKey
            code = str(getattr(e, "response", {}).get("Error", {}).get("Code", ""))
            if code in ("404", "NoSuchKey", "NotFound") or isinstance(e, self._s3.exceptions.NoSuchKey):
                return False
            raise

    def keys(self, prefix: str) -> list[str]:
        found = {str(p.relative_to(self.root)) for p in (self.root / prefix).rglob("*") if p.is_file()} \
            if (self.root / prefix).exists() else set()
        if self.bucket:
            token = None
            while True:
                kw = {"Bucket": self.bucket, "Prefix": self._s3key(prefix)}
                if token:
                    kw["ContinuationToken"] = token
                resp = self._s3.list_objects_v2(**kw)
                for o in resp.get("Contents", []):
                    k = o["Key"]
                    found.add(k[len(self.prefix) + 1:] if self.prefix else k)
                if not resp.get("IsTruncated"):
                    break
                token = resp.get("NextContinuationToken")
        return sorted(found)

    # -- typed helpers -----------------------------------------------------
    def put_frame(self, key: str, df: pd.DataFrame) -> None:
        buf = io.BytesIO()
        df.to_parquet(buf, index=False)
        self.put_bytes(key, buf.getvalue())

    def get_frame(self, key: str, columns: list[str] | None = None) -> pd.DataFrame | None:
        data = self.get_bytes(key)
        return None if data is None else pd.read_parquet(io.BytesIO(data), columns=columns)

    def put_json(self, key: str, obj) -> None:
        self.put_bytes(key, json.dumps(obj, indent=1, default=str).encode())

    def get_json(self, key: str):
        data = self.get_bytes(key)
        return None if data is None else json.loads(data)


def from_settings(s) -> Store:
    return Store(s.data_dir, s.bucket, s.prefix, keep_local=s.keep_local)
