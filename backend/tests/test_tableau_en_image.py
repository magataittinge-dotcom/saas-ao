"""Un tableau d'Excel collé en image dans un Word : ses mots sont dans le dessin (services/tableau_en_image.py)."""
import io
import struct
import zipfile

import pytest

from services.document_processor import texte_docx
from services.parties_annoncees import listes_du_memoire
from services.tableau_en_image import _TAILLE_MAX, rangees
from tests.cadre_fabrique import INVITE, cadre

LETTRE, LIGNE = 7, 21


def _enregistrement(genre: int, corps: bytes = b"") -> bytes:
    corps += b"\0" * (-len(corps) % 4)
    return struct.pack("<II", genre, 8 + len(corps)) + corps


def _mots(x: int, y: int, texte: str) -> bytes:
    lettres, pas = texte.encode("utf-16-le"), struct.pack(f"<{len(texte)}I", *[LETTRE] * len(texte))
    return _enregistrement(84, struct.pack("<4iIff", 0, 0, -1, -1, 1, 1.0, 1.0) + struct.pack("<iiIII4iI", x, y, len(texte), 76, 0, 0, 0, -1, -1, 76 + len(lettres) + -len(lettres) % 4)
                           + lettres + b"\0" * (-len(lettres) % 4) + pas)


def metafichier(*cases, avant: bytes = b"", bornees: bool = True) -> bytes:
    """Chaque case : (gauche, haut, droite, bas, ses lignes), posées dans l'ordre donné, centrées en hauteur comme Excel les dessine."""
    sortie = _enregistrement(1, b"\0" * 80) + avant
    for gauche, haut, droite, bas, *lignes in cases:
        sortie += _enregistrement(33) + (_enregistrement(30, struct.pack("<4i", gauche, haut, droite, bas)) if bornees else b"")
        y = (haut + bas - LIGNE * len(lignes)) // 2
        for n, ligne in enumerate(lignes):
            sortie += _mots(gauche + 4, y + n * LIGNE, ligne)
        sortie += _enregistrement(34, struct.pack("<i", -1))
    return sortie + _enregistrement(14, b"\0" * 12)


ENTETE = ((0, 0, 300, 40, "Déclinaison du critère selon sous-", "critère"), (300, 0, 500, 40, "Thèmes"), (500, 0, 900, 40, "Résultats attendus"))
# la deuxième rangée d'abord : Excel ne dessine pas ses cases de haut en bas
TABLEAU = (*ENTETE, (300, 160, 500, 240, "Arrosage"), (500, 160, 900, 240, "- Fréquence des passages", "- Relevé des", "consommations"),
           (0, 40, 300, 240, "1- Entretien"), (300, 40, 500, 160, "Organisation, planning "), (500, 40, 900, 160, "- Nature des tâches ", "- Chronologie"))
LU = [[["Déclinaison du critère selon sous-critère"], ["Thèmes"], ["Résultats attendus"]], [["1- Entretien"]],
      [["Organisation, planning"], ["- Nature des tâches", "- Chronologie"]], [["Arrosage"], ["- Fréquence des passages", "- Relevé des consommations"]]]


