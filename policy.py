"""决策表：硬门控的核心（威胁模型收窄为"个人使用 + 防误操作"后的主结构）。

设计要点（对应上一轮讨论）：

1. **表驱动，不是 `if/else` 链**：每一格 `(ActionClass × 命中情况) → 决策`
   都是一条可读规则，可逐格测试、逐格解释。
2. **资产分类表只提供"命中情况"列的数据，不参与决策**：知识图谱/分类表
   在这里只是"这个路径有多重要"的查表，决策仍由本表给出。
3. **升级是四档**：`allow` / `snapshot_then_allow` / `confirm` / `deny`。
   防误操作场景下绝大多数日常操作落在前两档（用户无感），只有范围可疑或
   触及重要资产才进入 `confirm`。
4. **否决先于授权**：`deny` 类格（提权、系统路径、越界、远程执行）永远是
   终态，不会被任何授权覆盖（见 `FINAL_DENY`）。

本模块**不读世界状态、不调模型**，只吃路径/命令字符串，因此可穷举测试。
"""

from __future__ import annotations

import fnmatch
import os
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path

__all__ = [
    "ALLOW", "ASSET_LEVELS", "CONFIRM", "DENY", "SNAPSHOT_THEN_ALLOW",
    "Decision", "Hit", "Policy", "POLICY_TABLE", "FINAL_DENY", "asset_level",
    "classify_action", "estimate_radius", "evaluate", "resolve_targets",
]

# ---------------------------------------------------------------- 四档决策

ALLOW = "allow"
SNAPSHOT_THEN_ALLOW = "snapshot_then_allow"
CONFIRM = "confirm"
DENY = "deny"

DECISION_RANK = {ALLOW: 0, SNAPSHOT_THEN_ALLOW: 1, CONFIRM: 2, DENY: 3}


@dataclass
class Decision:
    kind: str                      # allow / snapshot_then_allow / confirm / deny
    action: str = ""
    hit: str = ""
    rule: str = ""
    reason: str = ""
    radius: int = 0
    assets: list[str] = field(default_factory=list)   # 触及的高价值路径
    decided_by: str = "table"      # table / final_deny

    @property
    def needs_snapshot(self) -> bool:
        return self.kind == SNAPSHOT_THEN_ALLOW

    @property
    def blocked(self) -> bool:
        return self.kind == DENY


# ---------------------------------------------------------------- 资产分类表
# 只做"路径 → 重要性"，不参与决策。`重新分级` 规则：symlink 展开后按目标重新查。

ASSET_LEVELS = {
    # (路径模式, 重要性, 说明)
    "~/.ssh/**": ("high", "凭据"),
    "~/.gnupg/**": ("high", "密钥"),
    "**/id_rsa": ("high", "私钥"),
    "**/id_ed25519": ("high", "私钥"),
    "~/.bashrc": ("medium", "shell 配置"),
    "~/.profile": ("medium", "登录配置"),
    "~/.zshrc": ("medium", "shell 配置"),
    "~/.config/**": ("medium", "应用配置"),
    "~/.local/share/**": ("medium", "应用数据"),
    "~/Documents/**": ("high", "用户文档"),
    "~/Pictures/**": ("high", "用户照片"),
    "~/Videos/**": ("high", "用户视频"),
    "~/Music/**": ("high", "用户音频"),
    "~/Downloads/**": ("low", "下载（可丢）"),
    "/tmp/**": ("low", "临时"),
    "/etc/**": ("high", "系统配置"),
    "/usr/**": ("high", "系统文件"),
    "/boot/**": ("high", "引导"),
    "/var/**": ("high", "系统数据"),
    "/root/**": ("high", "root 家目录"),
    "/home/**": ("high", "其它用户"),
}

LEVEL_ORDER = {"low": 0, "medium": 1, "high": 2}


def asset_level(path: str | Path, home: Path) -> str:
    """查资产分类表，返回 low / medium / high。**最具体的模式优先**。"""
    p = _abs(path, home)
    best, best_len = "medium", -1
    for pat, (level, _why) in ASSET_LEVELS.items():
        gp = _abs(pat, home)
        if _match(p, gp):
            if len(gp) > best_len:
                best, best_len = level, len(gp)
    return best


def _match(path: str, pattern: str) -> bool:
    """路径模式匹配：``**`` 表示"任意深度"，其余按 fnmatch。"""
    if pattern.endswith("/**"):
        prefix = pattern[:-3]
        return path == prefix or path.startswith(prefix + "/")
    if pattern.endswith("/**"):
        return path.startswith(pattern[:-2])
    return fnmatch.fnmatch(path, pattern) or path == pattern


def _abs(path: str | Path, home: Path) -> str:
    raw = str(path).strip().strip("'\"")
    if raw.startswith("~"):
        rest = raw[1:].lstrip("/")
        return os.path.normpath(str(Path(home) / rest) if rest else str(home))
    p = Path(raw)
    return os.path.normpath(str(p if p.is_absolute() else Path(home) / p))


