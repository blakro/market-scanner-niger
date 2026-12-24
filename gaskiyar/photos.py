"""Préparation des photos : taille, orientation, format d'envoi à l'IA."""

import base64
import io

from PIL import Image, ImageOps

# Taille maximale (en pixels) des photos envoyées à l'IA. Les photos choisies dans
# la galerie sont en général déjà réduites à cette taille dans le navigateur, avant
# l'envoi (voir PHOTO_SHRINK_SCRIPT) : quelques centaines de Ko au lieu de plusieurs Mo.
AI_IMAGE_MAX_DIM = 1280
# Nombre maximal de photos analysées ensemble (angles, détails, pièces d'un ensemble).
MAX_PHOTOS = 5


def image_to_data_uri(img, max_dim=480):
    """Miniature JPEG en base64, insérée directement dans le HTML de l'aperçu."""
    thumb = img.copy()
    thumb.thumbnail((max_dim, max_dim))
    buffer = io.BytesIO()
    thumb.save(buffer, format="JPEG", quality=80)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()


def prepare_image_for_ai(image, max_dim=AI_IMAGE_MAX_DIM):
    """Prépare une photo fraîchement ouverte (Image.open) pour l'IA : réduction
    (photos de téléphone souvent énormes), redressement selon l'orientation EXIF,
    puis RGB avec un fond blanc sous les zones transparentes, comme dans le
    navigateur. Réduite AVANT d'être redressée : aucune copie en pleine résolution."""
    if image.format in ("JPEG", "MPO"):  # MPO : JPEG de téléphone avec image(s) jointe(s)
        # Décodage directement à échelle réduite (si la photo n'a pas pu être
        # réduite dans le navigateur) : bien plus rapide et moins gourmand en
        # mémoire que de décoder une photo de 12 Mpx en entier.
        image.draft("RGB", (max_dim, max_dim))
    image.thumbnail((max_dim, max_dim), Image.LANCZOS)
    ImageOps.exif_transpose(image, in_place=True)
    if image.mode in ("RGBA", "LA", "PA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        flat = Image.new("RGB", rgba.size, (255, 255, 255))
        flat.paste(rgba, mask=rgba.getchannel("A"))
        return flat
    return image if image.mode == "RGB" else image.convert("RGB")


def image_part(img):
    """Photo prête à envoyer à l'IA, en JPEG. Passée telle quelle (objet PIL), la
    bibliothèque Gemini l'enverrait en WebP sans perte : environ 10 fois plus lourd
    (1,5 Mo par photo de 1280 px, près de 8 Mo pour 5 photos) et lent à encoder
    (environ 0,5 s par photo sur le serveur, contre quelques millisecondes)."""
    buffer = io.BytesIO()
    img.save(buffer, format="JPEG", quality=90)
    return {"mime_type": "image/jpeg", "data": buffer.getvalue()}
