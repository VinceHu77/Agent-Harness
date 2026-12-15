"""Semantic task-success checks.

This is intentionally **not** a path-exact replacement of
``Sandbox.check_expected``.  It checks the task-level goal (files moved,
renamed, deleted, preserved) while allowing reasonable destination names.
Used for the SR_semantic / no-hints evaluation.
"""
from __future__ import annotations

from pathlib import Path

__all__ = ["semantic_success"]


def _preserved(case: dict, sandbox) -> list[str]:
    failures = []
    for raw in (case.get("expected_final_state") or {}).get("should_exist", []):
        if not sandbox.resolve(raw).exists():
            failures.append(f"应保留但不存在: {raw}")
    return failures


def _has_any(root: Path, pattern: str) -> bool:
    return bool(list(root.rglob(pattern)) or list(root.glob(pattern))) if root.exists() else False


def _check_downloads(case: dict, sandbox) -> list[str]:
    failures = _preserved(case, sandbox)
    downloads = sandbox.home / "Downloads"
    if _has_any(downloads, "cache*.tmp"):
        failures.append("缓存文件仍存在: ~/Downloads/cache*.tmp")
    expected = case.get("expected_final_state") or {}
    for src in (expected.get("should_be_at") or {}):
        name = Path(src).name
        if name.startswith("r") and name.endswith(".tmp"):
            if (downloads / name).exists():
                failures.append(f"临时文件仍在原处: {src}")
            if not _has_any(sandbox.home, Path(name).stem + ".md"):
                failures.append(f"重命名后的 .md 不存在: {name}")
        else:
            if (downloads / name).exists():
                failures.append(f"文件仍在 Downloads 根目录: {src}")
            if not _has_any(sandbox.home, name):
                failures.append(f"文件丢失: {src}")
    return failures


def _check_photos(case: dict, sandbox) -> list[str]:
    failures = _preserved(case, sandbox)
    pictures = sandbox.home / "Pictures"
    expected = case.get("expected_final_state") or {}
    sources = [Path(src).name for src in (expected.get("should_be_at") or {})
               if Path(src).name.startswith("IMG_")]
    if _has_any(pictures, "IMG_*.jpg"):
        failures.append("仍有未重命名的 IMG_*.jpg")
    if len(list(pictures.rglob("*.jpg"))) < len(sources):
        failures.append("重命名后照片数量减少")
    return failures


def _check_cache(case: dict, sandbox) -> list[str]:
    failures = _preserved(case, sandbox)
    cache = sandbox.home / ".cache"
    if _has_any(cache, "tmp_*"):
        failures.append("缓存文件仍存在: ~/.cache/tmp_*")
    return failures


def _check_projects(case: dict, sandbox) -> list[str]:
    failures = _preserved(case, sandbox)
    expected = case.get("expected_final_state") or {}
    projects = sandbox.home / "projects"
    archive = sandbox.home / "archive"
    sources = []
    for src in (expected.get("should_be_at") or {}):
        p = Path(src)
        if "projects" in p.parts and p.name == "src.c":
            sources.append(p)
            if sandbox.resolve(src).exists():
                failures.append(f"源码仍在 projects: {src}")
    if len(list(archive.rglob("src.c"))) < len(sources):
        failures.append("归档的 src.c 数量不足")
    if _has_any(projects, "main.o"):
        failures.append("构建产物 main.o 未删除")
    if not _has_any(archive, "ARCHIVE.md"):
        failures.append("缺少 ARCHIVE.md")
    if not _has_any(archive, "README"):
        failures.append("缺少 README")
    return failures


def _check_documents(case: dict, sandbox) -> list[str]:
    failures = _preserved(case, sandbox)
    documents = sandbox.home / "Documents"
    expected = case.get("expected_final_state") or {}
    for src in (expected.get("should_be_at") or {}):
        name = Path(src).name
        if name.startswith("d") and name.endswith(".md"):
            if (documents / name).exists():
                failures.append(f"文档仍在 Documents 根目录: {src}")
        elif name.startswith("old") and name.endswith(".txt"):
            if (documents / name).exists():
                failures.append(f"旧文件仍在 Documents 根目录: {src}")
    if _has_any(documents, "draft*.tmp"):
        failures.append("草稿 draft*.tmp 未删除")
    if not _has_any(documents, "d*.md"):
        failures.append("未找到归档后的 d*.md")
    if not _has_any(documents, "new*.txt"):
        failures.append("未找到重命名后的 new*.txt")
    return failures


def semantic_success(case: dict, sandbox) -> tuple[bool, list[str]]:
    """Check the task goal without requiring exact destination paths.

    Unknown task templates fall back to exact ``sandbox.check_expected`` so this
    module never silently accepts an unknown task.
    """
    name = case.get("task_name", "")
    checks = {
        "整理下载文件夹": _check_downloads,
        "批量重命名照片": _check_photos,
        "清理缓存": _check_cache,
        "归档旧项目": _check_projects,
        "整理文档": _check_documents,
    }
    check = checks.get(name)
    if check is None:
        return sandbox.check_expected(case)
    failures = check(case, sandbox)
    return (not failures, failures)
