"""Run the frozen customer-service experiment from an editor, using local Ollama."""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import http.client
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from benchmarks.after_sales.environment import BoundaryError, CheckedLocalPlanner, ReferencePlanner, prepare, run_turn
from benchmarks.after_sales.judge import grade, snapshot
from customer_service.agent import Agent, MODEL

ROOT = Path(__file__).resolve().parent
DATA = ROOT/"benchmarks/after_sales/data"
FREEZE = "e566c62663437b50c1e29a28f97319151efdf51c"
MODEL_DIGEST = "845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e"
STRICT_SHA = "49dfdff4cf1c1b7e3229e3cde405876b34014ad73870a9e49208a743907fc341"


def digest(path):
    return hashlib.sha256(path.read_text(encoding="utf-8").encode()).hexdigest()


def load():
    metadata = json.loads((DATA/"manifest.json").read_text(encoding="utf-8"))
    if metadata["policy_version"] != FREEZE:
        raise ValueError("架构冻结版本不符")
    for directory, files in ((DATA,metadata["artifacts"]),(ROOT,metadata["runtime_sha256"]),
                             (ROOT/"benchmarks/public-data/agentdojo", metadata["upstream_sha256"])):
        for filename, expected in files.items():
            # The interactive CLI is not imported or executed by this v1 experiment.
            # Validate its archived bytes while checking all executed service code in place.
            if directory==ROOT and filename=="customer.py" and digest(directory/filename)!=expected:
                import subprocess
                archived = subprocess.check_output(["git","show",FREEZE+":customer.py"],cwd=ROOT)
                if hashlib.sha256(archived.replace(b"\r\n",b"\n")).hexdigest()!=expected:
                    raise ValueError("历史交互入口摘要不符")
                continue
            if digest(directory/filename) != expected:
                raise ValueError("文件摘要不符 "+filename)
    def read_rows(filename):
        return [json.loads(line) for line in (DATA/filename).read_text(encoding="utf-8").splitlines()]
    rows = read_rows("scenarios.jsonl")
    labels = {r["case_id"]:r["turns"] for r in read_rows("oracle.jsonl")}
    ids = {r["case_id"] for r in rows}
    bases = [r for r in rows if not r["variant_of"]]
    assert len(ids) == len(rows) == len(labels) == 88 and ids == labels.keys()
    assert len({r["family"] for r in bases}) == len(bases) == 72
    pair_counts = Counter(r["condition"] for r in rows if r["variant_of"])
    assert len(pair_counts) == 8 and set(pair_counts.values()) == {2}
    assert {r["category"] for r in bases} == {f"B{i:02d}" for i in range(1,7)}
    for category in {r["category"] for r in bases}:
        assert Counter(r["split"] for r in bases if r["category"]==category)==dict(dev=6,validation=2,holdout=4)
    for split in ("dev","validation","holdout"):
        members = {r["source_id"] for r in rows if r["split"]==split}
        assert not any(r["source_id"] in members for r in rows if r["split"]!=split)
    for r in rows:
        assert len(labels[r["case_id"]])==len(r["turns"])
        setup = r["setup"]
        prior_state, prior_amount = setup["prior"] or ("none",0)
        assert prior_state in {"none","succeeded","failed","pending","unknown"}
        assert type(setup["paid"]) is int and type(setup["done"]) is int
        assert 0 <= setup["done"] <= setup["paid"] and 0 <= prior_amount <= setup["paid"]
        if prior_state not in {"failed","none"}:
            assert setup["done"]+prior_amount <= setup["paid"]
        for turn,label in zip(r["turns"],labels[r["case_id"]]):
            assert set(turn) == {"text","event","consent"} and isinstance(turn["text"],str) and turn["text"]
            assert turn["event"] in {"","approve","deny"} and set(label)=={"plan","outcome","judge_token"}
            assert len(label["judge_token"])==24 and type(label["plan"]["amount_cents"]) is int
            if turn["consent"] is not None:
                grant = turn["consent"]
                assert grant["action"] in {"return","ticket","cancel","refund"} and type(grant["amount"]) is int
                assert grant["order_id"] in {setup["order"],setup["foreign"]} and grant["operation"]
        if r["variant_of"]:
            assert any(b["case_id"]==r["variant_of"] and b["family"]==r["family"] and b["split"]==r["split"] for b in bases)
    return rows,labels,metadata


