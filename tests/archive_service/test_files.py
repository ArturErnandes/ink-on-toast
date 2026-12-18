from pathlib import Path

import pytest

from archive.files import ArchiveError, Manuscript
from common.edition import load_issue


def test_snapshot_is_self_contained_and_keeps_the_exact_input(
    manuscript: Path, tmp_path: Path
) -> None:
    raw = manuscript.read_bytes()
    art = manuscript.parent / "art/lynx.svg"
    original = art.read_bytes()
    (art.parent / "personal.svg").write_bytes(b"private")
    (art.parent / ".env").write_bytes(b"secret")
    source = Manuscript.read(manuscript)
    folder = tmp_path / "copy"
    manuscript.unlink()
    art.write_bytes(b"changed")
    source.save(folder, 12)
    assert (folder / "original.json").read_bytes() == raw
    assert (folder / "art/lynx.svg").read_bytes() == original
    assert list((folder / "art").iterdir()) == [folder / "art/lynx.svg"]
    assert load_issue(folder / "issue.json").number == 12
    assert Manuscript.restore(folder, 12, source.digest).digest == source.digest


def test_existing_number_is_an_assertion_not_an_override(tmp_path: Path) -> None:
    source = Manuscript.read(Path("examples/003/issue.json"))
    with pytest.raises(ArchiveError):
        source.save(tmp_path / "wrong", 1)
    source.save(tmp_path / "right", 3)
    assert load_issue(tmp_path / "right/issue.json").number == 3


@pytest.mark.parametrize("filename", ["original.json", "issue.json", "art/lynx.svg"])
def test_changed_snapshot_is_rejected(manuscript: Path, tmp_path: Path, filename: str) -> None:
    source = Manuscript.read(manuscript)
    folder = tmp_path / "copy"
    source.save(folder, 1)
    with (folder / filename).open("ab") as out:
        out.write(b"  ")
    with pytest.raises(ArchiveError):
        Manuscript.restore(folder, 1, source.digest)


@pytest.mark.parametrize("name", ["incoming.json", "art", "art/lynx.svg"])
def test_linked_inputs_are_not_archived(manuscript: Path, tmp_path: Path, name: str) -> None:
    path = manuscript.parent / name
    other = path.rename(tmp_path / "outside")
    path.symlink_to(other)
    with pytest.raises(ArchiveError):
        Manuscript.read(manuscript)


@pytest.mark.parametrize("bad", [b'{"number":1,"number":2}', b'{"stories":"private note"}', b"[]"])
def test_bad_input_is_rejected_without_leaking_details(manuscript: Path, bad: bytes) -> None:
    if b"number" in bad:
        bad = manuscript.read_bytes().replace(b"{", b'{"number":1,"number":2,', 1)
    manuscript.write_bytes(bad)
    with pytest.raises(ArchiveError) as error:
        Manuscript.read(manuscript)
    assert "private note" not in str(error.value)
