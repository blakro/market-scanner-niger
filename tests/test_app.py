"""Parcours complets dans l'application (sans navigateur), avec un faux serveur Gemini."""

import concurrent.futures
import io
import threading
from pathlib import Path

import pytest
import streamlit as st
from faux_gemini import RAPPORT
from PIL import Image
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).parents[1] / "app.py")


def photo(nom="canape.jpg", couleur="sienna", taille=(640, 480)):
    """Photo telle que renvoyée par st.file_uploader ou st.camera_input."""
    fichier = io.BytesIO()
    Image.new("RGB", taille, couleur).save(fichier, "JPEG")
    fichier.seek(0)
    fichier.name, fichier.size, fichier.file_id = nom, len(fichier.getvalue()), f"{nom}-{couleur}"
    return fichier


class Page:
    """L'application ouverte par un client."""

    def __init__(self):
        self.galerie, self.camera = [], None
        self.test = AppTest.from_file(APP, default_timeout=20)
        self.test.secrets["GOOGLE_API_KEY"] = "cle-de-test"

    def ouvrir(self):
        self.test.run()
        assert not self.test.exception
        return self

    def toucher(self, texte):
        """Touche un bouton. Pour vérifier ensuite qu'un élément a disparu, appeler ouvrir() :
        AppTest 1.50 garde ceux de l'exécution précédente quand la page se recharge."""
        bouton, = [b for b in self.test.button if texte in b.label]
        assert not bouton.disabled
        bouton.click()
        return self.ouvrir()

    def prix(self, montant):
        self.test.number_input[0].set_value(montant)
        return self.ouvrir()

    def prix_du_rapport(self, montant):
        champ, = [c for c in self.test.number_input if (c.key or "").startswith("report_price_")]
        champ.set_value(montant)
        return self.ouvrir()

    def verdict(self):
        """Titre de la bannière du rapport."""
        return self.texte().split('<p class="v-title">')[1].split("</p>")[0]

    def historique(self):
        return [m.value.replace("\u00a0", " ") for m in self.test.markdown if "· Score" in m.value]

    def boutons(self):
        return [b.label for b in self.test.button]

    def texte(self):
        return "\n".join(m.value for m in self.test.markdown)


@pytest.fixture
def page(gemini, monkeypatch):
    page = Page()
    # AppTest ne sait pas envoyer de photo dans les versions les plus anciennes de Streamlit.
    monkeypatch.setattr(st, "file_uploader", lambda *a, **k: page.galerie)
    monkeypatch.setattr(st, "camera_input", lambda *a, **k: page.camera)
    return page


@pytest.fixture
def coupure(monkeypatch):
    """Interrompt la page pendant l'attente du résultat, comme une coupure du réseau."""
    normal = concurrent.futures.wait

    def regler(active):
        monkeypatch.setattr(concurrent.futures, "wait", (lambda *a, **k: st.stop()) if active else normal)
    return regler


