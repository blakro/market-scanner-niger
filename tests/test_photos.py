"""Préparation des photos envoyées par les clients."""

import base64
import io

import pytest
from PIL import Image

from gaskiyar import photos


def fichier(mode="RGB", taille=(400, 300), couleur="red", fmt="JPEG", **options):
    """Une photo « envoyée » : encodée puis rouverte, comme dans l'application."""
    tampon = io.BytesIO()
    Image.new(mode, taille, couleur).save(tampon, format=fmt, **options)
    tampon.seek(0)
    return Image.open(tampon)


def tournee(orientation, taille=(400, 300)):
    exif = Image.Exif()
    exif[0x0112] = orientation
    return fichier(taille=taille, exif=exif)


@pytest.mark.parametrize("taille, attendu", [((4000, 3000), (1280, 960)), ((3000, 4000), (960, 1280)), ((640, 480), (640, 480))])
def test_photo_reduite_sans_etre_agrandie(taille, attendu):
    assert photos.prepare_image_for_ai(fichier(taille=taille)).size == attendu


@pytest.mark.parametrize("orientation, attendu", [(1, (400, 300)), (3, (400, 300)), (6, (300, 400)), (8, (300, 400))])
def test_photo_de_telephone_redressee(orientation, attendu):
    assert photos.prepare_image_for_ai(tournee(orientation)).size == attendu


@pytest.mark.parametrize("mode, couleur, fmt", [
    ("RGBA", (255, 0, 0, 0), "PNG"), ("LA", (0, 0), "PNG"), ("RGBA", (0, 0, 0, 0), "WEBP"),
])
def test_transparence_sur_fond_blanc(mode, couleur, fmt):
    image = photos.prepare_image_for_ai(fichier(mode, couleur=couleur, fmt=fmt))
    assert image.mode == "RGB" and image.getpixel((5, 5)) == (255, 255, 255)


@pytest.mark.parametrize("mode, fmt", [("L", "PNG"), ("P", "PNG"), ("CMYK", "JPEG"), ("1", "PNG"), ("I;16", "PNG")])
def test_tous_les_formats_deviennent_rgb(mode, fmt):
    assert photos.prepare_image_for_ai(fichier(mode, couleur=0, fmt=fmt)).mode == "RGB"


def test_miniature_integree_au_html():
    uri = photos.image_to_data_uri(Image.new("RGB", (1280, 960), "blue"))
    entete, donnees = uri.split(",", 1)
    assert entete == "data:image/jpeg;base64"
    assert Image.open(io.BytesIO(base64.b64decode(donnees))).size == (480, 360)
