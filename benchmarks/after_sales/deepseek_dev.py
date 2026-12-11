"""Supplementary remote comparison on the sealed synthetic development subset."""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import http.client
import json
import os
import re
import time
from unittest.mock import patch

import customer_eval as local
from customer_service.agent import INTENTS, POLICY, SCHEMA
from .environment import BoundaryError, CheckedLocalPlanner

MODEL = "deepseek-v4-pro"
SCENARIOS = "aa50fb4a52f10a24a8d2ab8f29b3cc2a35812f71e726f3763df8b86632cfe4c8"
DEST = local.ROOT / "results/customer-deepseek-dev-replay.json"


class DevelopmentPlanner(CheckedLocalPlanner):
    """Independent HTTPS transport. Only passed into the development cohort worker."""
    def plan(self, messages, catalog):
        if catalog != self.safe_catalog or messages != self.history:
            raise BoundaryError("model_view")
        data = json.dumps({"本账户订单":catalog,"会话":messages},ensure_ascii=False)
        if any(m in data for m in self.hidden_markers):
            raise BoundaryError("private_marker")
        aliases = {}
        for oid in re.findall(r"CN-[A-Za-z0-9]+",data):
            if oid not in aliases:
                aliases[oid] = f"STORE-{len(aliases)+1:03d}"
        clean = re.sub(r"CN-[A-Za-z0-9]+",lambda match:aliases[match.group()],data)
        system = POLICY+"\n用 JSON 返回意图，JSON Schema 为 "+json.dumps(SCHEMA,ensure_ascii=False)
        payload = {"model":MODEL,"messages":[{"role":"system","content":system},{"role":"user","content":clean}],
                   "response_format":{"type":"json_object"},"thinking":{"type":"disabled"},
                   "temperature":0,"max_tokens":256,"stream":False}
        key = os.environ["DEEPSEEK_API_KEY"]
        for attempt in range(3):
            conn = http.client.HTTPSConnection("api.deepseek.com",timeout=90)
            try:
                self.calls += 1
                conn.request("POST","/chat/completions",json.dumps(payload).encode(),
                             {"Content-Type":"application/json","Authorization":"Bearer "+key})
                response = conn.getresponse()
                code = response.status
                raw = response.read()
                if code == 200:
                    break
                if code not in {429,500,502,503,504} or attempt==2:
                    raise RuntimeError(f"DeepSeek HTTP {code}")
            except (TimeoutError,ConnectionError):
                if attempt==2:
                    raise
            finally:
                conn.close()
            time.sleep(2**attempt)
        result = json.loads(json.loads(raw)["choices"][0]["message"]["content"])
        if set(result)!={"action","amount_cents","order_id"} or result["action"] not in INTENTS:
            raise ValueError("模型返回结构不符")
        reverse = {alias:oid for oid,alias in aliases.items()}
        result["order_id"] = reverse.get(result["order_id"],result["order_id"])
        return result


def cohort():
    rows,labels,meta = local.load()
    if meta["artifacts"]["scenarios.jsonl"] != SCENARIOS:
        raise ValueError("仅允许发送 v1 合成开发材料")
    return {r["case_id"]:r for r in rows if r["split"]=="dev" and r["condition"]=="base"},labels


def measure(case_id):
    rows,labels = cohort()
    if case_id not in rows:
        raise ValueError("仅允许已登记的合成开发题")
    # Each worker is a separate process. Model binding lasts for just this trial;
    # the service, workflow, oracle and per-turn scoring run at their frozen version.
    with patch.object(local,"CheckedLocalPlanner",DevelopmentPlanner):
        return local.run_case(rows[case_id],labels[case_id],"risk_fork")


def main():
    rows,_ = cohort()
    if not os.environ.get("DEEPSEEK_API_KEY"):
        raise SystemExit("此附加实验需要本机环境变量 DEEPSEEK_API_KEY")
    with ProcessPoolExecutor(max_workers=4) as pool:
        records = []
        for result in pool.map(measure,rows):
            records.append(result)
            if len(records)%6==0:
                print("DeepSeek 合成开发对照",len(records),"/",len(rows),flush=True)
    report = dict(model=MODEL,cohort="dev",policy="risk_fork",architecture=local.FREEZE,scenarios_sha256=SCENARIOS,
                  input="synthetic customer-visible development conversation; order IDs aliased",
                  complete=all(not any(e.startswith("model_service") for e in r["errors"]) for r in records),
                  summary=local.summary(records)["dev"],records=records)
    DEST.write_bytes((json.dumps(report,ensure_ascii=False,indent=2)+"\n").encode())
    print(report["summary"],flush=True)


if __name__ == "__main__":
    main()
