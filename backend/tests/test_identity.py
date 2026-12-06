"""Artifact identity (data-model §3): the rules that make the same content get the same ID on every machine.

The pinned values below must never change. If one of these tests fails, the hashing scheme changed, and every
artifact ID ever recorded (in both developers' databases) would no longer match its content.
"""

import hashlib
import uuid

import pytest

from medrag.artifacts import identity
from medrag.artifacts.identity import (
    artifact_id,
    canonical_json,
    chunk_id,
    content_hash,
    document_id,
    new_event_id,
    question_id,
    recipe_fingerprint,
    revision_id,
    sha256_file,
    sha256_source,
    source_hashes,
)

SHA_A = "ab" * 32
SHA_B = "cd" * 32


class TestPinnedValues:
    def test_namespace(self):
        assert str(identity.NAMESPACE) == "61edf1ee-0be0-5e92-8d5a-29f6b65e930a"
        assert identity.NAMESPACE == uuid.uuid5(uuid.NAMESPACE_URL, "medrag:artifacts:v1")

    def test_document_version_id(self):
        hash_ = content_hash("document_version", {}, {"pdf_sha256": SHA_A})
        assert hash_ == "d7f087c4b17c700fcc178d8169c26c75c0d9a687b808af80ef8e3eac691f06ed"
        assert artifact_id("document_version", hash_) == "6be17c90-5878-5945-83b4-e0fa604aa006"

    def test_other_ids(self):
        assert document_id("pato-1") == "13586986-b235-58f4-9980-f0be615164ca"
        assert chunk_id("11111111-1111-5111-8111-111111111111", "22222222-2222-5222-8222-222222222222", 7) == (
            "99c49ceb-41d7-5ac9-98a1-abaa3c4d3893"
        )
        assert question_id("11111111-1111-5111-8111-111111111111", "q001") == "d7c90fff-a411-51da-b23a-e3f01f835fd0"
        assert revision_id("11111111-1111-4111-8111-111111111111", SHA_B) == "a361727e-42eb-5950-8c99-beb4af6e1b9e"

    def test_recipe_fingerprint(self):
        fingerprint = recipe_fingerprint(
            "chunk_set", 1, {"max_tokens": 512}, {"parses": ["x"]}, {"medrag/a.py": "ef" * 32}, {"docling": "2.154.0"}
        )
        assert fingerprint == "bf4515b7666934384b95501171625741fb6fe2e7a7cef5ec3e214d1b65e5dae2"


class TestCanonicalJson:
    def test_form(self):
        # sorted keys, no whitespace, non-ASCII text kept as UTF-8 (not \u escapes)
        assert canonical_json({"b": [1, 2.5, "ћ"], "a": None}).encode("utf-8") == b'{"a":null,"b":[1,2.5,"\xd1\x9b"]}'

    def test_key_order_does_not_matter(self):
        assert canonical_json({"x": 1, "y": {"b": 2, "a": 1}}) == canonical_json({"y": {"a": 1, "b": 2}, "x": 1})

    @pytest.mark.parametrize("bad", [float("nan"), float("inf"), {"a": [1, float("-inf")]}])
    def test_non_finite_numbers_rejected(self, bad):
        with pytest.raises(ValueError, match="non-finite"):
            canonical_json(bad)

    def test_non_string_keys_rejected(self):
        # json.dumps would silently turn 1 into "1", so {1: x} and {"1": x} would collide
        with pytest.raises(TypeError, match="keys must be strings"):
            canonical_json({1: "x"})

    def test_text_is_not_unicode_normalized(self):
        composed, decomposed = "ѓ", "ѓ"  # ѓ as one code point vs г + combining accent
        assert canonical_json(composed) != canonical_json(decomposed)


