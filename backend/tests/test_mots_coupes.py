"""Les mots coupés en fin de ligne dans un PDF justifié (services/mots_coupes.py), et les puces d'un scan (services/pieces_numerisees.py)."""
import time

import pytest

from services import document_processor, pdf_lecture
from services.mots_coupes import recoller
from services.pieces_numerisees import puces_reconnues


@pytest.mark.parametrize("coupe, attendu", [
    ("les différentes presta-\ntions du marché", "les différentes prestations\ndu marché"),
    ("en cas d'intempé-\nries, le délai", "en cas d'intempéries,\nle délai"), ("(grou-\npement).\nArticle 2", "(groupement).\nArticle 2"),
    ("Les péna-\n  lités\n\n\n2/17", "Les pénalités\n\n\n2/17"),
    # Une syllabe qui ouvre aussi des mots composés
    ("en pré-\nsence du ci-\nment, au-\ntomatique et", "en présence\ndu ciment,\nautomatique\net"),
    # Le document l'écrit ailleurs d'un seul tenant, ou avec son trait d'union
    ("une plate-\nforme. La plateforme", "une plateforme.\nLa plateforme"), ("L'entre-\nprise prise par une entreprise", "L'entreprise\nprise par une entreprise"),
])
def test_un_mot_coupe_se_recolle(coupe, attendu):
    assert recoller(coupe) == attendu


@pytest.mark.parametrize("texte", [
    "les sous-\ntraitants", "un accord-\ncadre, l'accord-cadre", "celle-\nci", "au-\ndelà", "c'est-à-\ndire", "Peut-\nil", "coupe-\nfeu", "le CCAG-\ntravaux",
    "marché mono-\nattributaire. Un seul attributaire", "Plâtrerie-\npeinture : peinture de la plâtrerie",
    "Du rdc-\nétage, rdc-étage compris", "https://www.marches-\npublics.gouv.fr", "le site marches-\npublics.gouv.fr", "sur www.exemple.fr/politique-\ngenerale", "contact@mairie-\nvalfleury.fr",
    "Prix unitaire -\nhors taxes", "Lot 3-\nbardage", "- béton\n- acier", "Fin de ligne-\n\nautre page", ""])
def test_le_reste_ne_change_pas(texte):
    assert recoller(texte) == texte


def test_un_reglement_lu_dans_son_pdf_n_a_plus_de_mot_coupe(monkeypatch):
    pages = ["Le mémoire décrit les presta-\ntions.\n", "", "Les péna-\nlités de retard\n"]
    monkeypatch.setattr(document_processor, "lire_document", lambda *_a, **_k: pdf_lecture.PdfLu(pages, 3, ()))
    brutes = []
    texte, *_ = document_processor.DocumentProcessor()._extract_pdf(b"", on_pages=brutes.extend)
    assert texte == "Le mémoire décrit les prestations.\n\n\nLes pénalités\nde retard\n" and brutes == pages


@pytest.mark.parametrize("lue, attendue", [
    ("e Un acte de sous-traitance", "• Un acte de sous-traitance"), ("+ _ Attestation de visite", "• Attestation de visite"), ("°< __L'Acte", "• L'Acte"),
    ("° les délais", "• les délais"), ("-__ Planning", "- Planning"), ("- _1-l'acte", "- 1-l'acte"),
    *((ligne, ligne) for ligne in ("et le planning", "+ 5 %", "° 45", "- Planning", "+33 1 02", "es travaux", "le total + les options"))])
def test_les_puces_d_un_scan(lue, attendue):
    assert puces_reconnues(f"Le mémoire comprend :\n{lue}\nFin") == f"Le mémoire comprend :\n{attendue}\nFin"


@pytest.mark.parametrize("motif", ["a-\n", "a-\n" + " " * 50, "abc-\nbcd ", "a-b", "-\n", "\u00e9" * 40 + "-\n"])
def test_un_texte_demesure_se_lit_vite(motif):
    debut = time.perf_counter()
    recoller(motif * (1_500_000 // len(motif)))
    assert time.perf_counter() - debut < 10
