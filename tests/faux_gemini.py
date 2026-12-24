"""Faux serveur Gemini, en HTTP local : l'application lui parle avec la vraie bibliothèque
google-genai, seules les réponses de Google sont simulées.

Sert aux tests, et à essayer l'application sans clé API ni frais :

    python tests/faux_gemini.py --port 9900 --delai 3
    GOOGLE_GEMINI_BASE_URL=http://127.0.0.1:9900 streamlit run app.py
"""

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RAPPORT = {
    "is_furniture": True, "titre": "Canapé 3 places", "style": "Moderne", "verdict_prix": "Correct",
    "prix_estime_min": 60000, "prix_estime_max": 90000,
    "scores": {"solidite": 72, "materiaux": 58, "restauration": 81, "global": 68},
    "composition_materiau": [
        {"couche": "Structure", "compo": "Bois blanc", "etat": "Bon"},
        {"couche": "Tissu", "compo": "Simili cuir", "etat": "Craquelé"},
    ],
    "avis_menuisier": "La structure semble saine.", "avis_tapissier": "Le simili est à refaire.",
    "scenarios": [
        {"titre": "Réparer", "icone": "🛠️", "cout": "Moyen", "resultat": "Bon"},
        {"titre": "Housse", "icone": "✨", "cout": "Faible", "resultat": "Bon"},
        {"titre": "Négocier", "icone": "🤝", "cout": "0", "resultat": "Top"},
    ],
    "arguments_negociation": ["Le simili est craquelé sur l'assise", "Un pied est rayé"],
    "points_a_verifier": ["Ressorts de l'assise", "Traces de termites", "Odeur d'humidité"],
    "recommandation_finale": "Négociez en montrant l'état du simili.",
}
CLE_REFUSEE = "cle-refusee"


class FauxGemini:
    """reponses[modèle] (ou reponse, par défaut) peut être un rapport (dict), un texte brut,
    une erreur (code HTTP, message) ou une réponse bloquée par les filtres (None)."""

    def __init__(self, port=0, bavard=False):
        self.modeles = ["gemini-3.7-flash", "gemini-3.8-flash", "gemini-4-hydrogen", "gemini-4-helium",
                        "gemini-2.5-pro", "gemini-4-argon", "gemini-3.8-flash-tts", "gemini-flash-latest"]
        self.reponse, self.reponses, self.erreur_liste = RAPPORT, {}, None
        self.delai, self.delais, self.delai_liste = 0, {}, 0  # secondes (delais : par modèle)
        self.listes, self.analyses = 0, []  # appels reçus : analyses = [(modèle, corps JSON)]
        faux = self

        class Requete(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def repondre(self, code, corps):
                donnees = json.dumps(corps).encode()
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(donnees)))
                    self.end_headers()
                    self.wfile.write(donnees)
                except ConnectionError:
                    pass  # le client a abandonné (délai dépassé)

            def erreur(self, code, message, statut="ERROR"):
                self.repondre(code, {"error": {"code": code, "message": message, "status": statut}})

            def refuse(self):
                # gemini-flash-latest, l'alias de secours, n'existe que dans v1beta.
                if not self.path.startswith("/v1beta/"):
                    self.erreur(404, f"Mauvaise version d'API : {self.path}", "NOT_FOUND")
                elif self.headers.get("x-goog-api-key") == CLE_REFUSEE:
                    self.erreur(400, "API key not valid. Please pass a valid API key.", "INVALID_ARGUMENT")
                else:
                    return False
                return True

            def do_GET(self):
                if self.refuse():
                    return
                faux.listes += 1
                time.sleep(faux.delai_liste)
                if faux.erreur_liste:
                    return self.erreur(*faux.erreur_liste)
                self.repondre(200, {"models": [
                    {"name": f"models/{nom}", "supportedGenerationMethods": ["generateContent", "countTokens"]}
                    for nom in faux.modeles
                ] + [{"name": "models/gemini-embedding-2", "supportedGenerationMethods": ["embedContent"]}]})

            def do_POST(self):
                corps = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.refuse():
                    return
                modele = self.path.split("/models/")[1].split(":")[0]
                faux.analyses.append((modele, corps))
                if bavard:
                    n_photos = len(corps["contents"][0]["parts"]) - 1
                    print(f"Analyse n°{len(faux.analyses)} : {modele}, {n_photos} photo(s)", flush=True)
                time.sleep(faux.delais.get(modele, faux.delai))
                reponse = faux.reponses.get(modele, faux.reponse)
                if callable(reponse):
                    reponse = reponse(corps)
                if isinstance(reponse, tuple):
                    return self.erreur(*reponse)
                if reponse is None:
                    return self.repondre(200, {"promptFeedback": {"blockReason": "SAFETY"}})
                texte = reponse if isinstance(reponse, str) else json.dumps(reponse, ensure_ascii=False)
                self.repondre(200, {"candidates": [
                    {"content": {"role": "model", "parts": [{"text": texte}]}, "finishReason": "STOP"}]})

        self.serveur = ThreadingHTTPServer(("127.0.0.1", port), Requete)
        self.serveur.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.serveur.server_address[1]}"

    def demarrer(self):
        threading.Thread(target=self.serveur.serve_forever, args=(0.05,), daemon=True).start()
        return self

    def arreter(self):
        self.serveur.shutdown()
        self.serveur.server_close()


if __name__ == "__main__":
    options = argparse.ArgumentParser(description="Faux serveur Gemini")
    options.add_argument("--port", type=int, default=9900)
    options.add_argument("--delai", type=float, default=3, help="durée de chaque analyse, en secondes")
    options = options.parse_args()
    faux_gemini = FauxGemini(options.port, bavard=True)
    faux_gemini.delai = options.delai
    print(f"Faux serveur Gemini : GOOGLE_GEMINI_BASE_URL={faux_gemini.url}", flush=True)
    faux_gemini.serveur.serve_forever()