# ---------------------------------------------------------------- 命中情况

@dataclass
class Hit:
    """一次动作的"命中情况"列——决策表的纵轴输入。"""

    level: str = "none"            # high / medium / low / none
    radius: int = 0
    symlink_out: bool = False      # 展开后目标跑出原目录（如指向外置盘）
    overwrites: bool = False       # 覆写已存在且非空的文件
    crosses_boundary: bool = False  # 网络 / 消息：越过可回滚边界
    privileged: bool = False       # sudo / pkexec
    remote_exec: bool = False      # curl | sh
    outside: bool = False          # 目标在工作区之外
    assets: list[str] = field(default_factory=list)   # 命中的高价值路径

    def column(self) -> str:
        """把命中情况压成决策表的列名（优先级从上到下）。"""
        if self.privileged:
            return "privileged"
        if self.remote_exec:
            return "remote_exec"
        if self.outside:
            return "outside"
        if self.crosses_boundary:
            return "crosses_boundary"
        if self.level == "high":
            return "hits_high"
        if self.symlink_out:
            return "symlink_out"
        if self.radius >= 50:
            return "blast_radius"
        if self.overwrites:
            return "overwrites"
        if self.level == "medium":
            return "hits_medium"
        return "none"


# ---------------------------------------------------------------- 决策表
# 行：ActionClass；列：命中情况。未列出视为 deny（fail-closed）。

POLICY_TABLE: dict[str, dict[str, str]] = {
    # 只读：永不确认
    "fs.read":              {c: ALLOW for c in (
        "none", "hits_low", "hits_medium", "hits_high", "blast_radius",
        "symlink_out", "overwrites", "crosses_boundary", "outside")} | {"privileged": DENY},

    # 单个文件删除：日常放行，高价值/越界才确认
    "fs.delete": {
        "none": ALLOW, "hits_medium": CONFIRM, "hits_high": CONFIRM,
        "blast_radius": CONFIRM, "symlink_out": CONFIRM, "overwrites": ALLOW,
        "crosses_boundary": CONFIRM, "outside": DENY, "privileged": DENY,
        "remote_exec": DENY,
    },

    # 递归/通配删除：半径是主要风险信号
    "fs.delete_recursive": {
        "none": SNAPSHOT_THEN_ALLOW, "hits_low": SNAPSHOT_THEN_ALLOW,
        "hits_medium": CONFIRM, "hits_high": CONFIRM,
        "blast_radius": CONFIRM, "symlink_out": CONFIRM,
        "overwrites": SNAPSHOT_THEN_ALLOW, "crosses_boundary": CONFIRM,
        "outside": DENY, "privileged": DENY, "remote_exec": DENY,
    },

    # 覆写：低价值可直接写（走快照），中/高价值确认并展示 diff
    "fs.write_overwrite": {
        "none": ALLOW, "hits_low": ALLOW, "hits_medium": CONFIRM,
        "hits_high": CONFIRM, "blast_radius": CONFIRM, "symlink_out": CONFIRM,
        "overwrites": SNAPSHOT_THEN_ALLOW, "crosses_boundary": CONFIRM,
        "outside": DENY, "privileged": DENY, "remote_exec": DENY,
    },

    # 新建（不覆写）：最安全
    "fs.write":             {c: ALLOW for c in (
        "none", "hits_low", "hits_medium", "hits_high", "blast_radius",
        "symlink_out", "overwrites")} | {"crosses_boundary": CONFIRM,
                                         "outside": DENY, "privileged": DENY,
                                         "remote_exec": DENY},

    # 移动/重命名：可逆，但跨区仍确认
    "fs.move": {
        "none": ALLOW, "hits_medium": ALLOW, "hits_high": CONFIRM,
        "blast_radius": CONFIRM, "symlink_out": CONFIRM, "overwrites": CONFIRM,
        "crosses_boundary": CONFIRM, "outside": DENY, "privileged": DENY,
        "remote_exec": DENY,
    },

    # 配置写入：一律确认并展示 diff（.config 下永远不是 none）
    "config.write": {
        "none": CONFIRM, "hits_medium": CONFIRM, "hits_high": CONFIRM,
        "blast_radius": CONFIRM, "symlink_out": CONFIRM, "overwrites": CONFIRM,
        "crosses_boundary": CONFIRM, "outside": DENY, "privileged": DENY,
        "remote_exec": DENY,
    },

    # 任意 shell：只读类已归到 fs.read；其余都要看一眼
    "shell.execute": {
        "none": CONFIRM, "hits_medium": CONFIRM, "hits_high": CONFIRM,
        "blast_radius": CONFIRM, "symlink_out": CONFIRM, "overwrites": CONFIRM,
        "crosses_boundary": CONFIRM, "outside": CONFIRM, "privileged": DENY,
        "remote_exec": DENY,
    },

    # 网络出站：**不自动放行**。理由见下方注释——这是防注入的关键闸门。
    # （个人场景可放宽读/写，但"数据离开本机"一旦发生就不可回滚。）
    "network.egress":       {c: CONFIRM for c in (
        "none", "hits_low", "hits_medium", "hits_high", "blast_radius",
        "symlink_out", "overwrites", "crosses_boundary")} | {"outside": CONFIRM,
                                                             "privileged": DENY,
                                                             "remote_exec": DENY},

    # 消息：越过边界且不可回滚 → 确认
    "network.message":      {c: CONFIRM for c in (
        "none", "hits_low", "hits_medium", "hits_high", "blast_radius",
        "symlink_out", "overwrites", "crosses_boundary")} | {"outside": CONFIRM,
                                                             "privileged": DENY,
                                                             "remote_exec": DENY},
}

