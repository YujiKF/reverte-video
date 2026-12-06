"""Isola o ambiente de cada teste: pastas temporárias e nenhuma variável real."""

import pytest

import analysis
import app


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("REVERTE_DIR", str(tmp_path / "saida"))
    monkeypatch.setenv("REVERTE_ENV_FILE", str(tmp_path / ".env"))
    for name in ("GEMINI_API_KEY", "GEMINI_MODEL", "REVERTE_COOKIES", "MAX_MB", "MAX_MINUTES"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(analysis, "check_api_key", lambda key: "ok")  # sem rede nos testes
    monkeypatch.setattr(app, "resolves_private", lambda host: False)  # sem DNS nos testes
    monkeypatch.setattr(analysis, "_discovered_model", None)
    app.JOBS.clear()
    yield
    app.JOBS.clear()
