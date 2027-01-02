"""Ce que le règlement dit de la négociation (``services/negociation.py``). Textes inventés, de la forme de vrais règlements."""
from types import SimpleNamespace

import pytest

from services import negociation as ng
from services.critical_fields import build_critical_fields
from services.critical_fields_pages import termes_du_fait

_SANS = " Toutefois, le pouvoir adjudicateur se réserve la possibilité d'attribuer le marché sur la base des offres initiales, sans négociation."


def _piece(texte, type_="rc"):
    return SimpleNamespace(id="1", type=type_, file_name="RC.pdf", extracted_text=texte, related_lots=None, file_url="", uploaded_at=None)


def _lu(texte, type_="rc"):
    valeur, _ = ng.du_dossier([_piece(texte, type_)])
    return valeur and (valeur["regime"], valeur["avec"], valeur["sans_elle"])


@pytest.mark.parametrize("texte, lu", [
    ("Après examen des offres, le pouvoir adjudicateur engagera des négociations avec les 3 candidats sélectionnés." + _SANS, ("prevue", "les 3 candidats sélectionnés", True)),
    ("Le pouvoir adjudicateur engagera des négociations avec un ou plusieurs candidats ayant présenté les meilleures offres Toutefois, il se réserve la "
     "possibilité d'attribuer le marché sur la base des offres initiales, sans négociation.", ("prevue", "un ou plusieurs candidats", True)),
    ("La phase de négociation ne sera engagée qu’avec les 3 meilleurs soumissionnaires à l’issue du classement.", ("prevue", "les 3 meilleurs soumissionnaires", False)),
    ("Les négociations seront engagées avec, au minimum, 3 candidats les mieux classés.", ("prevue", "au minimum 3 candidats les mieux classés", False)),
    ("L'acheteur se réserve la possibilité de négocier.", ("reservee", None, False)),
    ("Le pouvoir adjudicateur se réserve le droit de procéder à une négociation, par écrit ou sous forme d'audition, avec au maximum les candidats arrivant "
     "en position 1, 2 et 3 du classement des offres au regard des critères de jugement des offres.",
     ("reservee", "au maximum les candidats arrivant en position 1, 2 et 3 du classement des offres", False)),
    ("L'acheteur pourra négocier avec les 2 premiers candidats, 3 jours après l'ouverture.", ("reservee", "les 2 premiers candidats", False)),
    ("6 NÉGOCIATION\nUne phase de négociation des offres est prévue. Toutefois, l’acheteur se réserve la possibilité d’attribuer le marché public sur "
     "la base des offres initiales sans négociation.", ("prevue", None, True)),
    ("Le pouvoir adjudicateur prévoit une négociation des offres.", ("prevue", None, False)),
    ("Les candidats les mieux classés seront invités, par écrit, à engager les négociations.", ("prevue", None, False)),
    ("Aucune phase de négociation des offres n'est prévue.", ("exclue", None, False)),
    ("La Ville pourra négocier les offres.\nElle engagera des négociations avec les 3 candidats les mieux classés.", ("prevue", "les 3 candidats les mieux classés", False)),
    ("La Ville pourra négocier avec Les candidats ayant remis une offre.", ("reservee", "les candidats", False)),
    ("Le pouvoir adjudicateur se laisse la possibilité d'engager des négociations avec tous les candidats.", ("reservee", "tous les candidats", False)),
    ("La Régie se réserve la faculté d’engager une négociation ou d’attribuer chaque marché sur la base des offres initiales, sans négociation.", ("reservee", None, True)),
    ("La négociation ne sera qu’éventuelle.", ("reservee", None, False)),
    ("Il n'y aura pas de négociation.", ("exclue", None, False)), ("Aucune négociation ne sera engagée.", ("exclue", None, False)),
    ("Les offres ne pourront faire l'objet d'aucune négociation.", ("exclue", None, False)),
    ("PSE Sans\nNégociation Sans\nVisite sur site Obligatoire", ("exclue", None, False)),
    # comment elle se passe ne dit pas qu'elle aura lieu, et ce qui vient après elle ne dit pas qu'elle n'a pas lieu
    ("6.2 Négociation\nLa commune se réserve la possibilité d'ouvrir une phase de négociation avec les trois meilleures offres. Elle pourra attribuer le marché "
     "sur la base des offres initiales sans négociation.\nLa négociation sera menée dans le respect du principe d'égalité de traitement.", ("reservee", "les trois meilleures offres", True)),
    ("L'acheteur se réserve la possibilité de négocier.\nLes offres remises à l'issue peuvent faire l'objet d'une régularisation.\nLes offres finales ne feront pas "
     "l'objet d'une négociation.", ("reservee", None, False)),
    ("La présente procédure permet la tenue d'une négociation.\nL'acheteur se réserve la possibilité d'engager une négociation avec les trois (3) offres ayant "
     "obtenu les meilleures notes.", ("reservee", "les trois offres", False)),
])
def test_ce_que_le_reglement_dit_de_la_negociation(texte, lu):
    assert _lu(texte) == lu


@pytest.mark.parametrize("texte", [
    "Négociation NON\nVariantes NON\nARTICLE 9\nLe pouvoir adjudicateur se réserve la possibilité de négocier.",                        # un non et un oui
    "Une offre irrégulière pourra être régularisée pendant la négociation.", "En cas d’échec des négociations directes, le juge pourra être saisi.",
    "L'acheteur se réserve le droit de passer des marchés négociés de prestations similaires.", "Le montant négocié du devis pourra être revu après négociation.",
    "Le marché est attribué au mieux classé, sans négociation.", "Aucune négociation n'est évoquée ailleurs. L'acheteur pourra négocier.", "", "Rien.",
    "Si une phase de négociation est prévue, les candidats en seront informés.",
    "Dans le cas où l'acheteur prévoit une négociation, un courrier précisera le calendrier.",
])
def test_dans_le_doute_rien(texte):
    assert _lu(texte) is None


def test_seul_le_reglement_le_dit():
    assert _lu("L'acheteur se réserve la possibilité de négocier.", "ccap") is None


def test_le_fait_arrive_a_l_ecran_avec_son_passage():
    champ = build_critical_fields({}, [], [_piece("7.3 - Suite\nL'acheteur pourra négocier avec les deux premiers candidats.")])["negociation"]
    assert champ["value"] == {"regime": "reservee", "avec": "les deux premiers candidats", "sans_elle": False}
    assert champ["source"] == {"document": "RC.pdf", "page": None, "excerpt": "L'acheteur pourra négocier avec les deux premiers candidats."}
    assert "negocier" in termes_du_fait("negociation", champ["value"])


def test_une_tournure_trop_longue_ne_dit_pas_avec_qui():
    assert _lu("L'acheteur pourra négocier avec les candidats " + "dont la proposition retenue par la commission " * 3 + ".") == ("reservee", "les candidats", False)
    assert _lu("L'acheteur pourra négocier avec les candidats " + "classés en tête au terme du premier examen des plis reçus " * 3 + ".") == ("reservee", None, False)
    assert _lu("L'acheteur pourra négocier avec le maître d'œuvre à ses côtés.") == ("reservee", None, False)
