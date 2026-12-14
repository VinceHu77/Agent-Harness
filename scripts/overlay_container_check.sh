#!/usr/bin/env bash
# 在特权容器里验证 OverlayFSShadowStore（宿主无 CAP_SYS_ADMIN 时的替代验证）。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

if ! command -v docker >/dev/null 2>&1; then
  echo "docker 不可用，跳过" >&2
  exit 0
fi

docker run --rm --privileged -e PYTHONDONTWRITEBYTECODE=1 -v "$ROOT":/app -w /app python:3.12-alpine sh -lc '
set -e
mkdir -p /mnt/ovl
mount -t tmpfs tmpfs /mnt/ovl
mkdir -p /mnt/ovl/base/home/user
echo old > /mnt/ovl/base/home/user/a.txt
echo bee > /mnt/ovl/base/home/user/b.txt
python3 - <<"PY"
from harness.models import Action
from harness.shadow_store import OverlayFSShadowStore

s = OverlayFSShadowStore(
    "/mnt/ovl/base", "/mnt/ovl/stage", "/mnt/ovl/work", "/mnt/ovl/merged"
)
assert s._mounted

# 1) stage 删除 + stage 覆盖，逐动作 review：批准删除，拒绝覆盖
s.stage(Action(1, "file.delete", {"path": "~/a.txt"}))
s.stage(Action(2, "file.overwrite", {"path": "~/b.txt", "content": "new"}))
counts = s.review({1: True, 2: False})
assert counts == {"approved": 1, "rejected": 1}, counts
assert not (s.merged_dir / "home" / "user" / "a.txt").exists()
assert (s.merged_dir / "home" / "user" / "b.txt").read_text().strip() == "bee"
assert (s.base_dir / "home" / "user" / "a.txt").exists()

# 2) commit：base 接受批准的删除，拒绝的覆盖不生效
s.commit()
assert not (s.base_dir / "home" / "user" / "a.txt").exists()
assert (s.base_dir / "home" / "user" / "b.txt").read_text().strip() == "bee"

# 3) rollback：暂存覆盖后回滚，base/merged 都是旧内容
s.stage(Action(3, "file.overwrite", {"path": "~/b.txt", "content": "again"}))
s.rollback()
assert (s.base_dir / "home" / "user" / "b.txt").read_text().strip() == "bee"
assert (s.merged_dir / "home" / "user" / "b.txt").read_text().strip() == "bee"
s.close()
print("OVERLAY_OK")
PY
umount /mnt/ovl
'
