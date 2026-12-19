#!/usr/bin/env python3
"""RustFS / S3 兼容对象存储验收脚本（Phase 1）

用法：
  uv run --with boto3 --python 3.12 python infra/scripts/verify-object-store.py put
  uv run --with boto3 --python 3.12 python infra/scripts/verify-object-store.py check
  uv run --with boto3 --python 3.12 python infra/scripts/verify-object-store.py anon

约束：
- 只读取本地 .env，绝不打印密钥。
- 只使用脱敏测试内容，不含任何真实客户或个人信息。
"""

import hashlib
import json
import os
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = ROOT / ".env"
MANIFEST = Path(tempfile.gettempdir()) / "hrfde-objstore-smoke.json"
KEY = "smoke/objstore-test.txt"


def load_env():
    cfg = {}
    for raw in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        cfg[k.strip()] = v.strip()
    return cfg


def client(cfg):
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=cfg["S3_ENDPOINT"],
        aws_access_key_id=cfg["S3_ACCESS_KEY"],
        aws_secret_access_key=cfg["S3_SECRET_KEY"],
        region_name=cfg.get("S3_REGION", "us-east-1"),
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def action_put(cfg):
    s3 = client(cfg)
    bucket = cfg["S3_BUCKET"]
    created = False
    try:
        s3.head_bucket(Bucket=bucket)
    except Exception:
        s3.create_bucket(Bucket=bucket)
        created = True

    ts = datetime.now(timezone.utc).isoformat()
    body = (
        "HR-FDE object store smoke test\n"
        "内容仅用于连通性验证，不含任何真实客户或个人信息。\n"
        f"timestamp={ts}\n"
    ).encode("utf-8")

    s3.put_object(
        Bucket=bucket,
        Key=KEY,
        Body=body,
        ContentType="text/plain; charset=utf-8",
        Metadata={"purpose": "smoke-test"},
    )
    head = s3.head_object(Bucket=bucket, Key=KEY)
    got = s3.get_object(Bucket=bucket, Key=KEY)["Body"].read()
    digest = sha256(body)
    ok = digest == sha256(got)

    listing = s3.list_objects_v2(Bucket=bucket, Prefix="smoke/")

    MANIFEST.write_text(
        json.dumps(
            {"bucket": bucket, "key": KEY, "sha256": digest, "size": len(body)},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    print(
        json.dumps(
            {
                "action": "put",
                "bucket": bucket,
                "bucket_created": created,
                "key": KEY,
                "bytes": len(body),
                "sha256": digest,
                "head_content_length": head["ContentLength"],
                "roundtrip_sha256_match": ok,
                "objects_in_prefix": len(listing.get("Contents", [])),
            },
            ensure_ascii=False,
        )
    )
    return 0 if ok else 1


def action_check(cfg):
    s3 = client(cfg)
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    got = s3.get_object(Bucket=manifest["bucket"], Key=manifest["key"])["Body"].read()
    digest = sha256(got)
    print(
        json.dumps(
            {
                "action": "check",
                "key": manifest["key"],
                "bytes": len(got),
                "expected_sha256": manifest["sha256"],
                "actual_sha256": digest,
                "match": digest == manifest["sha256"],
            },
            ensure_ascii=False,
        )
    )
    return 0 if digest == manifest["sha256"] else 1


def action_anon(cfg):
    bucket = cfg["S3_BUCKET"]
    base = cfg["S3_ENDPOINT"].rstrip("/")
    results = {}

    # 1) 匿名 GET 对象
    try:
        with urllib.request.urlopen(f"{base}/{bucket}/{KEY}", timeout=10) as r:
            results["anon_get_object"] = r.status
    except urllib.error.HTTPError as e:
        results["anon_get_object"] = e.code
    except Exception as e:  # noqa: BLE001
        results["anon_get_object"] = f"ERR {type(e).__name__}"

    # 2) 匿名 PUT 对象
    req = urllib.request.Request(
        f"{base}/{bucket}/smoke/anon-should-fail.txt", data=b"x", method="PUT"
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            results["anon_put_object"] = r.status
    except urllib.error.HTTPError as e:
        results["anon_put_object"] = e.code
    except Exception as e:  # noqa: BLE001
        results["anon_put_object"] = f"ERR {type(e).__name__}"

    # 3) 匿名 LIST 桶
    try:
        with urllib.request.urlopen(f"{base}/{bucket}?list-type=2", timeout=10) as r:
            results["anon_list_bucket"] = r.status
    except urllib.error.HTTPError as e:
        results["anon_list_bucket"] = e.code
    except Exception as e:  # noqa: BLE001
        results["anon_list_bucket"] = f"ERR {type(e).__name__}"

    results["action"] = "anon"
    results["all_denied"] = all(
        results[k] in (401, 403) for k in ("anon_get_object", "anon_put_object", "anon_list_bucket")
    )
    print(json.dumps(results, ensure_ascii=False))
    return 0 if results["all_denied"] else 1


def main():
    action = sys.argv[1] if len(sys.argv) > 1 else "put"
    cfg = load_env()
    if action == "put":
        return action_put(cfg)
    if action == "check":
        return action_check(cfg)
    if action == "anon":
        return action_anon(cfg)
    print(f"unknown action: {action}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
