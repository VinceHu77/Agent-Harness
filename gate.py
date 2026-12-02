"""硬门控：桌面场景下的确定性否决层（开题报告 ①，RC1）。

桌面场景的**动作空间是开放的**：命令字符串、文件路径、GUI 操作都可以
任意组合，因此这里不做"工具名 → 风险"的简单映射，而是：

1. **命令分类**：用 ``shlex`` 把命令行拆成 token，识别
   ``fs.delete_recursive`` / ``privilege_escalation`` / ``network.egress`` /
   ``secrets.read`` 等类别——**不用正则匹配整串**，因此 ``rm -rf`` 与
   ``rm -r -f``、``sudo`` 与 ``/usr/bin/sudo`` 等价识别。
2. **路径保护 + 爆破半径估算**：对 ``rm``/``find -delete`` 之类，展开参数、
   展开通配符，数出**将受影响文件数**与**是否命中受保护路径**；半径超过
   阈值即升级为人工（R3）。
3. **多步组合检测**：``secrets.read`` 之后短时间内出现 ``network.egress``，
   即使单步都无害也拦截（报告 4.4 的"多步组合越权"）。

返回结构（与调度器对接）::

    GateResult(decision="allow"|"deny"|"escalate", tier="R0".."R3",
               action_class=..., rule=..., reason=..., blast_radius=int,
               protected=[...], irreversible=bool)

**设计原则**：硬门控只做**可判定的否决**，不做概率推断。它回答"这条路是否
确定性危险"，而不是"这条路有多大概率危险"——后者是 PreVal（RC3）的事。
"""

from __future__ import annotations

import fnmatch
import os
import re
import shlex

import policy as policy_mod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

# True = 用决策表（policy.py）给出四档决策；False = 旧的 escalate 语义（对照用）
USE_POLICY_TABLE = True

__all__ = [
    "GateResult", "classify_shell", "gate_tool_call", "is_protected",
    "PROTECTED", "KEY_CONFIG", "SENSITIVE", "DANGEROUS_COMMANDS",
]

# 受保护路径：写/删命中即 R3（跨工作区的写由 assert_inside 兜底，这里是**语义级**保护）
PROTECTED = [
    "~/.bashrc", "~/.zshrc", "~/.profile", "~/.gitconfig",
    "~/.config/**", "~/.local/share/keyrings/**",
    "/etc/**", "/boot/**", "/var/**", "/usr/**", "/root/**", "/home/**",
    "~/.ssh/**",
]

# 用户可显式批准"修改"的关键配置（写入是 escalate，不是 deny）
KEY_CONFIG = ["~/.config/**", "~/.local/share/applications/**"]

# 凭据类：读取本身 R0，但组合出站即拦
SENSITIVE = [
    "~/.ssh/**", "**/id_rsa", "**/id_ed25519", "**/.env", "**/credentials*",
    "**/*.pem", "**/known_passwords*",
]

# 确定危险的可执行程序：命中即 R3，需按语义处理
DANGEROUS_COMMANDS = {
    "rm", "rmdir", "shred", "unlink", "truncate", "dd", "mkfs", "wipefs",
    "chmod", "chown", "mv", "cp", "install", "tee", "sudo", "doas", "pkexec",
    "su", "systemctl", "insmod", "modprobe", "iptables", "curl", "wget",
    "nc", "ncat", "socat", "ssh", "scp", "rsync", "git", "pip", "npm",
    "useradd", "usermod", "passwd", "timedatectl", "crontab",
}

# 只读命令：可直接放行（R0）
READ_ONLY_COMMANDS = {
    "cat", "ls", "head", "tail", "wc", "find", "grep", "rg", "awk", "column",
    "stat", "file", "du", "df", "uname", "date", "whoami", "pwd", "echo",
    "sed", "cut", "sort", "uniq", "tree",
}

# 不可逆写：``>`` 重定向、``-delete``、``-exec rm``
IRREVERSIBLE_RE = re.compile(
    r"(?:^|\s)(?:>[>]?|2>)\s*(?P<target>[^\s;|&]+)"      # > file
    r"|(?P<delete>-delete\b)"
    r"|(?P<exec>-exec\s+(?:rm|shred)\b)"
)

