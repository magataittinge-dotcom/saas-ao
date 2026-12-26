"""Un fichier bizarre ne fige pas le serveur : le temps de lecture grandit comme le texte, pas comme son carré.

Une expression régulière tient tout le serveur pendant qu'elle cherche. Dix mille espaces, une ligne de tirets, un sommaire tout en points :
aucun de ces textes, venus d'un tableur vide ou d'un PDF mal exporté, ne doit coûter plus qu'un cahier ordinaire de la même taille."""
import time
from datetime import date

import pytest

from models.project import ProjectDocument
from services import date_questions, limite_pages, lot_detector, parties_annoncees
from services.ai.dtu_autorises import decouper_articles, dtu_autorises
from services.critical_fields import build_critical_fields
from services.extrait import extrait_lisible
from services.fiches_donnees import _court
from services.masquage_rgpd import masquer
from services.pdf_pages_faits import est_sommaire
from services.rc_article import LecteurRc

TAILLE = 100_000
EXTRAIT = "Une visite du site est obligatoire avant la remise des offres"
TEXTES = {
    "espaces": " ", "lignes vides": "\n", "cases vides": "\t", "points": ".", "points espacés": ". ", "tirets": "-", "soulignés": "_",
    "un seul mot": "a", "un seul nombre": "1", "montants": "1 000 000,00 € HT ", "énumération de lots": "1, 2, 3, ", "lots": "lot 1, lot 2 et ",
    "puces": "- \n", "phrase sans fin": "le candidat fournit un mémoire technique après une visite obligatoire du site ",
}


def _pieces(texte: str) -> list[ProjectDocument]:
    return [ProjectDocument(id=type_, project_id="p", type=type_, file_url=f"/{type_}.pdf", file_name=f"{type_.upper()} lot 01.pdf",
                            extracted_text=texte, related_lots=["all"], is_user_completed=False) for type_ in ("rc", "ccap", "cctp")]


LECTURES = {
    "faits du dossier": lambda t: build_critical_fields({"validite_offres_jours": 120}, [{"nom": "Prix", "poids": 60}], _pieces(t)),
    "lots": lambda t: lot_detector.detect_all_lots(_pieces(t)),
    "listes du mémoire": lambda t: parties_annoncees.listes_du_memoire([{"texte": t, "source": {}, "cadre": True}]),
    "limite de pages": lambda t: limite_pages.limite_de_pages([{"texte": t, "source": {}}], "lot1"),
    "date des questions": lambda t: date_questions.trouver_date_questions([("RC.pdf", t)], date(2027, 1, 20)),
    "article cité": lambda t: LecteurRc(f"{t} {EXTRAIT}.").phrase(EXTRAIT, 500),
    "normes": lambda t: (decouper_articles(t), dtu_autorises(_pieces(f"{t} DTU 43.1"), "lot1", "Gros œuvre")),
    "extrait affiché": extrait_lisible,
    "page de sommaire": est_sommaire,
    "texte du profil": _court,
    "données personnelles masquées": masquer,
}


@pytest.mark.parametrize("lecture", LECTURES.values(), ids=LECTURES)
def test_un_texte_hors_norme_se_lit_sans_figer_le_serveur(lecture):
    lents = {}
    for nom, motif in TEXTES.items():
        depart = time.process_time()
        lecture((motif * (TAILLE // len(motif) + 1))[:TAILLE])
        if (duree := time.process_time() - depart) > 4:
            lents[nom] = round(duree, 1)
    assert not lents


def test_un_sommaire_reste_reconnu():
    points = "\n".join(f"{n}. Objet du marché {'.' * 40} {n + 3}" for n in range(1, 5))
    espaces = "\n".join(f"{n}. Objet du marché {'. ' * 20}{n + 3}" for n in range(1, 5))
    assert est_sommaire(points) and est_sommaire(espaces)
    assert est_sommaire("Table des matières\n" + "\n".join(f"  Article {n}   Objet du marché   {n + 3}" for n in range(1, 5)))
    assert not est_sommaire("Sommaire\nLe présent marché dure 12 mois.\nLe délai est de 30 jours.\n" + "Nom : ..............\n" * 6)


def test_les_adresses_restent_masquees_meme_collees():
    assert masquer("jean.essai@exemple.fr_marie@exemple.fr").texte.count("[EMAIL]") == 2
    assert _court("  Une ligne \n\n  \t une autre\r\n") == "Une ligne une autre"
    assert extrait_lisible("Objet\n. . . . .\t. 12 du marché") == extrait_lisible("Objet 12 du marché")
