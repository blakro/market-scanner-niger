"""Le rapport d'expertise : lecture de la réponse de l'IA, verdict, négociation, résumé.

Aucun appel à Streamlit ni au réseau ici : ces fonctions se testent directement
(tests/test_rapport.py)."""

import html
import json
import math
import re
from datetime import timedelta, timezone

# Le Niger est à UTC+1 toute l'année, les serveurs de Streamlit Cloud à l'heure UTC.
NIAMEY_TIME = timezone(timedelta(hours=1))


def extract_json(text):
    """Extrait l'objet JSON de la réponse de l'IA, même entouré de ```json ou de
    texte ("Voici mon analyse : {...}"). Renvoie None si rien d'exploitable."""
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    candidates = [text]
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start:end + 1])
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return None


def to_int(value, default=None):
    """Convertit un nombre renvoyé par l'IA en entier : 72, 66.0, "72%", "66/100",
    "90 000 FCFA", "90.000"... Renvoie default si aucun nombre n'est lisible."""
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return int(round(value)) if math.isfinite(value) else default
    match = re.search(r"\d[\d\s.,]*", str(value))
    if not match:
        return default
    number = re.sub(r"\s", "", match.group()).rstrip(".,")
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", number):  # séparateurs de milliers
        number = re.sub(r"[.,]", "", number)
    try:
        return int(round(float(number.replace(",", "."))))
    except ValueError:
        return default


def normalize_analysis(data):
    """Valide et nettoie la réponse de l'IA (types inattendus, valeurs manquantes)
    pour que l'affichage du rapport ne plante jamais."""
    def text(value, default=""):
        return str(value).strip() if value not in (None, "") else default

    def text_list(value, limit):
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            return []
        items = []
        for v in value:
            if isinstance(v, dict):  # ex : [{"argument": "..."}]
                v = " ".join(text(x) for x in v.values() if text(x))
            if text(v):
                items.append(text(v))
        return items[:limit]

    def dict_list(value, limit):
        if not isinstance(value, list):
            return []
        return [v for v in value if isinstance(v, dict)][:limit]

    raw_scores = data.get("scores") if isinstance(data.get("scores"), dict) else {}
    scores = {}
    for name in ("solidite", "materiaux", "restauration", "global"):
        value = to_int(raw_scores.get(name))
        scores[name] = None if value is None else max(0, min(100, value))
    if scores["global"] is None:
        parts = [v for k, v in scores.items() if k != "global" and v is not None]
        scores["global"] = round(sum(parts) / len(parts)) if parts else 50

    prix_min = to_int(data.get("prix_estime_min"))
    prix_max = to_int(data.get("prix_estime_max"))
    if not (prix_min and prix_max and prix_min > 0 and prix_max > 0):
        prix_min = prix_max = None
    elif prix_min > prix_max:
        prix_min, prix_max = prix_max, prix_min

    return {
        "titre": text(data.get("titre"), "Meuble"),
        "style": text(data.get("style")),
        "verdict_prix": text(data.get("verdict_prix")),
        "prix_estime_min": prix_min,
        "prix_estime_max": prix_max,
        "scores": scores,
        "composition_materiau": dict_list(data.get("composition_materiau"), 6),
        "avis_menuisier": text(data.get("avis_menuisier")),
        "avis_tapissier": text(data.get("avis_tapissier")),
        "scenarios": dict_list(data.get("scenarios"), 3),
        "arguments_negociation": text_list(data.get("arguments_negociation"), 4),
        "points_a_verifier": text_list(data.get("points_a_verifier"), 5),
        "recommandation_finale": text(data.get("recommandation_finale")),
    }


def refusal_reason(data):
    """Raison du refus donnée par l'IA, en texte lisible (même renvoyée en liste)."""
    value = data.get("raison_refus")
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, (list, tuple)):
        value = " ".join(str(v).strip() for v in value if v not in (None, ""))
    reason = str(value or "").strip()
    if len(reason) > 300:
        reason = reason[:300].rsplit(" ", 1)[0] + "…"
    return reason


def is_furniture_answer(data):
    """Lit le champ is_furniture, y compris s'il est renvoyé en texte ("true", "oui")."""
    value = data.get("is_furniture")
    if isinstance(value, str):
        return value.strip().lower() in ("true", "oui", "yes", "1")
    return bool(value)


def fmt_number(n):
    """125000 -> '125 000' (espaces insécables : le montant ne se coupe pas en fin de ligne)."""
    try:
        return f"{int(n):,}".replace(",", " ")
    except Exception:
        return str(n)


def fmt_fcfa(n):
    """Formate un nombre en FCFA : 125000 -> '125 000 FCFA'."""
    return f"{fmt_number(n)} FCFA"


def fmt_range(low, high):
    """Fourchette avec l'unité une seule fois : '60 000 – 90 000 FCFA'."""
    return f"{fmt_number(low)} – {fmt_number(high)} FCFA"


def esc(value):
    """Échappe un texte venant de l'IA pour l'insérer dans du HTML. Les retours à
    la ligne deviennent <br> : une ligne vide couperait le bloc HTML de st.markdown."""
    return html.escape(str(value)).replace("\n", "<br>")


def score_color(score):
    """Retourne une couleur hex selon le score (rouge / orange / vert)."""
    if score >= 70:
        return "#10b981", "#d1fae5"  # vert
    if score >= 45:
        return "#f59e0b", "#fef3c7"  # orange
    return "#ef4444", "#fee2e2"      # rouge


