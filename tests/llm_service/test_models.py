"""A partial transfer must never look like a model, including across restarts."""

import hashlib
from pathlib import Path

import pytest


def test_catalogue_is_pinned_and_identifies_the_files() -> None:
    from local_llm.models import MODELS

    assert len(MODELS) == 3
    assert sum(m.size for m in MODELS) == 3505565184
    for m in MODELS:
        assert m.url.startswith("https://huggingface.co/")
        assert len(m.url.split("/resolve/")[1].split("/")[0]) == 40
        assert m.url.endswith(m.filename)
        assert len(bytes.fromhex(m.digest)) == 32


def test_resume_and_cache_revalidate_the_bytes(tmp_path: Path) -> None:
    from local_llm.models import Model, obtain, verify

    blob = b"GGUF example"
    model = Model(
        "lab", "lab/test", "abcd", "file.gguf", len(blob), hashlib.sha256(blob).hexdigest()
    )
    path = tmp_path / "file.gguf"
    partial = tmp_path / "file.gguf.part"
    partial.write_bytes(b"GGUF")

    def finish(url: str, target: Path) -> None:
        assert url == "https://huggingface.co/lab/test/resolve/abcd/file.gguf"
        with target.open("ab") as f:
            f.write(b" example")

    obtain(tmp_path, model, transfer=finish)
    assert path.read_bytes() == blob and not partial.exists()
    obtain(tmp_path, model, transfer=finish)
    path.write_bytes(b"GXXF example")
    with pytest.raises(ValueError, match="SHA-256"):
        verify(tmp_path, model)
    with pytest.raises(ValueError, match="SHA-256"):
        obtain(tmp_path, model, transfer=finish)
    assert path.read_bytes() == b"GXXF example"


def test_invalid_or_short_transfer_does_not_publish_weights(tmp_path: Path) -> None:
    from local_llm.models import Model, obtain

    model = Model("lab", "lab/test", "abcd", "test.gguf", 9, "0" * 64)

    def transfer(url: str, target: Path) -> None:
        target.write_bytes(b"truncated")

    with pytest.raises(ValueError, match="SHA-256"):
        obtain(tmp_path, model, transfer=transfer)
    assert not (tmp_path / "test.gguf").exists()
    assert not (tmp_path / "test.gguf.part").exists()


def test_resume_needs_only_the_missing_bytes(tmp_path: Path) -> None:
    from local_llm.models import Model, bytes_needed

    m = Model("trial", "trial/test", "abcd", "demo.gguf", 100, "0" * 64)
    assert bytes_needed(tmp_path, m) == 100
    (tmp_path / "demo.gguf.part").write_bytes(b"x" * 80)
    assert bytes_needed(tmp_path, m) == 20
    (tmp_path / "demo.gguf").write_bytes(b"x" * 100)
    assert bytes_needed(tmp_path, m) == 0
