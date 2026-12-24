"""Appel à Gemini : choix du modèle, consigne, modèles de secours et erreurs.

Aucun appel à Streamlit ici : l'analyse tourne dans un fil d'exécution séparé, où
st.session_state n'est pas utilisable."""

import queue
import re
import threading
import time

from google import genai
from google.genai import types

from gaskiyar.photos import MAX_PHOTOS

# Les alias de FALLBACK_MODELS n'existent que dans l'API v1beta, alors que google-genai
# utilise v1 par défaut depuis sa version 3 : ne pas retirer cette option.
API_VERSION = "v1beta"
# Alias maintenus par Google vers ses derniers modèles rapides (si la liste est inaccessible).
FALLBACK_MODELS = ("models/gemini-flash-latest", "models/gemini-flash-lite-latest")
# Délai max de chaque appel à l'IA avant d'afficher un message clair.
AI_TIMEOUT_SECONDS = 90
# Nombre max de modèles essayés pour une analyse (le meilleur, puis les secours).
MAX_ATTEMPTS = 3
# Un modèle disponible répond en 3 à 10 secondes ; surchargé, il refuse ou fait attendre plus
# d'une minute (mesuré en décembre 2026). Passé ce délai, on interroge aussi le suivant.
SLOW_SECONDS = 12
# Un modèle qui a tardé ou échoué passe après les autres pendant ce temps : le client qui
# compare plusieurs meubles n'attend pas à chaque fois.
DEMOTION_SECONDS = 10 * 60
# La liste des modèles de Google change rarement : inutile de la redemander (aller-retour
# réseau) pour chaque visiteur.
MODELS_CACHE_SECONDS = 6 * 3600


# --- ERREURS ---
# Les appels partent du serveur : ces messages ne doivent pas accuser la connexion ou la
# photo du client quand le problème vient du service IA.
ERROR_MESSAGES = {
    "no_key": "Clé API manquante. Ouvrez la section Configuration ci-dessus.",
    "api_key": "Clé API refusée par Google. Vérifiez-la (section Configuration ci-dessus, ou "
               "secrets de l'application).",
    "overload": "Le service IA est momentanément surchargé. Réessayez dans quelques instants : "
                "vos photos et votre prix sont conservés.",
    "timeout": "L'analyse a pris trop de temps. Réessayez : vos photos et votre prix sont conservés.",
    "network": "Le service IA est injoignable pour le moment. Réessayez : vos photos et votre "
               "prix sont conservés.",
    "blocked": "L'IA n'a pas pu analyser cette photo. Essayez avec une autre photo, plus nette "
               "et bien cadrée.",
    "model": "Le modèle d'IA a changé. Réessayez : l'application va choisir automatiquement le "
             "bon modèle.",
    "unknown": "Une erreur inattendue s'est produite pendant l'analyse. Réessayez, ou essayez "
               "avec une photo plus nette.",
}


class AnalysisError(Exception):
    """Échec de l'analyse. kind choisit le message affiché au client (ERROR_MESSAGES) ;
    str(erreur) garde le détail technique."""

    def __init__(self, kind, detail=""):
        super().__init__(str(detail) or kind)
        self.kind = kind


def classify_error(error):
    """Classe une erreur de Gemini ou du réseau (clé de ERROR_MESSAGES).

    Les erreurs réseau sont reconnues par leur nom : selon la version de google-genai,
    elles viennent de httpx ou de httpx2, deux bibliothèques aux classes distinctes."""
    if isinstance(error, AnalysisError):
        return error.kind
    code = getattr(error, "code", None)
    low = str(error).lower()
    if code in (401, 403) or "api key not valid" in low or "api_key_invalid" in low:
        return "api_key"
    if code == 404:
        return "model"
    if code in (408, 504):
        return "timeout"
    if code == 429 or (isinstance(code, int) and code >= 500):
        return "overload"
    if code == 400 and "image" in low:  # ex : "Unable to process input image"
        return "blocked"
    names = " ".join(cls.__name__ for cls in type(error).__mro__)
    if "Timeout" in names:
        return "timeout"
    # Clé collée avec des caractères impossibles dans un en-tête HTTP.
    if "LocalProtocolError" in names or "UnicodeEncodeError" in names:
        return "api_key"
    if any(name in names for name in ("ConnectionError", "TransportError", "NetworkError")):
        return "network"
    return "unknown"


