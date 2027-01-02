"""Un tableau de prix rempli dans Word (bordereau d'un accord-cadre, décomposition) : ses lignes sans prix sont dites, comme dans un tableur.

Le bordereau de tous les lots, ses tableaux sans en-tête et son tableau de rabais viennent de la forme d'un vrai bordereau publié ; ses
textes et ses prix sont inventés."""

import pytest

from services import extraction_processus, formulaires_remplis, tableaux_word
from services.dpgf_checker import check_dpgf
from services.lecture_doc import rangees_doc
from services.pdfium_processus import TravailPdfiumEchoue
from tests import docx_fabrique, odt_fabrique
from tests.word97_fabrique import word97

ENTETE = ("DESIGNATION", "Unité de mesure", "Montant HT", "Montant TTC")
VIDE = ("", "")


def _bordereau(lot2=("12,00 €", "14,40 €")):
    """[titre, ou (rangées)] : deux lots, le second rempli sauf un prix hors taxes."""
    return [
        "Annexe 1 – Bordereau de prix",
        "Lot n° 1 – Plomberie", (ENTETE, ("FOURNITURE", "", *VIDE), ("Robinet d’arrêt", "U", *VIDE), ("Tube cuivre", "ml", *VIDE)),
        "AUTRES COÛTS", (("- Ouvrier spécialisé", "H", *VIDE), ("- Aide", "H", *VIDE)),
        "Lot n°2 – Maçonnerie", (ENTETE, ("FOURNITURE ET POSE", "", *VIDE), ("Parpaing creux de 10", "M²", *lot2), ("Carreau de plâtre", "M²", "", lot2[1])),
        "AUTRES COÛTS", (("Pendant les heures de bureau", "", *VIDE), ("- Ouvrier spécialisé", "H", *lot2), ("- Aide", "H", *lot2)),
        "HORS BORDEREAU", (("Références des catalogues", "Rabais proposé"), ("", "%"), ("Fournisseur", "Remise")),
        "Date :        Signature et cachet de l’entreprise :"]


def _en_docx(blocs):
    return docx_fabrique.docx("".join(docx_fabrique.paragraphe(b) if isinstance(b, str) else docx_fabrique.tableau(*b) for b in blocs))


def _en_odt(blocs):
    return odt_fabrique.odt("".join(odt_fabrique.paragraphe(b) if isinstance(b, str) else odt_fabrique.tableau(*b) for b in blocs))


def _en_doc(blocs):
    return word97("".join(f"{b}\r" if isinstance(b, str) else "".join("".join(f"{c}\x07" for c in r) + "\x1d" for r in b) for b in blocs))


ECRIRE = {".docx": _en_docx, ".odt": _en_odt, ".doc": _en_doc}


@pytest.fixture
def controle(tmp_path):
    def verifier(blocs, extension=".docx"):
        chemin = tmp_path / f"bordereau{extension}"
        chemin.write_bytes(blocs if isinstance(blocs, bytes) else ECRIRE[extension](blocs))
        return check_dpgf(chemin)
    return verifier


@pytest.mark.parametrize("extension", ECRIRE)
def test_la_ligne_sans_prix_d_un_bordereau_word_est_dite(controle, extension):
    rapport = controle(_bordereau(), extension)
    assert rapport["warnings"] == ["1 ligne sans prix : « Carreau de plâtre »"]
    assert (rapport["nb_lignes"], rapport["nb_lignes_remplies"], rapport["nb_lignes_vides"]) == (4, 3, 1)
    assert rapport["notes"] == ["Partie sans aucun prix, non comptée : « Lot n° 1 – Plomberie »"]
    assert rapport["total_ht"] is None                          # des prix au m² et à l'heure ne s'additionnent pas


@pytest.mark.parametrize("extension", ECRIRE)
def test_la_trame_de_l_acheteur_deposee_par_erreur_se_reconnait(controle, extension):
    rapport = controle(_bordereau(VIDE), extension)
    assert not rapport["valid"] and rapport["warnings"][0].startswith("Aucun prix dans ce tableau")


