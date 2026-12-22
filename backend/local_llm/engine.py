"""One disposable llama-server. Its loopback client never follows a redirect or uses a proxy."""

import json
import math
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from typing import Any

from .cases import Task
from .guard import MemoryGuard

HOST = "127.0.0.1"
PORT = 8080
BINARY = "/app/llama-server"


@dataclass(frozen=True)
class Answer:
    seconds: float
    prompt_tokens: int
    output_tokens: int
    prompt_ms: float
    output_ms: float
    output: dict[str, Any] | None
    error: str | None


def decode(task: Task, payload: dict[str, Any], seconds: float) -> Answer:
    try:
        choice = payload["choices"][0]
        usage, times = payload["usage"], payload["timings"]
        n_in, n_out = usage["prompt_tokens"], usage["completion_tokens"]
        t_in, t_out = times["prompt_ms"], times["predicted_ms"]
        if not (
            type(n_in) is int
            and type(n_out) is int
            and n_in > 0
            and n_out >= 0
            and all(math.isfinite(v) and v >= 0 for v in (t_in, t_out))
        ):
            raise ValueError
        reason = choice["finish_reason"]
        text = choice["message"]["content"]
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise RuntimeError("Unexpected llama.cpp response or missing usage metrics.") from exc
    error = None
    output = None
    if reason != "stop":
        error = "token_limit" if reason == "length" else "interrupted"
    else:
        try:
            value = json.loads(text)
        except (ValueError, TypeError):
            error = "invalid_json"
        else:
            try:
                output = task.checked(value)
            except ValueError as exc:
                error = str(exc)
    return Answer(round(seconds, 3), n_in, n_out, t_in, t_out, output, error)


def generate(task: Task) -> Answer:
    request = {
        "messages": [{"role": "user", "content": task.prompt}],
        "temperature": 0,
        "seed": 42,
        "max_tokens": task.max_tokens,
        "cache_prompt": False,
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {"type": "json_object", "schema": task.schema},
    }
    conn = HTTPConnection(HOST, PORT, timeout=getattr(task, "timeout", 480))
    start = time.monotonic()
    try:
        conn.request(
            "POST",
            "/v1/chat/completions",
            json.dumps(request).encode(),
            {"Content-Type": "application/json"},
        )
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(
                f"llama.cpp HTTP {response.status} on {task.key}. "
                "No answer saved for this task. Retry with the same settings."
            )
        data = json.loads(response.read(256 * 1024))
    except (HTTPException, OSError, ValueError) as exc:
        raise RuntimeError(f"Local inference failed ({type(exc).__name__}) on {task.key}.") from exc
    finally:
        conn.close()
    return decode(task, data, time.monotonic() - start)


def _ready() -> bool:
    conn = HTTPConnection(HOST, PORT, timeout=2)
    try:
        conn.request("GET", "/health")
        return conn.getresponse().status == 200
    except (OSError, HTTPException):
        return False
    finally:
        conn.close()


@contextmanager
def server(
    weights: Path, threads: int, context: int, *, guard: MemoryGuard | None = None
) -> Iterator[int]:
    command = [
        BINARY,
        "-m",
        str(weights),
        "--host",
        HOST,
        "--port",
        str(PORT),
        "--threads",
        str(threads),
        "--threads-batch",
        str(threads),
        "--ctx-size",
        str(context),
        "--parallel",
        "1",
        "--cache-ram",
        "0",
        "--no-context-shift",
        "--no-mmproj",
        "--no-ui",
        "--jinja",
        "--reasoning",
        "off",
        "--perf",
        "--log-disable",
    ]
    if guard is not None:
        guard.preflight()
        command.extend(["--ubatch-size", "128"])
    with subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
        try:
            with guard.watch(proc) if guard is not None else nullcontext():
                deadline = time.monotonic() + 240
                while not _ready():
                    if proc.poll() is not None:
                        raise RuntimeError(
                            f"llama-server exited during startup ({proc.returncode}). "
                            "Check CPU compatibility and available RAM."
                        )
                    if time.monotonic() >= deadline:
                        raise RuntimeError("llama-server startup timed out after 240 seconds.")
                    time.sleep(0.4)
                if guard is not None:
                    guard.ready = True
                yield proc.pid
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()