# --- CHOIX DU MODÈLE ---
# Variantes spécialisées (voix, génération d'images, temps réel...) qui acceptent
# generateContent mais ne savent pas analyser une photo et répondre en JSON.
UNSUITABLE_MODEL_HINTS = ("tts", "image", "live", "audio", "embedding", "aqa", "robotics",
                          "computer-use", "customtools", "transcribe", "banana", "omni")
# Familles de modèles. Depuis Gemini 4, les noms ne disent plus « flash » ou « pro » : Hydrogen
# succède à Flash et Helium à Flash-Lite ; les autres (Neon, Carbon, Argon...) sont plus
# puissants et plus chers.
FLASH, HYDROGEN, LITE, PRO, OTHER = range(5)


def model_family(name):
    low = name.lower()
    if "flash" in low:
        return LITE if "lite" in low else FLASH
    if "hydrogen" in low:
        return HYDROGEN
    if "helium" in low:
        return LITE
    return PRO if "pro" in low else OTHER


def rank_models(model_names):
    """Modèles capables de faire l'analyse, du meilleur choix au dernier recours : par famille
    (Flash et Hydrogen d'abord), stables avant préversions, version la plus récente d'abord."""
    def rank(name):
        low = name.lower()
        family = model_family(name)
        version = re.search(r"gemini-(\d+(?:\.\d+)?)", low)
        unstable = any(tag in low for tag in ("preview", "exp", "thinking"))
        return (FLASH if family == HYDROGEN else family, unstable,
                -float(version.group(1)) if version else 0.0)

    candidates = [n for n in model_names if n.split("/")[-1].startswith("gemini-")
                  and not any(hint in n.lower() for hint in UNSUITABLE_MODEL_HINTS)]
    return sorted(candidates, key=rank)


def models_to_try(model_names):
    """Le meilleur modèle, puis les modèles de secours (MAX_ATTEMPTS en tout).

    D'abord un modèle léger : quand Google est surchargé, il répond en 7 à 14 secondes, contre
    plus d'une minute pour les Flash. Ensuite les autres familles rapides, car les modèles d'une
    même famille sont souvent surchargés ensemble. Jamais de modèle bien plus cher."""
    ranked = rank_models(model_names)
    if not ranked:
        return list(FALLBACK_MODELS)
    known = {model_family(ranked[0])}
    other_families, others = [], []
    for name in ranked[1:]:
        family = model_family(name)
        if family > LITE or name.endswith("-latest"):  # -latest : autre nom d'un modèle déjà listé
            continue
        (others if family in known else other_families).append(name)
        known.add(family)
    other_families.sort(key=lambda name: model_family(name) != LITE)
    return (ranked[:1] + other_families + others)[:MAX_ATTEMPTS]


_demoted_until = {}  # modèle -> heure jusqu'à laquelle il passe après les autres


def demote(model):
    _demoted_until[model] = time.monotonic() + DEMOTION_SECONDS


def is_demoted(model):
    return time.monotonic() < _demoted_until.get(model, 0)


_models_cache = {}  # clé API -> (date d'expiration, noms des modèles)
_models_lock = threading.Lock()


def available_models(client, api_key):
    """Noms des modèles utilisables avec cette clé, gardés en mémoire quelques heures
    pour toutes les sessions. Renvoie [] si la liste est inaccessible."""
    with _models_lock:
        expires, names = _models_cache.get(api_key, (0, []))
    if time.monotonic() < expires:
        return names
    config = {"page_size": 200, "http_options": {"timeout": SLOW_SECONDS * 1000}}
    try:
        names = [m.name for m in client.models.list(config=config)
                 if "generateContent" in (m.supported_actions or [])]
    except Exception as e:
        if classify_error(e) == "api_key":
            raise  # inutile de tenter l'analyse : elle échouerait de la même façon
        return []
    if names:
        with _models_lock:
            _models_cache[api_key] = (time.monotonic() + MODELS_CACHE_SECONDS, names)
    return names


def forget_models(api_key):
    """Oublie la liste des modèles (un modèle a été retiré par Google entre-temps)."""
    with _models_lock:
        _models_cache.pop(api_key, None)


