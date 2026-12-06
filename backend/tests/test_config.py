"""Tests for environment settings and device selection (medrag.config)."""

import pytest
import torch

from medrag.config import REPO_ROOT, load_settings, resolve_device


class TestLoadSettings:
    def test_defaults(self):
        settings = load_settings({})
        assert settings.environment == "development"
        assert settings.data_dir == (REPO_ROOT / "data").resolve()
        assert settings.database_path == settings.data_dir / "medrag.db"
        assert settings.pdf_dir == settings.data_dir / "pdfs"
        assert settings.parsed_dir == settings.data_dir / "parsed"
        assert settings.device == "auto"

    def test_data_dir_moves_the_database_with_it(self, tmp_path):
        settings = load_settings({"MEDRAG_DATA_DIR": str(tmp_path)})
        assert settings.database_path == tmp_path.resolve() / "medrag.db"

    def test_explicit_database_path_wins(self, tmp_path):
        settings = load_settings({"MEDRAG_DATA_DIR": str(tmp_path), "MEDRAG_DB": str(tmp_path / "x.db")})
        assert settings.database_path == (tmp_path / "x.db").resolve()

    def test_device_is_normalised(self):
        assert load_settings({"MEDRAG_DEVICE": " CUDA "}).device == "cuda"

    def test_unknown_device_is_rejected(self):
        with pytest.raises(ValueError, match="MEDRAG_DEVICE"):
            load_settings({"MEDRAG_DEVICE": "gpu"})

    def test_reads_process_environment_by_default(self, isolated_environment):
        assert load_settings().data_dir == isolated_environment.resolve()


class TestResolveDevice:
    def test_cpu_is_always_available(self):
        assert resolve_device("cpu") == "cpu"

    def test_auto_prefers_cuda(self, monkeypatch):
        monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
        assert resolve_device("auto") == "cuda"

    def test_auto_falls_back_to_cpu(self, monkeypatch):
        monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
        monkeypatch.setattr(torch.backends.mps, "is_available", lambda: False)
        assert resolve_device("auto") == "cpu"

    def test_unavailable_explicit_device_is_an_error_not_a_silent_fallback(self, monkeypatch):
        monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
        with pytest.raises(RuntimeError, match="not available"):
            resolve_device("cuda")

    def test_unknown_device_is_rejected(self):
        with pytest.raises(ValueError):
            resolve_device("tpu")
