"""Artifact file store (architecture §4.4): written once, read-only, never overwritten, re-hashed on load (V14)."""

import hashlib
import os
import stat

import pytest

from medrag.artifacts.identity import new_event_id
from medrag.storage.files import ArtifactFileStore, FileIntegrityError, StoredFile, artifact_path

ID = "6be17c90-5878-5945-83b4-e0fa604aa006"


@pytest.fixture
def store(settings):
    return ArtifactFileStore(settings.data_dir)


def make_writable(path):
    path.chmod(path.stat().st_mode | stat.S_IWUSR)


def test_artifact_paths():
    assert artifact_path("parses", ID, ".json") == f"artifacts/parses/{ID}.json"
    assert artifact_path("embeddings", ID, ".chunks.json") == f"artifacts/embeddings/{ID}.chunks.json"
    for bad in [("Parses", ID, ".json"), ("parses", "not-a-uuid", ".json"), ("parses", ID, "json"),
                ("parses", ID.upper(), ".json"), ("../x", ID, ".json")]:
        with pytest.raises(ValueError):
            artifact_path(*bad)


def test_put_bytes_writes_hashes_and_marks_read_only(store):
    data = "Докling JSON".encode()
    stored = store.put_bytes(artifact_path("parses", ID, ".json"), data)
    assert stored == StoredFile(f"artifacts/parses/{ID}.json", hashlib.sha256(data).hexdigest(), len(data))
    path = store.absolute(stored.path)
    assert path.read_bytes() == data
    assert not os.access(path, os.W_OK)
    assert [p.name for p in path.parent.iterdir()] == [path.name]  # no temporary file left behind


def test_put_file_streams_a_copy(store, tmp_path):
    source = tmp_path / "vectors.npy"
    source.write_bytes(os.urandom(3 << 20))
    stored = store.put_file(artifact_path("embeddings", ID, ".npy"), source)
    assert store.absolute(stored.path).read_bytes() == source.read_bytes()


def test_storing_the_same_content_again_is_a_no_op(store):
    relative = artifact_path("parses", ID, ".json")
    assert store.put_bytes(relative, b"same") == store.put_bytes(relative, b"same")


def test_different_content_is_never_written_over_an_existing_file(store):
    relative = artifact_path("parses", ID, ".json")
    store.put_bytes(relative, b"original")
    with pytest.raises(FileIntegrityError, match="never overwritten"):
        store.put_bytes(relative, b"different")
    assert store.absolute(relative).read_bytes() == b"original"
    assert len(list(store.absolute(relative).parent.iterdir())) == 1


def test_verify_and_read_detect_changed_files(store):
    stored = store.put_bytes(artifact_path("parses", ID, ".json"), b"original content")
    assert store.verify(stored) == store.absolute(stored.path)
    assert store.read_bytes(stored) == b"original content"

    path = store.absolute(stored.path)
    make_writable(path)
    path.write_bytes(b"tampered content")  # same size, different bytes
    with pytest.raises(FileIntegrityError, match="does not match its recorded hash"):
        store.verify(stored)
    with pytest.raises(FileIntegrityError):
        store.read_bytes(stored)

    path.write_bytes(b"short")
    with pytest.raises(FileIntegrityError, match="bytes"):
        store.verify(stored)

    path.unlink()
    with pytest.raises(FileIntegrityError, match="missing"):
        store.verify(stored)


@pytest.mark.parametrize(
    "bad",
    ["../outside.json", "artifacts/../../outside.json", "pdfs/book.pdf", "/abs/artifacts/x.json",
     "artifacts\\parses\\x.json", "C:/artifacts/x.json"],
)
def test_paths_outside_the_store_are_rejected(store, bad):
    with pytest.raises(ValueError):
        store.absolute(bad)


def test_failed_write_leaves_nothing_behind(store, tmp_path):
    missing_source = tmp_path / "does-not-exist.npy"
    relative = artifact_path("embeddings", new_event_id(), ".npy")
    with pytest.raises(FileNotFoundError):
        store.put_file(relative, missing_source)
    assert list(store.absolute(relative).parent.iterdir()) == []
