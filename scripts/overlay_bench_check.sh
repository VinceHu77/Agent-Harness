#!/usr/bin/env bash
# 特权容器内测 OverlayFS stage/commit 开销。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

if ! command -v docker >/dev/null 2>&1; then
  echo "docker 不可用，跳过" >&2
  exit 0
fi

docker run --rm --privileged -e HOME=/home/user -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$ROOT":/app -w /app python:3.12-alpine sh -lc '
set -e
mkdir -p /mnt/ovl
mount -t tmpfs tmpfs /mnt/ovl
mkdir -p /mnt/ovl/base/home/user
for i in $(seq 1 20); do echo "old-$i" > "/mnt/ovl/base/home/user/f$i.txt"; done
python3 - <<"PY"
import statistics
import time
from harness.models import Action
from harness.shadow_store import OverlayFSShadowStore

s = OverlayFSShadowStore(
    "/mnt/ovl/base", "/mnt/ovl/stage", "/mnt/ovl/work", "/mnt/ovl/merged"
)
stage_ms, commit_ms = [], []
for i in range(10):
    t0 = time.perf_counter()
    s.stage(Action(i + 1, "file.overwrite", {
        "path": f"~/f{(i % 20) + 1}.txt", "content": f"new-{i}"
    }))
    t1 = time.perf_counter()
    s.commit()
    t2 = time.perf_counter()
    stage_ms.append((t1 - t0) * 1000)
    commit_ms.append((t2 - t1) * 1000)
s.close()
print("stage_median_ms", round(statistics.median(stage_ms), 3))
print("commit_median_ms", round(statistics.median(commit_ms), 3))
print("commit_max_ms", round(max(commit_ms), 3))
PY
umount /mnt/ovl
'
