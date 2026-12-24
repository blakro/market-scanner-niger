"""Scripts exécutés dans le navigateur."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import streamlit as st
from test_app import page, photo  # noqa: F401 (fixture)

PAGE_JS = Path(__file__).parents[1] / "gaskiyar" / "page.js"


def test_scripts_acceptes_par_streamlit(page, monkeypatch):  # noqa: F811
    """st.html supprime en entier, sans rien dire, un script qui ressemble à du HTML."""
    codes = []
    monkeypatch.setattr(st, "html", lambda code, unsafe_allow_javascript=False: codes.append(code))
    page.galerie = [photo()]
    page.ouvrir().toucher("Lancer l'analyse")
    scripts = [s for code in codes for s in re.findall(r"<script>(.*?)</script>", code, re.S)]
    assert any("gaskiyarPage(window, " in s for s in scripts)
    assert any("result-top" in s and "window.document" in s for s in scripts)
    assert any("share-btn" in s for s in scripts)
    for script in scripts:
        assert not re.search(r"<[A-Za-z/!]", script)
        # Dans la page elle-même, window.parent est la page de Streamlit Cloud, pas l'app.
        assert "window.parent" not in script


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js n'est pas installé")
@pytest.mark.parametrize("texte, attendu", [
    ("Take Photo", "📸 Prendre la photo"), (" Clear photo", " Reprendre la photo"), ("Upload", "Choisir des photos"),
    ("upload", "upload"), ("25MB per file", "25 Mo maximum par photo"),
    ("Limit 200MB per file", "200 Mo maximum par photo"), ("Remove canape.jpg", "Retirer canape.jpg"),
    ("canape.jpg", "canape.jpg"),
])
def test_textes_en_francais(texte, attendu):
    source = PAGE_JS.read_text(encoding="utf-8")
    fonction = source[source.index("    const FRENCH = {"):source.index("    function translate()")]
    sortie = subprocess.run(["node", "-e", f"{fonction}\nconsole.log(JSON.stringify(french({json.dumps(texte)})))"],
                            capture_output=True, text=True, encoding="utf-8", check=True)
    assert json.loads(sortie.stdout) == attendu
