"""Lecture de la réponse de l'IA, verdict, négociation et résumé."""

import pytest

from gaskiyar import rapport

FOURCHETTE = {"prix_estime_min": 60_000, "prix_estime_max": 90_000}


def analyse(**champs):
    """Rapport normalisé minimal, avec une fourchette de 60 000 à 90 000 FCFA."""
    return rapport.normalize_analysis({"titre": "Canapé 3 places", **FOURCHETTE, **champs})


# --- Lecture de la réponse de l'IA ---
@pytest.mark.parametrize("texte", [
    '{"a": 1}',
    '```json\n{"a": 1}\n```',
    '```\n{"a": 1}\n```',
    'Voici mon analyse : {"a": 1} Bonne négociation !',
    '  \n{"a": 1}\n ',
])
def test_json_lu_meme_entoure_de_texte(texte):
    assert rapport.extract_json(texte) == {"a": 1}


@pytest.mark.parametrize("texte", [None, "", "désolé", "[1, 2]", '{"a": ', "}{", "null"])
def test_json_inexploitable(texte):
    assert rapport.extract_json(texte) is None


@pytest.mark.parametrize("valeur, attendu", [
    (72, 72), (66.0, 66), ("72%", 72), ("66/100", 66), ("90 000 FCFA", 90_000),
    ("90\u00a0000 FCFA", 90_000), ("90\u202f000", 90_000), ("90.000", 90_000), ("90,000", 90_000),
    ("1.250.000", 1_250_000), ("66,5", 66), ("environ 45000", 45_000),
    (None, None), ("", None), ("gratuit", None), (True, None), (float("nan"), None), (float("inf"), None),
])
def test_nombres_ecrits_de_toutes_les_facons(valeur, attendu):
    assert rapport.to_int(valeur) == attendu


@pytest.mark.parametrize("reponse", [
    {},
    {"scores": None, "scenarios": "x", "composition_materiau": {"a": 1}, "arguments_negociation": 3},
    {"scores": [1, 2], "scenarios": [1, None, "x"], "points_a_verifier": {"a": 1}, "titre": 12},
    {"scores": {"global": "très bon"}, "prix_estime_min": "?", "prix_estime_max": [], "style": None},
])
def test_reponse_incomplete_ou_mal_typee_ne_plante_pas(reponse):
    data = rapport.normalize_analysis(reponse)
    assert data["titre"]
    assert 0 <= data["scores"]["global"] <= 100
    assert data["prix_estime_min"] is None and data["prix_estime_max"] is None
    assert all(isinstance(data[cle], list) for cle in (
        "composition_materiau", "scenarios", "arguments_negociation", "points_a_verifier"))
    for prix in (0, 50_000):  # tout ce que l'affichage calcule ensuite
        assert rapport.price_verdict(prix, data) in rapport.VERDICTS
        assert rapport.negotiation_plan(prix, data) is None
        assert rapport.price_delta(prix, data) is None
        assert rapport.build_summary(data, prix)


def test_fourchette_inversee_ou_incomplete():
    assert rapport.normalize_analysis({"prix_estime_min": 90, "prix_estime_max": 60})["prix_estime_min"] == 60
    assert rapport.normalize_analysis({"prix_estime_min": 60_000})["prix_estime_min"] is None
    assert rapport.normalize_analysis({"prix_estime_min": 0, "prix_estime_max": 10})["prix_estime_max"] is None


def test_scores_bornes_et_note_globale_deduite():
    scores = rapport.normalize_analysis({"scores": {"solidite": 150, "materiaux": -5, "restauration": "60%"}})["scores"]
    assert scores == {"solidite": 100, "materiaux": 0, "restauration": 60, "global": 53}


def test_listes_nettoyees_et_limitees():
    data = rapport.normalize_analysis({
        "arguments_negociation": [{"argument": "Pied cassé"}, "", None, "Tissu usé", "c", "d", "e", "f"],
        "points_a_verifier": "Termites",
    })
    assert data["arguments_negociation"] == ["Pied cassé", "Tissu usé", "c", "d"]
    assert data["points_a_verifier"] == ["Termites"]


@pytest.mark.parametrize("valeur, attendu", [
    (True, True), (False, False), ("true", True), ("Oui", True), ("false", False), ("non", False), (None, False),
])
def test_meuble_reconnu(valeur, attendu):
    assert rapport.is_furniture_answer({"is_furniture": valeur}) is attendu


