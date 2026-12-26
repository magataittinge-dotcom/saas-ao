"""« DCE.zip » : la plateforme de l'État nomme ainsi toutes ses archives, et « Mes AO » ne montrait que des « DCE »."""
import pytest

from models.audit_log import AuditLog
from models.project import Project
from routers import analysis
from services.nom_ao import NOM_MAX, d_apres_l_objet, ne_dit_rien, nom_apres_lecture

OBJET = "Accords-cadres à bons de commande mono-attributaires pour les travaux d'entretien des bâtiments de la Ville (9 lots), MAPA n° 12/2027"
NOM = "Travaux d'entretien des bâtiments de la Ville"


@pytest.mark.parametrize("nom, vide", [
    ("DCE", True), ("dce", True), ("2026057PAT DCE V2", True), ("Dossier de consultation des entreprises (1)", True), ("12 34 2027 RC", True),
    ("Règlement de la consultation", True), ("CCTP lot 03", True), ("Nouvel appel d’offres", True),
    # il dit de quel marché il s'agit, ou le client a pu le choisir
    ("DCE école Prévert", False), ("RC gymnase", False), ("DCE Charleville 42 logements", False), ("24-056", False), ("Marché 12", False), ("", False), (None, False)])
def test_un_nom_qui_ne_dit_rien(nom, vide):
    assert ne_dit_rien(nom) is vide


@pytest.mark.parametrize("objet, nom", [
    (OBJET, NOM),
    ("Marché public de travaux relatif à la construction d'une école", "Construction d'une école"),
    ("Marché à procédure adaptée portant sur la réhabilitation du gymnase", "Réhabilitation du gymnase"),
    ("Réfection de la toiture - Marché n°2027-14", "Réfection de la toiture"),
    # tout ce qui suit dit quelque chose : rien ne s'enlève
    ("Marché d'entretien des espaces verts pour la commune de Vire", "Marché d'entretien des espaces verts pour la commune de Vire"),
    ("Voirie du lotissement Les Chênes - Commune de Vire", "Voirie du lotissement Les Chênes - Commune de Vire"),
    ("Accord-cadre à bons de commande pour 2027", "Accord-cadre à bons de commande pour 2027"), ("MAPA n° 12", "MAPA n° 12"), ("", None), (None, None)])
def test_le_nom_vient_de_l_objet(objet, nom):
    assert d_apres_l_objet(objet) == nom


def test_un_objet_tres_long_tient_dans_la_liste():
    nom = d_apres_l_objet("Réhabilitation énergétique et mise en accessibilité " * 20)
    assert len(nom) <= NOM_MAX and nom.endswith("…")


def test_une_seule_fois():
    """Après la première analyse, « DCE » est le choix du client."""
    assert nom_apres_lecture("DCE", None, {"objet": OBJET}) == nom_apres_lecture("DCE", {"source_avis": {}}, {"objet": OBJET}) == NOM
    assert nom_apres_lecture("DCE", {"objet": "Autre"}, {"objet": OBJET}) is None
    assert nom_apres_lecture("École Prévert", None, {"objet": OBJET}) is None
    assert nom_apres_lecture("DCE", None, {}) is None


def test_l_analyse_nomme_l_ao(db_session, test_org):
    for ident, nom in (("p-dce", "DCE"), ("p-dit", "École Prévert")):
        db_session.add(Project(id=ident, organization_id=test_org.id, name=nom))
        db_session.commit()
        analysis._ranger_commun(db_session, ident, test_org.id, [{"exigence": "Fournir le DC1"}], [], {"objet": OBJET}, None)
    db_session.expire_all()
    assert db_session.get(Project, "p-dce").name == NOM and db_session.get(Project, "p-dit").name == "École Prévert"
    traces = db_session.query(AuditLog).filter_by(action="project.name").all()
    assert [(t.target_id, t.organization_id) for t in traces] == [("p-dce", test_org.id)]