def avec_images(fichier: bytes, *images: tuple[str, bytes], lien: str = "media/{}") -> bytes:
    """Chaque image remplace le paragraphe « IMAGE » suivant."""
    source, sortie = zipfile.ZipFile(io.BytesIO(fichier)), io.BytesIO()
    with zipfile.ZipFile(sortie, "w", zipfile.ZIP_DEFLATED) as archive:
        for nom in source.namelist():
            contenu = source.read(nom).decode() if nom.endswith((".xml", ".rels")) else source.read(nom)
            for n, (image, _) in enumerate(images):
                if nom == "word/document.xml":
                    dessin = (f'<w:drawing><a:blip xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/'
                              f'officeDocument/2006/relationships" r:embed="rIdImage{n}"/></w:drawing>')
                    contenu = contenu.replace("<w:t>IMAGE</w:t>", dessin, 1)
                elif nom == "word/_rels/document.xml.rels":
                    contenu = contenu.replace("</Relationships>", f'<Relationship Id="rIdImage{n}" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                                              f'relationships/image" Target="{lien.format(image)}"/></Relationships>')
            archive.writestr(nom, contenu)
        for image, octets in images:
            archive.writestr(f"word/media/{image}", octets)
    return sortie.getvalue()


def test_le_tableau_se_relit_rangee_par_rangee_la_case_fusionnee_au_dessus():
    assert rangees(metafichier(*TABLEAU)) == LU


@pytest.mark.parametrize("aligne, x", [(0, 0), (6, 35), (2, 70)])
def test_un_morceau_pose_par_son_milieu_ou_par_sa_fin_precede_la_suite_de_sa_ligne(aligne, x):
    """« Nature des », large de 70, puis « tâches » à 70 : Word donne la place du premier par son début, son milieu ou sa fin."""
    def poser(mode: int) -> bytes:
        return _enregistrement(22, struct.pack("<I", mode))

    dessin = metafichier((300, 0, 500, 40, "Points"), avant=poser(aligne) + _mots(x, 10, "Nature des") + poser(0) + _mots(70, 10, " tâches"), bornees=False)
    assert rangees(dessin) == [[["Nature des tâches"], ["Points"]]]


def test_sans_borne_les_mots_poses_cote_a_cote_font_la_rangee():
    assert rangees(metafichier((0, 0, 200, 40, "Critère"), (300, 0, 500, 40, "Points"), (0, 60, 200, 100, "Prix"), (300, 60, 500, 100, "40"), bornees=False)) == [
        [["Critère"], ["Points"]], [["Prix"], ["40"]]]


def test_un_dessin_tourne_rend_ses_mots_dans_leur_ordre():
    tourne = _enregistrement(35, struct.pack("<6f", 0, 1, -1, 0, 0, 0))
    assert rangees(metafichier((0, 0, 200, 40, "Critère"), (300, 0, 500, 40, "Points"), avant=tourne)) == [[["Critère"]], [["Points"]]]


@pytest.mark.parametrize("octets, lu", [
    (b"", []), (b"\x89PNG\r\n\x1a\n" + b"\0" * 80, []), (metafichier(), []), (metafichier(*TABLEAU)[:400], [[["Déclinaison du critère selon sous-"]]]),
    (struct.pack("<II", 84, 0) * 9, []), (_enregistrement(84, b"\xff" * 80) + _enregistrement(34) * 5, [])], ids=["vide", "photo", "sans mots", "coupe", "nul", "faux"])
def test_un_dessin_sans_mots_ou_coupe_ne_dit_que_ce_qui_se_lit(octets, lu):
    assert rangees(octets) == lu


def test_le_tableau_se_lit_a_sa_place_dans_le_word():
    lignes = texte_docx(avec_images(cadre("Avant", "IMAGE", "Après", "IMAGE"), ("image1.emf", metafichier(*TABLEAU)), ("image2.png", b"\x89PNG"))).split("\n")
    assert lignes == ["Avant", "Déclinaison du critère selon sous-critère\tThèmes\tRésultats attendus", "1- Entretien",
                      "Organisation, planning\t- Nature des tâches - Chronologie", "Arrosage\t- Fréquence des passages - Relevé des consommations", "Après"]


@pytest.mark.parametrize("octets, lien", [(metafichier(*TABLEAU) + b"\0" * _TAILLE_MAX, "media/{}"), (metafichier(*TABLEAU), "media/ailleurs-{}"),
                                          (metafichier(*TABLEAU), "../../../etc/{}")])
def test_un_dessin_trop_gros_ou_introuvable_laisse_lire_le_reste(octets, lien):
    assert texte_docx(avec_images(cadre("Avant", "IMAGE", "Après"), ("image1.emf", octets), lien=lien)) == "Avant\nAprès"


def test_les_resultats_attendus_vont_a_la_case_de_leur_theme():
    """Ville : ce que le jury note n'était que dans les images du cadre ; le mémoire répondait sans l'avoir lu."""
    fichier = avec_images(cadre("CADRE DE RÉPONSE", "ENTRETIEN", "IMAGE", "ENGAGEMENTS DES ENTREPRISES :", "Organisation, planning :", INVITE, "Arrosage :", INVITE,
                                "DÉCHETS DU CHANTIER", "IMAGE", "ENGAGEMENTS DES ENTREPRISES :", "Tri :", INVITE, "Filières :", INVITE),
                          ("image1.emf", metafichier(*TABLEAU)),
                          ("image2.emf", metafichier(*ENTETE, (0, 40, 300, 80, "2- Déchets du chantier"), (300, 40, 500, 80, "Tri"), (500, 40, 900, 80, "- Bennes"),
                                                     (300, 80, 500, 120, "Suivi"), (500, 80, 900, 120, "- Bordereaux"))))
    (liste,) = listes_du_memoire([{"texte": texte_docx(fichier), "source": {}, "cadre": True}])
    assert [(p["libelle"], [(s["libelle"], s["details"]) for s in p["sous"]]) for p in liste["parties"]] == [
        ("Entretien", [("Organisation, planning", "- Nature des tâches - Chronologie"), ("Arrosage", "- Fréquence des passages - Relevé des consommations")]),
        ("Déchets du chantier", [("Tri", "- Bennes"), ("Filières", "")])]
    assert liste["parties"][1]["details"] == "Suivi : - Bordereaux\n- Tri :\n- Bennes\n- Filières :"
