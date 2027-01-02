"""Le compte des pages du mémoire (``services/pages_memoire.py``) est celui du PDF, sans l'écrire ni le convertir. Textes inventés."""
import io
import random
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import docx
import pytest
from PIL import Image

from services.docx_exporter import CARTE, build_memoire_docx
from services.pages_memoire import Pages, pages_des_chapitres, pages_du_memoire, part_de_page
from services.pdf_export import convertir_en_pdf, docx_to_pdf, soffice_available
from services.pdf_lecture import lire_pages
from services.structure_memoire import MODELE, numeroter
from services.visuels.assemblage import construire_visuels
from tests.cadre_fabrique import HUMAINS, METHODE, contenu

# Les pages de mémoires tirés au sort (``_memoire``), relevées dans leurs PDF. Un rang impair porte des dessins.
COMPTES = {16: 24, 17: 18, 37: 16, 75: 24, 87: 14, 94: 15, 102: 13}
AVEC_LA_CARTE = {55: 22}
LEGENDE = ("Situation de l'entreprise (siège : 12 rue des Tilleuls, 49000 Angers) et du chantier (4 place de la Mairie, 49120 Clairval). "
           "Distance à vol d'oiseau : 38 km. Source : IGN – Plan IGN v2 (Géoplateforme), extrait du 25/12/2026")
MOTS = ("le", "la", "du", "de", "et", "en", "à", "sur", "avant", "chaque", "chantier", "façade", "supports", "échafaudage", "approvisionnements", "purge",
        "hygrométrie", "mise en œuvre", "d'exécution", "l'équipe", "sous-traitants", "rez-de-chaussée", "main-d'œuvre", "9 h 30", "1 200 m²", "DTU 59.1",
        "**autocontrôle**", "**fiches techniques**", "**point d'arrêt**")


def _phrase(r: random.Random, mots: int) -> str:
    return " ".join(["Pour", *r.choices(MOTS, k=r.randint(1, mots))]) + "."


def _texte(r: random.Random) -> str:
    """Une section comme l'IA en écrit : paragraphes, listes à un ou deux niveaux, tableaux, intertitres."""
    blocs = []
    for _ in range(r.randint(2, 7)):
        genre = r.random()
        if genre < 0.55:
            blocs.append(_phrase(r, 90))
        elif genre < 0.75:
            blocs.append("\n".join("  " * (r.random() < 0.3) + "- " + _phrase(r, 25) for _ in range(r.randint(2, 7))))
        elif genre < 0.9:
            rangees = [[f"Phase {k}", _phrase(r, 20), f"{r.randint(1, 9)} jours"] for k in range(1, r.randint(3, 12))]
            blocs.append("\n".join("| " + " | ".join(c) + " |" for c in (["Phase", "Ce qui est fait", "Durée"], ["---"] * 3, *rangees)))
        else:
            blocs.append(f"### {_phrase(r, 20)}\n\n{_phrase(r, 30)}")
    return "\n\n".join(blocs)


def _memoire(graine: int) -> dict:
    """De 6 à 30 pages : les 25 sections du modèle, ou une partie d'entre elles."""
    r = random.Random(graine)
    sections = [(partie, cle) for partie, siennes in MODELE.items() for cle, _titre in siennes]
    contenu = {"preambule": _texte(r), **{partie: {} for partie in MODELE}}
    for partie, cle in r.sample(sections, r.randint(8, len(sections))):
        contenu[partie][cle] = _texte(r)
    return contenu


def _dessins(graine: int, contenu: dict, **plus) -> list:
    """Un rang impair en porte ; une fois sur deux, son planning est long : il passe en paysage."""
    if not graine % 2:
        return []
    entreprise = SimpleNamespace(
        gerant_nom="Julien Marchal", gerant_titre="Gérant", materiel="2 échafaudages de pied\nNacelle articulée", vehicules="Fourgon atelier",
        postes_cles=[{"poste": "Conductrice de travaux", "nom": "Sophie Lemaire", "role": ""}, {"poste": "Compagnon", "nom": "Louis Perrin", "role": ""}])
    references = [SimpleNamespace(id=str(k), intitule=f"Ravalement de l'école n° {k}", maitre_ouvrage="Ville de Clairval", lot="Façades",
                                  montant_ht=48_000 + k, annee=2024, description="", client_type="", client_nom_complet="") for k in range(9)]
    choix = {"include_organigramme": True, "nb_ouvriers": 4,
             "gantt_phases": [{"nom": "Installation", "duree_semaines": 1}, {"nom": "Ravalement", "duree_semaines": 40 if graine % 4 == 3 else 9}]}
    return construire_visuels(choix, entreprise, references=references, content_json=contenu, **plus)


