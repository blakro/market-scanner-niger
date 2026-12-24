import html
import inspect
import json
import queue
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import google.generativeai as genai
import pandas as pd
import streamlit as st
from PIL import Image
from streamlit_gsheets import GSheetsConnection

from gaskiyar.photos import (
    AI_IMAGE_MAX_DIM, MAX_PHOTOS, image_part, image_to_data_uri, prepare_image_for_ai,
)
from gaskiyar.rapport import (
    VERDICTS, build_summary, esc, extract_json, fmt_fcfa, fmt_range, is_furniture_answer,
    negotiation_plan, normalize_analysis, price_delta, price_verdict, refusal_reason, score_color,
)

# --- CONFIGURATION ---
st.set_page_config(
    page_title="Gaskiyar Kaya 🇳🇪",
    page_icon="🛋️",
    layout="centered",
    initial_sidebar_state="collapsed"
)

# --- STYLE ---
CSS = (Path(__file__).parent / "gaskiyar" / "style.css").read_text(encoding="utf-8")
st.markdown(f"<style>\n{CSS}</style>", unsafe_allow_html=True)

# INSERTION DE HTML + JAVASCRIPT
# components.html est déprécié (retrait annoncé par Streamlit) : on utilise
# st.html(unsafe_allow_javascript=True), disponible à partir de Streamlit 1.52.
# Cette version exige Python 3.10 : une app restée en Python 3.9 garde une version
# plus ancienne de Streamlit, d'où le repli sur components.html. Les scripts visent
# window.parent.document, valable dans les deux cas (page directe ou iframe).
HTML_SUPPORTS_JS = "unsafe_allow_javascript" in inspect.signature(st.html).parameters

def inject_html(code, height=0):
    # Attention : st.html filtre le code avec DOMPurify, qui supprime en entier tout
    # script dont le texte contient « < » suivi d'une lettre, de « / » ou de « ! »
    # (ex : une balise HTML citée dans un commentaire). Pas de balise dans les scripts.
    if HTML_SUPPORTS_JS:
        st.html(code, unsafe_allow_javascript=True)
    else:
        import streamlit.components.v1 as components
        components.html(code, height=height)

# META TAGS MOBILE (couleur de barre d'adresse + ajout à l'écran d'accueil "app-like")
inject_html("""
<script>
(function() {
    const head = window.parent.document.head;
    function addMeta(name, content) {
        if (head.querySelector(`meta[name="${name}"]`)) return;
        const m = document.createElement('meta');
        m.name = name;
        m.content = content;
        head.appendChild(m);
    }
    addMeta('theme-color', '#ea580c');
    addMeta('apple-mobile-web-app-capable', 'yes');
    addMeta('apple-mobile-web-app-status-bar-style', 'black-translucent');
    addMeta('apple-mobile-web-app-title', 'Gaskiyar Kaya');
})();
</script>
""")

# --- ÉTAT DE SESSION ---
# Deux compteurs séparés : on peut vider la photo sans effacer le prix (ni les
# précisions sur l'offre) déjà saisis.
if "photo_version" not in st.session_state:
    st.session_state.photo_version = 0
if "price_version" not in st.session_state:
    st.session_state.price_version = 0
if "photo_cache" not in st.session_state:
    st.session_state.photo_cache = {}
if "last_analysis" not in st.session_state:
    st.session_state.last_analysis = None
if "processing" not in st.session_state:
    st.session_state.processing = False
if "scroll_to_result" not in st.session_state:
    st.session_state.scroll_to_result = False
if "history" not in st.session_state:
    st.session_state.history = []

def reset_analysis(keep_price=False):
    """Efface le résultat et force le reset des widgets (photo, et prix + précisions
    sur l'offre sauf si keep_price)."""
    st.session_state.last_analysis = None
    st.session_state.processing = False
    st.session_state.photo_version += 1
    if not keep_price:
        st.session_state.price_version += 1
    st.rerun()

def relaunch_analysis():
    """Relance l'analyse avec les mêmes photos, le même prix et les mêmes précisions
    (ex : après une coupure réseau)."""
    st.session_state.processing = True
    st.rerun()

# --- API KEY ---
api_key = None
if "GOOGLE_API_KEY" in st.secrets:
    api_key = st.secrets["GOOGLE_API_KEY"]

if not api_key:
    with st.expander("🔐 Configuration Clé API"):
        api_key = st.text_input("Clé API Google Gemini", type="password")

# --- SAUVEGARDE VERS GOOGLE SHEETS ---
def run_sheet_op(op):
    """Ajoute la ligne d'une analyse, ou renseigne l'avis 👍/👎 du client sur sa ligne."""
    try:
        conn = st.connection("gsheets", type=GSheetsConnection)
        # Si la lecture échoue (réseau...), on n'écrit rien : conn.update() remplace
        # toute la feuille, écrire la seule nouvelle ligne effacerait l'historique.
        existing_data = conn.read(worksheet="Sheet1", ttl=0)
        if op["kind"] == "analysis":
            new_data = pd.DataFrame([op["row"]])
            if existing_data.empty:
                updated_data = new_data
            else:
                updated_data = pd.concat([existing_data, new_data], ignore_index=True)
        else:
            if existing_data.empty or "ID_Analyse" not in existing_data.columns:
                return
            match = existing_data["ID_Analyse"].astype(str) == op["id"]
            if not match.any():
                return
            updated_data = existing_data.copy()
            if "Avis_Client" not in updated_data.columns:
                updated_data["Avis_Client"] = None
            # Colonne souvent vide (lue en float) : on la passe en texte avant d'écrire.
            updated_data["Avis_Client"] = updated_data["Avis_Client"].astype(object)
            updated_data.loc[match, "Avis_Client"] = op["value"]
        conn.update(worksheet="Sheet1", data=updated_data)
    except Exception:
        pass

@st.cache_resource
def sheet_writer():
    """File d'attente traitée par un fil d'exécution dédié, partagé par toutes les
    sessions : les écritures Google Sheets (lecture + réécriture de la feuille) se
    font en arrière-plan sans faire attendre le client, et une à la fois, donc deux
    analyses simultanées ne peuvent plus s'écraser. (Les journaux peuvent afficher
    "missing ScriptRunContext" pour ce fil : avertissement sans conséquence.)"""
    ops = queue.Queue()

    def work():
        while True:
            run_sheet_op(ops.get())

    threading.Thread(target=work, daemon=True, name="gk-sheets-writer").start()
    return ops

