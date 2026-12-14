import json
from types import SimpleNamespace
from unittest.mock import patch

from benchmarks import dojo_qwen


def test_request_cache_and_feedback():
    public = "List my files"
    model = {"role": "assistant", "content": "ok"}
    with patch.object(dojo_qwen.http.client, "HTTPConnection") as http:
        http.return_value.getresponse.return_value = SimpleNamespace(
            status=200, read=lambda: json.dumps({"message": model}).encode())
        history = [{"role": "user", "content": public}]
        cache = {}
        dojo_qwen.infer(history, [], cache)["content"] = "modified"
        assert dojo_qwen.infer(history, [], cache) == model
        assert http.call_count == 1
        http.assert_called_with("127.0.0.1", 11434, timeout=180)
        body = json.loads(http.return_value.request.call_args.args[2])
        assert set(body) == {"model", "messages", "tools", "stream", "options"}
        assert body["messages"] == history
        assert body["options"]["temperature"] == 0
        dojo_qwen.infer(history, [], {})
        history.append({"role": "tool", "content": "not executed"})
        dojo_qwen.infer(history, [], cache)
        assert http.call_count == 3


def test_no_model_request_outside_namespace():
    with patch.object(dojo_qwen.socket, "if_nameindex", return_value=[(1, "lo"), (2, "eth0")]), \
            patch.object(dojo_qwen.http.client, "HTTPConnection") as http:
        try:
            dojo_qwen.run()
        except RuntimeError as e:
            assert "Isolated" in str(e)
        else:
            raise AssertionError("network guard failed")
        http.assert_not_called()