def test_une_decomposition_word_dont_le_total_est_faux(controle):
    lignes = (("N°", "Désignation", "U", "Qté", "P.U. HT", "Montant HT"), ("1", "Dépose de cloisons", "m²", "10", "20,00", "200,00"),
              ("2", "Cloison neuve", "m²", "10", "50,00", "500,00"), ("", "TOTAL HT", "", "", "", "900,00"))
    assert controle([lignes])["warnings"] == ["Le total affiché (900,00\u00a0€) n'est pas la somme de ses lignes (700,00\u00a0€)"]
    juste = controle([(*lignes[:3], ("", "TOTAL HT", "", "", "", "700,00 €"))])
    assert (juste["valid"], juste["total_ht"], juste["nb_lignes"]) == (True, 700, 2)


def test_les_lignes_sans_prix_se_nomment_huit_au_plus(controle):
    """Un tableau Word n'a pas de numéros de ligne : « lignes 4 à 15 » n'y mènerait nulle part."""
    remarque, = controle([(ENTETE, ("Fouille", "m³", "12,00", "14,40"), *((f"Ouvrage {n}", "U", *VIDE) for n in range(1, 11)))])["warnings"]
    assert remarque.startswith("10 lignes sans prix : « Ouvrage 1 », « Ouvrage 2 »") and remarque.endswith("« Ouvrage 8 » et 2 autres")


def test_deux_lots_remplis_sont_nommes_et_le_titre_repete_ne_les_separe_pas(controle):
    lot = (ENTETE, ("Fouille", "m³", "12,00", "14,40"), ("Remblai", "m³", *VIDE))
    rapport = controle(["LOT 1 : VOIRIE", lot, "LOT 2 : RÉSEAUX", lot, "Lot 01 – Voirie (suite)", lot])
    assert rapport["warnings"] == ["« LOT 1 : VOIRIE » : 2 lignes sans prix : « Remblai », « Remblai »", "« LOT 2 : RÉSEAUX » : 1 ligne sans prix : « Remblai »"]


def test_un_titre_de_lot_encadre_et_des_cellules_fusionnees(controle):
    fusion = '<w:tcPr><w:gridSpan w:val="3"/></w:tcPr>'
    prix = docx_fabrique.tableau(ENTETE, ("Fouille", "m³", *VIDE), ("Remblai", "m³", "8,00", "9,60")).replace(
        "</w:tbl>", f"<w:tr><w:tc>{fusion}{docx_fabrique.paragraphe('Évacuation, unité : m³')}</w:tc><w:tc>{docx_fabrique.paragraphe('9,60')}</w:tc></w:tr></w:tbl>")
    rapport = controle(docx_fabrique.docx(docx_fabrique.tableau(("LOT 3",)) + prix + docx_fabrique.tableau(("LOT 4",)) + docx_fabrique.tableau(ENTETE, ("Autre", "U", *VIDE))))
    assert rapport["warnings"] == ["1 ligne sans prix : « Fouille »"]           # le prix toutes taxes de la dernière n'est lu ni comme un montant HT, ni comme une unité
    assert rapport["notes"] == ["Partie sans aucun prix, non comptée : « LOT 4 »"]


def test_un_tableau_de_prix_dans_un_cadre_de_mise_en_page(controle):
    dedans = docx_fabrique.tableau(ENTETE, ("Fouille", "m³", *VIDE), ("Remblai", "m³", "8,00", "9,60"))
    assert controle(docx_fabrique.docx(docx_fabrique.tableau((docx_fabrique.paragraphe("Entreprise") + dedans, "Cachet"))))["nb_lignes"] == 2


def test_un_word_sans_tableau_de_prix_n_est_pas_dit_verifie(controle):
    rapport = controle(["Lettre d’accompagnement", (("Fait à", "Le"), ("Angers", "3 mai"))])
    assert (rapport["valid"], rapport["nb_lignes"]) == (True, 0) and rapport["notes"][0].endswith("la forme n'est pas vérifiée")
    abime = controle(b"PK\x03\x04 rien")
    assert not abime["valid"] and "enregistrez-le au format .docx" in abime["warnings"][0]


def test_un_ancien_word_abime_ne_donne_pas_de_rangee(controle):
    """Sans ses mises en forme, une cellule vide y ressemble à une fin de rangée : un prix se lirait dans la mauvaise colonne."""
    lignes = "".join("".join(f"{c}\x07" for c in r) + "\x07" for r in (ENTETE, ("Fouille", "m³", *VIDE), ("Remblai", "m³", "8,00", "9,60")))
    abime = word97(f"Bordereau\r{lignes}Fin\r")
    assert controle(abime, ".doc")["nb_lignes"] == 0 and not any(isinstance(ligne, list) for ligne in rangees_doc(abime))