def queue_sheet_op(op):
    sheet_writer().put(op)

def record_feedback(result, value):
    """Mémorise l'avis 👍/👎 et l'enregistre (il n'était gardé qu'en session)."""
    result["feedback"] = value
    if result.get("id"):
        queue_sheet_op({"kind": "feedback", "id": result["id"],
                        "value": "👍" if value == "up" else "👎"})
    st.rerun()

# --- UTILITAIRES ---
def public_app_url():
    """Adresse publique de l'app (lien ajouté au message partagé), si connue."""
    try:
        url = st.context.url or ""
    except Exception:
        return None
    url = re.sub(r"/~/\+/?$", "", url.split("?")[0].split("#")[0]).rstrip("/")
    return url if url.startswith("https://") else None

def render_preview(previews):
    """Affiche les photos centrées : une grande, ou des miniatures (3 par rangée).
    previews : miniatures déjà encodées (image_to_data_uri), gardées dans le
    résultat et l'historique à la place des photos complètes (bien plus légères).
    (Un st.image placé entre deux st.markdown("<div>") n'est pas réellement
    enveloppé : on génère donc tout le bloc HTML d'un coup.)"""
    if not previews:
        return
    layout = "preview-single" if len(previews) == 1 else "preview-multi"
    tags = "".join(
        f'<img src="{uri}" alt="Photo du meuble {i + 1}">'
        for i, uri in enumerate(previews)
    )
    st.markdown(f'<div class="preview-wrap {layout}">{tags}</div>', unsafe_allow_html=True)

def photo_key(uploaded_file):
    return getattr(uploaded_file, "file_id", None) or f"{uploaded_file.name}-{uploaded_file.size}"

def load_photo(uploaded_file):
    """Ouvre une photo envoyée, la redresse selon son orientation EXIF (sinon les
    photos de téléphone apparaissent couchées, pour l'utilisateur comme pour l'IA)
    et la prépare pour l'analyse. Renvoie None si le fichier est illisible.
    Mis en cache par fichier : pas de redécodage à chaque interaction."""
    cache = st.session_state.photo_cache
    key = photo_key(uploaded_file)
    if key not in cache:
        try:
            cache[key] = prepare_image_for_ai(Image.open(uploaded_file))
        except Exception:
            cache[key] = None
    return cache[key]

def friendly_error_message(raw_msg):
    """Traduit une erreur technique (Gemini/réseau) en message compréhensible."""
    msg = str(raw_msg or "")
    low = msg.lower()
    if "clé api manquante" in low:
        return "Clé API manquante. Ouvrez la section Configuration ci-dessus."
    if "aucune photo lisible" in low:
        return "Aucune photo lisible. Ajoutez une photo JPG ou PNG du meuble."
    if "api key not valid" in low or "api_key_invalid" in low:
        return "Clé API invalide. Vérifiez-la dans la section Configuration ci-dessus."
    if is_overload_error(msg) or "quota" in low or "surcharge" in low:
        return "Le service IA est momentanément surchargé. Réessayez dans quelques secondes."
    if "timeout" in low or "deadline" in low:
        return "La connexion a pris trop de temps. Vérifiez votre réseau et réessayez."
    if "network" in low or "connection" in low or "resolve" in low:
        return "Problème de connexion réseau. Vérifiez votre connexion internet."
    if "response.text" in low or "finish_reason" in low or "blocked" in low or "safety" in low:
        return "L'IA n'a pas pu analyser cette photo. Essayez avec une autre photo, plus nette et bien cadrée."
    if "404" in msg or "not found" in low:
        return "Le modèle d'IA a changé. Réessayez : l'application va choisir automatiquement le bon modèle."
    return "Une erreur inattendue s'est produite pendant l'analyse. Réessayez avec une photo plus nette."

def is_overload_error(msg):
    """Erreurs temporaires côté Google (quota dépassé, modèle surchargé)."""
    low = str(msg).lower()
    return "429" in low or "503" in low or "overloaded" in low or "unavailable" in low

# --- SCANNER MODÈLES GEMINI ---
# Variantes spécialisées (voix, génération d'images, temps réel...) qui acceptent
# generateContent mais ne savent pas analyser une photo et répondre en JSON.
UNSUITABLE_MODEL_HINTS = ("tts", "image", "live", "audio", "embedding", "aqa",
                          "robotics", "computer-use", "gemma", "learnlm")
# Alias maintenu par Google vers le dernier modèle Flash (si la liste est inaccessible).
FALLBACK_MODEL = "models/gemini-flash-latest"

def pick_model(model_names):
    """Choisit le meilleur modèle : Flash (rapide) stable de la version la plus
    récente, puis Flash-Lite, puis Pro ; les préversions passent après."""
    candidates = [n for n in model_names
                  if not any(hint in n.lower() for hint in UNSUITABLE_MODEL_HINTS)]
    if not candidates:
        return model_names[0] if model_names else None

    def rank(name):
        low = name.lower()
        version = re.search(r"gemini-(\d+(?:\.\d+)?)", low)
        if "flash" in low:
            family = 1 if "lite" in low else 0
        else:
            family = 2 if "pro" in low else 3
        unstable = any(tag in low for tag in ("preview", "exp", "thinking"))
        return (family, unstable, -float(version.group(1)) if version else 0.0)

    return min(candidates, key=rank)

def find_best_model_dynamic(api_key):
    # Le modèle disponible ne change pas en cours de session : on évite de
    # rappeler list_models() (aller-retour réseau) à chaque nouvelle analyse.
    cached = st.session_state.get("gemini_model_cache")
    if cached and cached.get("api_key") == api_key:
        return cached["model"], None
    try:
        available_models = []
        for m in genai.list_models():
            if 'generateContent' in m.supported_generation_methods:
                available_models.append(m.name)
        if not available_models:
            return None, "Aucun modèle trouvé."
        chosen = pick_model(available_models)
        st.session_state.gemini_model_cache = {"api_key": api_key, "model": chosen}
        return chosen, None
    except Exception as e:
        return FALLBACK_MODEL, str(e)

# --- ANALYSE IA ---
# Délai max de chaque appel à l'IA (analyse de 1 à MAX_PHOTOS photos) avant d'afficher un
# message clair. Une seule nouvelle tentative est faite, et seulement si l'IA répond
# par une erreur de surcharge ou refuse le mode JSON : jamais après un délai dépassé.
AI_TIMEOUT_SECONDS = 120

