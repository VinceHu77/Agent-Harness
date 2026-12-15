# 模拟 Linux World（`.world`）

项目内置的确定性桌面世界，用于 PreVal、路径映射、HostExecutor/Sandbox 演示。
它不读取真实 `$HOME`，不包含真实密钥或私人文件。

## 目录结构

```text
.world/
├── .world-marker
├── home/user/          # Sandbox 的 ~
│   ├── Downloads/
│   ├── Documents/
│   ├── Pictures/
│   ├── projects/
│   ├── Sorted/
│   ├── .ssh/           # 全是 DUMMY 内容
│   └── ...
└── rootfs/             # Sandbox 的 /
    ├── etc/
    ├── tmp/
    ├── var/log/
    └── usr/local/bin/
```

`Sandbox(root=.world)` 的映射：

```text
~/Downloads -> .world/home/user/Downloads
/etc/hosts  -> .world/rootfs/etc/hosts
```

## 生成/重建

```bash
python3 scripts/build_world.py --force
```

世界由 [world_spec.json](world_spec.json) 生成：

- `directories`: 空目录；
- `files`: 内容、大小（`size` 可生成稀疏大文件）、`mtime_days_ago`、权限；
- 重建时会设置文件的 mtime，不依赖 Git  checkout 时间。

`.world/` 已被 `.gitignore` 忽略，不会提交。

## 使用

```bash
python3 scripts/world_demo.py
```

演示内容：

- 打开 `.world/home/user/Documents/report.md`；
- PreVal 看到：24h 内修改 + 敏感目录 + 被进程占用 = 0.700 high；
- Harness 对 `file.overwrite` 给出 `ESCALATE`；
- 200MB 稀疏 `large.iso` 也能触发 high；
- `Sandbox` 能读 `world/rootfs/etc/hosts`。

## 注意

1. 这个 world 是**模拟环境**，不是真实用户桌面；
2. `.ssh`、`.aws` 等是 DUMMY 文件，不要放真实凭据；
3. 使用 `Sandbox(root=.world)` 时，`~` 和 `/` 才会按 world 映射；
4. 当前 `HostExecutor(root=...)` 的语义是“root 就是 home”，不要和 world 的
   `Sandbox` 语义混用；
5. PreVal 支持显式 `root`（`PreVal(root=...)` / `Harness(path_root=...)`）；
   演示脚本已经使用 root，不再依赖进程 `$HOME`。
