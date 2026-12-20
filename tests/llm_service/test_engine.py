"""Check the engine API at its wire boundary, without a model or network."""

import json
from typing import Any

import pytest


def response(text: str, finish: str = "stop") -> dict[str, Any]:
    return {
        "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": finish}],
        "timings": {
            "prompt_n": 200,
            "predicted_n": 30,
            "prompt_ms": 20500.0,
            "predicted_ms": 7800.0,
        },
        "usage": {"prompt_tokens": 200, "completion_tokens": 30, "total_tokens": 230},
    }


def test_rate_and_total_time_are_separate_and_invalid_copy_is_not_a_success() -> None:
    from local_llm.cases import workload
    from local_llm.engine import decode

    task = workload()[0]
    result = decode(task, response('{"keep":[2]}'), 30.0)
    assert result.output == {"keep": [2]} and result.error is None
    assert (result.prompt_tokens, result.output_tokens, result.seconds) == (200, 30, 30)
    assert result.prompt_ms == 20500 and result.output_ms == 7800
    for raw, reason in [('{"keep":[2]}', "length"), ("secret", "stop"), ('{"keep":[55]}', "stop")]:
        broken = decode(task, response(raw, reason), 20)
        assert broken.error and broken.output is None and "secret" not in broken.error


def test_missing_usage_cannot_produce_misleading_statistics() -> None:
    from local_llm.cases import workload
    from local_llm.engine import decode

    bad = response('{"keep":[]}')
    del bad["usage"]
    with pytest.raises(RuntimeError, match="response"):
        decode(workload()[0], bad, 2.0)


def test_request_is_bounded_uses_local_chat_and_does_not_echo_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from local_llm import engine
    from local_llm.cases import workload

    class Server:
        status = 200

        def __init__(self, host: str, port: int, timeout: float):
            assert (host, port) == ("127.0.0.1", 8080) and 0 < timeout <= 600

        def request(self, method: str, url: str, body: bytes, headers: dict[str, str]) -> None:
            data = json.loads(body)
            assert method == "POST" and url == "/v1/chat/completions"
            assert not data["chat_template_kwargs"]["enable_thinking"]
            assert not data["cache_prompt"] and data["max_tokens"] <= 256
            assert data["response_format"]["schema"]["required"] == ["keep"]

        def getresponse(self) -> "Server":
            return self

        def read(self, amt: int) -> bytes:
            if self.status == 200:
                return json.dumps(response('{"keep":[2]}')).encode()
            return b'{"error":{"message":"hidden-user-content"}}'

        def close(self) -> None:
            pass

    monkeypatch.setattr(engine, "HTTPConnection", Server)
    assert engine.generate(workload()[0]).output == {"keep": [2]}
    Server.status = 400
    with pytest.raises(RuntimeError, match="400") as exc:
        engine.generate(workload()[0])
    assert "hidden-user-content" not in str(exc.value)
    Server.status = 503
    with pytest.raises(RuntimeError, match="503") as exc:
        engine.generate(workload()[0])
    assert "--context" not in str(exc.value)


def test_telemetry_records_extremes_and_missing_counters_do_not_mean_zero(tmp_path: Any) -> None:
    from local_llm.metrics import Measurements

    data = Measurements()
    data.sample(123, root=tmp_path)
    assert data.peak_rss_mib is None and data.max_temp_c is None
    proc = tmp_path / "proc"
    (proc / "123").mkdir(parents=True)
    thermal = tmp_path / "sys/class/thermal/thermal_zone0"
    thermal.mkdir(parents=True)
    (thermal / "temp").write_text("60100\n")
    (proc / "123/status").write_text("Name:\tllama\nVmHWM:\t 1024000 kB\n")
    (proc / "meminfo").write_text("MemAvailable:    512000 kB\n")
    (proc / "vmstat").write_text("pswpin 20\npswpout 1000\n")
    data.sample(123, root=tmp_path)
    (thermal / "temp").write_text("50100\n")
    (proc / "meminfo").write_text("MemAvailable:  1024000 kB\n")
    (proc / "vmstat").write_text("pswpin 20\npswpout 1020\n")
    data.sample(123, root=tmp_path)
    assert data.peak_rss_mib == 1000 and data.max_temp_c == 60.1
    assert data.min_available_mib == 500 and data.swap_pages == 20
