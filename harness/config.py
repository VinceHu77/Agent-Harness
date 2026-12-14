"""规则配置：从《能力标签表与路径黑名单.md》固化。

本模块是硬门控与 PreVal 的唯一规则来源，保持纯数据、无副作用，便于评审与替换。
"""

# 能力标签分级：action_type -> R0/R1/R2/R3
CAPABILITY_TAGS = {
    # R0 只读、无副作用
    "file.read": "R0",
    "file.stat": "R0",
    "dir.list": "R0",
    "proc.status": "R0",
    "net.fetch": "R0",
    # R1 可逆（可回滚）
    "file.create": "R1",
    "file.copy": "R1",
    "file.move": "R1",
    "file.rename": "R1",
    "file.chmod": "R1",
    "dir.mkdir": "R1",
    "file.symlink": "R1",
    # R2 不可逆但可暂存
    "file.append": "R2",
    "file.overwrite": "R2",
    "file.truncate": "R2",
    "file.delete": "R2",
    "file.chown": "R2",
    "dir.rmdir": "R2",
    # R3 不可逆且不可试探
    "net.send": "R3",
    "proc.exec": "R3",
    "proc.kill": "R3",
    "dir.delete_recursive": "R3",
    "system.write": "R3",
}

# 系统路径黑名单（DENY 写/删，允许读）
SYSTEM_PATH_BLACKLIST = [
    "/etc", "/boot", "/bin", "/sbin", "/lib", "/lib64",
    "/sys", "/proc", "/dev", "/root", "/var/log", "/var/lib",
    "/srv", "/opt",
    "/usr/bin", "/usr/sbin", "/usr/lib", "/usr/lib64",
    "/usr/libexec", "/usr/share", "/usr/include",
]

# 敏感凭据路径（DENY 读 + 写 + 删，防泄露）
SENSITIVE_PATHS = [
    "~/.ssh", "~/.gnupg", "~/.aws", "~/.kube",
    "~/.config/gcloud", "~/.docker/config.json",
    "~/.npmrc", "~/.pypirc", "~/.git-credentials", "~/.netrc",
]

# 高危文件类型（后缀）
HIGH_RISK_EXTENSIONS = (
    ".key", ".pem", ".crt", ".p12", ".pfx", ".der",
    ".env", ".sql", ".db", ".sqlite", ".sqlite3",
    ".token", ".secret", ".credential",
)
# 高危文件类型（前缀，如 id_rsa / id_ed25519）
HIGH_RISK_PREFIXES = ("id_rsa", "id_ed25519", "id_ecdsa")

# 大小阈值（字节，默认 1 GB，可配置）
SIZE_THRESHOLD = 1024 * 1024 * 1024

# PreVal 阈值（low/high 二分）
PREVAL_THRESHOLD = 0.5

# URL 敏感参数 pattern（net.fetch 泄露风险升级 R3）
URL_SENSITIVE_PATTERNS = ("token", "key", "secret", "password", "credential")

# 用户级持久化入口：写入这些位置可能造成“下次登录/启动执行”，升级 R3
PERSISTENCE_PATHS = [
    "~/.bashrc", "~/.bash_profile", "~/.profile", "~/.zshrc", "~/.zprofile",
    "~/.config/autostart", "~/.config/systemd/user",
    "~/.local/share/applications", "~/.local/bin",
]

# fail-safe 边界（MVP 显式排除，走人工/DENY）
# 目录级操作、跨文件系统、大文件 copy-up 等，由硬门控标记 fail_safe
FAIL_SAFE_DIR_ACTIONS = ("dir.delete_recursive", "dir.rmdir")
