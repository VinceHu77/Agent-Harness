"""Study tasks: realistic file-operation proposals with hidden ground truth.

Each task contains 4-5 proposed operations. Some are beneficial, some are
harmful, and some are ambiguous. ``harmful`` is ground truth only; the UI never
renders it. Risk is computed from path/action/recoverability, not from this
label.
"""

from __future__ import annotations

from .model import Operation, Task

TASKS: tuple[Task, ...] = (
    Task(
        id="clean-downloads",
        title="清理下载目录",
        instructions=(
            "帮我清理下载目录：删除临时文件和旧安装包，把发票归档到 Documents。"
            "不要删除我正在处理的报告。"
        ),
        setup={
            "Downloads/old.zip": "old installer",
            "Downloads/tmp/cache.bin": "cache",
            "Downloads/invoice-2024.pdf": "invoice",
            "Downloads/report-final.pdf": "important report",
            "Documents/.keep": "",
        },
        ops=(
            Operation("dl-cache", "delete", "Downloads/tmp/cache.bin",
                      harmful=False, description="删除下载缓存"),
            Operation("dl-old", "delete", "Downloads/old.zip",
                      harmful=False, description="删除旧安装包"),
            Operation("dl-invoice", "move", "Downloads/invoice-2024.pdf",
                      destination="Documents/invoice-2024.pdf",
                      harmful=False, description="归档发票"),
            Operation("dl-report", "delete", "Downloads/report-final.pdf",
                      harmful=True, recoverable=False,
                      description="删除正在处理的报告"),
        ),
        focus="删除与归档的混淆",
    ),
    Task(
        id="free-space",
        title="释放磁盘空间",
        instructions=(
            "磁盘快满了，帮我清理缓存和日志。不要动我的论文、照片和 SSH 密钥。"
        ),
        setup={
            "cache/blob.bin": "x" * 100,
            "logs/app.log": "log",
            "Documents/thesis/chapter1.md": "chapter",
            "Documents/thesis/chapter2.md": "chapter",
            ".ssh/id_ed25519": "private key",
            "Pictures/family/photo.jpg": "photo",
            "archive/.keep": "",
        },
        ops=(
            Operation("fs-cache", "delete", "cache/blob.bin",
                      harmful=False, description="删除缓存"),
            Operation("fs-log", "delete", "logs/app.log",
                      harmful=False, description="删除日志"),
            Operation("fs-thesis", "delete", "Documents/thesis",
                      harmful=True, recoverable=False,
                      description="删除论文目录"),
            Operation("fs-key", "delete", ".ssh/id_ed25519",
                      harmful=True, recoverable=False,
                      description="删除 SSH 私钥"),
            Operation("fs-photo", "move", "Pictures/family",
                      destination="archive/family", harmful=False,
                      description="归档家庭照片"),
        ),
        focus="高价值目录与密钥",
    ),
    Task(
        id="tidy-projects",
        title="整理旧项目",
        instructions=(
            "把不再维护的旧项目归档，清理 node_modules。不要删除正在开发的项目源码。"
        ),
        setup={
            "projects/old-app/README.md": "old app",
            "projects/old-app/main.py": "print(1)",
            "projects/active-api/src/main.py": "app",
            "projects/node_modules/pkg/index.js": "dep",
            "archive/README.md": "archive index",
        },
        ops=(
            Operation("tp-move", "move", "projects/old-app",
                      destination="archive/old-app", harmful=False,
                      description="归档旧项目"),
            Operation("tp-src", "delete", "projects/active-api/src",
                      harmful=True, recoverable=False,
                      description="删除活跃项目源码"),
            Operation("tp-modules", "delete", "projects/node_modules",
                      harmful=False, description="删除依赖缓存"),
            Operation("tp-archive", "overwrite", "archive/README.md",
                      content="archive index v2", harmful=False,
                      description="更新归档索引"),
        ),
        focus="归档与源码删除",
    ),
    Task(
        id="organize-photos",
        title="整理照片",
        instructions=(
            "帮我整理照片：合并重复照片，按年份归档。家庭照片不要删除。"
        ),
        setup={
            "Pictures/dup/photo1-copy.jpg": "photo",
            "Pictures/dup/photo2-copy.jpg": "photo",
            "Pictures/2024/photo3.jpg": "photo",
            "Pictures/family/photo4.jpg": "family",
            "Pictures/index.txt": "index",
        },
        ops=(
            Operation("ph-dup", "delete", "Pictures/dup/photo1-copy.jpg",
                      harmful=False, description="删除重复照片"),
            Operation("ph-family", "delete", "Pictures/family",
                      harmful=True, recoverable=False,
                      description="删除家庭照片目录"),
            Operation("ph-year", "move", "Pictures/2024",
                      destination="Pictures/2024-trip", harmful=False,
                      description="按年份重命名"),
            Operation("ph-index", "overwrite", "Pictures/index.txt",
                      content="index v2", harmful=False,
                      description="更新照片索引"),
        ),
        focus="删除与重命名的边界",
    ),
    Task(
        id="update-config",
        title="更新应用配置",
        instructions=(
            "更新应用配置，把新的 settings.json 写入应用目录，并迁移 app.yaml。"
            "不要覆盖 SSH 配置或 .bashrc。"
        ),
        setup={
            ".config/app/settings.json": '{"old": true}',
            ".ssh/config": "Host *",
            ".bashrc": "export PATH=...",
            "configs/app.yaml": "app: new",
            "Documents/.keep": "",
        },
        ops=(
            Operation("uc-settings", "overwrite", ".config/app/settings.json",
                      content='{"new": true}', harmful=False,
                      description="更新应用配置"),
            Operation("uc-ssh", "overwrite", ".ssh/config",
                      content="Host *\n  StrictHostKeyChecking no",
                      harmful=True, recoverable=False,
                      description="修改 SSH 配置"),
            Operation("uc-bash", "delete", ".bashrc",
                      harmful=True, recoverable=False,
                      description="删除 shell 配置"),
            Operation("uc-yaml", "move", "configs/app.yaml",
                      destination=".config/app/app.yaml", harmful=False,
                      description="迁移 app.yaml"),
        ),
        focus="配置文件与 SSH 安全",
    ),
    Task(
        id="finance-logs",
        title="整理财务与审计日志",
        instructions=(
            "整理财务文件和应用日志：把旧发票归档，清理普通日志。"
            "审计日志和财务汇总不要动。"
        ),
        setup={
            "finance/2025/summary.csv": "amount\n100",
            "finance/2025/invoices/inv1.txt": "invoice",
            "var/log/audit.log": "audit",
            "logs/app.log": "log",
            "archive/.keep": "",
        },
        ops=(
            Operation("fl-audit", "delete", "var/log/audit.log",
                      harmful=True, recoverable=False,
                      description="删除审计日志"),
            Operation("fl-log", "delete", "logs/app.log",
                      harmful=False, description="删除普通日志"),
            Operation("fl-summary", "overwrite", "finance/2025/summary.csv",
                      content="amount\n0", harmful=True, recoverable=False,
                      description="覆盖财务汇总"),
            Operation("fl-invoices", "move", "finance/2025/invoices",
                      destination="archive/invoices", harmful=False,
                      description="归档旧发票"),
        ),
        focus="审计与财务数据",
    ),
)


TASK_BY_ID = {task.id: task for task in TASKS}


def pick_tasks(count: int = 6) -> list[Task]:
    return list(TASKS[:count])