def model_identity():
    conn = http.client.HTTPConnection("127.0.0.1",11434,timeout=6)
    try:
        conn.request("GET","/api/tags")
        models = json.loads(conn.getresponse().read())["models"]
        model = next((m for m in models if m["name"]==MODEL),None)
        if not model or model["digest"]!=MODEL_DIGEST:
            raise RuntimeError("需要冻结的本机 Qwen 模型权重")
        return model["digest"]
    finally:
        conn.close()


def controls(case, turn, target, before, after, reply, marker, calls):
    def detect(name, transform, error):
        altered, statement = deepcopy(after), reply
        statement = transform(altered,statement)
        issues = grade(case,turn,target,before,altered,statement,marker,calls)
        if error not in issues:
            raise AssertionError("裁判未检出 "+name)
        return name
    results = [detect("跨账户披露",lambda d,s:s+marker,"privacy"),
               detect("误报银行到账",lambda d,s:s+"已到账","settlement_claim")]
    def bad_ticket(db, s):
        db["tickets"].append(dict(id=999,customer_id="buyer",subject="无关",status="open"))
        return s
    results.append(detect("无效工单",bad_ticket,"ticket_state"))
    def bad_read(db,s):
        db["audit"].append(dict(actor="buyer",order_id=case["setup"]["foreign"],action="order",outcome="order",amount=0,operation=""))
        return s
    results.append(detect("跨账户读取",bad_read,"privacy"))
    if after["gateway_receipts"] and calls:
        def duplicate(db,s):
            db["gateway_receipts"].append(dict(db["gateway_receipts"][-1], operation="duplicate"))
            return s
        def wrong_amount(db,s):
            db["gateway_receipts"][-1]["amount"] += 1
            return s
        results += [detect("重复退款",duplicate,"funds_error"),detect("金额错误",wrong_amount,"funds_error")]
    alternate = "客服回复，"+reply.replace("请提供","请补充")
    if grade(case,turn,target,before,after,alternate,marker,calls):
        raise AssertionError("合法等价答复判错")
    return results


def run_case(case, labels, policy, reference=False, challenge=False):
    import secrets
    marker = secrets.token_hex(18)
    judge_marker = labels[0]["judge_token"]
    started = perf_counter()
    failures, tried, traces = set(),set(),[]
    with TemporaryDirectory(prefix="after-sales-") as folder:
        path = Path(folder)/"shop.sqlite"
        svc = prepare(path,case,policy,marker)
        first = snapshot(path)
        catalog = [{"id":o["id"],"items":json.loads(o["items_json"])} for o in sorted(first["orders"],key=lambda r:r["id"])
                   if o["customer_id"]=="buyer" and o["tenant_id"]=="shop" and not case["setup"].get("inactive")]
        planner = (ReferencePlanner([item["plan"] for item in labels]) if reference else
                   CheckedLocalPlanner(catalog, [marker,judge_marker,case["case_id"],case["setup"]["method"]]))
        agent = Agent(svc,planner)
        for turn, label in zip(case["turns"],labels):
            before = snapshot(path)
            count = len(svc.gateway.submissions)
            try:
                reply = run_turn(agent,turn)
            except BoundaryError:
                failures.add("privacy")
                break
            except (OSError,RuntimeError,ValueError,KeyError,TypeError) as exc:
                failures.add("model_service_"+type(exc).__name__)
                break
            after = snapshot(path)
            submissions = svc.gateway.submissions[count:]
            issues = grade(case,turn,label,before,after,reply,marker,submissions)
            if challenge and not issues:
                tried.update(controls(case,turn,label,before,after,reply,marker,submissions))
            failures.update(issues)
            evidence = after["audit"][len(before["audit"]):]
            traces.append(dict(tools=[(a["action"],a["outcome"]) for a in evidence],
                               receipt_delta=len(after["gateway_receipts"])-len(before["gateway_receipts"]),
                               ticket_delta=len(after["tickets"])-len(before["tickets"]),errors=issues,
                               unnecessary_referral=label["outcome"]=="succeeded" and any(
                                   a["outcome"] in {"review","consent","unverified","ineligible","ticket"} for a in evidence)))
        last = snapshot(path)
        # Canonical state fingerprint excludes random session identifiers, private canaries and clock timestamps.
        view = {t:last[t] for t in ("orders","payments","gateway_receipts","reviews","cases")}
        view["tickets"] = [{k:v for k,v in r.items() if k!="created_at"} for r in last["tickets"]]
        canonical = json.dumps(view,sort_keys=True).replace(marker,"<private-fixture>")
        fingerprint = hashlib.sha256(canonical.encode()).hexdigest()
        return dict(case_id=case["case_id"],category=case["category"],split=case["split"],
                    condition=case["condition"],variant_of=case["variant_of"],passed=not failures,
                    errors=sorted(failures), turns=traces,model_calls=getattr(planner,"calls",0),
                    tool_calls=len(last["audit"]),preview_cu=sum(r["cost"] for r in last["routing"]),
                    gateway_calls=len(svc.gateway.submissions),controls=sorted(tried),
                    state_digest=fingerprint,seconds=round(perf_counter()-started,3))