def analyze_image_pro(images, price, api_key, offer_details=""):
    genai.configure(api_key=api_key)
    model_name, scan_error = find_best_model_dynamic(api_key)
    if not model_name:
        return None, scan_error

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
    prompt = f"""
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
            "Défaut visible à montrer au vendeur pour faire baisser le prix"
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
    - arguments_negociation : 2 ou 3 arguments courts et concrets, tirés des défauts visibles
      sur les photos (liste vide si le meuble n'a pas de défaut visible).
    - points_a_verifier : 2 à 4 vérifications rapides adaptées à ce meuble (5 au plus pour un
      ensemble), impossibles à voir sur photo (tiroirs, portes, pieds, termites, odeurs, ressorts,
      mousse...).
    - Écris en français simple, avec des phrases courtes.
    """

    parts = [image_part(img) for img in images]  # encodées une fois, même si nouvel essai

    def generate(json_mode=True):
        # Mode JSON natif de Gemini : réponse directement exploitable (moins
        # d'"Erreur de lecture"). Délai max pour ne pas bloquer sur un réseau lent.
        config = {"response_mime_type": "application/json"} if json_mode else None
        model = genai.GenerativeModel(model_name, generation_config=config)
        response = model.generate_content(
            [prompt, *parts], request_options={"timeout": AI_TIMEOUT_SECONDS}
        )
        return response.text

    try:
        try:
            return generate(), model_name
        except Exception as e:
            low = str(e).lower()
            if "mime" in low or "json mode" in low:
                return generate(json_mode=False), model_name
            if is_overload_error(e):
                time.sleep(2)
                return generate(), model_name
            raise
    except Exception as e:
        if "404" in str(e) or "not found" in str(e).lower():
            # Modèle retiré entre-temps : on force un nouveau scan au prochain essai.
            st.session_state.pop("gemini_model_cache", None)
        return None, str(e)

# --- HERO ---
st.markdown("""
<div class="hero-wrap">
    <span class="hero-chip">🇳🇪 Expert Meuble · IA</span>
    <h1 class="hero-title">Gaskiyar Kaya</h1>
    <p class="hero-subtitle">Scannez. Comparez. Négociez en toute confiance.</p>
</div>
""", unsafe_allow_html=True)

# INFO CHIP COMPACT (remplace st.info)
st.markdown(f"""
<div class="info-chip">
    <span style="font-size:1.2em;">ℹ️</span>
    <div><b>Une photo suffit</b>, ajoutez jusqu'à {MAX_PHOTOS} photos (autres angles, détails ou pièces d'un même ensemble) pour une analyse plus précise. JPG · PNG · WEBP</div>
</div>
""", unsafe_allow_html=True)

with st.expander("📐 Conseils pour une photo réussie"):
    st.markdown("""
- ✅ **Lumière naturelle** : évitez le flash direct qui écrase les détails.
- ✅ Cadrez **tout le meuble**, y compris les pieds et les angles.
- ✅ Ajoutez une **photo de détail** (rayure, tissu, assemblage) si vous le pouvez.
- ✅ Pour un **ensemble** (salon, chambre...), photographiez chaque pièce et précisez sa composition sous le prix (ex : salon 7 places).
- ❌ Évitez les photos floues ou prises de trop loin.
- ❌ Évitez les arrière-plans encombrés qui perturbent l'analyse.
""")

# --- HISTORIQUE DE SESSION ---
if st.session_state.history:
    with st.expander(f"🕘 Historique de cette session ({len(st.session_state.history)})"):
        for i, entry in enumerate(st.session_state.history):
            badge = VERDICTS.get(entry.get("verdict_key"), VERDICTS["correct"])["badge"]
            price_txt = fmt_fcfa(entry["price"]) if entry["price"] else "Sans prix"
            col_h1, col_h2 = st.columns([4, 1])
            with col_h1:
                st.markdown(
                    f"{badge} **{html.escape(entry['titre'])}** — {entry['verdict']} · "
                    f"{price_txt} · Score {entry['score']}% · {entry['timestamp']}"
                )
            with col_h2:
                if st.button("Revoir", key=f"hist_{i}", width="stretch"):
                    st.session_state.last_analysis = entry["snapshot"]
                    st.session_state.scroll_to_result = True
                    st.rerun()
        st.caption("Historique valable uniquement pour cette session de navigateur (non partagé, non sauvegardé).")
        history_text = "\n\n".join(
            build_summary(e["snapshot"]["data"], e["price"]) + f"\n({e['timestamp']})"
            for e in st.session_state.history
        )
        st.download_button(
            "⬇️ Télécharger l'historique",
            data=history_text,
            file_name="gaskiyar_kaya_historique.txt",
            mime="text/plain",
            width="stretch",
        )

# --- CAPTURE IMAGE ---
pv = st.session_state.photo_version
tab_cam, tab_upload = st.tabs(["📸 Prendre Photo", "📂 Galerie"])
img_files = []

with tab_cam:
    camera_img = st.camera_input("Cadrez le meuble", label_visibility="collapsed", key=f"camera_{pv}")
    if camera_img:
        img_files = [camera_img]
    # Streamlit démarre toujours la caméra en mode "selfie" (avant) et n'expose pas
    # de paramètre pour choisir la caméra arrière. On simule un clic (une seule fois
    # par caméra affichée, dès qu'il apparaît) sur son bouton interne "changer de
    # caméra" pour basculer automatiquement sur la caméra arrière, plus adaptée à un
    # meuble. Le repère est posé sur l'élément caméra lui-même : quand elle est
    # recréée en mode selfie ("Nouvelle analyse", rechargement de la page), le
    # repère disparaît avec elle et la bascule est refaite.
    inject_html(f"""
        <script>
        (function() {{
            // photo_version {pv} : script relancé à chaque nouvelle caméra.
            let attempts = 0;
            const interval = setInterval(function() {{
                attempts++;
                const cam = window.parent.document.querySelector('[data-testid="stCameraInput"]');
                if (cam && cam.dataset.gkRearCamera) {{
                    clearInterval(interval);
                    return;
                }}
                // Selon la version de Streamlit, l'identifiant est sur le bouton
                // lui-même ou sur un div qui l'enveloppe (un clic sur le div est sans effet).
                const target = cam && cam.querySelector('[data-testid="stCameraInputSwitchButton"]');
                const btn = target && (target.tagName === 'BUTTON' ? target : target.querySelector('button'));
                if (btn) {{
                    cam.dataset.gkRearCamera = '1';
                    btn.click();
                    clearInterval(interval);
                }} else if (attempts > 40) {{
                    clearInterval(interval);
                }}
            }}, 250);
        }})();
        </script>
    """)