def _compte(graine: int, **plus) -> int:
    contenu = _memoire(graine)
    return pages_du_memoire(contenu, visuels=_dessins(graine, contenu, images=False), **plus).total


def test_les_pages_de_memoires_connus():
    assert {graine: _compte(graine) for graine in COMPTES} == COMPTES
    assert {graine: _compte(graine, carte=True) for graine in AVEC_LA_CARTE} == AVEC_LA_CARTE


@pytest.mark.skipif(not soffice_available(), reason="LibreOffice absent de cet environnement")
def test_ce_sont_celles_du_pdf():
    """55 : dessins, planning en paysage et carte. 94 : LibreOffice y laisse un titre seul en bas d'une page, le PDF remis non."""
    carte = io.BytesIO()
    Image.new("RGB", (1200, 600), "#cfd8dc").save(carte, "PNG")

    def pages(graine: int, convertir, **plus) -> int:
        contenu = _memoire(graine)
        return len(lire_pages(convertir(build_memoire_docx(
            contenu, "École des Tilleuls", "Marchal Façades", visuels=_dessins(graine, contenu), **plus))))

    with ThreadPoolExecutor(3) as fils:
        faits = [fils.submit(pages, 102, convertir_en_pdf), fils.submit(pages, 94, docx_to_pdf),
                 fils.submit(pages, 55, convertir_en_pdf, map_image=carte.getvalue(), map_caption=LEGENDE)]
        assert [f.result() for f in faits] == [COMPTES[102], COMPTES[94], AVEC_LA_CARTE[55]]


def test_la_place_que_prend_un_dessin():
    places = {graine: {v.nom: part_de_page(v) for v in _dessins(graine, _memoire(graine), images=False)} for graine in (1, 3)}
    assert places[3].pop("gantt") == 1 and 0.1 < places[1].pop("gantt") < 0.4      # quarante semaines : une page en paysage, à lui seul
    assert places[1] == places[3] and all(0.1 < place < 0.6 for place in places[1].values()) and len(places[1]) > 3
    assert part_de_page(CARTE) == pytest.approx(0.38, abs=0.02)


UN_TITRE = "\n### Un titre\n\nUn mot."
LONG_TITRE = "### Contrôles, réception et levée des réserves sur chaque façade avant la dépose des échafaudages du site\n\nUn mot.\n\n"


@pytest.mark.parametrize("cle, texte, pages", [
    ("implantation", "Un mot.\n\n" * 12 + "- un\n" * 9, 1),                  # la carte et sa légende tiennent tout juste…
    ("implantation", "Un mot.\n\n" * 13 + "- un\n" * 5 + UN_TITRE, 2),       # … ou plus, à un point près
    ("references", "Un mot.\n\n" * 5 + "- un\n" * 11 + UN_TITRE, 1),         # de même pour le tableau des références
    ("references", "Un mot.\n\n" * 9 + "- un\n" * 10, 2),
    ("references", "Un mot.\n\n" * 4 + "- un\n" * 13 + UN_TITRE, 2),         # la ligne vide sous le tableau pousse le titre
    ("effectifs", LONG_TITRE * 12, 2),                                       # en gras, ce titre passe à la ligne
    ("effectifs", "Un mot.\n\n" * 32 + "- un\n" * 45, 2),                    # la dernière ligne de la première page y reste…
    ("effectifs", "Un mot.\n\n" * 31 + "Nos engagements :\n\n" + "- un\n" * 45, 3),     # … sauf si elle annonce la liste
    ("effectifs", "Un mot.\n\n" * 31 + "**Déposes (art. 1.1).**\n\n" + "- un\n" * 45, 3),
    ("effectifs", "**Lessivage**\n\nUn mot.\n\n" * 15, 1),                   # une ligne en gras s'écarte de ce qui la précède
    ("effectifs", "**Lessivage**\n\nUn mot.\n\n" * 15 + "Un mot.", 2),
], ids=["carte-au-bord", "carte-trop-basse", "references-au-bord", "references-trop-basses", "references-et-leur-titre", "titres-en-gras", "texte-et-liste",
        "annonce-et-liste", "ligne-en-gras-et-liste", "intertitres-au-bord", "intertitres-de-trop"])
def test_au_bord_d_une_page(cle, texte, pages):
    """Un point de plus ou de moins change le compte : relevé dans les PDF."""
    contenu = {"partie_c" if cle == "effectifs" else "partie_a": {cle: texte}}
    references = [v for v in _dessins(1, contenu, images=False) if v.tableau and cle == "references"]
    assert pages_du_memoire(contenu, carte=cle == "implantation", visuels=references).corps == pages