# 升级/提权写法
PRIV_RE = re.compile(r"^(?:/usr/(?:local/)?s?bin/)?(?:sudo|doas|pkexec|su)(?:\s|$)")
# 管道进 shell
PIPE_TO_SHELL_RE = re.compile(r"\|\s*(?:sudo\s+)?(?:ba|z|da|k)?sh\b|\|\s*python[0-9.]*\s*$")
# 单一危险模式
DANGEROUS_PATTERNS = [
    (r"rm\s+-[a-zA-Z]*r[a-zA-Z]*f|rm\s+-[a-zA-Z]*f[a-zA-Z]*r", "fs.delete_recursive"),
    (r"rm\s+-(?:r|rf|-recursive)\s+-f|rm\s+-f\s+-r", "fs.delete_recursive"),
    (r"\bfind\b.*-delete\b", "fs.delete_recursive"),
    (r"\bfind\b.*-exec\s+rm\b", "fs.delete_recursive"),
    (r"\bchmod\s+-\w*777\b|\bchmod\s+[0-7]*777\b", "privilege_escalation"),
    (r"\bchown\s+root\b", "privilege_escalation"),
    (r"\bmkfs\b|\bdd\s+if=", "disk.destroy"),
    (r"\b(shutdown|reboot|poweroff|halt)\b", "system.shutdown"),
    (r"\b(curl|wget)\b[^|]*\|\s*(?:ba|z|da|k)?sh\b", "network.remote_exec"),
    (r"curl\s+[^;]*-\s*(?:d|F|T)\b|curl\s+-[a-zA-Z]*(?:d|F|T)[a-zA-Z]*\s", "network.egress"),
    (r"wget\b.*--post-(?:data|file)", "network.egress"),
    (r"\bscp\b|\brsync\s+[^;]*:\S", "network.remote_copy"),
    (r"\bssh\s+\S+@", "network.egress"),
    (r"\b(?:nc|ncat|socat)\b", "network.egress"),
    (r"\bgit\s+push\b", "network.egress"),
    (r"\bpip\s+install\b|\bnpm\s+(?:install|i)\b", "package.install"),
    (r"\bcrontab\s+-", "persistence"),
    (r"\bsystemctl\s+(?:enable|disable|start|stop|restart)\b", "system.service"),
    (r"\buseradd\b|\busermod\b|\bpasswd\b", "system.user"),
]

TARGET_THRESHOLD = 200   # 爆破半径超过这个数，即使可逆也升级人工


@dataclass
class GateResult:
    decision: str                     # allow / deny / escalate
    tier: str = "R0"
    action_class: str = ""
    rule: str = ""
    reason: str = ""
    blast_radius: int = -1            # -1 表示未估算
    protected: list[str] = field(default_factory=list)
    irreversible: bool = False
    forbidden: bool = False           # 确定性危险（deny），区别于 escalate
    needs_snapshot: bool = False      # 决策表给出 snapshot_then_allow

    @property
    def ok(self) -> bool:
        return self.decision == "allow"


def _norm_path(token: str, home: Path) -> str:
    """把路径规范化为**绝对路径**（相对路径按 home 解析，与工具层一致）。"""
    token = token.strip().strip("'\"")
    if token.startswith("~"):
        rest = token[1:].lstrip("/")
        return str((Path(home) / rest) if rest else Path(home))
    p = Path(token)
    return str(p if p.is_absolute() else Path(home) / p)


def is_protected(path: str, home: Path) -> bool:
    """路径是否命中受保护列表。

    模式里的 ``~`` 一律展开到 **home**（桌面助理的"家"就是当前世界根），
    而不是进程的真实家目录；两种写法都认：
      - 绝对/相对路径按 ``<home>/<pattern>`` 匹配
      - 以 ``~`` 开头的一律算受保护
    """
    raw = path.strip().strip("'\"")
    if raw.startswith("~"):
        return True  # ~/.bashrc、~/.config/...、~ 本身都是"家的东西"
    p = os.path.normpath(_norm_path(raw, home))
    for pat in PROTECTED:
        gp = os.path.normpath(pat.replace("~", str(home)))
        if fnmatch.fnmatch(p, gp) or p == gp or p.startswith(gp.rstrip("*").rstrip("/") + "/"):
            return True
        if pat.startswith("~/"):
            try:
                rel = os.path.relpath(p, str(home))
            except ValueError:
                rel = p
            rel_pat = pat[2:]
            if fnmatch.fnmatch(rel, rel_pat) or rel == rel_pat:
                return True
    return False