def test_ouverture_sans_fichier_de_secrets(gemini, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    test = AppTest.from_file(APP, default_timeout=20).run()
    assert not test.exception
    assert "Clé API Google Gemini" in [champ.label for champ in test.text_input]


def test_analyse_complete(page, gemini):
    page.galerie = [photo()]
    page.ouvrir().prix(150_000).toucher("Lancer l'analyse")
    texte = page.texte()
    for attendu in ("Trop cher", "Canapé 3 places", "Plan de négociation", "À vérifier avant de payer"):
        assert attendu in texte
    assert "150000 FCFA" in gemini.analyses[0][1]["contents"][0]["parts"][0]["text"]
    assert "Historique de cette session (1)" in " ".join(e.label for e in page.test.expander)
    page.ouvrir()
    assert len(gemini.analyses) == 1


def test_sans_photo_rien_n_est_envoye(page, gemini):
    page.ouvrir().toucher("Lancer l'analyse")
    assert "Ajoutez d'abord une photo" in page.test.toast[0].value
    assert not gemini.analyses


def test_sans_cle_api(page, gemini):
    page.test.secrets["GOOGLE_API_KEY"] = " "
    page.galerie = [photo()]
    page.ouvrir().toucher("Lancer l'analyse")
    assert "Clé API manquante" in page.texte()
    assert not gemini.analyses


def test_coupure_pendant_l_analyse(page, gemini, coupure):
    reponse_prete = threading.Event()
    gemini.reponse = lambda corps: RAPPORT if reponse_prete.wait(10) else (500, "trop long")
    page.galerie = [photo()]
    page.ouvrir()
    coupure(True)
    page.toucher("Lancer l'analyse")
    assert page.test.status[0].state == "running"
    assert next(b for b in page.test.button if "Lancer" in b.label).disabled
    page.prix(50_000)  # le client saisit le prix pendant l'attente
    coupure(False)
    reponse_prete.set()
    page.ouvrir()
    assert "Bonne affaire" in page.texte()
    assert len(gemini.analyses) == 1  # un seul appel payant


def test_prix_modifie_dans_le_rapport(page, gemini):
    page.galerie = [photo()]
    page.ouvrir().prix(150_000).toucher("Lancer l'analyse")
    assert page.verdict() == "Trop cher"
    assert "Conseil rédigé" not in page.texte()
    page.prix_du_rapport(80_000)  # le vendeur baisse son prix
    assert page.verdict() == "Prix correct"
    assert [("Prix correct" in ligne, "80 000" in ligne) for ligne in page.historique()] == [(True, True)]
    assert "Conseil rédigé pour un prix de 150 000 FCFA." in page.texte().replace("\u00a0", " ")
    assert page.test.number_input[0].value == 80_000  # le formulaire aussi
    page.prix_du_rapport(None)
    assert page.verdict() == "Valeur estimée"
    assert len(gemini.analyses) == 1


def test_nouveau_prix_dans_le_formulaire(page, gemini):
    page.galerie = [photo()]
    page.ouvrir().toucher("Lancer l'analyse")
    assert page.verdict() == "Valeur estimée"
    page.prix(50_000).toucher("Lancer l'analyse")
    assert page.verdict() == "Bonne affaire"
    assert "Conseil rédigé sans connaître le prix du vendeur." in page.texte()
    assert len(gemini.analyses) == 1  # seul le prix a changé : pas de nouvel appel payant
    page.toucher("Lancer l'analyse")  # rien n'a changé : le client veut un deuxième avis
    assert len(gemini.analyses) == 2
    page.galerie = [photo(couleur="gray")]
    page.ouvrir().toucher("Lancer l'analyse")  # autre photo
    assert len(gemini.analyses) == 3


def test_prix_retrouve_dans_l_historique(page, gemini):
    page.galerie = [photo()]
    page.ouvrir().prix(150_000).toucher("Lancer l'analyse").prix_du_rapport(80_000)
    page.toucher("Nouvelle analyse").ouvrir()
    page.toucher("Revoir").ouvrir()
    assert page.verdict() == "Prix correct"
    assert [c.value for c in page.test.number_input] == [None, 80_000]


def test_photo_refusee(page, gemini):
    gemini.reponse = {"is_furniture": False, "raison_refus": "La photo 2 montre une moto."}
    page.galerie = [photo()]
    page.ouvrir().prix(75_000).toucher("Lancer l'analyse")
    assert "La photo 2 montre une moto." in page.texte()
    page.toucher("Changer de photo").ouvrir()
    assert "Photo non acceptée" not in page.texte()
    assert page.test.number_input[0].value == 75_000


def test_panne_puis_nouvel_essai(page, gemini):
    gemini.reponse = (503, "The model is overloaded")
    page.galerie = [photo()]
    page.ouvrir().toucher("Lancer l'analyse")
    assert "momentanément surchargé" in page.texte()
    gemini.reponse = RAPPORT
    page.toucher("Réessayer").ouvrir()
    assert "Valeur estimée" in page.texte() and "Analyse impossible" not in page.texte()


def test_reponse_illisible(page, gemini):
    gemini.reponse = "Je ne peux pas répondre en JSON."
    page.galerie = [photo()]
    page.ouvrir().toucher("Lancer l'analyse")
    assert "Erreur de lecture" in page.texte()


def test_historique(page, gemini):
    page.galerie = [photo()]
    page.ouvrir().toucher("Lancer l'analyse")
    gemini.reponse = {**RAPPORT, "titre": "Lit 2 places"}
    page.toucher("Lancer l'analyse")
    assert "Lit 2 places" in page.texte() and "Historique de cette session (2)" in page.test.expander[1].label
    page.toucher("Nouvelle analyse").ouvrir()
    assert "Performance" not in page.texte()
    [b for b in page.test.button if b.label == "Revoir"][1].click()
    page.ouvrir()
    assert '<h3 class="item-title">Canapé 3 places</h3>' in page.texte()


def test_avis_du_client(page):
    page.galerie = [photo()]
    page.ouvrir().toucher("Lancer l'analyse").toucher("Oui, pertinent")
    assert "Merci pour votre retour" in page.texte()
    assert not any("pertinent" in b for b in page.boutons())