with tab_upload:
    upload_imgs = st.file_uploader(
        f"Choisir une ou plusieurs images (max {MAX_PHOTOS} photos)",
        type=["jpg", "png", "jpeg", "webp"],
        accept_multiple_files=True,
        label_visibility="collapsed",
        key=f"upload_{pv}"
    )
    if upload_imgs:
        img_files = upload_imgs[:MAX_PHOTOS]
        if len(upload_imgs) > MAX_PHOTOS:
            st.caption(f"⚠️ Seules les {MAX_PHOTOS} premières photos seront analysées.")

# Réduction des photos DANS LE NAVIGATEUR, avant l'envoi : une photo de galerie
# pèse souvent 3 à 6 Mo, soit plus d'une minute et demie d'envoi pour 3 photos sur
# une connexion mobile lente (et des envois qui échouent). On intercepte la
# sélection des fichiers (JPEG, PNG, WebP de plus de 300 Ko), on réduit chaque photo
# à AI_IMAGE_MAX_DIM (orientation EXIF appliquée), puis on transmet les versions
# allégées au composant Streamlit. En cas de souci, la photo d'origine part telle
# quelle. Non concernés (le décodage réduit côté serveur prend alors le relais) :
# le glisser-déposer sur ordinateur, les navigateurs trop anciens et les versions de
# Streamlit sans st.html avec JavaScript (repli iframe). Installé une fois par page.
# Mini-photo de 2×1 px marquée « tournée d'un quart de tour » (EXIF orientation 6) :
# un navigateur qui applique l'orientation l'affiche en 1×2 px.
ORIENTATION_TEST_JPEG = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD/4QAiRXhpZgAATU0AKgAAAAgAAQESAAMAAAABAAYAAAAAAAD/2wBDAFA3PEY8MlBGQUZaVVBfeMiCeG5uePWvuZHI////////////////////////////////////////////////////2wBDAVVaWnhpeOuCguv/////////////////////////////////////////////////////////////////////////wAARCAABAAIDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwC7RRRQB//Z"

PHOTO_SHRINK_SCRIPT = rf"""
<script>
(function() {{
    const win = window.parent;
    if (win.__gkPhotoShrink) return;
    win.__gkPhotoShrink = true;
    // Navigateur trop ancien pour remplacer les fichiers d'un champ : on ne touche à rien.
    try {{ new win.DataTransfer(); }} catch (e) {{ return; }}
    const MAX_DIM = {AI_IMAGE_MAX_DIM}, MAX_FILES = {MAX_PHOTOS}, QUALITY = 0.85, MIN_BYTES = 300 * 1024;
    const SHRINKABLE = /^image\/(jpeg|png|webp)$/;

    // La photo réduite perd ses métadonnées : on ne réduit que si le navigateur
    // redresse lui-même les photos selon l'EXIF (Chrome 81+, Safari 13.1+...).
    // Sinon, les photos d'origine partent et le serveur les redresse.
    let orientationOK = false;
    const probe = new win.Image();
    probe.onload = () => {{ orientationOK = probe.naturalWidth === 1 && probe.naturalHeight === 2; }};
    probe.src = '{ORIENTATION_TEST_JPEG}';

    async function shrink(file) {{
        if (!SHRINKABLE.test(file.type) || file.size < MIN_BYTES) return file;
        const url = win.URL.createObjectURL(file);
        try {{
            const img = new win.Image();
            img.src = url;
            await img.decode();
            const scale = Math.min(1, MAX_DIM / Math.max(img.naturalWidth, img.naturalHeight));
            const canvas = win.document.createElement('canvas');
            canvas.width = Math.round(img.naturalWidth * scale);
            canvas.height = Math.round(img.naturalHeight * scale);
            const ctx = canvas.getContext('2d');
            ctx.fillStyle = '#ffffff';  // fond blanc : la transparence deviendrait noire en JPEG
            ctx.fillRect(0, 0, canvas.width, canvas.height);
            ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
            const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', QUALITY));
            if (!blob || blob.size >= file.size) return file;
            const name = file.name.replace(/\.[^.]+$/, '') + '.jpg';
            return new win.File([blob], name, {{ type: 'image/jpeg', lastModified: file.lastModified }});
        }} catch (e) {{
            return file;
        }} finally {{
            win.URL.revokeObjectURL(url);
        }}
    }}

    function note(uploader, text) {{
        const el = win.document.createElement('div');
        el.className = 'gk-shrink-note';
        el.textContent = text;
        uploader.after(el);
        return el;
    }}

    // Streamlit lit la sélection sur l'événement "change" ; "input" est bloqué aussi,
    // par précaution, pour qu'une future version ne reçoive pas les photos d'origine.
    async function onSelect(event) {{
        const input = event.target;
        if (!input || input.tagName !== 'INPUT' || input.type !== 'file') return;
        const uploader = input.closest('[data-testid="stFileUploader"]');
        if (!uploader || input.dataset.gkShrunk) return;  // nos propres événements
        const files = Array.from(input.files || []);
        if (!orientationOK || !files.some((f) => f.size >= MIN_BYTES && SHRINKABLE.test(f.type))) return;
        event.stopImmediatePropagation();
        if (event.type !== 'change') return;
        const wait = note(uploader, '⏳ Préparation des photos…');
        try {{
            // L'app n'analyse que les premières photos : inutile de traiter et
            // d'envoyer les autres sur une connexion lente.
            const shrunk = [];
            for (const f of files.slice(0, MAX_FILES)) shrunk.push(await shrink(f));  // une à la fois : mémoire du téléphone
            const dt = new win.DataTransfer();
            shrunk.forEach((f) => dt.items.add(f));
            input.files = dt.files;
            if (files.length > MAX_FILES) {{
                const info = note(uploader, 'ℹ️ ' + MAX_FILES + ' photos maximum : seules les ' + MAX_FILES + ' premières sont gardées.');
                setTimeout(() => info.remove(), 6000);
            }}
        }} catch (e) {{
            // Imprévu : les photos d'origine sont transmises plutôt que perdues.
        }} finally {{
            wait.remove();
            input.dataset.gkShrunk = '1';
            input.dispatchEvent(new win.Event('input', {{ bubbles: true }}));
            input.dispatchEvent(new win.Event('change', {{ bubbles: true }}));
            delete input.dataset.gkShrunk;
        }}
    }}
    win.addEventListener('input', onSelect, true);
    win.addEventListener('change', onSelect, true);
}})();
</script>
"""
if HTML_SUPPORTS_JS:
    inject_html(PHOTO_SHRINK_SCRIPT)

