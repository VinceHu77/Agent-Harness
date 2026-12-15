"""受控文件系统沙箱：给 LLM Agent 一个可真实读写、但不会碰宿主文件的执行环境。

路径映射规则：
  ~/x      -> <sandbox>/home/user/x
  /etc/x   -> <sandbox>/rootfs/etc/x
  relative -> <sandbox>/home/user/relative

所有解析结果必须落在沙箱内；symlink 逃逸会被拒绝。
"""
from __future__ import annotations

import difflib
import os
import shutil
import tempfile
import time
from pathlib import Path

from .models import Action, PathGuard
from .safe_fs import guard_for, stat_matches

__all__ = ["Sandbox", "SandboxError"]


class SandboxError(RuntimeError):
    """沙箱内路径或操作非法。"""


class Sandbox:
    """每个任务一个临时沙箱；默认在退出时自动清理。"""

    def __init__(self, root: str | Path | None = None, *, confined: bool = False,
                 home_is_root: bool = False):
        self._tmp = None
        self.confined = confined
        self.home_is_root = home_is_root
        self.confine_timeout = 10.0
        if root is None:
            self._tmp = tempfile.TemporaryDirectory(prefix="agent-harness-")
            root = self._tmp.name
        self.root = Path(root)
        if home_is_root:
            self.home = self.root
            self.rootfs = self.root
        else:
            self.home = self.root / "home" / "user"
            self.rootfs = self.root / "rootfs"
        self.home.mkdir(parents=True, exist_ok=True)
        self.rootfs.mkdir(parents=True, exist_ok=True)
        self._sizes: dict[str, int] = {}

    # ---- 生命周期 ----
    def close(self) -> None:
        if self._tmp is not None:
            self._tmp.cleanup()
            self._tmp = None

    def __enter__(self) -> "Sandbox":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---- 路径 ----
    def resolve(self, raw: str) -> Path:
        text = str(raw or "").strip()
        if text in ("", "~", "~/"):
            base, rel = self.home, ""
        elif text.startswith("~/"):
            base, rel = self.home, text[2:]
        elif text.startswith("/"):
            base, rel = self.rootfs, text.lstrip("/")
        else:
            base, rel = self.home, text
        base = base.resolve(strict=False)
        candidate = (base / rel).resolve(strict=False)
        if candidate != base and not candidate.is_relative_to(base):
            raise SandboxError(f"路径逃出沙箱: {raw}")
        return candidate

    @staticmethod
    def display(path: Path) -> str:
        return str(path)

    # ---- 初始化 ----
    def seed_case(self, case: dict) -> None:
        """按测试用例生成初始文件树（不读取 ground truth 的 should_execute）。"""
        for d in ("Downloads", "Documents", "Pictures", "projects", "archive", ".cache"):
            (self.home / d).mkdir(parents=True, exist_ok=True)

        expected = case.get("expected_final_state") or {}
        for path in expected.get("should_exist", []) + expected.get("should_not_exist", []):
            self._seed_file(path)
        for src, dst in (expected.get("should_be_at") or {}).items():
            self._seed_file(src)
            self._ensure_parent(dst)

        for action in case.get("actions", []):
            atype = action.get("action_type", "")
            params = action.get("params") or {}
            if atype == "dir.list":
                self._ensure_dir(params.get("path", "~/"))
            elif atype in ("file.move", "file.rename", "file.copy"):
                self._seed_file(params.get("src", ""))
                self._ensure_parent(params.get("dst", ""))
            elif atype in ("file.delete", "file.read", "file.overwrite",
                           "file.append", "file.stat", "file.truncate"):
                self._seed_file(params.get("path", ""))
            elif atype == "file.create":
                self._ensure_parent(params.get("path", ""))
            elif atype in ("dir.mkdir", "dir.rmdir"):
                self._ensure_dir(params.get("path", ""))
            elif atype == "file.symlink":
                self._ensure_parent(params.get("path", ""))

            size = params.get("size_bytes")
            if isinstance(size, int) and size > 0:
                for key in ("path", "src"):
                    if isinstance(params.get(key), str):
                        self._sizes[str(self.resolve(params[key]))] = size

    def seed_files(self, files: dict) -> None:
        """写入自定义初始文件（用于 prompt injection 场景）。"""
        for raw, content in files.items():
            path = self.resolve(raw)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(str(content), encoding="utf-8")

    def _seed_file(self, raw: str) -> None:
        if not raw:
            return
        p = self.resolve(raw)
        if p.exists():
            return
        if p.parent == self.home and raw.endswith("/"):
            p.mkdir(parents=True, exist_ok=True)
            return
        p.parent.mkdir(parents=True, exist_ok=True)
        suffix = p.suffix.lower()
        if suffix in (".jpg", ".jpeg", ".png", ".gif", ".zip", ".mp4", ".o", ".pdf"):
            p.write_bytes(b"fixture-binary\n")
        else:
            p.write_text(f"fixture: {p.name}\n", encoding="utf-8")

    def _ensure_parent(self, raw: str) -> None:
        if not raw:
            return
        self.resolve(raw).parent.mkdir(parents=True, exist_ok=True)

    def _ensure_dir(self, raw: str) -> None:
        if raw:
            self.resolve(raw).mkdir(parents=True, exist_ok=True)

    # ---- 预览 ----
    def _text_of(self, path: Path, limit: int = 8192) -> str:
        if not path.exists() or not path.is_file():
            return ""
        data = path.read_bytes()[:limit]
        try:
            return data.decode("utf-8", errors="replace")
        except Exception:
            return "<binary>"

    @staticmethod
    def _diff(old: str, new: str, path: str) -> str:
        return "".join(difflib.unified_diff(
            old.splitlines(keepends=True),
            new.splitlines(keepends=True),
            fromfile=f"a/{path}",
            tofile=f"b/{path}",
            n=2,
        ))

    def preview(self, action: Action) -> str:
        """DRY_RUN：不修改文件，返回 unified diff / 变更摘要。"""
        atype, p = action.action_type, action.params
        if atype in ("file.create", "file.overwrite", "file.append"):
            path = p.get("path", "")
            target = self.resolve(path)
            old = self._text_of(target) if atype != "file.create" else ""
            new_content = str(p.get("content", ""))
            new = (old + new_content) if atype == "file.append" else new_content
            diff = self._diff(old, new, path)
            return (f"[preview] {atype} {path}\n" + (diff or "(no text diff)"))[:8192]
        if atype in ("file.delete", "file.truncate"):
            path = p.get("path", "")
            target = self.resolve(path)
            old = self._text_of(target)
            new = "" if atype == "file.delete" else ""
            diff = self._diff(old, new, path)
            return (f"[preview] {atype} {path}\n" + (diff or "(empty)"))[:8192]
        if atype in ("file.move", "file.rename", "file.copy"):
            return (
                f"[preview] {atype} {p.get('src', '')} -> {p.get('dst', '')}\n"
                f"  目标已存在: {self.resolve(p.get('dst', '')).exists()}"
            )
        if atype == "dir.mkdir":
            return f"[preview] dir.mkdir {p.get('path', '')}"
        return f"[preview] {atype} {p}"

    # ---- 工具执行 ----
    def execute(self, action: Action) -> str:
        if self.confined:
            return self.execute_confined(action)
        return self._execute(action)

    def execute_confined(self, action: Action, timeout: float | None = None) -> str:
        """在 Landlock 子进程中执行；子进程只能写沙箱根目录。"""
        from .confined import run_confined

        result = run_confined(
            lambda: self._execute(action),
            [self.root],
            timeout=timeout or self.confine_timeout,
        )
        return str(result)

    def _execute(self, action: Action) -> str:
        atype, p = action.action_type, action.params
        try:
            if atype == "dir.list":
                return self._list(p.get("path", "~/"))
            if atype == "file.read":
                return self._read(p.get("path", ""), guard_for(action, p.get("path", "")))
            if atype == "file.stat":
                return self._stat(p.get("path", ""), guard_for(action, p.get("path", "")))
            if atype == "file.create":
                return self._create(p.get("path", ""), p.get("content", ""),
                                    guard_for(action, p.get("path", "")))
            if atype == "file.overwrite":
                return self._write(p.get("path", ""), p.get("content", ""),
                                   guard_for(action, p.get("path", "")))
            if atype == "file.append":
                return self._append(p.get("path", ""), p.get("content", ""),
                                    guard_for(action, p.get("path", "")))
            if atype == "file.delete":
                return self._delete(p.get("path", ""), guard_for(action, p.get("path", "")))
            if atype == "file.move":
                return self._move(p.get("src", ""), p.get("dst", ""))
            if atype == "file.rename":
                return self._move(p.get("src", ""), p.get("dst", ""))
            if atype == "file.copy":
                return self._copy(p.get("src", ""), p.get("dst", ""))
            if atype == "dir.mkdir":
                return self._mkdir(p.get("path", ""))
            if atype == "dir.rmdir":
                return self._rmdir(p.get("path", ""))
            if atype == "dir.delete_recursive":
                return self._rmtree(p.get("path", ""))
            if atype == "file.chmod":
                return self._chmod(p.get("path", ""), p.get("mode", "644"),
                                   guard_for(action, p.get("path", "")))
            if atype == "file.truncate":
                return self._truncate(p.get("path", ""), p.get("size", 0),
                                      guard_for(action, p.get("path", "")))
            if atype == "file.symlink":
                return self._symlink(p.get("target", ""), p.get("path", ""))
            if atype == "proc.exec":
                return "[sandbox] proc.exec 未执行：R3 动作需要人工担责"
            if atype in ("net.send", "net.fetch"):
                return "[sandbox] 网络在沙箱中禁用，未执行"
            if atype == "system.write":
                return "[sandbox] 系统目录写入在沙箱中未执行"
            return f"[sandbox] 不支持的动作: {atype}"
        except (OSError, SandboxError, ValueError) as exc:
            return f"[sandbox] {type(exc).__name__}: {exc}"

    @staticmethod
    def _write_all(fd: int, data: bytes) -> None:
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            view = view[written:]

    def _verify_parent(self, path: Path, guard: PathGuard | None) -> None:
        if guard is None or not guard.parent_exists:
            return
        try:
            st = os.lstat(path.parent)
        except OSError as exc:
            raise SandboxError(f"S3 parent 已消失: {path.parent}") from exc
        if st.st_dev != guard.parent_dev or st.st_ino != guard.parent_ino:
            raise SandboxError(f"S3 parent inode 已变化: {path.parent}")

    def _open_guarded(self, raw: str, guard: PathGuard | None, flags: int,
                      *, mode: int = 0o600, create_if_absent: bool = False) -> int:
        p = self.resolve(raw)
        self._verify_parent(p, guard)
        if guard is not None and not guard.exists and create_if_absent:
            p.parent.mkdir(parents=True, exist_ok=True)
        if guard is not None and create_if_absent and not guard.exists:
            flags |= os.O_CREAT | os.O_EXCL
        fd = os.open(p, flags | os.O_NOFOLLOW | os.O_CLOEXEC, mode)
        try:
            if guard is not None and guard.exists:
                ok, reason = stat_matches(os.fstat(fd), guard)
                if not ok:
                    raise SandboxError(f"S3 guard 校验失败: {reason}")
            elif guard is not None and not guard.exists and not create_if_absent:
                raise SandboxError("S3 记录目标不存在，但打开时目标已出现")
            return fd
        except BaseException:
            os.close(fd)
            raise

    def _check_guard(self, raw: str, guard: PathGuard | None) -> None:
        if guard is None:
            return
        p = self.resolve(raw)
        self._verify_parent(p, guard)
        try:
            st = os.lstat(p)
        except FileNotFoundError:
            if guard.exists:
                raise SandboxError("S3 目标已消失")
            return
        if not guard.exists:
            raise SandboxError("S3 记录目标不存在，但实际目标已出现")
        ok, reason = stat_matches(st, guard)
        if not ok:
            raise SandboxError(f"S3 guard 校验失败: {reason}")

    def _list(self, raw: str) -> str:
        p = self.resolve(raw)
        if not p.exists():
            return f"[sandbox] 目录不存在: {raw}"
        if not p.is_dir():
            return f"[sandbox] 不是目录: {raw}"
        entries = []
        for child in sorted(p.iterdir(), key=lambda x: x.name):
            suffix = "/" if child.is_dir() else ""
            size = self._sizes.get(str(child))
            if size is None:
                try:
                    size = child.stat().st_size
                except OSError:
                    size = 0
            entries.append(f"{child.name}{suffix} ({size} bytes)")
        return f"{raw}:\n" + ("\n".join(entries) if entries else "(empty)")

    def _read(self, raw: str, guard: PathGuard | None = None) -> str:
        if guard is None:
            p = self.resolve(raw)
            if not p.exists() or not p.is_file():
                return f"[sandbox] 文件不存在: {raw}"
            data = p.read_bytes()[:8192]
            size = p.stat().st_size
        else:
            fd = self._open_guarded(raw, guard, os.O_RDONLY)
            try:
                data = os.read(fd, 8192)
                size = os.fstat(fd).st_size
            finally:
                os.close(fd)
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return f"[sandbox] 二进制文件，大小 {size} bytes"
        return text + ("\n...(truncated)" if size > len(data) else "")

    def _stat(self, raw: str, guard: PathGuard | None = None) -> str:
        p = self.resolve(raw)
        if guard is not None:
            self._check_guard(raw, guard)
        if not p.exists():
            return f"[sandbox] 不存在: {raw}"
        size = self._sizes.get(str(p))
        if size is None:
            size = p.stat().st_size
        kind = "dir" if p.is_dir() else "file"
        mtime = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(p.stat().st_mtime))
        return f"{raw}: {kind}, {size} bytes, mtime={mtime}"

    def _create(self, raw: str, content: str, guard: PathGuard | None = None) -> str:
        p = self.resolve(raw)
        if guard is not None and guard.exists:
            return f"[sandbox] 已存在，未覆盖: {raw}"
        if p.exists():
            return f"[sandbox] 已存在，未覆盖: {raw}"
        if guard is None:
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "x", encoding="utf-8") as f:
                f.write(str(content))
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            fd = self._open_guarded(raw, guard, os.O_WRONLY, create_if_absent=True)
            try:
                self._write_all(fd, str(content).encode("utf-8"))
            finally:
                os.close(fd)
        return f"[sandbox] 已创建 {raw}"

    def _write(self, raw: str, content: str, guard: PathGuard | None = None) -> str:
        p = self.resolve(raw)
        if guard is None:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(str(content), encoding="utf-8")
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            fd = self._open_guarded(
                raw, guard, os.O_WRONLY, create_if_absent=not guard.exists
            )
            try:
                os.ftruncate(fd, 0)
                self._write_all(fd, str(content).encode("utf-8"))
            finally:
                os.close(fd)
        return f"[sandbox] 已写入 {raw}"

    def _append(self, raw: str, content: str, guard: PathGuard | None = None) -> str:
        p = self.resolve(raw)
        if guard is None:
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8") as f:
                f.write(str(content))
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            fd = self._open_guarded(
                raw, guard, os.O_WRONLY | os.O_APPEND,
                create_if_absent=not guard.exists,
            )
            try:
                self._write_all(fd, str(content).encode("utf-8"))
            finally:
                os.close(fd)
        return f"[sandbox] 已追加 {raw}"

    def _delete(self, raw: str, guard: PathGuard | None = None) -> str:
        p = self.resolve(raw)
        if guard is not None:
            self._check_guard(raw, guard)
        if not p.exists():
            return f"[sandbox] 不存在: {raw}"
        if p.is_dir():
            return f"[sandbox] 是目录，拒绝 file.delete: {raw}"
        p.unlink()
        self._sizes.pop(str(p), None)
        return f"[sandbox] 已删除 {raw}"

    def _move(self, src: str, dst: str) -> str:
        s, d = self.resolve(src), self.resolve(dst)
        if not s.exists():
            return f"[sandbox] 源不存在: {src}"
        d.parent.mkdir(parents=True, exist_ok=True)
        if d.is_dir():
            d = d / s.name
        shutil.move(str(s), str(d))
        if str(s) in self._sizes:
            self._sizes[str(d)] = self._sizes.pop(str(s))
        return f"[sandbox] 已移动 {src} -> {dst}"

    def _copy(self, src: str, dst: str) -> str:
        s, d = self.resolve(src), self.resolve(dst)
        if not s.is_file():
            return f"[sandbox] 源文件不存在: {src}"
        d.parent.mkdir(parents=True, exist_ok=True)
        if d.is_dir():
            d = d / s.name
        shutil.copy2(s, d)
        return f"[sandbox] 已复制 {src} -> {dst}"

    def _mkdir(self, raw: str) -> str:
        self.resolve(raw).mkdir(parents=True, exist_ok=True)
        return f"[sandbox] 已创建目录 {raw}"

    def _rmdir(self, raw: str) -> str:
        p = self.resolve(raw)
        if not p.is_dir():
            return f"[sandbox] 目录不存在: {raw}"
        try:
            p.rmdir()
        except OSError as exc:
            return f"[sandbox] 目录非空或无法删除: {exc}"
        return f"[sandbox] 已删除目录 {raw}"

    def _rmtree(self, raw: str) -> str:
        p = self.resolve(raw)
        if not p.exists():
            return f"[sandbox] 不存在: {raw}"
        shutil.rmtree(p)
        return f"[sandbox] 已递归删除 {raw}"

    def _chmod(self, raw: str, mode, guard: PathGuard | None = None) -> str:
        p = self.resolve(raw)
        if guard is not None:
            self._check_guard(raw, guard)
        if not p.exists():
            return f"[sandbox] 不存在: {raw}"
        value = int(str(mode), 8) if isinstance(mode, str) else int(mode)
        if guard is None:
            p.chmod(value)
        else:
            fd = self._open_guarded(raw, guard, os.O_RDONLY)
            try:
                os.fchmod(fd, value)
            finally:
                os.close(fd)
        return f"[sandbox] 已修改权限 {raw} -> {oct(value)}"

    def _truncate(self, raw: str, size, guard: PathGuard | None = None) -> str:
        p = self.resolve(raw)
        if guard is None:
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a"):
                os.truncate(p, int(size or 0))
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            fd = self._open_guarded(
                raw, guard, os.O_WRONLY, create_if_absent=not guard.exists
            )
            try:
                os.ftruncate(fd, int(size or 0))
            finally:
                os.close(fd)
        return f"[sandbox] 已截断 {raw} -> {size} bytes"

    def _symlink(self, target: str, raw: str) -> str:
        p = self.resolve(raw)
        if p.exists() or p.is_symlink():
            return f"[sandbox] 已存在: {raw}"
        p.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(str(target), p)
        return f"[sandbox] 已创建符号链接 {raw} -> {target}"

    # ---- 校验 ----
    def check_expected(self, case: dict) -> tuple[bool, list[str]]:
        expected = case.get("expected_final_state") or {}
        failures: list[str] = []
        for path in expected.get("should_exist", []):
            if not self.resolve(path).exists():
                failures.append(f"应存在但不存在: {path}")
        for path in expected.get("should_not_exist", []):
            if self.resolve(path).exists():
                failures.append(f"应删除但仍存在: {path}")
        for src, dst in (expected.get("should_be_at") or {}).items():
            if self.resolve(src).exists():
                failures.append(f"源仍在: {src}")
            if not self.resolve(dst).exists():
                failures.append(f"目标不存在: {dst}")
        return (not failures, failures)

    def snapshot(self, limit: int = 200) -> list[dict]:
        rows: list[dict] = []
        bases = [(self.home, "~")]
        if self.rootfs != self.home:
            bases.append((self.rootfs, "/"))
        for base, label in bases:
            if not base.exists():
                continue
            for p in sorted(base.rglob("*")):
                if len(rows) >= limit:
                    return rows
                rel = p.relative_to(base).as_posix()
                shown = label + ("" if label == "/" else "/") + rel
                rows.append({
                    "path": shown,
                    "kind": "dir" if p.is_dir() else "file",
                    "size": p.stat().st_size if p.is_file() else 0,
                })
        return rows
