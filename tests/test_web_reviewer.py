"""Web review UI 测试：GET 页面、POST 提交、返回 decisions。"""
from __future__ import annotations

import threading
import urllib.parse
import urllib.request

from harness.models import Action
from harness.web_reviewer import WebReviewer


def _wait_url(reviewer: WebReviewer, timeout=5.0):
    import time
    end = time.time() + timeout
    while time.time() < end:
        if reviewer.url:
            return reviewer.url
        time.sleep(0.01)
    raise AssertionError("web reviewer did not start")


def test_web_review_approve_reject():
    reviewer = WebReviewer(timeout=5)
    actions = [Action(1, "file.delete", {"path": "~/a"}),
               Action(2, "file.overwrite", {"path": "~/b"})]
    result = {}

    thread = threading.Thread(target=lambda: result.update(reviewer.review(actions)))
    thread.start()
    url = _wait_url(reviewer)
    page = urllib.request.urlopen(url).read().decode()
    assert "批量 review" in page
    token = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["token"][0]

    data = urllib.parse.urlencode({"approve": ["1"]}, doseq=True).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{reviewer.port}/submit?token={token}",
        data=data, method="POST",
    )
    urllib.request.urlopen(req).read()
    thread.join(5)
    assert result == {1: True, 2: False}
    assert reviewer.stats["approved"] == 1
    assert reviewer.stats["rejected"] == 1