# --- ANALYSE ---
def build_prompt(price, offer_details=""):
    if price:
        price_context = f"Prix demandé par le vendeur : {price} FCFA"
    else:
        price_context = "le vendeur n'a pas encore donné de prix : estime seulement sa valeur"
    # Précisions du client (ex : "salon 7 places") : indispensables quand le vendeur
    # n'a photographié qu'une partie de l'ensemble, pour estimer l'offre complète.
    offer_context = (
        f"\n    Le client précise ce que propose le vendeur : « {offer_details} ». Sers-t'en pour "
        "connaître la composition de l'offre (nombre de places, pièces comprises...), y compris "
        "les pièces absentes des photos."
        if offer_details else ""
    )
    return f"""
    Tu es un expert menuisier à Niamey (Niger). Analyse ce meuble ou cet ensemble de meubles ({price_context}).{offer_context}
    Tu reçois une ou plusieurs photos (jusqu'à {MAX_PHOTOS}) d'UNE MÊME OFFRE : soit un seul meuble
    (plusieurs angles, gros plans), soit un ENSEMBLE ASSORTI vendu en une fois (ex : salon 7 places
    = canapés + fauteuils, chambre à coucher = lit + armoire + chevets, table + chaises).
    Croise les informations entre les photos pour affiner ton diagnostic (structure, matériaux, défauts).

    Liste des objets acceptés : Canapé, fauteuil, table basse, meuble TV, lit, armoire, commode, chevet, table à manger, chaise, buffet, bureau, bibliothèque, console, meuble à chaussures, dressing, lit superposé, canapé-lit, banquette, table de cuisine, tabouret, meuble sous-vasque, et les ensembles de ces meubles (salon complet, chambre à coucher, salle à manger).

    RÈGLE DE VALIDATION STRICTE : examine CHAQUE photo individuellement et juge son SUJET PRINCIPAL.
    Sont VALIDES :
    - une photo de DÉTAIL (gros plan sur le tissu, le bois, un pied, un tiroir, une charnière,
      une rayure, un assemblage...), même si le meuble n'y apparaît pas en entier : c'est
      justement ce qui permet un diagnostic précis ;
    - les photos des différentes PIÈCES d'un même ensemble, prises séparément (le vendeur n'a pas
      toujours de vue d'ensemble) : on les reconnaît au même tissu, à la même couleur, à la même
      finition ou au même style ;
    - une capture d'écran d'annonce (Marketplace, WhatsApp...) : ignore l'interface du téléphone
      (barre d'état, boutons, bandes noires).
    Le décor autour du meuble (tapis, rideaux, objets posés, autre meuble au second plan) n'est
    jamais un motif de refus.
    En revanche, si NE SERAIT-CE QU'UNE SEULE des photos a pour sujet autre chose qu'un meuble
    (personne, animal, véhicule, autre objet) ou est totalement floue ou vide, OU si les photos
    montrent des meubles sans rapport entre eux (ni le même meuble, ni le même ensemble), renvoie
    pour l'ensemble de la soumission, même si les autres photos sont valides :
    {{"is_furniture": false, "raison_refus": "Explication courte pour l'utilisateur, ex : La photo 2 montre une moto."}}

    Sinon, renvoie un JSON valide STRICT :
    {{
        "is_furniture": true,
        "titre": "Type précis (ex: Table de chevet)",
        "style": "Style identifié",
        "verdict_prix": "Cher / Correct / Affaire",
        "prix_estime_min": 15000,
        "prix_estime_max": 25000,
        "scores": {{
            "solidite": 75,
            "materiaux": 60,
            "restauration": 90,
            "global": 70
        }},
        "composition_materiau": [
            {{"couche": "Matière Principale", "compo": "ex: Bois massif", "etat": "ex: Bon"}},
            {{"couche": "Finition/Tissu", "compo": "ex: Vernis", "etat": "ex: Rayé"}}
        ],
        "avis_menuisier": "Avis structure...",
        "avis_tapissier": "Avis finition...",
        "scenarios": [
            {{"titre": "Réparer", "icone": "🛠️", "cout": "Cher", "resultat": "Moyen"}},
            {{"titre": "Housse/Vernis", "icone": "✨", "cout": "Faible", "resultat": "Bon"}},
            {{"titre": "Négocier", "icone": "🤝", "cout": "0", "resultat": "Top"}}
        ],
        "arguments_negociation": [
            "Argument à donner au vendeur pour faire baisser le prix"
        ],
        "points_a_verifier": [
            "Vérification rapide à faire sur place avant de payer"
        ],
        "recommandation_finale": "Conseil court et actionnable."
    }}
    RÈGLES :
    - Les scores sont sur 100.
    - prix_estime_min et prix_estime_max sont des nombres entiers en FCFA : la valeur d'occasion
      de CE meuble (ou de TOUT l'ensemble) dans son état réel, cohérente avec le marché de Niamey
      (Katako, Wadata, Marketplace).
    - Pour un ensemble : "titre" donne sa composition (ex : "Salon 7 places : canapé 3 places +
      canapé 2 places + 2 fauteuils") ; prix, scores et avis portent sur l'ensemble complet, y
      compris les pièces annoncées par le client mais absentes des photos (suppose-les dans le
      même état et ajoute dans points_a_verifier de les examiner sur place). Si un meuble visible
      n'est peut-être pas compris dans l'offre (ex : table basse), ajoute dans points_a_verifier
      de demander au vendeur s'il est inclus dans le prix.
    - verdict_prix compare le prix demandé à ta fourchette : "Affaire" s'il est en dessous,
      "Correct" s'il est dedans, "Cher" s'il est au-dessus (vide si aucun prix n'est donné).
    - arguments_negociation : 2 ou 3 arguments courts et concrets. D'abord les défauts visibles
      sur les photos ; à défaut, ce qui limite vraiment la valeur du meuble (tissu clair
      salissant, pièce vendue seule, entretien à prévoir...). N'invente jamais un défaut.
    - points_a_verifier : 2 à 4 vérifications rapides adaptées à ce meuble (5 au plus pour un
      ensemble), impossibles à voir sur photo (tiroirs, portes, pieds, termites, odeurs, ressorts,
      mousse...).
    - Écris en français simple, avec des phrases courtes.
    """


