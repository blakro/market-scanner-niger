import pytest
from faux_gemini import FauxGemini

from gaskiyar import gemini as module_gemini


@pytest.fixture
def gemini(monkeypatch):
    """Faux serveur Gemini, neuf à chaque test."""
    faux = FauxGemini().demarrer()
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", faux.url)
    monkeypatch.setattr(module_gemini, "_models_cache", {})
    monkeypatch.setattr(module_gemini, "_demoted_until", {})
    yield faux
    faux.arreter()
