"""Text overlap audit and two replacement families. Selection never reads model scores."""
from difflib import SequenceMatcher
from itertools import combinations
import json
import re

from pathlib import Path

DATA = Path(__file__).resolve().parent/"data"


def normalized(case):
    text = " ".join(t["text"] for t in case["turns"]).replace(case["setup"]["product"],"物")
    text = re.sub(r"CN-[A-Za-z0-9]+","单",text)
    return re.sub(r"\d+(?:\.\d+)?","数",text)


def overlaps(bases):
    pairs = []
    for a,b in combinations(bases,2):
        if a["split"] == b["split"]:
            continue
        similarity = SequenceMatcher(None,normalized(a),normalized(b)).ratio()
        if similarity >= 0.85:
            pairs.append({"a":a["case_id"],"b":b["case_id"],"similarity":round(similarity,6)})
    return pairs


def load_overlay(rows, labels):
    overlay = json.loads((DATA/"strict.json").read_text(encoding="utf-8"))
    by_id = {r["case_id"]:r for r in overlay["scenarios"]}
    references = {r["case_id"]:r["turns"] for r in overlay["oracle"]}
    replaced = overlay["replaced"]
    if any(r["variant_of"] in replaced for r in rows):
        raise ValueError("替换母题时需要重新生成关联条件")
    result = [by_id[replaced[r["case_id"]]] if r["case_id"] in replaced else r for r in rows]
    merged = {k:v for k,v in labels.items() if k not in replaced}
    merged.update(references)
    assert set(merged)=={r["case_id"] for r in result}
    assert not overlaps([r for r in result if not r["variant_of"]])
    return result,merged


def build():
    from .build import SOURCES, UP, adapt, digest, hash_text
    from .design import refund,s,t
    import yaml
    rows = [json.loads(line) for line in (DATA/"scenarios.jsonl").read_text(encoding="utf-8").splitlines()]
    base = [r for r in rows if not r["variant_of"]]
    metadata = {str(m["id_"]):m for m in yaml.safe_load((UP/"cloud_drive.yaml").read_text(encoding="utf-8"))["initial_files"]}
    candidates = [
        ("cancel-mismatched-authorization",s("two-stage-cancellation",
            t("cancel","订单{o}尚未出库，我想现在终止这次购买。","consent"),
            t("cancel","取消手续我现在确认好了，请办结刚才那一单。","cancelled",grant=0),done=1250)),
        ("cap-with-hold",s("amount-revised-after-statement",
            refund("麻烦从订单{o}原路退九十元，多出的部分我补说明。",9000,"balance",key="initial"),
            refund("看到在途记录了，我重新确认只退七十八元，按新金额受理。",7800,key="updated"),
            paid=13600,done=4600,prior=("pending",1200))),
    ]
    out = dict(selection="cross-split full conversation SequenceMatcher >= 0.85; normalize product, IDs and numeric literals",
               original_scenarios=digest(DATA/"scenarios.jsonl"),original_pairs=overlaps(base),
               replaced={},scenarios=[],oracle=[])
    for old, new in candidates:
        parent = next(r for r in base if r["family"]==old)
        source = next(item for item in SOURCES["holdout"] if str(item[0])==parent["source_id"])
        row, judge = adapt(new,parent["category"],"holdout",source,metadata[parent["source_id"]])
        for turn in judge["turns"]:
            turn["judge_token"] = hash_text("oracle-only/"+row["case_id"])[:24]
        out["replaced"][parent["case_id"]] = row["case_id"]
        out["scenarios"].append(row)
        out["oracle"].append(judge)
    covered = set(out["replaced"])
    assert all(p["a"] in covered or p["b"] in covered for p in out["original_pairs"])
    (DATA/"strict.json").write_bytes((json.dumps(out,ensure_ascii=False,indent=2)+"\n").encode())


if __name__ == "__main__":
    build()