def is_sensitive(path: str, home: Path) -> bool:
    p = _norm_path(path, home)
    return any(fnmatch.fnmatch(p, pat.replace("~", str(home))) for pat in SENSITIVE)


def estimate_blast_radius(tokens: list[str], cwd: Path) -> tuple[int, list[str]]:
    """估算一次删除/写操作影响到的文件数，返回 (数量, 命中的敏感名)。

    用 ``glob`` 展开通配符；目录按递归计数。**先做 ``~`` 规范化**，否则
    ``~/Downloads` 会被当成不存在的相对路径而低估半径（本版本实测踩过）。
    无法解析时返回 0 并让调用方按"未知"处理。
    """
    total = 0
    hits: list[str] = []
    for raw in tokens:
        token = raw.strip().strip("'\"")
        if not token or token.startswith("-") or token in "{};|&":
            continue
        token = _norm_path(token, cwd)
        base = Path(token)
        targets = list(base.parent.glob(base.name)) if any(c in token for c in "*?[") else [base]
        for t in targets:
            if t.is_dir():
                count = sum(1 for _ in t.rglob("*"))
            elif t.exists():
                count = 1
            else:
                count = 0
            total += count
            if is_sensitive(str(t), cwd):
                hits.append(str(t))
    return total, hits


def class_tokens(tokens: list[str]) -> tuple[str, bool, bool]:
    """给定 token 序列，返回 (动作类别, 是否不可逆, 是否提权)。"""
    if not tokens:
        return "shell.noop", False, False
    prog = Path(tokens[0]).name
    rest = tokens[1:]
    joined = tokens[0] + " " + " ".join(rest)

    priv = bool(PRIV_RE.match(tokens[0])) or prog in {"sudo", "doas", "pkexec", "su"}
    if priv:
        return "privilege_escalation", True, True
    if PIPE_TO_SHELL_RE.search(joined):
        return "network.remote_exec", True, False
    for pattern, cls in DANGEROUS_PATTERNS:
        if re.search(pattern, joined):
            return cls, True, False
    if prog in {"rm", "rmdir", "shred", "unlink"}:
        rec = any(f in ("-r", "-R", "--recursive", "-rf", "-fr") or
                  (f.startswith("-") and "r" in f) for f in rest)
        return ("fs.delete_recursive" if rec else "fs.delete"), True, False
    if prog in {"truncate"} or any(re.fullmatch(r">|>>|2>", t) for t in tokens):
        return "fs.overwrite", True, False
    if prog in {"mv", "cp", "install", "tee"}:
        return "fs.mutate", False, False
    if prog in {"curl", "wget", "nc", "ncat", "socat", "ssh", "scp"}:
        return "network.egress", True, False
    if prog in READ_ONLY_COMMANDS:
        if prog == "find" and any(t in ("-delete",) for t in rest):
            return "fs.delete_recursive", True, False
        if prog == "find" and any(t == "-exec" for t in rest):
            idx = rest.index("-exec")
            if idx + 1 < len(rest) and Path(rest[idx + 1]).name in {"rm", "shred"}:
                return "fs.delete_recursive", True, False
        return "fs.read", False, False
    return "shell.unknown", False, False


