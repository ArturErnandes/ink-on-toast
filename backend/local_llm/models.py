"""Immutable GGUF catalogue. Only the explicit host preparation step downloads files."""

import hashlib
import logging
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from common.logger import setup_logging

log = logging.getLogger("llm.models")


@dataclass(frozen=True)
class Model:
    key: str
    repo: str
    revision: str
    filename: str
    size: int
    digest: str

    @property
    def url(self) -> str:
        return f"https://huggingface.co/{self.repo}/resolve/{self.revision}/{self.filename}"


MODELS = (
    Model(
        "qwen25",
        "Qwen/Qwen2.5-1.5B-Instruct-GGUF",
        "91cad51170dc346986eccefdc2dd33a9da36ead9",
        "qwen2.5-1.5b-instruct-q4_k_m.gguf",
        1117320736,
        "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e",
    ),
    Model(
        "vikhr",
        "Vikhrmodels/QVikhr-3-1.7B-Instruction-noreasoning-GGUF",
        "f110f16bba76d25148374ca017e659343defe583",
        "QVikhr-3-1.7B-Instruction-noreasoning-Q4_K_M.gguf",
        1107408608,
        "425495de8462e63c98aae4e18561fa1fc7e153fa218e3067a5b39753258b48f2",
    ),
    Model(
        "qwen35",
        "unsloth/Qwen3.5-2B-GGUF",
        "f6d5376be1edb4d416d56da11e5397a961aca8ae",
        "Qwen3.5-2B-Q4_K_M.gguf",
        1280835840,
        "aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223",
    ),
)


def _check(path: Path, model: Model) -> None:
    if path.is_symlink() or not path.is_file() or path.stat().st_size != model.size:
        raise ValueError(f"{model.key}: missing or incomplete GGUF. Run prepare.")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != model.digest:
            raise ValueError(f"{model.key}: SHA-256 mismatch for {path.name}.")


def verify(directory: Path, model: Model) -> Path:
    path = directory / model.filename
    _check(path, model)
    return path


def _download(url: str, part: Path) -> None:
    # Redirect URLs can contain signed credentials. Keep curl's output out of the log.
    args = [
        "curl",
        "-q",
        "--http1.1",
        "--fail",
        "--location",
        "--proto",
        "=https",
        "--retry",
        "3",
        "--connect-timeout",
        "20",
        "--max-time",
        "5400",
        "--speed-time",
        "90",
        "--speed-limit",
        "4096",
        "--silent",
        "--write-out",
        "%{http_code}",
        "--continue-at",
        "-",
        "-o",
        str(part),
        url,
    ]
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        try:
            while True:
                try:
                    output, _ = proc.communicate(timeout=15)
                    code = proc.returncode
                    break
                except subprocess.TimeoutExpired:
                    size = part.stat().st_size if part.exists() else 0
                    log.info("%s · %.1f MiB downloaded", part.name, size / 2**20)
        finally:
            if proc.poll() is None:
                proc.terminate()
    if code:
        status = output.decode("ascii", errors="replace").strip()
        details = f"HTTP {status}, " if status.isdigit() and status != "000" else ""
        action = "Rerun prepare to resume."
        if code == 33:
            action = "Resume not supported. Move the partial file aside and rerun prepare."
        raise ValueError(f"{part.name}: {details}curl exit {code}. {action}")


def obtain(
    directory: Path, model: Model, *, transfer: Callable[[str, Path], None] = _download
) -> None:
    path = directory / model.filename
    part = directory / (model.filename + ".part")
    if path.exists() or path.is_symlink():
        _check(path, model)
        return
    if part.is_symlink():
        raise ValueError("Refusing to write through a symlink.")
    if not part.exists() or part.stat().st_size < model.size:
        transfer(model.url, part)
    try:
        _check(part, model)
    except ValueError:
        if part.is_file() and part.stat().st_size >= model.size:
            part.unlink()
        raise
    part.replace(path)


def bytes_needed(directory: Path, model: Model) -> int:
    if (directory / model.filename).exists():
        return 0
    part = directory / (model.filename + ".part")
    if part.is_file() and not part.is_symlink():
        return max(0, model.size - part.stat().st_size)
    return model.size


def prepare(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    needed = sum(bytes_needed(directory, m) for m in MODELS)
    free = shutil.disk_usage(directory).free
    log.info("Free %.1f GiB · weights up to %.1f GiB", free / 2**30, needed / 2**30)
    if free < needed + 512 * 2**20:
        raise ValueError("Not enough disk space for weights and 512 MiB of headroom.")
    for index, model in enumerate(MODELS, 1):
        log.info(
            "[%d/%d] %s · %.1f MiB · download or verify",
            index,
            len(MODELS),
            model.key,
            model.size / 2**20,
        )
        obtain(directory, model)
        log.info("%s · SHA-256 OK", model.key)


if __name__ == "__main__":
    setup_logging(stderr_only=True)
    try:
        prepare(Path("data/llm/models"))
    except (ValueError, OSError) as exc:
        log.error("%s", exc)
        sys.exit(1)
