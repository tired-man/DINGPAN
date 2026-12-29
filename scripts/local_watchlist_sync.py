#!/usr/bin/env python3
"""Optional lightweight local watchlist watcher script (pure Python stdlib + optional httpx/requests).

Monitors a local exported watchlist file or directory (e.g., Tonghuashun PC `.txt`/`.csv` export)
by SHA-256 content hash and pushes incremental ADD-ONLY updates to a local or remote DINGPAN API.
Strictly never scrapes accounts or deletes existing items in DINGPAN.

Usage:
    python scripts/local_watchlist_sync.py \
        --watch ~/Desktop/ths_watchlist.txt \
        --api http://localhost:8000 \
        --group "同花顺本地同步" \
        --interval 5

    # With optional password gate:
    DINGPAN_PASSWORD="your-password" python scripts/local_watchlist_sync.py --watch ./exports/
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SUPPORTED_EXTS = {".txt", ".csv", ".xlsx"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def login_for_token(api_base: str, password: str) -> str:
    url = f"{api_base.rstrip('/')}/api/auth/login"
    body = json.dumps({"password": password}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return str(data.get("token") or "")


def post_multipart_file(url: str, file_path: Path, token: str = "") -> dict:
    boundary = f"----DingpanSync{int(time.time() * 1000)}"
    raw = file_path.read_bytes()
    header = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{file_path.name}"\r\n'
        f"Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8")
    footer = f"\r\n--{boundary}--\r\n".encode("utf-8")
    body = header + raw + footer
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def post_json(url: str, payload: dict, token: str = "") -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def sync_file_once(api_base: str, file_path: Path, group_tag: str, token: str = "") -> None:
    parse_url = f"{api_base.rstrip('/')}/api/watchlist/import/parse"
    commit_url = f"{api_base.rstrip('/')}/api/watchlist/import/commit"

    diff = post_multipart_file(parse_url, file_path, token=token)
    to_add = diff.get("to_add") or []
    if not to_add:
        print(f"[SYNC] {file_path.name}: 无新增自选（已存在 {len(diff.get('already_exists') or [])} 只）")
        return

    commit_res = post_json(
        commit_url,
        {
            "items": [
                {"symbol": x["symbol"], "name": x.get("name"), "market": x.get("market")}
                for x in to_add
            ],
            "group_tag": group_tag,
            "mark_auction_core": False,
            "delete_missing": False,
        },
        token=token,
    )
    print(
        f"[SYNC] {file_path.name}: 增量新增 {commit_res.get('added_count', 0)} 只，"
        f"跳过已存在 {commit_res.get('skipped_existing_count', 0)} 只"
    )


def discover_targets(watch_path: Path) -> list[Path]:
    if watch_path.is_file():
        return [watch_path]
    if watch_path.is_dir():
        return sorted(p for p in watch_path.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS)
    return []


def main() -> int:
    parser = argparse.ArgumentParser(description="DINGPAN 本地自选文件变化监听增量同步脚本")
    parser.add_argument("--watch", required=True, help="监听的本地自选导出文件或目录路径 (.txt/.csv/.xlsx)")
    parser.add_argument("--api", default="http://127.0.0.1:8000", help="DINGPAN 后端 API 基地址")
    parser.add_argument("--group", default="同花顺自动同步", help="新增自选股写入的分组标签")
    parser.add_argument("--interval", type=float, default=5.0, help="轮询检测间隔（秒）")
    parser.add_argument("--once", action="store_true", help="仅同步一次后退出")
    args = parser.parse_args()

    watch_path = Path(args.watch).expanduser().resolve()
    token = os.environ.get("DINGPAN_ACCESS_TOKEN", "").strip()
    password = os.environ.get("DINGPAN_PASSWORD", "").strip()
    if not token and password:
        token = login_for_token(args.api, password)
        print("[AUTH] 已获取访问令牌")

    hashes: dict[Path, str] = {}
    print(f"[WATCH] 正在监听 {watch_path} -> {args.api}（仅新增模式，绝不删除现有自选）")

    while True:
        try:
            for target in discover_targets(watch_path):
                cur_hash = sha256_file(target)
                if hashes.get(target) != cur_hash:
                    sync_file_once(args.api, target, args.group, token=token)
                    hashes[target] = cur_hash
        except urllib.error.HTTPError as exc:
            print(f"[ERROR] HTTP {exc.code}: {exc.read().decode('utf-8', errors='ignore')}", file=sys.stderr)
        except Exception as exc:
            print(f"[ERROR] 同步异常: {exc}", file=sys.stderr)

        if args.once:
            break
        time.sleep(max(1.0, args.interval))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
