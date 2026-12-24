"""Analyse complète en arrière-plan."""

import threading

import pytest
from faux_gemini import RAPPORT

from gaskiyar import analyse


class FauxJournal(list):
    add = list.append


def test_resultat_et_ligne_du_journal(gemini):
    journal = FauxJournal()
    resultat = analyse.run_analysis([b"photo"], 100_000, "", "cle", journal)
    assert resultat["status"] == "success" and resultat["data"]["titre"] == RAPPORT["titre"]
    ligne, = journal
    assert ligne["ID_Analyse"] == resultat["id"]
    assert resultat["ai_price"] == 100_000
    assert (ligne["Prix_FCFA"], ligne["Verdict_IA"], ligne["Score_Global"]) == (100_000, "Cher", 68)


def test_ligne_du_journal_sans_prix(gemini):
    journal = FauxJournal()
    analyse.run_analysis([b"photo"], 0, "", "cle", journal)
    assert (journal[0]["Prix_FCFA"], journal[0]["Verdict_IA"]) == (None, "Estimation")


@pytest.mark.parametrize("reponse, statut", [
    ({"is_furniture": False, "raison_refus": "Une moto."}, "not_furniture"),
    ("pas du JSON", "json_error"), (None, "error"), ((503, "overloaded"), "error")])
def test_echecs_non_inscrits_au_journal(gemini, reponse, statut):
    gemini.reponse = reponse
    journal = FauxJournal()
    assert analyse.run_analysis([b"photo"], 0, "", "cle", journal)["status"] == statut
    assert not journal


def test_erreur_imprevue_affichable(monkeypatch):
    monkeypatch.setattr(analyse, "analyze_photos", lambda *a: 1 / 0)
    resultat = analyse.run_analysis([], 0, "", "cle")
    assert (resultat["status"], resultat["error_kind"]) == ("error", "unknown")
    assert "ZeroDivisionError" in resultat["error_msg"]


def test_arriere_plan():
    feu_vert = threading.Event()
    futur = analyse.in_background(lambda x: feu_vert.wait(5) and x * 2, 21)
    assert not futur.done()
    feu_vert.set()
    assert futur.result(timeout=5) == 42
    with pytest.raises(ZeroDivisionError):
        analyse.in_background(lambda: 1 / 0).result(timeout=5)
