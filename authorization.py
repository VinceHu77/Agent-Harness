"""研究一三元组索引 + 确定性文件策略。主体和策略来自宿主，模型只提交操作参数。"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path, PurePosixPath

from agentcore.relations import KG

POLICY_FILE = Path(__file__).with_name("desktop_policy.json")
MUTATE = ("permit_mutate", "forbid_mutate")


@dataclass(frozen=True)
class Authorization:
    allowed: bool
    rule: str
    trace: tuple


class FilePolicy:
    def __init__(self, policy_file=POLICY_FILE):
        raw = Path(policy_file).read_bytes()
        self.revision = hashlib.sha256(raw).hexdigest()[:16]
        spec = json.loads(raw)
        if spec["version"] != 1 or "." not in spec["scopes"]:
            raise ValueError("策略版本或默认资源域无效")
        self.graph = KG()
        self.scopes = {}
        for path, resource in spec["scopes"].items():
            key = PurePosixPath(path.casefold())
            if key.is_absolute() or ".." in key.parts or not resource.startswith("space:") or key in self.scopes:
                raise ValueError("无效或重复资源域")
            self.scopes[key] = resource
        for s, p, o in spec["facts"]:
            if not s.startswith(("role:", "principal:")):
                raise ValueError("主体类型无效")
            if p == "member" and o.startswith("role:"):
                self.graph.add(s, p, o)
            elif p in MUTATE and o in self.scopes.values():
                self.graph.add(s, p, o)
            else:
                raise ValueError("关系或资源类型无效")

    def subjects(self, actor):
        queue = deque([(actor, ())])
        found = {actor}
        while queue:
            subject, proof = queue.popleft()
            yield subject, proof
            for role in sorted(self.graph.out(subject, "member")):
                if role not in found:
                    found.add(role)
                    queue.append((role, proof + ((subject, "member", role),)))

    def decide(self, actor, paths):
        roles = list(self.subjects(actor))
        evidence = []
        for rel in paths:
            path = PurePosixPath(rel.casefold())
            matches = [(prefix, space) for prefix, space in self.scopes.items()
                       if path.is_relative_to(prefix) or prefix.is_relative_to(path)]
            # 移动/删除父目录同样影响其中的受限资源。
            grants = []
            for prefix, space in matches:
                applies = (str(path), "overlaps", str(prefix))
                for subject, chain in roles:
                    for relation in MUTATE:
                        if self.graph.has(subject, relation, space):
                            proof = (applies,) + chain + ((subject, relation, space),)
                            if relation == "forbid_mutate":
                                return Authorization(False, "KG-FORBID", proof)
                            if path.is_relative_to(prefix):
                                grants.extend(proof)
            if not grants:
                return Authorization(False, "KG-NO-GRANT", ((actor,"missing_grant",str(path)),))
            evidence.extend(grants)
        return Authorization(True, "KG-PERMIT", tuple(dict.fromkeys(evidence)))