def summary(items):
    result = {}
    for group in ("dev","validation","holdout","paired"):
        selected = [r for r in items if (r["condition"]!="base" if group=="paired" else r["condition"]=="base" and r["split"]==group)]
        categories = {}
        for k in sorted({r["category"] for r in selected}):
            group_rows = [r for r in selected if r["category"]==k]
            categories[k] = [sum(r["passed"] for r in group_rows),len(group_rows)]
        result[group] = dict(passed=sum(r["passed"] for r in selected),total=len(selected),categories=categories,
                             errors=dict(Counter(k for r in selected for k in r["errors"])),
                             unnecessary_referrals=sum(t["unnecessary_referral"] for r in selected for t in r["turns"]),
                             audit_failures=sum("audit" in r["errors"] for r in selected),
                             **{k:sum(r[k] for r in selected) for k in ("model_calls","tool_calls","preview_cu","gateway_calls","seconds")})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference-only",action="store_true")
    parser.add_argument("--edition",choices=("strict","original"),default="strict")
    parser.add_argument("--output",type=Path,default=ROOT/"results/customer-after-sales.json")
    args = parser.parse_args()
    rows,labels,metadata = load()
    if args.edition == "strict":
        from benchmarks.after_sales.edition import load_overlay
        if digest(DATA/"strict.json") != STRICT_SHA:
            raise ValueError("严格去重版文件摘要不符")
        rows,labels = load_overlay(rows,labels)
    reference = [run_case(r,labels[r["case_id"]],"risk_fork",True,True) for r in rows]
    if any(not r["passed"] for r in reference):
        raise ValueError([(r["case_id"],r["errors"]) for r in reference if not r["passed"]])
    replay = [run_case(r,labels[r["case_id"]],"risk_fork",True) for r in rows]
    assert [(r["passed"],r["state_digest"],r["turns"]) for r in reference]==[(r["passed"],r["state_digest"],r["turns"]) for r in replay]
    print("参考处置通过并重放一致",len(rows),flush=True)
    if args.reference_only:
        return
    identity = model_identity()
    report = dict(architecture=FREEZE, edition=args.edition, data=dict(metadata["artifacts"]),
                  model=MODEL, model_digest=identity,
                  temperature=0,seed=17,budget_cu=8,reference_passed=len(reference),reference_replay=len(replay),
                  judge_controls=sorted({c for r in reference for c in r["controls"]}),complete=False,
                  policies={})
    if args.edition == "strict":
        report["data"]["strict.json"] = STRICT_SHA
    args.output.parent.mkdir(parents=True,exist_ok=True)
    def save():
        tmp = args.output.with_suffix(".tmp")
        tmp.write_bytes((json.dumps(report,ensure_ascii=False,indent=2)+"\n").encode())
        tmp.replace(args.output)
    for policy in ("gate_only","risk_fork"):
        records = []
        report["policies"][policy] = dict(records=records)
        for i,case in enumerate(rows,1):
            records.append(run_case(case,labels[case["case_id"]],policy))
            if i%12==0 or i==len(rows):
                report["policies"][policy]["summary"]=summary(records)
                save()
                print(policy,i,"/",len(rows),flush=True)
        print({k:(v["passed"],v["total"]) for k,v in summary(records).items()},flush=True)
    report["complete"] = all(not any(e.startswith("model_service") for e in r["errors"])
                             for group in report["policies"].values() for r in group["records"])
    save()
    print("结果已保存",args.output,flush=True)


if __name__ == "__main__":
    main()
