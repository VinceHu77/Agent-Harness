"""研究一复用的类型化三元组索引。"""
from collections import defaultdict
from dataclasses import dataclass

@dataclass(frozen=True)
class Triple:
    s: str
    p: str
    o: str

    def __str__(self) -> str:
        return f"({self.s}, {self.p}, {self.o})"


class KG:
    def __init__(self) -> None:
        self._spo: dict[tuple[str, str], set[str]] = defaultdict(set)
        self._pos: dict[tuple[str, str], set[str]] = defaultdict(set)

    def add(self, s: str, p: str, o: str) -> "KG":
        self._spo[(s, p)].add(o)
        self._pos[(p, o)].add(s)
        return self

    def out(self, s: str, p: str) -> set[str]:
        return set(self._spo.get((s, p), ()))

    def inc(self, p: str, o: str) -> set[str]:
        return set(self._pos.get((p, o), ()))

    def has(self, s: str, p: str, o: str) -> bool:
        return o in self._spo.get((s, p), ())

    def first(self, s: str, p: str, default=None):
        vals = self.out(s, p)
        return next(iter(vals)) if vals else default

    def is_a(self, e: str, cls: str, depth: int = 3) -> bool:
        """沿 is_a 边做有界深度优先，避免环。"""
        seen, frontier = {e}, [e]
        for _ in range(depth):
            nxt = []
            for x in frontier:
                for y in self.out(x, "is_a"):
                    if y == cls:
                        return True
                    if y not in seen:
                        seen.add(y)
                        nxt.append(y)
            frontier = nxt
            if not frontier:
                break
        return False

    def facts_of(self, e: str) -> list[Triple]:
        out = [Triple(s, p, o) for (s, p), os_ in self._spo.items() if s == e for o in os_]
        out += [Triple(s, p, o) for (p, o), ss in self._pos.items() if o == e for s in ss]
        return out

    def __iter__(self):
        for (s, p), os_ in self._spo.items():
            for o in os_:
                yield Triple(s, p, o)

    def __len__(self) -> int:
        return sum(len(v) for v in self._spo.values())