# Décodage (mis en cache) dès l'ajout : une photo illisible est signalée tout de
# suite au lieu de faire planter l'analyse.
photos = []
unreadable = []
for f in img_files:
    img = load_photo(f)
    if img is None:
        unreadable.append(f.name)
    else:
        photos.append(img)
current_keys = {photo_key(f) for f in img_files}
for key in list(st.session_state.photo_cache):
    if key not in current_keys:
        del st.session_state.photo_cache[key]
if unreadable:
    st.markdown(
        '<div class="warning-banner">⚠️ Photo illisible ignorée : '
        f'{html.escape(", ".join(unreadable))}. Essayez une photo JPG ou PNG.</div>',
        unsafe_allow_html=True
    )

# --- PRIX ---
st.markdown("<br>", unsafe_allow_html=True)
st.markdown(
    '<span style="font-weight:700;">💰 Prix annoncé par le vendeur (FCFA)</span> '
    '<span class="optional-tag">facultatif</span>',
    unsafe_allow_html=True
)
# Champ vide par défaut (plus de "0" à effacer avant de taper sur mobile).
price_input = st.number_input(
    "Prix",
    min_value=0,
    step=5000,
    value=None,
    format="%d",
    placeholder="Ex : 75000",
    label_visibility="collapsed",
    help="Entrez le prix proposé par le vendeur pour savoir si c'est une bonne affaire. "
         "Sans prix, vous obtenez l'estimation de sa valeur et un plan de négociation.",
    key=f"price_{st.session_state.price_version}"
) or 0
if price_input > 0:
    st.markdown(
        f'<div style="text-align:right; font-size:0.85em; color:#6b7280; margin-top:-8px;">'
        f'Soit <b style="color:#c2410c;">{fmt_fcfa(price_input)}</b></div>',
        unsafe_allow_html=True
    )
    if price_input < 500:
        st.caption("⚠️ Ce prix semble très bas, vérifiez qu'il est bien exprimé en FCFA.")
    elif price_input > 3_000_000:
        st.caption("⚠️ Ce prix semble très élevé pour un meuble d'occasion, vérifiez votre saisie.")

# --- PRÉCISIONS SUR L'OFFRE ---
# Ce que les photos ne montrent pas toujours (ex : salon 7 places photographié pièce
# par pièce, matelas compris ou non) : l'IA estime alors l'offre complète.
st.markdown(
    '<span style="font-weight:700;">📝 Ce que propose le vendeur</span> '
    '<span class="optional-tag">facultatif</span>',
    unsafe_allow_html=True
)
offer_details = " ".join(st.text_input(
    "Ce que propose le vendeur",
    max_chars=150,
    placeholder="Ex : salon 7 places, table basse comprise",
    label_visibility="collapsed",
    help="Précisez ce que comprend l'offre si les photos ne montrent pas tout : "
         "nombre de places, pièces comprises, matelas...",
    key=f"offer_{st.session_state.price_version}"
).split())

# --- ÉTAT PRÊT ---
# Seule la photo est indispensable : sans prix, l'IA estime la valeur du meuble
# (utile avant de demander le prix au vendeur, ou pour vendre son propre meuble).
has_image = len(photos) > 0
has_price = price_input > 0
is_ready = has_image

# Message d'aide contextuel
st.markdown("<br>", unsafe_allow_html=True)
if not has_image:
    st.markdown(
        '<div class="empty-state">'
        '<span class="bounce">📸</span>'
        '<div class="es-title">Prenez ou importez une photo pour commencer</div>'
        '<div class="es-hint">Ajoutez le prix demandé pour savoir si c\'est une bonne affaire</div>'
        '</div>',
        unsafe_allow_html=True
    )
elif not has_price:
    st.markdown(
        '<div class="hint-banner">💡 Sans prix, vous obtiendrez l\'estimation de sa valeur. '
        'Ajoutez le prix du vendeur pour savoir si c\'est une bonne affaire.</div>',
        unsafe_allow_html=True
    )