class TestArtifactIds:
    def test_deterministic_and_a_real_uuid5(self):
        first = artifact_id("chunk_set", SHA_A)
        assert first == artifact_id("chunk_set", SHA_A)
        parsed = uuid.UUID(first)
        assert parsed.version == 5
        assert first == str(uuid.uuid5(identity.NAMESPACE, f"chunk_set:{SHA_A}"))

    def test_type_is_part_of_the_id(self):
        assert artifact_id("chunk_set", SHA_A) != artifact_id("parse", SHA_A)

    def test_parents_are_part_of_the_content_hash(self):
        content = {"chunks_sha256": SHA_A}
        assert content_hash("chunk_set", {"parses": ["p1"]}, content) != content_hash(
            "chunk_set", {"parses": ["p2"]}, content
        )

    def test_content_hash_is_sha256_of_the_canonical_envelope(self):
        expected = hashlib.sha256(
            canonical_json({"type": "parse", "parents": {"document_version": "d"}, "content": {"x": 1}}).encode()
        ).hexdigest()
        assert content_hash("parse", {"document_version": "d"}, {"x": 1}) == expected

    @pytest.mark.parametrize("bad_type", ["chunks", "", "Parse"])
    def test_unknown_type_rejected(self, bad_type):
        with pytest.raises(ValueError, match="unknown artifact type"):
            artifact_id(bad_type, SHA_A)
        with pytest.raises(ValueError, match="unknown artifact type"):
            content_hash(bad_type, {}, {})

    @pytest.mark.parametrize("bad_hash", ["abc", SHA_A.upper(), SHA_A[:-1] + "g", ""])
    def test_malformed_content_hash_rejected(self, bad_hash):
        with pytest.raises(ValueError, match="64 lowercase hex"):
            artifact_id("parse", bad_hash)

    def test_chunk_ids_differ_across_chunk_sets(self):
        assert chunk_id("set-a", "dv", 0) != chunk_id("set-b", "dv", 0)
        assert chunk_id("set-a", "dv", 0) != chunk_id("set-a", "dv", 1)

    def test_event_ids_are_random_uuid4(self):
        first, second = new_event_id(), new_event_id()
        assert first != second
        assert uuid.UUID(first).version == 4


class TestFingerprints:
    BASE = {
        "step": "chunk_set",
        "step_version": 1,
        "params": {"max_tokens": 512},
        "parents": {"parses": ["p1"]},
        "code": {"medrag/ingestion/cleaning.py": SHA_A},
        "libraries": {"docling-core": "2.108.0"},
    }

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("step_version", 2),
            ("params", {"max_tokens": 384}),
            ("parents", {"parses": ["p2"]}),
            ("code", {"medrag/ingestion/cleaning.py": SHA_B}),
            ("libraries", {"docling-core": "2.109.0"}),
        ],
    )
    def test_every_input_changes_the_fingerprint(self, field, value):
        assert recipe_fingerprint(**self.BASE) != recipe_fingerprint(**{**self.BASE, field: value})

    def test_parameter_order_does_not(self):
        a = recipe_fingerprint(**{**self.BASE, "params": {"a": 1, "b": 2}})
        b = recipe_fingerprint(**{**self.BASE, "params": {"b": 2, "a": 1}})
        assert a == b


class TestFileHashes:
    def test_source_hash_ignores_crlf(self, tmp_path):
        # git on Windows checks out CRLF; the same code must fingerprint the same on every machine
        lf, crlf = tmp_path / "lf.py", tmp_path / "crlf.py"
        lf.write_bytes(b"def f():\n    return 1\n")
        crlf.write_bytes(b"def f():\r\n    return 1\r\n")
        assert sha256_source(lf) == sha256_source(crlf)
        assert sha256_file(lf) != sha256_file(crlf)  # raw file hashes (data) do not normalize

    def test_source_hashes_of_real_modules(self):
        hashes = source_hashes(["medrag/ingestion/cleaning.py", "medrag/ingestion/chunking.py"])
        assert list(hashes) == ["medrag/ingestion/cleaning.py", "medrag/ingestion/chunking.py"]
        assert all(len(h) == 64 for h in hashes.values())

    @pytest.mark.parametrize("bad", ["ingestion/cleaning.py", "medrag/../config.py", "/abs/medrag/x.py"])
    def test_source_paths_must_be_package_relative(self, bad):
        with pytest.raises(ValueError):
            source_hashes([bad])

    def test_missing_source_file_is_an_error(self):
        with pytest.raises(FileNotFoundError):
            source_hashes(["medrag/does_not_exist.py"])

    def test_file_hash_streams_large_files(self, tmp_path):
        path = tmp_path / "big.bin"
        data = bytes(range(256)) * 20_000  # 5 MB, larger than one read chunk
        path.write_bytes(data)
        assert sha256_file(path, chunk_size=1 << 16) == hashlib.sha256(data).hexdigest()