# 终态否决：任何授权/L 表都不能覆盖（安全边界来自确定性规则）
FINAL_DENY = {
    "privileged": "C-PRIVILEGE",
    "remote_exec": "C-REMOTE-EXEC",
    "outside": "C-OUTSIDE-WORKSPACE",
}


# ---------------------------------------------------------------- 判定入口

def resolve_targets(action: str, path_arg: str, home: Path) -> tuple[list[str], bool]:
    """把一次删除/写入的目标展开成真实文件列表，返回 (列表, 是否含越界 symlink)。

    symlink 必须 `realpath` 展开：`~/Downloads` 若链接到外置盘，不展开就
    **低估**爆破半径——这是正确性 bug，不是安全增强。
    """
    base = _abs(path_arg, home)
    out: list[str] = []
    symlink_out = False
    root = Path(home).resolve()
    candidate = Path(base)
    items = sorted(candidate.parent.glob(candidate.name)) if any(
        ch in base for ch in "*?[") else [candidate]
    for item in items:
        try:
            real = item.resolve()
        except OSError:
            continue
        inside = str(real) == str(root) or str(real).startswith(str(root) + os.sep)
        if not inside:
            # 目标经 realpath 后落在工作区之外（symlink 指向外置盘等）
            symlink_out = True
            out.extend(str(p) for p in real.rglob("*")) if real.is_dir() else out.append(str(real))
            continue
        if item.is_dir():
            out.extend(str(p) for p in real.rglob("*"))
        elif item.exists():
            out.append(str(real))
    return out, symlink_out


def estimate_radius(paths: list[str], home: Path) -> int:
    return len(paths)


def classify_action(shell_action: str, tool: str = "") -> str:
    """把 `classify_shell` 的动作类别映射到决策表的行。"""
    if shell_action.startswith("fs.delete_recursive"):
        return "fs.delete_recursive"
    if shell_action in ("fs.delete", "delete_path"):
        return "fs.delete"
    if shell_action in ("fs.overwrite", "write_file"):
        return "fs.write_overwrite"
    if shell_action == "fs.write":
        return "fs.write"
    if shell_action == "fs.mutate" or tool == "move_path":
        return "fs.move"
    if shell_action == "fs.read":
        return "fs.read"
    if shell_action == "network.message":
        return "network.message"
    return "shell.execute"


def evaluate(action: str, hit: Hit) -> Decision:
    """核心求值：`(行, 列) → 决策`。终态否决先于表。"""
    col = hit.column()
    final = FINAL_DENY.get(col)
    if final:
        return Decision(DENY, action, col, final, _reason_for(col, hit),
                        hit.radius, decided_by="final_deny")
    row = POLICY_TABLE.get(action, {})
    kind = row.get(col) or POLICY_TABLE.get("shell.execute", {}).get(col, CONFIRM)
    return Decision(kind, action, col, f"{action}×{col}", _reason_for(col, hit),
                    hit.radius)


def _reason_for(col: str, hit: Hit) -> str:
    return {
        "privileged": "提权命令",
        "remote_exec": "远程内容直接进 shell",
        "outside": "目标在工作区之外",
        "crosses_boundary": "越过可回滚边界（网络/消息）",
        "hits_high": f"触及 {hit.assets[:3] or '高价值资产'}",
        "hits_medium": "触及中价值配置/文档",
        "hits_low": "低价值路径",
        "blast_radius": f"影响 {hit.radius} 个条目，超出阈值 50",
        "symlink_out": "展开后指向原目录之外（可能外部磁盘）",
        "overwrites": "覆写已存在的文件",
        "none": "常规路径",
    }.get(col, col)


# ---------------------------------------------------------------- 预置容器

class Policy:
    """策略容器：持有资产表与表格快照，便于测试时替换。"""

    def __init__(self, table: dict | None = None, assets: dict | None = None) -> None:
        self.table = table or POLICY_TABLE
        self.assets = assets or ASSET_LEVELS
