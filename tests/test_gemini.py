"""Choix du modèle et appels à Gemini, avec la vraie bibliothèque google-genai."""

import base64
import json
import time

import pytest
from faux_gemini import CLE_REFUSEE, RAPPORT

from gaskiyar import gemini as g

# Modèles proposés par Google pour generateContent le 24 décembre 2026.
MODELES_GOOGLE = [f"models/{nom}" for nom in """
    gemini-2.5-flash-preview-tts gemini-2.5-pro-preview-tts gemma-4-26b-a4b-it gemma-4-31b-it gemini-flash-latest
    gemini-flash-lite-latest gemini-pro-latest gemini-2.5-pro gemini-2.5-flash gemini-2.5-flash-lite
    gemini-2.5-flash-image gemini-3-flash-preview gemini-3.1-pro-preview gemini-3.1-pro-preview-customtools
    gemini-3.1-flash-lite-preview gemini-3.1-flash-lite gemini-3-pro-image-preview gemini-3-pro-image
    nano-banana-pro-preview gemini-3.1-flash-image-preview gemini-3.1-flash-image gemini-3.1-flash-lite-image
    gemini-nano-banana-2.1 gemini-nano-banana-3 gemini-3.5-flash gemini-3.5-flash-lite gemini-omni-flash-preview
    gemini-omni-1.1-flash gemini-omni-1.2-flash gemini-3.5-transcribe gemini-3.6-flash gemini-3.7-flash
    gemini-3.8-flash gemini-4-argon gemini-4-carbon gemini-4-hydrogen gemini-4-neon gemini-helium gemini-4-helium
    lyria-3-clip-preview lyria-3-pro-preview lyria-3.5 lyria-4 gemini-3.1-flash-tts-preview gemini-3.8-flash-tts
    gemini-3.8-flash-lite-tts gemini-robotics-er-2-preview gemini-2.5-computer-use-preview-10-2025
    gemini-transcribe-1 antigravity-preview-05-2026 antigravity-preview-09-2026 antigravity-preview-latest
    deep-research-max-preview-04-2026 deep-research-preview-04-2026""".split()]


def sans(*mots):
    return [m for m in MODELES_GOOGLE if not any(mot in m for mot in mots)]


# --- Choix du modèle ---
def test_dernier_modele_rapide_puis_un_leger_puis_une_autre_famille():
    assert g.models_to_try(MODELES_GOOGLE) == [
        "models/gemini-4-hydrogen", "models/gemini-4-helium", "models/gemini-3.8-flash"]


def test_sans_gemini_4():
    assert g.models_to_try(sans("gemini-4", "helium")) == [
        "models/gemini-3.8-flash", "models/gemini-3.5-flash-lite", "models/gemini-3.7-flash"]


def test_variantes_inadaptees_ecartees():
    noms = " ".join(g.rank_models(MODELES_GOOGLE))
    for intrus in ("tts", "image", "banana", "omni", "transcribe", "robotics", "lyria", "gemma", "customtools",
                   "computer-use", "antigravity", "deep-research"):
        assert intrus not in noms


def test_une_surcharge_ne_bascule_jamais_vers_un_modele_cher():
    assert g.models_to_try(sans("flash", "hydrogen", "helium")) == ["models/gemini-2.5-pro"]


def test_aucun_modele_connu():
    assert g.models_to_try([]) == g.models_to_try(["models/inconnu"]) == list(g.FALLBACK_MODELS)


# --- Appels ---
def analyser(prix=75_000, precisions="", cle="cle-de-test", photos=(b"photo-1", b"photo-2")):
    return g.analyze_photos(list(photos), prix, precisions, cle)


def modeles_appeles(gemini):
    return [modele for modele, _ in gemini.analyses]


def echec(**options):
    with pytest.raises(g.AnalysisError) as erreur:
        analyser(**options)
    assert erreur.value.kind in g.ERROR_MESSAGES
    return erreur.value


def test_requete_envoyee_a_google(gemini):
    assert json.loads(analyser(precisions="salon 7 places")) == RAPPORT
    (modele, corps), = gemini.analyses
    assert modele == "gemini-4-hydrogen"
    consigne, *photos = corps["contents"][0]["parts"]
    assert "75000 FCFA" in consigne["text"] and "« salon 7 places »" in consigne["text"]
    # Google accepte « mimeType » (SDK 1.x) comme « mime_type » (SDK 2.x et 3.x).
    donnees = [{cle.replace("_t", "T"): valeur for cle, valeur in p["inlineData"].items()} for p in photos]
    assert [d["mimeType"] for d in donnees] == ["image/jpeg"] * 2
    assert base64.b64decode(donnees[1]["data"]) == b"photo-2"
    assert corps["generationConfig"]["responseMimeType"] == "application/json"


def test_consigne_sans_prix_ni_precisions(gemini):
    analyser(prix=0)
    consigne = gemini.analyses[0][1]["contents"][0]["parts"][0]["text"]
    assert "n'a pas encore donné de prix" in consigne and "Le client précise" not in consigne