def _plan_de(nombre: int) -> dict:
    parties = [{"partie": "partie_c", "sous_cle": f"ajout_{k}", "titre": f"Partie n° {k} de la réponse", "attendue": None,
                "chapitre": {"id": f"att_{k // 5:010d}", "titre": f"Chapitre de l'acheteur n° {k // 5}"}} for k in range(1, nombre + 1)]
    phrase = "Les supports sont sondés au marteau, puis les zones creuses purgées jusqu'au support sain avant toute reprise."
    return {"preambule": "Un mot.", "partie_c": {p["sous_cle"]: phrase for p in parties}, "_plan": {"parties": numeroter(parties, {})}}


def test_un_plan_de_cinquante_cinq_parties_a_deux_pages_de_sommaire():
    assert pages_du_memoire(_plan_de(55)) == Pages(sommaire=2, corps=7)


@pytest.mark.skipif(not soffice_available(), reason="LibreOffice absent de cet environnement")
def test_un_sommaire_qui_deborde_de_quelques_lignes_se_resserre():
    """Un vrai mémoire avait une page pour les deux dernières lignes de son sommaire. Au-delà, il en prend deux, à l'aise."""
    def premiere_page_du_corps(nombre: int) -> tuple[int, bool]:
        contenu = _plan_de(nombre)
        word = build_memoire_docx(contenu, "École des Tilleuls", "Marchal Façades")
        style = docx.Document(io.BytesIO(word)).styles["TOC 1"].paragraph_format
        textes = lire_pages(convertir_en_pdf(word))
        assert len(textes) == pages_du_memoire(contenu).total
        return next(k for k, t in enumerate(textes) if "Un mot." in t), style.space_before.pt < 6

    with ThreadPoolExecutor(3) as fils:
        assert list(fils.map(premiere_page_du_corps, (29, 34, 35))) == [(2, False), (2, True), (3, False)]


@pytest.mark.skipif(not soffice_available(), reason="LibreOffice absent de cet environnement")
def test_un_chapitre_dont_l_acheteur_compte_les_pages_ouvre_la_sienne():
    texte = "\n\n".join(" ".join(["chantier"] * 60) for _ in range(2))
    long, bref = contenu(partie_a={"organigramme": texte}, partie_c={"materiels": texte, "methodologie": texte}), contenu()

    def lues(memoire, en_haut) -> tuple:
        word = build_memoire_docx(memoire, "Marché inventé", "Entreprise inventée", en_haut=en_haut)
        assert [p.paragraph_format.page_break_before for p in docx.Document(io.BytesIO(word)).paragraphs if "exécution" in p.text and p.style.name == "Heading 1"] \
            == [True if METHODE in en_haut else None]
        textes = lire_pages(convertir_en_pdf(word))
        assert len(textes) == pages_du_memoire(memoire, en_haut=en_haut).total and all(t.strip() for t in textes)
        return len(textes), next(n for n, t in enumerate(textes) if n > 1 and "Méthodologie d'exécution" in t)

    with ThreadPoolExecutor(3) as fils:
        assert list(fils.map(lues, (long, long, long, bref, bref), ((), (HUMAINS,), (HUMAINS, METHODE), (), (METHODE,)))) == [(4, 2), (4, 2), (4, 3), (3, 2), (4, 3)]


def test_les_pages_d_un_chapitre_limite_comptent_le_preambule_qui_l_ouvre():
    memoire = {**contenu(), "preambule": " ".join(["chantier"] * 700)}
    assert [pages_des_chapitres(memoire, ids).corps for ids in ((HUMAINS,), (METHODE,), ("inconnu",))] == [2, 1, 0]


def test_les_pages_que_l_acheteur_compte():
    assert pages_du_memoire({"preambule": "Un mot."}) == Pages(1, 1)
    assert pages_du_memoire({"preambule": ""}).total == 1               # rien n'est rédigé : la page de garde
    lues = Pages(sommaire=2, corps=20)
    assert [lues.comptees(sans) for sans in ((), ["garde"], ["sommaire"], ["annexes", "garde", "sommaire"])] == [23, 22, 21, 20] == [
        lues.total, lues.total - 1, lues.total - 2, lues.corps]


@pytest.mark.parametrize("texte", ["mot\n", "a-", "## a\n\nb\n\n", "- a\n", "| c | d |\n", "**a** ", "x"])
def test_un_texte_demesure_se_compte_vite(texte):
    """Le plus long mémoire enregistré ferait plus de trois cents pages ; le compte reste de l'ordre de la seconde."""
    debut = time.perf_counter()
    pages_du_memoire({"partie_c": {"methodologie": "| a | b |\n|---|---|\n" * (texte[0] == "|") + texte * (200_000 // len(texte))}})
    assert time.perf_counter() - debut < 5
