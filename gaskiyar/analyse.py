"""Analyse complète d'un meuble, en arrière-plan.

L'appel à l'IA est long et payant. Fait dans l'exécution normale de la page, il était
interrompu puis relancé (et facturé une deuxième fois) dès que le réseau du client coupait
ou qu'il touchait à la page. Dans son propre fil d'exécution, il va au bout, une seule fois.

Aucun appel à Streamlit ici : ce fil n'est rattaché à aucune page."""

import threading
import uuid
from concurrent.futures import Future

from gaskiyar.gemini import AnalysisError, analyze_photos
from gaskiyar.journal import analysis_row
from gaskiyar.rapport import extract_json, is_furniture_answer, normalize_analysis, refusal_reason


def run_analysis(photos, price, offer_details, api_key, journal=None):
    """Interroge l'IA, interprète sa réponse et l'inscrit au journal (s'il y en a un).

    Renvoie toujours un résultat affichable : « status » vaut success, not_furniture,
    json_error ou error. « ai_price » est le prix que connaissait l'IA en rédigeant son
    conseil : le client peut ensuite le changer dans le rapport."""
    try:
        answer = extract_json(analyze_photos(photos, price, offer_details, api_key))
        if answer is None:
            return {"status": "json_error"}
        if not is_furniture_answer(answer):
            return {"status": "not_furniture", "reason": refusal_reason(answer)}
        data = normalize_analysis(answer)
    except AnalysisError as e:
        return {"status": "error", "error_kind": e.kind, "error_msg": str(e)}
    except Exception as e:  # imprévu : le client doit voir un message, pas une attente sans fin
        return {"status": "error", "error_kind": "unknown", "error_msg": f"{type(e).__name__} : {e}"}
    # Identifiant de la ligne du journal : permet d'y rattacher ensuite l'avis du client.
    analysis_id = "GK-" + uuid.uuid4().hex[:10]
    if journal is not None:
        journal.add(analysis_row(analysis_id, data, price))
    return {"status": "success", "id": analysis_id, "data": data, "ai_price": price}


def in_background(function, *args):
    """Lance function(*args) dans un fil d'exécution et renvoie son résultat à venir (Future).

    Le fil est « daemon » : contrairement à ceux d'un ThreadPoolExecutor, il n'empêche pas
    l'application de redémarrer pendant une analyse."""
    future = Future()

    def work():
        try:
            future.set_result(function(*args))
        except Exception as e:
            future.set_exception(e)

    threading.Thread(target=work, daemon=True, name="gk-analyse").start()
    return future
