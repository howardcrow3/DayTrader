"""python -m lab.remote [summary|ledger]

Reads the ledger the server wrote to S3, with the read-only key made by
aws-setup.sh (LAB_READER_KEY_ID, LAB_READER_SECRET, LAB_S3_BUCKET). This is
how Claude's weekly run sees past results; it cannot write anything.
"""
from __future__ import annotations

import os
import sys


def fetch(name: str) -> str:
    import boto3
    s3 = boto3.client("s3", aws_access_key_id=os.environ["LAB_READER_KEY_ID"],
                      aws_secret_access_key=os.environ["LAB_READER_SECRET"],
                      region_name=os.environ.get("LAB_S3_REGION", "us-east-2"))
    key = {"summary": "lab/ledger/summary.md", "ledger": "lab/ledger/ledger.json"}[name]
    return s3.get_object(Bucket=os.environ["LAB_S3_BUCKET"], Key=key)["Body"].read().decode()


if __name__ == "__main__":
    print(fetch(sys.argv[1] if len(sys.argv) > 1 else "summary"))
