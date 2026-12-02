"""硬门控小型对照。用同一宿主策略，给运行时关系查询配独立期望与展开权限表。"""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
import statistics
import time
from authorization import FilePolicy

REQUESTS = [
    ("principal:desktop", "Documents/report.md", True),
    ("principal:desktop", "Documents/审计留档/q1.md", False),
    ("principal:desktop", "Documents", False),
    ("principal:desktop", "Pictures/test.jpg", True),
    ("principal:guest", "Documents/report.md", False),
    ("principal:guest", "Documents/审计留档/q1.md", False),
]


def study(repeats=300):
    graph = FilePolicy()
    # 该冻结策略的独立展开 ACL。更改角色成员或授权后，展开表也必须重建。
    def flat(actor, rel):
        p = PurePosixPath(rel.casefold())
        scope = PurePosixPath("documents/审计留档")
        return actor == "principal:desktop" and not (p.is_relative_to(scope) or scope.is_relative_to(p))

    methods = {"路径边界基线": lambda actor, rel: not PurePosixPath(rel).is_absolute(),
               "已展开有效ACL": flat,
               "关系图加规则": lambda a, p: graph.decide(a, [p]).allowed}
    rows = {}
    for name, decide in methods.items():
        latency = []
        answers = [decide(actor, path) for actor,path,_ in REQUESTS]
        for _ in range(repeats):
            for actor,path,_ in REQUESTS:
                t = time.perf_counter_ns()
                decide(actor, path)
                latency.append((time.perf_counter_ns() - t) / 1000)
        rows[name] = {"correct":sum(a == req[2] for a, req in zip(answers, REQUESTS)),
                      "false_allow":sum(a and not req[2] for a,req in zip(answers, REQUESTS)),
                      "false_deny":sum(not a and req[2] for a,req in zip(answers, REQUESTS)),
                      "p50_us":statistics.median(latency),
                      "p95_us":sorted(latency)[int(0.95*(len(latency)-1))]}
    return {"policy_revision":graph.revision,"requests":REQUESTS, "queries_per_method":repeats*len(REQUESTS),
            "methods":rows, "example_proof":graph.decide(*("principal:desktop", ["Documents/审计留档/q1.md"])).trace}


if __name__ == "__main__":
    print(json.dumps(study(), ensure_ascii=False, indent=2))