# --- VERDICT & NÉGOCIATION ---
VERDICTS = {
    "affaire": {"label": "Bonne affaire", "icon": "🎯", "css": "vh-green", "badge": "🟢",
                "sub": "Prix sous la valeur estimée du marché", "sheet": "Affaire"},
    "correct": {"label": "Prix correct", "icon": "⚖️", "css": "vh-orange", "badge": "🟠",
                "sub": "Proche du prix du marché, un petit rabais reste possible", "sheet": "Correct"},
    "cher": {"label": "Trop cher", "icon": "⚠️", "css": "vh-red", "badge": "🔴",
             "sub": "Au-dessus de la valeur estimée, négociez ferme", "sheet": "Cher"},
    "estimation": {"label": "Valeur estimée", "icon": "💡", "css": "vh-blue", "badge": "🔵",
                   "sub": "Ajoutez le prix du vendeur pour savoir si c'est une bonne affaire",
                   "sheet": "Estimation"},
}
# Dépassement toléré au-dessus de l'estimation haute avant de juger le prix
# "trop cher" : la fourchette de l'IA reste approximative.
PRICE_TOLERANCE_PCT = 10


def price_verdict(price, data):
    """Verdict déduit du prix demandé et de la fourchette estimée, pour qu'il soit
    toujours cohérent avec le comparateur (l'IA pouvait annoncer "Affaire" pour un
    prix au-dessus de sa propre estimation). Sans fourchette : verdict de l'IA."""
    if not price:
        return "estimation"
    low, high = data.get("prix_estime_min"), data.get("prix_estime_max")
    if low and high:
        if price < low:
            return "affaire"
        return "correct" if price * 100 <= high * (100 + PRICE_TOLERANCE_PCT) else "cher"
    raw = str(data.get("verdict_prix") or "").lower()
    if "affaire" in raw or "pas cher" in raw:
        return "affaire"
    if "cher" in raw:
        return "cher"
    return "correct"


def round_offer(amount):
    """Arrondit vers le bas à un montant rond, facile à annoncer au vendeur."""
    step = 500 if amount < 20_000 else (1_000 if amount < 200_000 else 5_000)
    return int(amount // step * step)


def negotiation_plan(price, data):
    """Première offre et prix maximum conseillés (None sans fourchette estimée).
    On ouvre environ 10 % sous l'estimation basse pour garder une marge, sans
    jamais conseiller de payer plus que le prix demandé ni que l'estimation haute."""
    low, high = data.get("prix_estime_min"), data.get("prix_estime_max")
    if not (low and high):
        return None
    ceiling = min(price, high) if price else high
    base = min(ceiling, low)
    offer = round_offer(base * 0.9) or base
    return {"offre": min(offer, ceiling), "plafond": ceiling}


def price_delta(price, data):
    """(classe CSS, texte) situant le prix demandé par rapport à la fourchette."""
    low, high = data.get("prix_estime_min"), data.get("prix_estime_max")
    if not (price and low and high):
        return None
    if price < low:
        return "delta-good", f"🎯 Sous le marché : {fmt_fcfa(low - price)} de moins que l'estimation basse"
    if price <= high:
        return "delta-good", "✅ Dans la fourchette du marché"
    if price * 100 <= high * (100 + PRICE_TOLERANCE_PCT):
        return "delta-neutral", f"↗️ Légèrement au-dessus du marché : +{fmt_fcfa(price - high)}"
    pct = (price - high) * 100 / high
    return "delta-bad", (f"⚠️ {fmt_fcfa(price - high)} de plus que l'estimation haute "
                         f"(+{pct:.0f} %)")


def advice_note(price, ai_price):
    """Précision à afficher sous le conseil de l'IA quand il a été rédigé pour un autre prix
    que celui du rapport (le vendeur a baissé le sien, ou le client l'a ajouté après)."""
    if price == ai_price:
        return ""
    if ai_price:
        return f"Conseil rédigé pour un prix de {fmt_fcfa(ai_price)}."
    return "Conseil rédigé sans connaître le prix du vendeur."


def build_summary(data, price, app_url=None, ai_price=None):
    """Résumé texte du rapport, prêt à envoyer (WhatsApp, SMS...). Le conseil de l'IA n'y
    figure pas s'il a été rédigé pour un autre prix : il pourrait contredire le verdict."""
    verdict = VERDICTS[price_verdict(price, data)]
    lines = [f"🛋️ Gaskiyar Kaya — {data['titre']}",
             f"{verdict['icon']} Verdict : {verdict['label']}"]
    if price:
        lines.append(f"Prix demandé : {fmt_fcfa(price)}")
    if data.get("prix_estime_min") and data.get("prix_estime_max"):
        lines.append(f"Valeur estimée : {fmt_range(data['prix_estime_min'], data['prix_estime_max'])}")
    plan = negotiation_plan(price, data)
    if plan:
        lines.append(f"🤝 Proposer {fmt_fcfa(plan['offre'])}, ne pas dépasser {fmt_fcfa(plan['plafond'])}")
    lines.append(f"État général : {data['scores']['global']} %")
    if data.get("recommandation_finale") and (not ai_price or ai_price == price):
        lines.append(f"💡 {data['recommandation_finale']}")
    if app_url:
        lines.append(f"\nAnalysé avec Gaskiyar Kaya : {app_url}")
    return "\n".join(lines)
