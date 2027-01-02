"""Ce qu'une tranche optionnelle engage (``services/tranches_optionnelles.py``). Textes inventés, de la forme de vrais contrats."""
import time
from types import SimpleNamespace

import pytest

from services import tranches_optionnelles as to
from services.critical_fields import build_critical_fields
from services.critical_fields_pages import termes_du_fait

AFFERMIR = ("■ Délai d’affermissement :\nA titre indicatif, l’acheteur envisage d’affermir la tranche optionnelle dans un délai de 24 mois \n"
            "maximum à l’issue de la tranche ferme.\n")
SANS_RIEN = ("■ Indemnités liées aux tranches optionnelles :\nLe contrat ne prévoit aucune indemnité pour le titulaire en cas de retard ou de non-affermissement \n"
             "d'une tranche optionnelle.\n")


def _piece(texte, type_="ccap", nom="CCAP.pdf"):
    return SimpleNamespace(id="1", type=type_, file_name=nom, extracted_text=texte, related_lots=None, file_url="", uploaded_at=None)


def _lu(*textes, type_="ccap"):
    valeur, _ = to.du_dossier([_piece(t, type_) for t in textes])
    return valeur and (valeur["quand"], valeur["sans_indemnite"], valeur["plusieurs"])


@pytest.mark.parametrize("texte, lu", [
    (AFFERMIR + SANS_RIEN, ("dans un délai de 24 mois maximum à l’issue de la tranche ferme", True, False)),
    (AFFERMIR, ("dans un délai de 24 mois maximum à l’issue de la tranche ferme", False, False)),
    ("Les tranches optionnelles pourront être affermies dans le délai de 12 mois suivant la notification du marché. Aucune indemnité de dédit ou d'attente ne sera versée.",
     ("dans le délai de 12 mois suivant la notification du marché", True, True)),
    ("L’affermissement de la tranche optionnelle pourra intervenir durant le délai d’exécution des travaux prévu à l’article 4.1 du présent CCAP.",
     ("durant le délai d’exécution des travaux", False, False)),
    ("L’absence d’affermissement des tranches optionnelles ne donne lieu à aucune indemnité.", (None, True, True)),
    # l'indemnité refusée est celle d'un arrêt du chantier, pas celle d'une tranche qui ne se fait pas
    (AFFERMIR + "L’arrêt du chantier au mois d’août n’ouvre droit à aucune indemnité.\n", ("dans un délai de 24 mois maximum à l’issue de la tranche ferme", False, False)),
    # le délai des travaux de la tranche n'est pas celui pour la décider
    ("En cas d’affermissement, les travaux de la tranche optionnelle sont réalisés dans un délai d’exécution de 2 mois.", None),
])
def test_ce_que_dit_le_contrat(texte, lu):
    assert _lu(texte) == lu


@pytest.mark.parametrize("texte", [
    "Une avance est accordée lorsque le montant de la tranche ferme ou de la tranche optionnelle affermie dépasse 50 000 euros HT.",
    "Si le marché fixe une indemnité de dédit en cas de non-exécution d'une tranche optionnelle, cette indemnité est due au titulaire.",
    "Les ordres de service d’affermissement (si tranches optionnelles) sont notifiés par l'acheteur.\nLe marché ne fixe aucune indemnité d'attente ou de dédit.",
    "Lorsque la tranche optionnelle est affermie dans un délai de 12 mois suivant la notification, ses prix restent fermes.",
    "La tranche optionnelle pourra être affermie dans le délai prévu au contrat, par ordre de service.",
    "8.2 Affermissement des tranches optionnelles dans un délai de 12 mois ..................... 16",
    "Le marché ne fixe aucune indemnité d'attente ou de dédit.",
    # elle n'engage que les lots qu'elle nomme
    "Tranche optionnelle 1 Lots 4 et 5 Ravalement de la façade 18 mois\nAucune indemnité de dédit ne sera versée si la tranche optionnelle n'est pas affermie.",
    "L’affermissement de la tranche optionnelle propre à chaque lot intervient dans un délai de 6 mois suivant la notification.",
])
def test_dans_le_doute_rien(texte):
    assert _lu(texte) is None


def test_chaque_fait_se_lit_dans_sa_piece_et_le_contrat_passe_avant_le_reglement():
    valeur, source = to.du_dossier([_piece(AFFERMIR.replace("24", "36"), "rc", "RC.pdf"), _piece(SANS_RIEN, nom="CCAP.pdf"), _piece(AFFERMIR, "acte_engagement_template", "AE.pdf")])
    assert (valeur["quand"], valeur["sans_indemnite"]) == ("dans un délai de 24 mois maximum à l’issue de la tranche ferme", True)
    assert source["document"] == "AE.pdf" and "affermir la tranche optionnelle" in source["excerpt"]


def test_il_arrive_sur_l_ecran_avec_son_passage():
    champ = build_critical_fields({}, [], [_piece(AFFERMIR + SANS_RIEN)])["tranches_optionnelles"]
    assert champ["value"]["sans_indemnite"] and champ["source"]["document"] == "CCAP.pdf"
    assert "affermir" in termes_du_fait("tranches_optionnelles", champ["value"])


def test_un_contrat_demesure_se_lit_vite():
    debut = time.perf_counter()
    for motif in ("affermissement de la tranche optionnelle ", "tranche optionnelle lot ", "aucune indemnité ", "a" * 50 + " tranche optionnelle affermir "):
        to.du_dossier([_piece(motif * (100_000 // len(motif)))])
    assert time.perf_counter() - debut < 4