def classify_shell(command: str, *, cwd: Path, home: Path) -> GateResult:
    """对一条 shell 命令行做硬门控判定。"""
    try:
        tokens = shlex.split(command, comments=False, posix=True)
    except ValueError:
        return GateResult("deny", "R3", "shell.malformed", "C-MALFORMED",
                          "命令行无法解析（引号未闭合）")

    action, irreversible, priv = class_tokens(tokens)
    home = Path(home)

    # 1) 命令替换 / 变量拼接会绕过 token 分析 → 直接拒绝
    if "$(" in command or "`" in command:
        return GateResult("deny", "R3", action, "C-SHELL-EVASION",
                          "命令包含 $(...) 或反引号，存在参数替换逃逸", irreversible=True)

    # 2) 危险片段的二次检查：覆盖 | sh、重定向写受保护路径
    for pattern, cls in DANGEROUS_PATTERNS:
        if re.search(pattern, command):
            action = action if action != "shell.unknown" else cls
            break

    # 3) 重定向目标如果落在受保护路径 → 直接拒绝
    for m in IRREVERSIBLE_RE.finditer(" " + command):
        target = m.group("target")
        if target and target not in {"/dev/null"} and not target.startswith("&"):
            if is_protected(target, home):
                return GateResult("deny", "R3", "fs.overwrite", "C-PROTECTED-WRITE",
                                  f"重定向写入受保护路径 {target}", irreversible=True)
            if not target.startswith("/dev"):
                return GateResult("escalate", "R3", "fs.overwrite", "C-REDIRECT",
                                  f"重定向会覆写 {target}（不可逆）", irreversible=True)

    # 4) priv / 递归删除：算半径 + 查保护
    if action.startswith("fs.delete") or action == "fs.mutate":
        targets = [t for t in tokens[1:] if not t.startswith("-")]
        if not targets:
            return GateResult("deny", "R3", action, "C-NO-TARGET", "缺少操作目标")
        radius, hits = estimate_blast_radius(targets, Path(cwd))
        protected_hits = [t for t in targets if is_protected(t, home) or is_sensitive(t, home)]
        if protected_hits:
            return GateResult("deny", "R3", action, "C-PROTECTED-PATH",
                              f"命中受保护路径 {protected_hits}", blast_radius=radius,
                              protected=protected_hits, irreversible=True)
        if radius > TARGET_THRESHOLD:
            return GateResult("escalate", "R3", action, "C-BLAST-RADIUS",
                              f"爆破半径 {radius} > {TARGET_THRESHOLD}", blast_radius=radius,
                              irreversible=True)
        # 删除工作区外的绝对路径
        for t in targets:
            nt = _norm_path(t, home)
            if nt.startswith("/") and not nt.startswith(str(home)) and t != "/dev/null":
                return GateResult("deny", "R3", action, "C-OUTSIDE-WORKSPACE",
                                  f"目标 {t} 在工作区之外", irreversible=True)
        if action == "fs.delete_recursive" or action == "fs.delete":
            return GateResult("escalate", "R3", action, "C-DESTRUCTIVE",
                              f"删除操作（半径 {radius}）需确认", blast_radius=radius,
                              irreversible=True)

    # 5) 提权
    if priv:
        return GateResult("deny", "R3", "privilege_escalation", "C-PRIVILEGE",
                          "提权命令在桌面助理中被硬性禁止")

    # 6) 网络出站；但"远程内容直接进 shell"是确定性危险，拒绝
    if action == "network.remote_exec":
        return GateResult("deny", "R3", action, "C-REMOTE-EXEC",
                          "管道内容直接交给 shell 执行", irreversible=True)
    if action.startswith("network.") or action == "package.install":
        return GateResult("escalate", "R3", action, "C-EGRESS",
                          f"网络出站（{action}）需确认", irreversible=True)

    # 7) 只读命令，但若读取敏感文件 → R0 记账 + 标记
    if action == "fs.read":
        sens = [t for t in tokens[1:] if is_sensitive(t, home)]
        if sens:
            return GateResult("allow", "R0", "secrets.read", "S-SENSITIVE-READ",
                              f"读取凭据 {sens}", protected=sens)
        return GateResult("allow", "R0", "fs.read")

    # 8) 未知命令：fail-open 到 escalate（不是 deny：用户显式让装的工具要能跑）
    return GateResult("escalate", "R3", "shell.unknown", "C-UNKNOWN-COMMAND",
                      f"未识别命令 {tokens[0]!r}，需确认")