def test_raison_du_refus():
    assert rapport.refusal_reason({"raison_refus": " La photo 2 montre une moto. "}) == "La photo 2 montre une moto."
    assert rapport.refusal_reason({"raison_refus": ["Photo 1 floue.", None, "Photo 2 vide."]}) == "Photo 1 floue. Photo 2 vide."
    assert rapport.refusal_reason({"raison_refus": {"photo_1": "Moto"}}) == "Moto"
    assert rapport.refusal_reason({}) == ""
    longue = rapport.refusal_reason({"raison_refus": "mot " * 200})
    assert len(longue) <= 301 and longue.endswith("mot…")


# --- Mise en forme ---
def test_montants_insecables():
    # Un montant ne doit jamais être coupé en fin de ligne, y compris avant « FCFA ».
    assert rapport.fmt_fcfa(1_250_000) == "1\u00a0250\u00a0000\u00a0FCFA"
    assert " " not in rapport.fmt_fcfa(1_250_000)
    assert rapport.fmt_range(60_000, 90_000).replace("\u00a0", " ") == "60 000 – 90 000 FCFA"


def test_texte_de_l_ia_echappe():
    assert rapport.esc("<script>alert(1)</script>\n\nfin") == "&lt;script&gt;alert(1)&lt;/script&gt;<br><br>fin"


# --- Verdict et négociation ---
@pytest.mark.parametrize("prix, verdict", [
    (0, "estimation"), (59_999, "affaire"), (60_000, "correct"), (90_000, "correct"),
    (99_000, "correct"), (99_001, "cher"), (300_000, "cher"),
])
def test_verdict_selon_la_fourchette(prix, verdict):
    # L'avis de l'IA ne compte pas quand une fourchette est disponible.
    assert rapport.price_verdict(prix, analyse(verdict_prix="Affaire")) == verdict


@pytest.mark.parametrize("texte, verdict", [
    ("Cher", "cher"), ("Trop cher", "cher"), ("Affaire", "affaire"), ("Pas cher", "affaire"), ("Correct", "correct"), ("", "correct"),
])
def test_verdict_de_l_ia_sans_fourchette(texte, verdict):
    assert rapport.price_verdict(50_000, rapport.normalize_analysis({"verdict_prix": texte})) == verdict


@pytest.mark.parametrize("prix", [0, 100, 700, 5_000, 45_000, 60_000, 75_000, 90_000, 99_000, 250_000, 4_000_000])
@pytest.mark.parametrize("bas, haut", [(300, 700), (15_000, 25_000), (60_000, 90_000), (450_000, 800_000)])
def test_negociation_jamais_au_dessus_du_prix_ni_de_l_estimation(prix, bas, haut):
    data = analyse(prix_estime_min=bas, prix_estime_max=haut)
    plan = rapport.negotiation_plan(prix, data)
    assert 0 < plan["offre"] <= plan["plafond"] <= haut
    if prix:
        assert plan["plafond"] <= prix


def test_ecart_de_prix_coherent_avec_le_verdict():
    couleurs = {"affaire": {"delta-good"}, "correct": {"delta-good", "delta-neutral"}, "cher": {"delta-bad"}}
    for prix in range(10_000, 200_000, 1_000):
        verdict = rapport.price_verdict(prix, analyse())
        assert rapport.price_delta(prix, analyse())[0] in couleurs[verdict], prix


def test_resume_a_partager():
    resume = rapport.build_summary(analyse(recommandation_finale="Négociez."), 100_000, "https://exemple.app")
    resume = resume.replace("\u00a0", " ")
    for attendu in ("Canapé 3 places", "Trop cher", "Prix demandé : 100 000 FCFA", "60 000 – 90 000 FCFA",
                    "Proposer 54 000 FCFA, ne pas dépasser 90 000 FCFA", "Négociez.", "https://exemple.app"):
        assert attendu in resume
    assert "Prix demandé" not in rapport.build_summary(analyse(), 0)


def test_conseil_redige_pour_un_autre_prix():
    data = analyse(recommandation_finale="Négociez ferme.")
    assert rapport.advice_note(100_000, 100_000) == ""
    assert rapport.advice_note(80_000, 100_000) == f"Conseil rédigé pour un prix de {rapport.fmt_fcfa(100_000)}."
    assert rapport.advice_note(80_000, 0) == "Conseil rédigé sans connaître le prix du vendeur."
    # Partagé seul sur WhatsApp, le conseil ne doit pas contredire le nouveau verdict.
    assert "Négociez ferme." in rapport.build_summary(data, 100_000, ai_price=100_000)
    assert "Négociez ferme." in rapport.build_summary(data, 80_000, ai_price=0)
    assert "Négociez ferme." not in rapport.build_summary(data, 80_000, ai_price=100_000)