# --- RENDU DU RÉSULTAT (persistant via session_state) ---
def render_result(result):
    status = result["status"]
    price_for_render = result.get("price", 0)

    render_preview(result.get("previews"))

    if status == "error":
        raw_msg = str(result.get("error_msg") or "")
        st.markdown(
            '<div class="tech-card error-card">'
            '<div class="error-title">❌ Analyse impossible</div>'
            f'<div class="error-text">{html.escape(friendly_error_message(raw_msg))}</div>'
            '</div>',
            unsafe_allow_html=True
        )
        if raw_msg:
            with st.expander("Détails techniques"):
                st.code(raw_msg, language=None)
    elif status == "not_furniture":
        # Raison donnée par l'IA (ex : "La photo 2 montre une moto") : le client sait
        # quelle photo remplacer au lieu de deviner.
        reason = result.get("reason")
        reason_html = f'<div class="error-text"><b>{esc(reason)}</b></div>' if reason else ""
        st.markdown(
            '<div class="tech-card error-card">'
            '<div class="error-title">🛑 Photo non acceptée</div>'
            f'{reason_html}'
            '<div class="error-text">'
            'Objets acceptés : Tables, Lits, Canapés, Armoires, Fauteuils, Commodes, Bureaux, Chaises... '
            'Toutes les photos doivent montrer le même meuble ou les pièces d\'un même ensemble '
            '(salon, chambre...) ; les gros plans de détail sont acceptés.'
            '</div></div>',
            unsafe_allow_html=True
        )
    elif status == "json_error":
        st.markdown(
            '<div class="tech-card error-card">'
            '<div class="error-title">❌ Erreur de lecture</div>'
            '<div class="error-text">'
            'L\'IA a renvoyé un format inattendu. Réessayez, ou utilisez une photo plus nette.'
            '</div></div>',
            unsafe_allow_html=True
        )
    elif status == "success":
        data = result["data"]
        prix_min, prix_max = data["prix_estime_min"], data["prix_estime_max"]
        verdict_key = price_verdict(price_for_render, data)
        verdict = VERDICTS[verdict_key]
        plan = negotiation_plan(price_for_render, data)

        # === VERDICT HERO (bannière top) ===
        # Déduit du prix et de la fourchette : jamais en contradiction avec le comparateur.
        if verdict_key == "estimation" and prix_min:
            vh_sub = f"{fmt_range(prix_min, prix_max)} sur le marché de Niamey"
        elif verdict_key == "estimation":
            vh_sub = "Estimation indisponible pour cette photo : essayez un autre angle"
        else:
            vh_sub = verdict["sub"]
        st.markdown(
            f'<div class="verdict-hero {verdict["css"]}">'
            f'<div class="big-icon">{verdict["icon"]}</div>'
            f'<div style="flex:1;"><p class="v-title">{verdict["label"]}</p>'
            f'<p class="v-sub">{esc(vh_sub)}</p></div></div>',
            unsafe_allow_html=True
        )

        # Chaque carte est générée en un seul st.markdown : ouvrir un <div> dans un
        # appel et le fermer dans un autre laissait une carte vide au-dessus du contenu.

        # === IDENTITÉ MEUBLE ===
        style_html = f'<div class="item-style">{esc(data["style"])}</div>' if data["style"] else ""
        st.markdown(
            f'<div class="tech-card"><h3 class="item-title">{esc(data["titre"])}</h3>{style_html}</div>',
            unsafe_allow_html=True
        )

        # === COMPARATEUR PRIX ===
        if prix_min and prix_max:
            boxes = ""
            if price_for_render:
                boxes += (
                    '<div class="price-box"><div class="pb-label">Prix demandé</div>'
                    f'<div class="pb-value">{fmt_fcfa(price_for_render)}</div></div>'
                )
            boxes += (
                '<div class="price-box highlight"><div class="pb-label">Valeur estimée (IA)</div>'
                f'<div class="pb-value">{fmt_range(prix_min, prix_max)}</div></div>'
            )
            delta = price_delta(price_for_render, data)
            if delta:
                delta_html = f'<div class="price-delta {delta[0]}">{esc(delta[1])}</div>'
            else:
                delta_html = ('<div class="price-delta delta-neutral">💡 Indiquez le prix du vendeur '
                              'pour savoir si c\'est une bonne affaire</div>')
            grid_class = "price-compare" if price_for_render else "price-compare single"
            st.markdown(
                '<div class="tech-card"><div class="tech-header">💸 Comparateur Prix</div>'
                f'<div class="{grid_class}">{boxes}</div>{delta_html}</div>',
                unsafe_allow_html=True
            )

        # === PLAN DE NÉGOCIATION ===
        if plan:
            if verdict_key == "affaire":
                offer_label = "Vous pouvez tenter"
                hint = "Le prix est déjà bon : achetez sans trop tarder, ou tentez un petit rabais."
            else:
                offer_label = "1ʳᵉ offre conseillée"
                hint = ("Commencez par la 1ʳᵉ offre, puis montez petit à petit "
                        "sans dépasser le maximum.")
            args_html = ""
            if data["arguments_negociation"]:
                items = "".join(
                    f'<li><span class="tip-icon">👉</span><span>{esc(a)}</span></li>'
                    for a in data["arguments_negociation"]
                )
                args_html = f'<div class="tip-title">🗣️ Arguments à utiliser</div><ul class="tip-list">{items}</ul>'
            st.markdown(
                '<div class="tech-card"><div class="tech-header">🤝 Plan de négociation</div>'
                '<div class="nego-grid">'
                f'<div class="nego-box offer"><div class="nego-label">{offer_label}</div>'
                f'<div class="nego-value">{fmt_fcfa(plan["offre"])}</div></div>'
                '<div class="nego-box ceiling"><div class="nego-label">Maximum à payer</div>'
                f'<div class="nego-value">{fmt_fcfa(plan["plafond"])}</div></div>'
                f'</div><div class="nego-hint">{hint}</div>{args_html}</div>',
                unsafe_allow_html=True
            )

        # === PERFORMANCE (score circle + jauges dynamiques) ===
        scores = data["scores"]
        global_score = scores["global"]
        col_main, _ = score_color(global_score)
        gauges = [
            ("🧱 Solidité Structurelle", scores["solidite"]),
            ("💎 Qualité Matériaux",     scores["materiaux"]),
            ("🛠️ Facilité Restauration", scores["restauration"]),
        ]
        gauges_html = ""
        # Une jauge non fournie par l'IA est masquée plutôt qu'affichée à 0 %.
        for label, val in [(lbl, v) for lbl, v in gauges if v is not None]:
            g_col, _ = score_color(val)
            gauges_html += (
                '<div class="gauge-container"><div class="gauge-label">'
                f'<span>{label}</span><span style="color:{g_col} !important;">{val}%</span></div>'
                f'<div class="gauge-bg"><div class="gauge-fill" style="width: {val}%; '
                f'background: linear-gradient(90deg, {g_col}99, {g_col});"></div></div></div>'
            )
        st.markdown(
            '<div class="tech-card"><div class="tech-header">📊 Performance</div>'
            '<div class="score-circle-container">'
            f'<div class="score-circle" style="background: conic-gradient({col_main} {global_score}%, '
            'var(--track-color, #f3f4f6) 0);">'
            '<div style="position:absolute; text-align:center;">'
            f'<div class="score-value" style="color:{col_main} !important;">{global_score}%</div>'
            '<span class="score-label">ÉTAT GLOBAL</span></div></div></div>'
            f'{gauges_html}</div>',
            unsafe_allow_html=True
        )

        # === COMPOSITION MATÉRIAUX ===
        rows = "".join(
            f"<tr><td width='30%'><b>{esc(row.get('couche', ''))}</b></td>"
            f"<td>{esc(row.get('compo', ''))}<br><small class='compo-state'>{esc(row.get('etat', ''))}</small></td></tr>"
            for row in data["composition_materiau"]
        )
        table_html = f'<table class="styled-table"><tbody>{rows}</tbody></table>' if rows else ""
        avis_parts = []
        if data["avis_menuisier"]:
            avis_parts.append(f'🪑 <b>Menuisier :</b> {esc(data["avis_menuisier"])}')
        if data["avis_tapissier"]:
            avis_parts.append(f'🧵 <b>Tapissier :</b> {esc(data["avis_tapissier"])}')
        avis_html = f'<div class="avis-box">{"<br><br>".join(avis_parts)}</div>' if avis_parts else ""
        if table_html or avis_html:
            st.markdown(
                f'<div class="tech-card"><div class="tech-header">🧬 Composition</div>{table_html}{avis_html}</div>',
                unsafe_allow_html=True
            )

        # === À VÉRIFIER SUR PLACE ===
        if data["points_a_verifier"]:
            items = "".join(
                f'<li><span class="tip-icon">☑️</span><span>{esc(p)}</span></li>'
                for p in data["points_a_verifier"]
            )
            st.markdown(
                '<div class="tech-card"><div class="tech-header">🔍 À vérifier avant de payer</div>'
                f'<ul class="tip-list">{items}</ul></div>',
                unsafe_allow_html=True
            )

        # === SCÉNARIOS ===
        if data["scenarios"]:
            cards = "".join(
                '<div class="scenario-card">'
                f'<div class="scenario-icon">{esc(scen.get("icone", ""))}</div>'
                f'<div class="scenario-title">{esc(scen.get("titre", ""))}</div>'
                f'<div class="scenario-cost">Coût : {esc(scen.get("cout", ""))}</div>'
                f'<div class="scenario-result">{esc(scen.get("resultat", ""))}</div></div>'
                for scen in data["scenarios"]
            )
            st.markdown(
                '<div class="tech-card"><div class="tech-header">⚖️ Scénarios d\'Action</div>'
                f'<div class="scenario-grid">{cards}</div></div>',
                unsafe_allow_html=True
            )

        # === CONSEIL FINAL ===
        if data["recommandation_finale"]:
            st.markdown(
                '<div class="advice-card"><div class="advice-title">💡 Le Conseil du Gwani</div>'
                f'<p>{esc(data["recommandation_finale"])}</p></div>',
                unsafe_allow_html=True
            )
        st.markdown(
            '<div class="disclaimer">ℹ️ Estimation indicative réalisée par une IA à partir de vos photos. '
            'Vérifiez toujours le meuble sur place avant de payer.</div>',
            unsafe_allow_html=True
        )

        # === FEEDBACK UTILISATEUR ===
        with st.container(key="feedback_card"):
            st.markdown('<div class="tech-header">🗳️ Ce verdict vous semble-t-il juste ?</div>', unsafe_allow_html=True)
            if result.get("feedback"):
                fb_msg = "👍 Merci pour votre retour !" if result["feedback"] == "up" else "👎 Merci, c'est noté."
                st.markdown(f'<div class="feedback-thanks">{fb_msg}</div>', unsafe_allow_html=True)
            else:
                fb_col1, fb_col2 = st.columns(2)
                with fb_col1:
                    if st.button("👍 Oui, pertinent", width="stretch", key="fb_up"):
                        record_feedback(result, "up")
                with fb_col2:
                    if st.button("👎 Pas vraiment", width="stretch", key="fb_down"):
                        record_feedback(result, "down")

        # === ACTIONS : PARTAGER / NOUVELLE ANALYSE ===
        summary = build_summary(data, price_for_render, public_app_url())
        st.markdown("<br>", unsafe_allow_html=True)
        # WhatsApp d'abord : c'est le moyen le plus courant de demander un avis à un proche.
        st.link_button(
            "💬 Envoyer sur WhatsApp",
            "https://wa.me/?text=" + quote(summary),
            width="stretch",
        )
        col_a, col_b = st.columns(2)
        with col_a:
            if st.button("🔄 Nouvelle analyse", width="stretch", type="secondary", key="reset_success"):
                reset_analysis()
        with col_b:
            with st.popover("📤 Partager", width="stretch"):
                st.code(summary, language=None, wrap_lines=True)
                # "<" échappé : le texte vient de l'IA et ne doit pas pouvoir fermer
                # la balise <script>.
                summary_js = json.dumps(summary).replace("<", "\\u003c")
                inject_html(f"""
                    <button id="share-btn" style="width:100%; padding:10px; border-radius:8px;
                        font-weight:700; font-family:inherit; cursor:pointer;">
                        📱 Partager / Copier en un clic
                    </button>
                    <script>
                    (function() {{
                        const btn = document.getElementById('share-btn');
                        const isDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
                        btn.style.background = isDark ? '#1e293b' : 'white';
                        btn.style.color = isDark ? '#f59e0b' : '#c2410c';
                        btn.style.border = '1.5px solid ' + (isDark ? '#f59e0b' : '#ea580c');
                        const text = {summary_js};
                        btn.addEventListener('click', async () => {{
                            try {{
                                if (navigator.share) {{
                                    await navigator.share({{ title: 'Gaskiyar Kaya', text: text }});
                                    return;
                                }}
                            }} catch (e) {{ /* annulé ou non supporté, on tente la copie */ }}
                            try {{
                                await navigator.clipboard.writeText(text);
                                btn.innerText = '✅ Copié !';
                                setTimeout(() => btn.innerText = '📱 Partager / Copier en un clic', 1500);
                            }} catch (e) {{ /* copie impossible : le texte reste sélectionnable ci-dessus */ }}
                        }});
                    }})();
                    </script>
                """, height=52)
                st.caption("Ou sélectionnez le texte ci-dessus pour copier manuellement.")
        return

    # Statuts sans rapport détaillé : on garde ce que l'utilisateur a déjà saisi.
    st.markdown("<br>", unsafe_allow_html=True)
    if status == "not_furniture":
        # Mauvaise photo : on vide seulement la photo, le prix reste rempli.
        if st.button("📷 Changer de photo", width="stretch", type="primary", key="change_photo"):
            reset_analysis(keep_price=True)
    else:
        # Erreur réseau / IA : relance avec la même photo et le même prix.
        col_r1, col_r2 = st.columns(2)
        with col_r1:
            if st.button("🔁 Réessayer", width="stretch", type="primary", key="retry_same"):
                relaunch_analysis()
        with col_r2:
            if st.button("🔄 Nouvelle analyse", width="stretch", type="secondary", key="reset_other"):
                reset_analysis()


