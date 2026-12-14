#!/usr/bin/env bash
# 容器内验证：删除本地 journal 后，由 Ledger 的 SHADOW_* 事件恢复 overlay。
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
from harness.ledger import Ledger
from harness.models import Action
from harness.shadow_store import OverlayFSShadowStore

args = ("/mnt/ovl/base", "/mnt/ovl/stage", "/mnt/ovl/work", "/mnt/ovl/merged")
ledger_path = "/mnt/ovl/ledger.jsonl"
ledger = Ledger(ledger_path)
s = OverlayFSShadowStore(*args, ledger=ledger)
s.stage(Action(1, "file.overwrite", {"path": "~/a.txt", "content": "new"}))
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
ledger.close()

# 删除本地 journal，模拟只剩 Ledger 的崩溃恢复
os.unlink("/mnt/ovl/base.journal.jsonl")
ledger2 = Ledger(ledger_path)
s2 = OverlayFSShadowStore(*args, ledger=ledger2)
assert (s2.base_dir / "home" / "user" / "a.txt").read_text().strip() == "old"
assert (s2.merged_dir / "home" / "user" / "a.txt").read_text().strip() == "old"
s2.close()
ledger2.close()
print("OVERLAY_LEDGER_RECOVERY_OK")
PY
umount /mnt/ovl
'