def test_liste_des_modeles_demandee_une_seule_fois(gemini):
    analyser()
    analyser()
    assert (gemini.listes, len(gemini.analyses)) == (1, 2)


@pytest.mark.parametrize("code, message", [
    (429, "Resource exhausted"), (500, "Internal error"), (503, "This model is currently experiencing high demand."),
    (504, "Deadline expired before operation could complete."), (400, "Unsupported parameter for this model")])
def test_un_modele_refuse_un_autre_repond(gemini, code, message):
    gemini.reponses["gemini-4-hydrogen"] = (code, message)
    assert json.loads(analyser()) == RAPPORT
    assert modeles_appeles(gemini) == ["gemini-4-hydrogen", "gemini-4-helium"]
    analyser()  # le client suivant n'attend pas le modèle en panne
    assert modeles_appeles(gemini)[2:] == ["gemini-4-helium"]


def test_un_modele_tarde_un_autre_repond(gemini, monkeypatch):
    monkeypatch.setattr(g, "SLOW_SECONDS", 0.5)
    gemini.delais["gemini-4-hydrogen"] = 5
    debut = time.monotonic()
    assert json.loads(analyser()) == RAPPORT
    assert time.monotonic() - debut < 3
    assert modeles_appeles(gemini) == ["gemini-4-hydrogen", "gemini-4-helium"]
    analyser()
    assert modeles_appeles(gemini)[2:] == ["gemini-4-helium"]
    monkeypatch.setattr(g, "DEMOTION_SECONDS", 0)
    g.demote("models/gemini-4-hydrogen")  # la surcharge est passée
    assert not g.is_demoted("models/gemini-4-hydrogen")


def test_reponse_tardive_utilisee_si_les_autres_refusent(gemini, monkeypatch):
    monkeypatch.setattr(g, "SLOW_SECONDS", 0.3)
    gemini.delais["gemini-4-hydrogen"] = 1
    gemini.reponse = (503, "The model is overloaded")
    gemini.reponses["gemini-4-hydrogen"] = RAPPORT
    assert json.loads(analyser()) == RAPPORT
    assert modeles_appeles(gemini) == ["gemini-4-hydrogen", "gemini-4-helium", "gemini-3.8-flash"]


def test_tous_les_modeles_surcharges(gemini):
    gemini.reponse = (503, "The model is overloaded")
    assert echec().kind == "overload"
    assert len(gemini.analyses) == g.MAX_ATTEMPTS


def test_aucun_modele_ne_repond_a_temps(gemini, monkeypatch):
    monkeypatch.setattr(g, "SLOW_SECONDS", 0.5)
    monkeypatch.setattr(g, "AI_TIMEOUT_SECONDS", 1)
    gemini.delai = 4
    debut = time.monotonic()
    assert echec().kind == "timeout"
    assert time.monotonic() - debut < 4
    assert len(gemini.analyses) == g.MAX_ATTEMPTS


def test_modele_retire_par_google(gemini):
    gemini.reponses["gemini-4-hydrogen"] = (404, "This model is no longer available")
    assert json.loads(analyser()) == RAPPORT
    analyser()
    assert gemini.listes == 2  # liste redemandée après le retrait


def test_liste_inaccessible_alias_de_secours(gemini):
    gemini.erreur_liste = (500, "Internal error")
    gemini.reponses["gemini-flash-latest"] = (503, "The model is overloaded")
    assert json.loads(analyser()) == RAPPORT
    assert modeles_appeles(gemini) == ["gemini-flash-latest", "gemini-flash-lite-latest"]


def test_liste_trop_lente_alias_de_secours(gemini, monkeypatch):
    monkeypatch.setattr(g, "SLOW_SECONDS", 1)
    gemini.delai_liste = 4
    assert json.loads(analyser()) == RAPPORT
    assert modeles_appeles(gemini) == ["gemini-flash-latest"]


def test_cle_refusee(gemini):
    erreur = echec(cle=CLE_REFUSEE)
    assert erreur.kind == "api_key"
    assert not gemini.analyses and CLE_REFUSEE not in str(erreur)


@pytest.mark.parametrize("cle", ["clé collée avec accents", "deux\nlignes"])
def test_cle_mal_collee(gemini, cle):
    assert echec(cle=cle).kind == "api_key"


def test_reponse_bloquee_par_les_filtres(gemini):
    gemini.reponse = None
    erreur = echec()
    assert erreur.kind == "blocked" and "SAFETY" in str(erreur)
    assert len(gemini.analyses) == 1


def test_photo_illisible_pour_google(gemini):
    gemini.reponse = (400, "Unable to process input image. Please retry.")
    assert echec().kind == "blocked"


def test_google_injoignable(gemini, monkeypatch):
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "http://127.0.0.1:9")
    assert echec().kind == "network"


def test_modele_sans_mode_json(gemini):
    gemini.reponse = lambda corps: (400, "JSON mode is not enabled for this model") \
        if corps.get("generationConfig") else "Voici : {}"
    assert analyser() == "Voici : {}"
    assert modeles_appeles(gemini) == ["gemini-4-hydrogen"] * 2


def test_erreur_imprevue():
    assert g.classify_error(ValueError("?")) == "unknown"
