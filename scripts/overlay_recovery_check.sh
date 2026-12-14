#!/usr/bin/env bash
# 特权容器内验证 OverlayFSShadowStore 的崩溃恢复。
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
echo old > /mnt/ovl/base/home/user/a.txt
python3 - <<"PY"
import os
from unittest.mock import patch
from harness.models import Action
from harness.shadow_store import OverlayFSShadowStore

args = ("/mnt/ovl/base", "/mnt/ovl/stage", "/mnt/ovl/work", "/mnt/ovl/merged")

# 1) stage 后崩溃：base 不变，merged 恢复
s = OverlayFSShadowStore(*args)
s.stage(Action(1, "file.delete", {"path": "~/a.txt"}))
assert not (s.merged_dir / "home" / "user" / "a.txt").exists()
s.close()
s = OverlayFSShadowStore(*args)
assert (s.base_dir / "home" / "user" / "a.txt").exists()
assert (s.merged_dir / "home" / "user" / "a.txt").exists()
s.close()

# 2) commit 中途崩溃：从 .bak 恢复旧 base
s = OverlayFSShadowStore(*args)
s.stage(Action(2, "file.overwrite", {"path": "~/a.txt", "content": "new"}))
real_replace = os.replace

def fail_swap(src, dst):
    if str(dst) == str(s.base_dir) or str(dst).endswith(".old"):
        raise OSError("simulated crash")
    return real_replace(src, dst)

try:
    with patch("harness.shadow_store.os.replace", side_effect=fail_swap):
        s.commit()
except OSError:
    pass
s.close()

s = OverlayFSShadowStore(*args)
assert (s.base_dir / "home" / "user" / "a.txt").read_text().strip() == "old"
assert (s.merged_dir / "home" / "user" / "a.txt").read_text().strip() == "old"
assert not os.path.exists("/mnt/ovl/base.journal.jsonl")
s.close()
print("OVERLAY_RECOVERY_OK")
PY
umount /mnt/ovl
'
