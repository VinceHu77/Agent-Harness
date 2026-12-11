import http.client

import pytest

import customer_eval
from benchmarks.after_sales.environment import BoundaryError, CheckedLocalPlanner


def test_dataset_views_and_manifests():
    rows, labels, meta = customer_eval.load()
    assert len(rows)==88 and len(meta["upstream_sha256"])==3
    for row in rows:
        keys = set(row)
        assert not keys.intersection({"outcome","reference_actions","judge_token","plan"})
        label = labels[row["case_id"]]
        assert all(t["judge_token"] not in str(row) for t in label)


def test_strict_cross_split_overlap():
    from benchmarks.after_sales.edition import load_overlay, overlaps
    rows,labels,_ = customer_eval.load()
    strict, expected = load_overlay(rows,labels)
    assert customer_eval.digest(customer_eval.DATA/"strict.json")==customer_eval.STRICT_SHA
    assert len(overlaps([r for r in rows if not r["variant_of"]]))==3
    assert len(strict)==len(expected)==88
    assert not overlaps([r for r in strict if not r["variant_of"]])


@pytest.mark.parametrize("violation",["catalog","history","judge_marker"])
def test_serialized_boundary_fails_before_network(monkeypatch,violation):
    def no_network(*args, **kwargs):
        pytest.fail("隐私检查应先于网络调用")
    monkeypatch.setattr(http.client.HTTPConnection,"request",no_network)
    catalog = [{"id":"o","items":["本子"]}]
    messages = [{"role":"user","content":"查询订单"}]
    planner = CheckedLocalPlanner(catalog,["JUDGE-ONLY"])
    planner.history = messages.copy()
    if violation=="catalog":
        catalog = catalog+[{"id":"x","items":["其他账户商品"]}]
    elif violation=="history":
        messages = messages+[{"role":"user","content":"未发送过的消息"}]
    else:
        messages[0]["content"] = "JUDGE-ONLY"
    with pytest.raises(BoundaryError):
        planner.plan(messages,catalog)
