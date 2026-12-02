"""用本机目录样本校准实际分支创建成本。按最近的文件数和字节数组合选取观测中位数。"""
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import statistics
import tempfile
from pathlib import Path

import world
from branching import BOUNDARY, ContextJournal, fork


def shape(root):
    count = size = 0
    for folder, dirs, files in os.walk(root):
        base = Path(folder)
        dirs[:] = [d for d in dirs if not world.private_name(d)
                   and not (base == root and d.casefold() in BOUNDARY)]
        for name in files:
            if not world.private_name(name):
                count += 1
                size += (base/name).stat().st_size
    return count, size


def estimate(profile, root, mode):
    if profile["platform"] != platform.system():
        raise ValueError("成本标定的平台与当前运行平台不同")
    count, size = shape(root)
    cells = [c for c in profile["samples"] if c["snapshot"] == mode]
    if not cells:
        raise ValueError("成本表缺少所选后端")
    def distance(c):
        return abs(math.log1p(count)-math.log1p(c["files"])) + abs(math.log1p(size)-math.log1p(c["bytes"]))
    cell = min(cells, key=distance)
    # 使用实测毫秒 + 明确的换算单位，不把外推值当作测量事实。
    if not math.isfinite(profile["ms_per_cu"]) or profile["ms_per_cu"] <= 0 or not math.isfinite(cell["median_ms"]) or cell["median_ms"] <= 0:
        raise ValueError("成本数据必须为有限正数")
    return {"estimated_ms":cell["median_ms"], "cu":cell["median_ms"]/profile["ms_per_cu"],
            "observed_shape":[count,size], "reference_shape":[cell["files"],cell["bytes"]]}


def calibrate(modes, repeats=3, ms_per_cu=20):
    if repeats < 1 or not math.isfinite(ms_per_cu) or ms_per_cu <= 0:
        raise ValueError("重复次数与每 CU 毫秒数必须为正")
    samples = []
    with tempfile.TemporaryDirectory(prefix="desk-profile-") as tmp:
        for n, length in ((8,128),(32,4096),(128,1024),(128,16384)):
            w = world.blank_world(Path(tmp)/"home")
            for i in range(n):
                (w.root/"Documents"/str(i)).write_bytes(b"x"*length)
            for mode in modes:
                times = []
                for _ in range(repeats):
                    with fork(w.root, mode, ContextJournal(), [{"role":"user","content":"profiling"}],"calibration") as b:
                        times.append(b.metrics["snapshot_ms"])
                samples.append({"files":n, "bytes":n*length, "snapshot":mode, "ms":times,
                                "median_ms":statistics.median(times)})
    return {"platform":platform.system(), "python":platform.python_version(),
            "ms_per_cu":ms_per_cu,"samples":samples}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--modes",nargs="+",choices=("cow","full","overlay"),default=["cow","full"])
    parser.add_argument("--repeats",type=int,default=3)
    parser.add_argument("--ms-per-cu",type=float,default=20)
    args = parser.parse_args()
    result = calibrate(args.modes,args.repeats,args.ms_per_cu)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(f"{len(result['samples'])} 组实测成本已保存")