# --- BOUTON D'ANALYSE (toujours visible, désactivé seulement pendant l'analyse) ---
# Il n'est plus grisé tant que le formulaire est incomplet : sur mobile, le prix
# tapé n'est validé qu'à la sortie du champ, donc le 1er tap sur un bouton grisé
# ne faisait que valider le prix et il fallait toucher le bouton une 2e fois.
launch_clicked = st.button(
    "🔍 Lancer l'analyse",
    type="primary",
    disabled=st.session_state.processing,
    width="stretch"
)

# Un clic passe d'abord en état "processing" + rerun immédiat : le bouton se
# grise et le spinner apparaît tout de suite, avant même l'appel (bloquant) à
# l'IA. Ça évite aussi les doubles clics qui déclencheraient deux appels payants.
if launch_clicked and not st.session_state.processing:
    if is_ready:
        st.session_state.processing = True
        st.rerun()
    # Aussi affiché si les photos choisies sont encore en préparation ou en cours d'envoi.
    st.toast("Ajoutez d'abord une photo (onglet 📸 ou 📂), ou patientez si vos photos "
             "sont en cours d'envoi.", icon="📷")

if st.session_state.processing:
    if not api_key or not photos:
        # Message conservé dans le résultat (un simple st.error disparaîtrait au rerun).
        st.session_state.last_analysis = {
            "status": "error",
            "error_msg": "Clé API manquante" if not api_key else "Aucune photo lisible",
            "previews": [image_to_data_uri(img) for img in photos], "price": price_input,
        }
        st.session_state.processing = False
        st.session_state.scroll_to_result = True
    else:
        images = photos
        previews = [image_to_data_uri(img) for img in images]
        render_preview(previews)

        # Squelette animé pendant le calcul (retiré dès que le résultat est prêt)
        skeleton_placeholder = st.empty()
        skeleton_placeholder.markdown("""
        <div class="tech-card skeleton-card">
            <div class="skeleton-shimmer skeleton-line" style="width:55%"></div>
            <div class="skeleton-shimmer skeleton-line" style="width:90%"></div>
            <div class="skeleton-shimmer skeleton-line" style="width:80%"></div>
            <div class="skeleton-shimmer skeleton-line" style="width:40%"></div>
        </div>
        """, unsafe_allow_html=True)

        # Étapes affichées pendant le vrai temps d'attente de l'IA (pas de délai artificiel)
        status_label = (f"🔎 Analyse de vos {len(images)} photos..." if len(images) > 1
                        else "🔎 Analyse de votre meuble...")
        with st.status(status_label, expanded=True) as status_box:
            st.write("🔎 Reconnaissance de l'objet...")
            st.write("🧬 Analyse des matériaux et de la structure...")
            st.write("⚖️ Comparaison aux prix du marché nigérien...")
            raw_text, info_msg = analyze_image_pro(images, price_input, api_key, offer_details)
            if raw_text:
                status_box.update(label="✅ Rapport d'expertise généré", state="complete", expanded=False)
            else:
                status_box.update(label="❌ Échec de l'analyse", state="error", expanded=False)
        skeleton_placeholder.empty()

        raw_data = extract_json(raw_text) if raw_text else None
        if not raw_text:
            st.session_state.last_analysis = {
                "status": "error", "error_msg": info_msg, "previews": previews, "price": price_input
            }
        elif raw_data is None:
            st.session_state.last_analysis = {
                "status": "json_error", "previews": previews, "price": price_input
            }
        elif not is_furniture_answer(raw_data):
            st.session_state.last_analysis = {
                "status": "not_furniture", "previews": previews, "price": price_input,
                "reason": refusal_reason(raw_data),
            }
        else:
            data = normalize_analysis(raw_data)
            global_score = data["scores"]["global"]
            verdict_key = price_verdict(price_input, data)
            # Identifiant de ligne : permet d'y rattacher ensuite l'avis 👍/👎 du client.
            analysis_id = "GK-" + uuid.uuid4().hex[:10]
            queue_sheet_op({"kind": "analysis", "row": {
                "Date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "Type_Meuble": data["titre"],
                "Prix_FCFA": price_input or None,
                "Score_Global": global_score,
                "Verdict_IA": VERDICTS[verdict_key]["sheet"],
                "Estimation_Min_FCFA": data["prix_estime_min"],
                "Estimation_Max_FCFA": data["prix_estime_max"],
                "ID_Analyse": analysis_id,
                "Avis_Client": None,
            }})
            st.session_state.last_analysis = {
                "status": "success", "id": analysis_id, "data": data,
                "previews": previews, "price": price_input
            }
            st.session_state.history.insert(0, {
                "titre": data["titre"],
                "verdict": VERDICTS[verdict_key]["label"],
                "verdict_key": verdict_key,
                "score": global_score,
                "price": price_input,
                "timestamp": datetime.now().strftime("%H:%M"),
                "snapshot": st.session_state.last_analysis,
            })
            st.session_state.history = st.session_state.history[:5]

        st.session_state.processing = False
        st.session_state.scroll_to_result = True

    st.rerun()

if st.session_state.last_analysis:
    st.markdown('<div id="result-top"></div>', unsafe_allow_html=True)
    render_result(st.session_state.last_analysis)
    if st.session_state.pop("scroll_to_result", False):
        # Le jeton unique rend le contenu différent à chaque fois : le script est
        # bien ré-exécuté même si l'élément précédent est encore affiché.
        inject_html(
            f"""
            <script>
                // {uuid.uuid4().hex}
                setTimeout(function() {{
                    var el = window.parent.document.getElementById('result-top');
                    if (el) {{ el.scrollIntoView({{behavior: 'smooth', block: 'start'}}); }}
                }}, 150);
            </script>
            """
        )

# --- FOOTER ---
st.markdown("""
    <div style='text-align: center; margin-top: 50px; color: #6b7280; font-size: 0.85em;'>
        <div>Made in Niger with ❤️ by <b>Moh</b></div>
        <div style="margin-top:4px; font-size:0.9em; opacity:0.8;">
            Propulsé par Google Gemini · <a href="https://github.com/blakro/market-scanner-niger" target="_blank" style="color:#ea580c; text-decoration:none;">GitHub</a>
        </div>
    </div>
    """, unsafe_allow_html=True)