def ask_model(client, model, contents, json_mode=True):
    """Un appel à un modèle. Renvoie le texte de sa réponse."""
    # Mode JSON natif de Gemini : réponse directement exploitable (moins d'"Erreur de lecture").
    config = types.GenerateContentConfig(response_mime_type="application/json") if json_mode else None
    try:
        response = client.models.generate_content(model=model, contents=contents, config=config)
    except Exception as e:
        low = str(e).lower()
        if json_mode and ("mime" in low or "json mode" in low):  # modèle sans mode JSON
            return ask_model(client, model, contents, json_mode=False)
        raise
    if not response.text:
        # Photo ou réponse bloquée par les filtres de Google : pas d'exception, un texte vide.
        candidate = (response.candidates or [None])[0]
        reason = (getattr(response.prompt_feedback, "block_reason", None)
                  or getattr(candidate, "finish_reason", None))
        raise AnalysisError("blocked", f"Réponse vide de {model} (raison : {reason})")
    return response.text


def first_answer(ask, models):
    """Première réponse obtenue ; ask(modèle) fait un appel, dans son propre fil d'exécution.

    Si un modèle tarde ou échoue, on interroge aussi le suivant, sans abandonner celui qui n'a
    pas encore répondu. On paie donc parfois plusieurs appels (MAX_ATTEMPTS au pire), mais le
    client n'attend plus un modèle surchargé."""
    results = queue.SimpleQueue()
    waiting, running = list(models), set()

    def attempt(model):
        try:
            results.put((model, ask(model), None))
        except Exception as e:
            results.put((model, None, e))

    while waiting or running:
        if waiting:
            model = waiting.pop(0)
            running.add(model)
            threading.Thread(target=attempt, args=(model,), daemon=True, name="gk-modele").start()
        try:
            model, answer, error = results.get(timeout=SLOW_SECONDS if waiting else None)
        except queue.Empty:
            for model in running:
                demote(model)
            continue
        if error is None:
            return answer
        running.remove(model)
        if classify_error(error) in ("api_key", "blocked", "network"):
            waiting.clear()  # un autre modèle ne ferait pas mieux
        else:
            demote(model)
    raise error


def analyze_photos(photos, price, offer_details, api_key):
    """Envoie les photos (JPEG, en octets) à l'IA et renvoie le texte JSON de sa réponse.
    Lève AnalysisError si aucun modèle n'a pu répondre."""
    try:
        client = genai.Client(api_key=api_key, http_options=types.HttpOptions(
            api_version=API_VERSION, timeout=AI_TIMEOUT_SECONDS * 1000))  # en millisecondes
        contents = [build_prompt(price, offer_details)]
        contents += [types.Part.from_bytes(data=photo, mime_type="image/jpeg") for photo in photos]

        def ask(model):
            try:
                return ask_model(client, model, contents)
            except Exception as e:
                if classify_error(e) == "model":  # retiré par Google depuis la dernière liste
                    forget_models(api_key)
                raise

        models = models_to_try(available_models(client, api_key))
        return first_answer(ask, sorted(models, key=is_demoted))
    except AnalysisError:
        raise
    except Exception as e:
        raise AnalysisError(classify_error(e), f"{type(e).__name__} : {e}") from e