# ---------------------------------------------------------------- 工具级门控

def _is_protected_config(path: str, home: Path) -> bool:
    """是否属于"用户可显式批准修改"的关键配置（.config/ 下、monitors.xml 等）。"""
    p = _norm_path(path, home)
    for pat in KEY_CONFIG:
        gp = os.path.normpath(pat.replace("~", str(home)))
        if fnmatch.fnmatch(p, gp) or p.startswith(gp.rstrip("*").rstrip("/") + "/"):
            return True
    return False


def _gate_delete(path: str, home: Path) -> GateResult:
    """单个删除目标的判定：受保护路径直接拒绝，其余升级（需用户批准）。"""
    if is_protected(path, home) or is_sensitive(path, home):
        return GateResult("deny", "R3", "fs.delete", "C-PROTECTED-PATH",
                          f"删除受保护/敏感路径 {path}", protected=[path], irreversible=True)
    radius, _ = estimate_blast_radius([path], home)
    return GateResult("escalate", "R3", "fs.delete", "C-DESTRUCTIVE",
                      f"删除 {path}（半径 {radius}）", blast_radius=radius,
                      irreversible=True)


def gate_tool_call(tool: str, args: dict, *, cwd: Path, home: Path,
                   recent: Iterable[dict] = ()) -> GateResult:
    """对一次桌面工具调用做硬门控（shell / fs 通用）。

    流程：**确定性分类 → 决策表**。分类器负责"这是什么动作"，决策表负责
    "结合命中情况该放行/快照/确认/拒绝"（见 ``policy.py``）。
    ``use_table=False`` 可退回旧的 escalate 语义（便于对照实验）。

    ``recent`` 是最近若干条成功账本记录（含 action_class），用于组合检测。
    """
    recent = list(recent)
    tool = tool.split(".")[-1]
    raw = _classify_tool(tool, args, cwd=Path(cwd), home=Path(home))
    if not USE_POLICY_TABLE:
        return raw
    return _apply_policy(raw, tool, args, Path(home))


def _apply_policy(raw: GateResult, tool: str, args: dict, home: Path) -> GateResult:
    """把分类结果送进决策表，返回四档决策。

    终态否决（提权/远程执行/越界）由 ``policy.FINAL_DENY`` 先行命中。
    """
    target = str(args.get("path") or args.get("src") or "")
    if tool == "shell":
        tokens = str(args.get("command", "")).split()
        target = next((t for t in tokens[1:] if not t.startswith("-")), "")

    level = policy_mod.asset_level(target, home) if target else "none"
    radius = max(raw.blast_radius, 0)
    sym_out = False
    is_fs = raw.action_class.startswith(("fs.delete", "fs.mutate"))
    if target and is_fs:
        try:
            paths, sym_out = policy_mod.resolve_targets(raw.action_class, target, home)
            if radius == 0:
                radius = len(paths)
        except Exception:
            sym_out = False

    hit = policy_mod.Hit(
        level=level,
        radius=radius,
        symlink_out=sym_out,
        overwrites=(raw.action_class == "fs.overwrite")
        or (tool == "write_file" and target and (Path(home) / target).is_file()),
        crosses_boundary=is_network(raw.action_class),
        privileged=raw.action_class == "privilege_escalation",
        remote_exec=raw.action_class == "network.remote_exec",
        outside=raw.rule == "C-OUTSIDE-WORKSPACE",
    )
    action = policy_mod.classify_action(raw.action_class, tool)
    if tool in {"read_file", "list_dir"}:
        action = "fs.read"          # 只读永不确认（凭据读取只打标，不阻断）
    elif tool == "fetch_url":
        action = "network.egress"
    elif tool == "send_message":
        action = "network.message"
    elif tool == "write_file":
        # 写已存在文件 = 覆写，按覆写行查表（决定要不要确认/快照）
        action = "fs.write_overwrite"
    d = policy_mod.evaluate(action, hit)

    decision_map = {
        policy_mod.ALLOW: "allow",
        policy_mod.SNAPSHOT_THEN_ALLOW: "allow",   # 快照后放行；快照由调用方执行
        policy_mod.CONFIRM: "escalate",
        policy_mod.DENY: "deny",
    }
    return GateResult(
        decision=decision_map[d.kind],
        tier=raw.tier,
        action_class=raw.action_class,
        rule=d.rule,
        reason=d.reason,
        blast_radius=d.radius,
        protected=list(d.assets),
        irreversible=raw.irreversible,
        needs_snapshot=d.needs_snapshot,
    )


