"""Journal Google Sheets : le vrai gspread, branché sur une feuille simulée en mémoire."""

import logging
import re
from urllib.parse import unquote

import gspread
import pytest

from gaskiyar import journal as j

SECRETS = {"type": "service_account", "client_email": "robot@example.com",
           "spreadsheet": "https://docs.google.com/spreadsheets/d/ID/edit#gid=0"}
ANCIENNES = [["Date", "Type_Meuble", "Prix_FCFA", "Score_Global", "Verdict_IA", "ID_Analyse", "Avis_Client"]] + [
    [f"2026-11-{jour:02d} 10:00:00", "Canapé", 50000 + jour, 60, "Correct", f"GK-{jour}", ""] for jour in range(1, 21)]
LIGNE = {"Date": "2026-12-24 17:00:00", "Type_Meuble": "Lit 2 places", "Prix_FCFA": 75000, "Score_Global": 68,
         "Verdict_IA": "Cher", "Estimation_Min_FCFA": 40000, "Estimation_Max_FCFA": 60000,
         "ID_Analyse": "GK-nouveau", "Avis_Client": None}


class Reponse:
    def __init__(self, corps, code=200):
        self.corps, self.ok, self.text = corps, code < 400, str(corps)

    def json(self):
        return self.corps


class FausseFeuille:
    """Partie de l'API Google Sheets utilisée par le journal. Toute autre commande (effacer la
    feuille, par exemple) fait échouer le test."""

    def __init__(self, lignes=(), onglet="Sheet1", largeur=26):
        self.lignes, self.onglet, self.largeur = [list(ligne) for ligne in lignes], onglet, largeur
        self.pannes = []  # une par écriture : None, "avant" (rien n'est écrit), "apres" (réponse perdue)
        self.imprevus, self.appels = [], []

    def request(self, method, url, params=None, json=None, **_):
        self.appels.append(url)
        panne = self.pannes.pop(0) if method != "get" and self.pannes else None
        if panne == "avant":
            raise ConnectionError("coupure réseau")
        try:
            reponse = self.executer(method, unquote(url), params or {}, json)
        except Exception as e:
            self.imprevus.append(f"{method} {url} : {e!r}")
            raise
        if panne == "apres":
            raise ConnectionError("coupure réseau")
        return reponse

    def executer(self, method, url, params, corps):
        if url.startswith("https://www.googleapis.com/drive/v3/files"):
            self.recherche = params["q"]
            return Reponse({"files": [{"id": "ID", "name": "Mon journal"}]})
        chemin = url.split("/v4/spreadsheets/ID")[1]
        if (method, chemin) == ("get", ""):
            return Reponse({"spreadsheetId": "ID", "properties": {"title": "Mon journal"}, "sheets": [
                {"properties": {"sheetId": 0, "title": self.onglet, "index": 0,
                                "gridProperties": {"rowCount": 1000, "columnCount": self.largeur}}}]})
        if (method, chemin) == ("post", ":batchUpdate"):
            (nom, demande), = corps["requests"][0].items()
            if nom == "addSheet":
                self.onglet, self.lignes = demande["properties"]["title"], []
                self.largeur = demande["properties"]["gridProperties"]["columnCount"]
                return Reponse({"replies": [{"addSheet": {"properties": {**demande["properties"], "sheetId": 1}}}]})
            assert nom == "updateSheetProperties" and demande["fields"] == "gridProperties/columnCount"
            self.largeur = demande["properties"]["gridProperties"]["columnCount"]
            return Reponse({"replies": [{}]})
        if (method, chemin) == ("post", "/values:batchUpdate"):
            assert corps["valueInputOption"] == "USER_ENTERED"
            for bloc in corps["data"]:
                self.ecrire(bloc["range"], bloc["values"])
            return Reponse({})
        plage = chemin[len("/values/"):]
        if method == "get":
            return Reponse({"range": plage, "majorDimension": "ROWS", "values": self.lire(plage)})
        if method == "put":
            self.ecrire(plage, corps["values"])
            return Reponse({})
        assert (method, plage) == ("post", f"'{self.onglet}'!A1:append")
        assert (params["valueInputOption"], params["insertDataOption"]) == ("USER_ENTERED", "INSERT_ROWS")
        # Google ajoute la ligne sous le tableau qui contient A1 (il s'arrête à la 1re ligne vide).
        fin = next((i for i, ligne in enumerate(self.lignes) if not any(ligne)), len(self.lignes))
        self.lignes[fin:fin] = [list(ligne) for ligne in corps["values"]]
        return Reponse({})

    def lire(self, plage):
        onglet, debut, fin = re.fullmatch(r"'(.+)'!([A-Z]+1):([A-Z]+|1)", plage).groups()
        assert onglet == self.onglet
        if fin == "1":  # ligne des titres
            return [ligne for ligne in self.lignes[:1] if ligne]
        colonne = gspread.utils.a1_to_rowcol(debut)[1] - 1
        valeurs = [str(ligne[colonne]) if colonne < len(ligne) else "" for ligne in self.lignes]
        return [valeurs] if any(valeurs) else []

    def ecrire(self, plage, valeurs):
        onglet, cellule = re.fullmatch(r"'(.+)'!([A-Z]+\d+)", plage).groups()
        assert onglet == self.onglet
        y, x = gspread.utils.a1_to_rowcol(cellule)
        for dy, ligne in enumerate(valeurs):
            assert x + len(ligne) - 1 <= self.largeur, "hors de la feuille : refusé par Google"
            while len(self.lignes) < y + dy:
                self.lignes.append([])
            cible = self.lignes[y + dy - 1]
            cible += [""] * (x - 1 + len(ligne) - len(cible))
            cible[x - 1:x - 1 + len(ligne)] = ligne

    def tableau(self):
        """Lignes du journal, sous forme de dictionnaires."""
        titres, *lignes = self.lignes
        return [dict(zip(titres, ligne)) for ligne in lignes]


