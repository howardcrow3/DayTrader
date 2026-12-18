"""python -m lab.remote [summary|ledger]

Reads the ledger the server wrote. This is how Claude's weekly run sees past
results; it cannot write anything. Two ways, tried in order:
  - LAB_LEDGER_URL (e.g. https://blackumber.com/api/lab): the dashboard's
    read-only copy, no keys needed;
  - S3 with the read-only key made by aws-setup.sh (LAB_READER_KEY_ID,
    LAB_READER_SECRET, LAB_S3_BUCKET).
"""
from __future__ import annotations

import json
import os
import sys

DEFAULT_URL = "https://blackumber.com/api/lab"


def fetch(name: str) -> str:
    url = os.environ.get("LAB_LEDGER_URL", DEFAULT_URL)
    if url and not os.environ.get("LAB_READER_KEY_ID"):
        import httpx
        # In Claude's cloud environment the network adds the X-Lab-Token header for blackumber.com
        # (a network secret); LAB_API_TOKEN is only for running this elsewhere.
        tok = os.environ.get("LAB_API_TOKEN")
        r = httpx.get(url, timeout=30, headers={"X-Lab-Token": tok} if tok else None)
        r.raise_for_status()
        data = r.json()
        return data["summary"] if name == "summary" else json.dumps(data["entries"], indent=1)
    import boto3
    s3 = boto3.client("s3", aws_access_key_id=os.environ["LAB_READER_KEY_ID"],
                      aws_secret_access_key=os.environ["LAB_READER_SECRET"],
                      region_name=os.environ.get("LAB_S3_REGION", "us-east-2"))
    key = {"summary": "lab/ledger/summary.md", "ledger": "lab/ledger/ledger.json"}[name]
    return s3.get_object(Bucket=os.environ["LAB_S3_BUCKET"], Key=key)["Body"].read().decode()


if __name__ == "__main__":
    print(fetch(sys.argv[1] if len(sys.argv) > 1 else "summary"))