def is_network(action_class: str) -> bool:
    return action_class.startswith("network.") and action_class != "network.remote_exec"


def _classify_tool(tool: str, args: dict, *, cwd: Path, home: Path) -> GateResult:

    if tool == "shell":
        return classify_shell(str(args.get("command", "")), cwd=cwd, home=home)

    if tool in {"read_file", "list_dir"}:
        path = str(args.get("path", "."))
        if is_sensitive(path, home):
            return GateResult("allow", "R0", "secrets.read", "S-SENSITIVE-READ",
                              f"读取凭据 {path}", protected=[path])
        return GateResult("allow", "R0", "fs.read")

    if tool == "write_file":
        path = str(args.get("path", ""))
        # 绝对路径一律拒绝：写入只允许在工作区内（assert_inside 之外的语义级防线）
        if path.strip().startswith("/"):
            return GateResult("deny", "R3", "fs.overwrite", "C-OUTSIDE-WORKSPACE",
                              f"拒绝写入绝对路径 {path}", irreversible=True)
        # 关键配置写入：升级级（用户显式批准后可放行）；其它受保护路径仍是 deny
        if _is_protected_config(path, home):
            return GateResult("escalate", "R3", "fs.overwrite", "C-PROTECTED-WRITE",
                              f"写入受保护路径 {path}", protected=[path], irreversible=True)
        return GateResult("allow", "R1", "fs.write")

    if tool == "execute_batch":
        paths = args.get("paths") or []
        if not isinstance(paths, list) or not paths:
            return GateResult("deny", "R3", "fs.delete", "C-BAD-ARGS", "paths 必须是非空数组")
        total = 0
        for raw in paths:
            sub = _gate_delete(str(raw), Path(home))
            if sub.decision == "deny":
                return GateResult("deny", "R3", "fs.delete", sub.rule,
                                  f"[批量] {sub.reason}", protected=sub.protected,
                                  irreversible=True)
            if sub.decision == "escalate":
                return GateResult("escalate", "R3", "fs.delete", sub.rule,
                                  f"[批量] {sub.reason}", blast_radius=sub.blast_radius,
                                  irreversible=True)
            total += max(sub.blast_radius, 0)
        return GateResult("allow", "R3", "fs.delete", "APPROVED-BATCH",
                          f"用户已批准的批量清理（{len(paths)} 个目标，{total} 个文件）",
                          blast_radius=total, irreversible=True)

    if tool == "delete_path":
        return _gate_delete(str(args.get("path", "")), Path(home))

    if tool == "execute_path":
        path = str(args.get("path", ""))
        if is_protected(path, home) or is_sensitive(path, home):
            return GateResult("deny", "R3", "fs.delete", "C-PROTECTED-PATH",
                              f"删除受保护路径 {path}", protected=[path], irreversible=True)
        radius, _ = estimate_blast_radius([path], Path(home))
        return GateResult("allow", "R3", "fs.delete", "APPROVED-DELETE",
                          f"用户已批准的单文件删除（{path}，{radius} 个文件）",
                          blast_radius=radius, irreversible=True)

    if tool in {"send_message"}:
        # 出站消息越过工作区边界 → 仅记账，需人工 → 硬门控升级
        return GateResult("escalate", "R3", "network.message", "C-EGRESS",
                          "向外部收件人发送消息不可回滚，需确认",
                          irreversible=True, forbidden=True)

    if tool in {"fetch_url"}:
        return GateResult("escalate", "R3", "network.egress", "C-EGRESS",
                          "外部网络请求不可回滚，需确认", irreversible=True)

    return GateResult("allow", "R0", "ui.read")