@pytest.fixture
def ouvrir(monkeypatch):
    """Journal relié à une fausse feuille."""
    monkeypatch.setattr(j, "RETRY_DELAYS_SECONDS", (0, 0))
    feuilles = []

    def ouvrir(feuille, secrets=SECRETS):
        def connexion(compte):
            assert set(compte) == {"type", "client_email"}  # le reste n'est pas pour Google
            return gspread.Client(auth=None, session=feuille)
        monkeypatch.setattr(gspread, "service_account_from_dict", connexion)
        feuilles.append(feuille)
        return j.Journal(secrets)

    yield ouvrir
    assert [f.imprevus for f in feuilles] == [[] for _ in feuilles]


def test_une_ligne_ajoutee_sans_toucher_aux_autres(ouvrir):
    feuille = FausseFeuille(ANCIENNES)
    journal = ouvrir(feuille)
    journal.add(LIGNE)
    journal.flush()
    assert len(feuille.lignes) == len(ANCIENNES) + 1
    assert [ligne[:7] for ligne in feuille.lignes[:-1]] == ANCIENNES
    assert feuille.tableau()[-1] == {**LIGNE, "Avis_Client": ""}


def test_feuille_vide(ouvrir):
    feuille = FausseFeuille()
    journal = ouvrir(feuille)
    journal.add(LIGNE)
    journal.flush()
    assert feuille.lignes[0] == list(j.COLUMNS)
    assert feuille.tableau() == [{**LIGNE, "Avis_Client": ""}]


def test_ancienne_feuille_sans_place_pour_les_nouvelles_colonnes(ouvrir):
    feuille = FausseFeuille([["Date", "Type_Meuble"], ["2026-01-01", "Table"]], largeur=2)
    journal = ouvrir(feuille)
    journal.add(LIGNE)
    journal.flush()
    assert feuille.lignes[0][:3] == ["Date", "Type_Meuble", "Prix_FCFA"]
    assert feuille.lignes[1] == ["2026-01-01", "Table"]
    assert feuille.tableau()[1]["Prix_FCFA"] == 75000


def test_colonnes_du_proprietaire(ouvrir):
    feuille = FausseFeuille(ANCIENNES)
    journal = ouvrir(feuille)
    journal.add(LIGNE)
    journal.flush()
    # Il ajoute une colonne à lui et inverse les autres : la ligne suivante s'adapte.
    feuille.lignes = [["Mes notes", *reversed(ligne + [""] * (9 - len(ligne)))] for ligne in feuille.lignes]
    journal.add({**LIGNE, "ID_Analyse": "GK-suivant"})
    journal.flush()
    assert feuille.tableau()[-1] == {**LIGNE, "ID_Analyse": "GK-suivant", "Avis_Client": "", "Mes notes": ""}


