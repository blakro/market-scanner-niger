"""Journal des analyses dans une feuille Google Sheets (facultatif).

Chaque analyse ajoute une ligne, et l'avis du client ne modifie que sa cellule. Les autres
lignes ne sont jamais réécrites : une coupure réseau ne peut donc pas effacer le journal."""

import logging
import queue
import threading
import time
from datetime import datetime

from gaskiyar.rapport import NIAMEY_TIME, VERDICTS, price_verdict

WORKSHEET = "Sheet1"
COLUMNS = ("Date", "Type_Meuble", "Prix_FCFA", "Score_Global", "Verdict_IA", "Estimation_Min_FCFA",
           "Estimation_Max_FCFA", "ID_Analyse", "Avis_Client")
TIMEOUT_SECONDS = 30
# Attente avant chaque nouvel essai. La minute laisse passer une limite de Google, qui
# compte les appels par minute.
RETRY_DELAYS_SECONDS = (5, 60)

# Visible dans les journaux de l'application (« Manage app » sur Streamlit Cloud).
log = logging.getLogger(__name__)


def price_cells(price, data):
    """Cellules qui dépendent du prix demandé (vide si le client ne l'a pas donné)."""
    return {"Prix_FCFA": price or None, "Verdict_IA": VERDICTS[price_verdict(price, data)]["sheet"]}


def analysis_row(analysis_id, data, price):
    """Ligne du journal pour une analyse réussie."""
    return {
        "Date": datetime.now(NIAMEY_TIME).strftime("%Y-%m-%d %H:%M:%S"),
        "Type_Meuble": data["titre"],
        "Score_Global": data["scores"]["global"],
        "Estimation_Min_FCFA": data["prix_estime_min"],
        "Estimation_Max_FCFA": data["prix_estime_max"],
        "ID_Analyse": analysis_id,
        **price_cells(price, data),
    }


def is_configured(secrets):
    """Le journal a besoin d'un compte de service Google et de la feuille où écrire."""
    return secrets.get("type") == "service_account" and bool(secrets.get("spreadsheet"))


def to_cell(value):
    """Valeur à écrire dans une cellule. Google Sheets lirait comme une formule un texte qui
    commence par « = », « + », « - » ou « @ » (le type de meuble est écrit par l'IA) :
    l'apostrophe, qu'il n'affiche pas, le garde en simple texte."""
    if value is None:
        return ""
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


class Journal:
    """Écrit dans la feuille en arrière-plan, une opération à la fois : le client n'attend
    pas, et une seule instance peut servir à toutes les sessions."""

    def __init__(self, secrets):
        self._secrets = dict(secrets)
        self._sheet = None
        self._operations = queue.Queue()
        threading.Thread(target=self._work, daemon=True, name="gk-journal").start()

    def add(self, row):
        """Ajoute la ligne d'une analyse : {colonne: valeur}, ID_Analyse obligatoire."""
        self._operations.put((self._add, row))

    def update(self, analysis_id, cells):
        """Complète la ligne d'une analyse déjà ajoutée : {colonne: valeur}."""
        self._operations.put((self._update, analysis_id, cells))

    def flush(self):
        """Attend la fin des écritures en cours."""
        self._operations.join()

    def _work(self):
        while True:
            operation, *args = self._operations.get()
            for delay in (*RETRY_DELAYS_SECONDS, None):
                try:
                    operation(*args)
                    break
                except Exception as e:
                    self._sheet = None  # nouvelle connexion au prochain essai
                    log.warning("Journal Google Sheets : écriture impossible, %s. %s : %s",
                                "abandon" if delay is None else f"nouvel essai dans {delay} s",
                                type(e).__name__, e)
                    if delay is not None:
                        time.sleep(delay)
            self._operations.task_done()

    def _open(self):
        """Onglet du journal et ses titres de colonnes. Les titres sont relus à chaque
        écriture : le propriétaire peut déplacer ou ajouter des colonnes à tout moment."""
        import gspread  # chargé seulement si le journal sert : ~20 Mo de mémoire
        if self._sheet is None:
            account = dict(self._secrets)
            # Mêmes secrets qu'avec st-gsheets-connection : « spreadsheet » est l'adresse ou
            # le titre du fichier, « worksheet » le dossier Drive où chercher ce titre.
            name, folder_id = account.pop("spreadsheet"), account.pop("worksheet", None)
            client = gspread.service_account_from_dict(account)
            client.set_timeout(TIMEOUT_SECONDS)
            book = client.open_by_url(name) if "://" in name else client.open(name, folder_id)
            try:
                self._sheet = book.worksheet(WORKSHEET)
            except gspread.WorksheetNotFound:  # ex : « Feuille 1 » dans un nouveau fichier
                self._sheet = book.add_worksheet(WORKSHEET, rows=1000, cols=len(COLUMNS))
        header = self._sheet.row_values(1)
        missing = [name for name in COLUMNS if name not in header]
        if missing:
            width = len(header) + len(missing)
            if width > self._sheet.col_count:
                self._sheet.resize(cols=width)
            self._sheet.update(values=[missing],
                               range_name=gspread.utils.rowcol_to_a1(1, len(header) + 1))
        return self._sheet, header + missing

    @staticmethod
    def _find_row(sheet, header, analysis_id):
        ids = sheet.col_values(header.index("ID_Analyse") + 1)
        return ids.index(analysis_id) + 1 if analysis_id in ids else None

    def _add(self, row):
        sheet, header = self._open()
        # Déjà là : l'essai précédent avait réussi, seule la réponse de Google s'est perdue.
        if self._find_row(sheet, header, row["ID_Analyse"]):
            return
        # INSERT_ROWS insère une nouvelle ligne sous le tableau : rien n'est jamais écrasé.
        sheet.append_row([to_cell(row.get(name)) for name in header], table_range="A1",
                         value_input_option="USER_ENTERED", insert_data_option="INSERT_ROWS")

    def _update(self, analysis_id, cells):
        sheet, header = self._open()
        row = self._find_row(sheet, header, analysis_id)
        if row is None:
            log.warning("Journal Google Sheets : ligne %s introuvable, %s non enregistré",
                        analysis_id, ", ".join(cells))
            return
        from gspread.utils import rowcol_to_a1
        sheet.batch_update(
            [{"range": rowcol_to_a1(row, header.index(name) + 1), "values": [[to_cell(value)]]}
             for name, value in cells.items()],
            value_input_option="USER_ENTERED")
