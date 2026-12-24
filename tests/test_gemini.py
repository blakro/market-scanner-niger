"""Choix du modèle et appels à Gemini, avec la vraie bibliothèque google-genai."""

import base64
import json

import pytest
from faux_gemini import CLE_REFUSEE, RAPPORT

from gaskiyar import gemini as g

# Noms publiés par Google (google-genai 3.12, décembre 2026).
MODELES_GOOGLE = [f"models/{nom}" for nom in """
    gemma-4-31b-it gemini-flash-latest gemini-flash-lite-latest gemini-pro-latest gemini-2.5-flash gemini-2.5-pro
    gemini-2.5-flash-lite gemini-3.5-flash-lite gemini-2.5-flash-image gemini-3-flash-preview gemini-3.1-pro-preview
    gemini-3.1-pro-preview-customtools gemini-3.1-flash-lite gemini-3.1-flash-lite-image nano-banana-pro-preview
    gemini-nano-banana-3 gemini-3.1-flash-tts-preview gemini-3.5-flash gemini-3.6-flash gemini-3.7-flash
    gemini-3.8-flash gemini-4-argon gemini-4-carbon gemini-4-hydrogen gemini-4-neon gemini-helium gemini-3.8-flash-tts
    gemini-3.5-transcribe lyria-3-pro-preview gemini-robotics-er-2-preview gemini-omni-1.2-flash
    gemini-omni-flash-preview""".split()]


def sans(*mots):
    return [m for m in MODELES_GOOGLE if not any(mot in m for mot in mots)]


# --- Choix du modèle ---
def test_dernier_flash_stable_puis_secours_de_la_meme_famille():
    assert g.models_to_try(MODELES_GOOGLE) == [
        "models/gemini-3.8-flash", "models/gemini-3.7-flash", "models/gemini-3.6-flash"]


def test_variantes_inadaptees_ecartees():
    noms = " ".join(g.rank_models(MODELES_GOOGLE))
    for intrus in ("tts", "image", "banana", "omni", "transcribe", "robotics", "lyria", "gemma", "customtools"):
        assert intrus not in noms


def test_gemini_4_rapide_prefere_aux_modeles_chers():
    # Les noms de Gemini 4 ne contiennent ni « flash » ni « pro ».
    assert g.models_to_try(sans("flash")) == ["models/gemini-4-hydrogen", "models/gemini-helium"]


def test_une_surcharge_ne_bascule_jamais_vers_un_modele_cher():
    assert g.models_to_try(sans("flash", "hydrogen", "helium")) == ["models/gemini-2.5-pro"]


def test_aucun_modele_connu():
    assert g.models_to_try([]) == [g.FALLBACK_MODEL]
    assert g.models_to_try(["models/inconnu"]) == ["models/inconnu"]


# --- Appels ---
def analyser(prix=75_000, precisions="", cle="cle-de-test", photos=(b"photo-1", b"photo-2")):
    return g.analyze_photos(list(photos), prix, precisions, cle)


def echec(**options):
    with pytest.raises(g.AnalysisError) as erreur:
        analyser(**options)
    assert erreur.value.kind in g.ERROR_MESSAGES
    return erreur.value


def test_requete_envoyee_a_google(gemini):
    assert json.loads(analyser(precisions="salon 7 places")) == RAPPORT
    (modele, corps), = gemini.analyses
    assert modele == "gemini-3.8-flash"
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


@pytest.mark.parametrize("code", [429, 500, 503])
def test_modele_surcharge_un_autre_repond(gemini, code):
    gemini.reponses["gemini-3.8-flash"] = (code, "Resource exhausted")
    assert json.loads(analyser()) == RAPPORT
    assert [m for m, _ in gemini.analyses] == ["gemini-3.8-flash", "gemini-3.7-flash"]


def test_tous_les_modeles_surcharges(gemini):
    gemini.reponse = (503, "The model is overloaded")
    assert echec().kind == "overload"
    assert len(gemini.analyses) == g.MAX_ATTEMPTS


def test_un_seul_modele_disponible_reessaye_une_fois(gemini, monkeypatch):
    monkeypatch.setattr(g.time, "sleep", lambda secondes: None)
    gemini.modeles = ["gemini-3.8-flash"]
    essais = iter([(503, "overloaded"), RAPPORT])
    gemini.reponse = lambda corps: next(essais)
    assert json.loads(analyser()) == RAPPORT


def test_modele_retire_par_google(gemini):
    gemini.reponses["gemini-3.8-flash"] = (404, "This model is no longer available")
    assert json.loads(analyser()) == RAPPORT
    analyser()
    assert gemini.listes == 2  # liste redemandée après le retrait


def test_liste_inaccessible_alias_de_secours(gemini):
    gemini.erreur_liste = (500, "Internal error")
    assert json.loads(analyser()) == RAPPORT
    assert gemini.analyses[0][0] == "gemini-flash-latest"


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


def test_delai_depasse_sans_deuxieme_appel_payant(gemini, monkeypatch):
    monkeypatch.setattr(g, "AI_TIMEOUT_SECONDS", 1)
    analyser()  # la liste des modèles est maintenant en mémoire
    gemini.delai = 3
    assert echec().kind == "timeout"
    assert len(gemini.analyses) == 2


def test_google_injoignable(gemini, monkeypatch):
    monkeypatch.setattr(g.time, "sleep", lambda secondes: None)
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "http://127.0.0.1:9")
    assert echec().kind == "network"


def test_modele_sans_mode_json(gemini):
    gemini.reponse = lambda corps: (400, "JSON mode is not enabled for this model") \
        if corps.get("generationConfig") else "Voici : {}"
    assert analyser() == "Voici : {}"
    assert [m for m, _ in gemini.analyses] == ["gemini-3.8-flash"] * 2


def test_erreur_imprevue():
    assert g.classify_error(ValueError("?")) == "unknown"
