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


avec_node = pytest.mark.skipif(not shutil.which("node"), reason="Node.js n'est pas installé")


def executer(script):
    """Exécute un script avec Node.js et renvoie la valeur qu'il passe à afficher()."""
    script = "const afficher = (valeur) => console.log(JSON.stringify(valeur));\n" + script
    sortie = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(sortie.stdout)


@avec_node
@pytest.mark.parametrize("texte, attendu", [
    ("Take Photo", "📸 Prendre la photo"), (" Clear photo", " Reprendre la photo"), ("Upload", "Choisir des photos"),
    ("upload", "upload"), ("25MB per file", "25 Mo maximum par photo"),
    ("Limit 200MB per file", "200 Mo maximum par photo"), ("Remove canape.jpg", "Retirer canape.jpg"),
    ("canape.jpg", "canape.jpg"),
])
def test_textes_en_francais(texte, attendu):
    source = PAGE_JS.read_text(encoding="utf-8")
    fonction = source[source.index("    const FRENCH = {"):source.index("    function translate()")]
    assert executer(f"{fonction}\nafficher(french({json.dumps(texte)}))") == attendu


# Le strict nécessaire d'un navigateur : une caméra Streamlit affichée, et un téléphone qui note
# le côté demandé (« user » : avant, « environment » : arrière).
FAUX_NAVIGATEUR = """
let touchers = 0;
const demandes = [];
const nouvelleCamera = () => ({
    dataset: {}, querySelector: () => ({ tagName: 'BUTTON', click: () => { touchers += 1; } }),
});
let camera = nouvelleCamera();
const win = {
    document: {
        documentElement: {}, body: {}, head: { appendChild() {} }, createElement: () => ({}),
        querySelector: (css) => (css.includes('stCameraInput') ? camera : null), querySelectorAll: () => [],
    },
    navigator: { mediaDevices: { getUserMedia: (demande) => demandes.push(demande.video.facingMode) } },
    HTMLCanvasElement: class { toDataURL(type, qualite) { return qualite; } },
    MutationObserver: class { observe() {} },
};
win.top = win;
const installer = () => gaskiyarPage(win, { shrink: false });
const streamlitDemande = (cote) => win.navigator.mediaDevices.getUserMedia({ video: { facingMode: cote } });
"""


@avec_node
def test_camera_arriere():
    """Streamlit ouvre la caméra avant : l'arrière doit s'ouvrir à la place, et le rester."""
    assert executer(FAUX_NAVIGATEUR + PAGE_JS.read_text(encoding="utf-8") + """
        installer();                      // caméra déjà ouverte : on touche « changer de caméra »
        streamlitDemande('environment');
        camera = nouvelleCamera();        // photo suivante
        streamlitDemande('user');
        installer();                      // script exécuté une 2e fois : ne pas repasser à l'avant
        streamlitDemande('environment');  // le client touche « changer de caméra »
        afficher({ touchers, demandes });
    """) == {"touchers": 1, "demandes": ["environment", "environment", "user"]}


@avec_node
def test_photos_de_la_camera_allegees():
    """Qualité maximale chez Streamlit : 4 fois plus lourd à envoyer."""
    assert executer(FAUX_NAVIGATEUR + PAGE_JS.read_text(encoding="utf-8") + """
        installer();
        const image = new win.HTMLCanvasElement();
        afficher([image.toDataURL('image/jpeg', 1), image.toDataURL('image/jpeg', 0.5), image.toDataURL('image/png', 1)]);
    """) == [0.85, 0.5, 1]