def test_une_lecture_bornee(tmp_path, monkeypatch):
    monkeypatch.setattr(tableaux_word, "_RANGEES", 3)
    chemin = tmp_path / "geant.docx"
    chemin.write_bytes(_en_docx([(ENTETE, *(("Fouille", "m³", *VIDE) for _ in range(9))), (ENTETE,)]))
    assert [len(b) for b in tableaux_word.blocs(str(chemin))] == [3, 0]
    large = docx_fabrique.tableau(("a",)).replace("<w:tc>", '<w:tc><w:tcPr><w:gridSpan w:val="99999"/></w:tcPr>')
    chemin.write_bytes(docx_fabrique.docx(large + docx_fabrique.paragraphe("b" * 9000)))
    (rangee,), texte = tableaux_word.blocs(str(chemin))
    assert (len(rangee), len(texte)) == (64, 500)


# ─── Au dépôt ─────────────────────────────────────────────────────────────────────

def _depose(tmp_path, blocs, type_="bpu_template"):
    chemin = tmp_path / "bpu.docx"
    chemin.write_bytes(_en_docx(blocs))
    return formulaires_remplis.controler(chemin, type_, raison_sociale="Maçonnerie Exemple", siret=None)


def test_un_bordereau_rempli_sans_le_nom_de_l_entreprise_n_est_pas_a_relire_pour_autant(tmp_path):
    """Un bordereau n'a souvent aucune case où se nommer : les prix écrits disent assez que c'est la version de l'entreprise."""
    complet = _depose(tmp_path, [(ENTETE, ("Fouille", "m³", "12,00", "14,40"))])
    assert "motif" not in complet and complet["tableau"]["valid"]
    assert _depose(tmp_path, _bordereau())["motif"] == "1 ligne sans prix : « Carreau de plâtre »"
    assert "raison sociale" in _depose(tmp_path, ["Une lettre sans tableau, assez longue pour être lue comme un texte rempli."])["motif"]
    assert "raison sociale" in _depose(tmp_path, [(ENTETE, ("Fouille", "m³", "12,00", "14,40"))], "acte_engagement_template")["motif"]


def test_un_bordereau_qui_decrit_ses_prix_sans_tableau(tmp_path):
    """Plérin : vingt pages de texte, une par prix. C'est le modèle de l'acheteur, complété ; il ne demande le nom de personne."""
    modele = [f"Prix {n}. Ce prix rémunère au mètre cube la fourniture et la pose de l'ouvrage numéro {n}." for n in range(1, 9)]
    trame = "\n".join([*modele, "Le responsable qualité sera rattaché à la direction de la qualité"])
    remplis = [*modele, "Le responsable qualité sera rattaché à la direction de la qualité", "Le mètre cube : 120,00 € HT"]

    def motif(blocs, trame):
        chemin = tmp_path / "bpu.docx"
        chemin.write_bytes(_en_docx(blocs))
        rendu = formulaires_remplis.controler(chemin, "bpu_template", raison_sociale="Maçonnerie Exemple", siret=None, trame=trame)
        assert rendu["tableau"]["notes"][0].endswith("la forme n'est pas vérifiée")
        return rendu.get("motif")

    assert motif(remplis, trame) is None
    assert "encore le modèle de l’acheteur" in motif(remplis[:-1], trame)
    assert "raison sociale" in motif(["Une lettre qui n'a rien à voir avec le bordereau, signée par la direction de la société."], trame)
    assert "raison sociale" in motif(remplis, "")


def test_une_lecture_interrompue_se_dit_et_ne_se_refait_pas_dans_l_api(controle, monkeypatch):
    def echoue(_chemin):
        raise TravailPdfiumEchoue("delai", "trop long")
    monkeypatch.setattr(extraction_processus, "tableaux_du_fichier", echoue)
    monkeypatch.setattr(tableaux_word, "blocs", lambda _chemin: pytest.fail("relu dans l'API"))
    assert not controle(_bordereau())["valid"]


def test_le_processus_de_lecture_rend_les_memes_tableaux(tmp_path, monkeypatch):
    chemin = tmp_path / "bpu.docx"
    chemin.write_bytes(_en_docx(_bordereau()))
    monkeypatch.setenv("SYNORIX_EXTRACTION_PROCESSUS", "1")
    assert extraction_processus.tableaux_du_fichier(chemin) == tableaux_word.blocs(str(chemin))