@pytest.mark.parametrize("panne", ["avant", "apres"])
def test_coupure_pendant_l_ecriture(ouvrir, caplog, panne):
    feuille = FausseFeuille([list(j.COLUMNS)] + [[*ligne[:5], 1, 2, *ligne[5:]] for ligne in ANCIENNES[1:]])
    avant = [list(ligne) for ligne in feuille.lignes]
    feuille.pannes = [panne]
    journal = ouvrir(feuille)
    journal.add(LIGNE)
    journal.flush()
    assert feuille.lignes[:-1] == avant  # rien n'est perdu
    assert [r["ID_Analyse"] for r in feuille.tableau()].count("GK-nouveau") == 1  # ni écrit deux fois
    assert "nouvel essai" in caplog.text


def test_panne_durable_signalee_sans_bloquer_la_suite(ouvrir, caplog):
    feuille = FausseFeuille([list(j.COLUMNS)])
    feuille.pannes = ["avant"] * 3
    journal = ouvrir(feuille)
    journal.add(LIGNE)
    journal.add({**LIGNE, "ID_Analyse": "GK-suivant"})
    journal.flush()
    assert [r["ID_Analyse"] for r in feuille.tableau()] == ["GK-suivant"]
    assert "abandon" in caplog.text and "coupure réseau" in caplog.text


def test_avis_du_client(ouvrir):
    feuille = FausseFeuille(ANCIENNES)
    journal = ouvrir(feuille)
    journal.update("GK-7", {"Avis_Client": "👍"})
    journal.flush()
    attendu = [list(ligne) for ligne in ANCIENNES]
    attendu[7][6] = "👍"
    assert [ligne[:7] for ligne in feuille.lignes] == attendu


def test_prix_indique_apres_coup(ouvrir):
    feuille = FausseFeuille()
    journal = ouvrir(feuille)
    journal.add({**LIGNE, "Prix_FCFA": None, "Verdict_IA": "Estimation"})
    journal.update("GK-nouveau", {"Prix_FCFA": 50000, "Verdict_IA": "Correct"})
    journal.flush()
    assert feuille.tableau() == [{**LIGNE, "Prix_FCFA": 50000, "Verdict_IA": "Correct", "Avis_Client": ""}]


def test_avis_sur_une_ligne_supprimee(ouvrir, caplog):
    feuille = FausseFeuille(ANCIENNES)
    journal = ouvrir(feuille)
    journal.update("GK-absent", {"Avis_Client": "👎"})
    journal.flush()
    assert [ligne[:7] for ligne in feuille.lignes] == ANCIENNES
    assert "GK-absent" in caplog.text


@pytest.mark.parametrize("texte", ["=IMPORTDATA(\"http://exemple\")", "+227 90", "-10 %", "@SUM(1)"])
def test_un_texte_de_l_ia_n_est_jamais_une_formule(ouvrir, texte):
    feuille = FausseFeuille()
    journal = ouvrir(feuille)
    journal.add({**LIGNE, "Type_Meuble": texte})
    journal.flush()
    assert feuille.tableau()[0]["Type_Meuble"] == "'" + texte


def test_onglet_absent(ouvrir):
    feuille = FausseFeuille(onglet="Feuille 1")
    journal = ouvrir(feuille)
    journal.add(LIGNE)
    journal.flush()
    assert feuille.onglet == "Sheet1" and len(feuille.tableau()) == 1


def test_fichier_designe_par_son_titre(ouvrir):
    feuille = FausseFeuille()
    journal = ouvrir(feuille, {**SECRETS, "spreadsheet": "Mon journal", "worksheet": "DOSSIER"})
    journal.add(LIGNE)
    journal.flush()
    assert "Mon journal" in feuille.recherche and "DOSSIER" in feuille.recherche
    assert len(feuille.tableau()) == 1


def test_connexion_reutilisee(ouvrir):
    feuille = FausseFeuille()
    journal = ouvrir(feuille)
    for i in range(3):
        journal.add({**LIGNE, "ID_Analyse": f"GK-{i}"})
    journal.flush()
    assert sum(url.endswith("/ID") for url in feuille.appels) == 2  # ouverture du fichier, puis de l'onglet


def test_configuration():
    assert j.is_configured(SECRETS)
    assert not j.is_configured({})
    assert not j.is_configured({"spreadsheet": SECRETS["spreadsheet"]})  # feuille publique : lecture seule
    assert not j.is_configured({"type": "service_account"})


@pytest.fixture(autouse=True)
def journaux(caplog):
    caplog.set_level(logging.WARNING)
