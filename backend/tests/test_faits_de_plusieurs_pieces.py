"""Les faits du marché, quand plusieurs pièces en parlent, ou une seule.

L'IA lit chaque pièce à part, et une longue pièce en plusieurs fois. Le premier relevé qui portait un fait cachait tous les suivants, même quand
il n'en disait rien : pour la visite du site, la passe 1 demande « true ou false », et l'acte d'engagement, déposé avant le règlement dans une
archive rangée par noms, répond « false ». Une visite obligatoire s'affichait « Facultative » ; la manquer fait écarter l'offre.
Textes inventés."""
import json
from datetime import datetime, timedelta

import pytest

from models.project import PROJECT_DOC_TYPES, Project, ProjectDocument
from routers import analysis
from schemas.marche import faits_lus
from services.ai import dce_analyzer
from services.ai.dce_analyzer import ENTETE_CCAP, DCEAnalyzer, fusionner_infos_marche
from tests import test_couts_ia_c03_client_simule as client_du_sdk
from tests.test_dossier_modifie import AO, _analyser, ao, ia  # noqa: F401 — l'appel d'offres à deux lots

MUETTE = {"visite_site": {"obligatoire": False, "details": None, "date": None}}
LE_12 = {"visite_site": {"obligatoire": True, "details": "Visite obligatoire le 12/02/2027 à 9h", "date": "2027-02-12"}}
CONSEILLEE = {"visite_site": {"obligatoire": False, "details": "Visite conseillée, sur rendez-vous"}}
NON_TRANSMIS = "Non précisé dans les pages fournies (article 7.3 du CCAP non transmis)"


def _paiement(delai=None, avance=None, acomptes=None) -> dict:
    return {"conditions_paiement": {"delai_jours": delai, "avance_pct": avance, "acomptes": acomptes}}


def _fait(nom, *valeurs) -> list[dict]:
    return [{nom: v} for v in valeurs]


@pytest.mark.parametrize("lus, attendu", [
    # la visite : « false » sans un mot de plus ne dit rien, et une seule pièce suffit à la rendre obligatoire
    ([MUETTE, LE_12], LE_12), ([LE_12, MUETTE], LE_12), ([{"visite_site": {"obligatoire": None}}, LE_12], LE_12), ([CONSEILLEE, LE_12], LE_12),
    ([MUETTE], {}), ([MUETTE, MUETTE], {}), ([MUETTE, CONSEILLEE], CONSEILLEE), ([CONSEILLEE, MUETTE], CONSEILLEE),
    ([{"visite_site": {"obligatoire": True, "details": "Attestation de visite à joindre"}}, LE_12], LE_12),
    ([{"visite_site": {"obligatoire": True, "details": None}}, CONSEILLEE], {"visite_site": {"obligatoire": True, "details": None}}),
    ([{"visite_site": {"obligatoire": None, "details": "Sur rendez-vous"}}, MUETTE], {"visite_site": {"obligatoire": None, "details": "Sur rendez-vous"}}),
    # les conditions de paiement se complètent une à une
    ([_paiement(), _paiement(30, 5, "mensuels")], _paiement(30, 5, "mensuels")), ([_paiement(30), _paiement(45, 5, "mensuels")], _paiement(30, 5, "mensuels")),
    ([_paiement(30, 0), _paiement(None, 5)], _paiement(30, 5)), ([_paiement(), _paiement()], {}), ([_paiement(0, 0)], {}),
    # une phrase qui dit que rien n'est dit
    (_fait("penalites_retard", NON_TRANSMIS, "300 € HT par jour"), {"penalites_retard": "300 € HT par jour"}),
    (_fait("penalites_retard", NON_TRANSMIS), {}), (_fait("assurances_specifiques", ["Non précisé"], ["Décennale"]), {"assurances_specifiques": ["Décennale"]}),
    # un renvoi cède à la mesure, et reste quand elle n'est nulle part
    (_fait("penalites_retard", "Voir article 4.3 du CCAP", "1/3000 par jour"), {"penalites_retard": "1/3000 par jour"}),
    (_fait("duree_marche", "Selon l'acte d'engagement", "8 mois", "10 mois"), {"duree_marche": "8 mois"}),
    (_fait("duree_marche", "Selon l'acte d'engagement", None), {"duree_marche": "Selon l'acte d'engagement"}),
    # le délai de certains lots cède à celui de tous ; un délai commun, ou donné pour d'autres lots, ne cède pas
    (_fait("duree_marche", "lot 2 : livraison le 21 mai ; lot 3 : pose le 4 juin", "préparation de 15 jours ; lot 1 : 3 mois ; lots 2 et 3 : 4 mois"),
     {"duree_marche": "préparation de 15 jours ; lot 1 : 3 mois ; lots 2 et 3 : 4 mois"}),
    (_fait("duree_marche", "lot 2 : 6 semaines", "lot 1 : 3 mois"), {"duree_marche": "lot 2 : 6 semaines"}),
    (_fait("duree_marche", "8 mois ; lot 2 : 6 semaines", "lot 1 : 3 mois ; lot 2 : 6 semaines"), {"duree_marche": "8 mois ; lot 2 : 6 semaines"}),
    (_fait("duree_marche", "8 mois", "lot 1 : 3 mois ; lot 2 : 6 semaines"), {"duree_marche": "8 mois"}),
    (_fait("objet", "Rénovation de l'école", "Lot 2 : façades"), {"objet": "Rénovation de l'école"}),
    # « false » est une réponse, zéro n'en est pas une
    (_fait("variantes_autorisees", False, True), {"variantes_autorisees": False}), (_fait("variantes_autorisees", None, True), {"variantes_autorisees": True}),
    (_fait("retenue_garantie_pct", 0, 5), {"retenue_garantie_pct": 5}), (_fait("validite_offres_jours", 0), {}),
    # les assurances s'ajoutent, sans doublon
    (_fait("assurances_specifiques", ["Décennale", "RC de 5 M€"], ["décennale ", "Dommages aux existants"]),
     {"assurances_specifiques": ["décennale ", "RC de 5 M€", "Dommages aux existants"]}),
    # le nom seul cède à la même assurance, plus précise ou nommée en entier
    (_fait("assurances_specifiques", ["RC professionnelle (corporels 1 500 000 €)", "Responsabilité civile décennale"],
           ["Responsabilité civile professionnelle", "Décennale"]),
     {"assurances_specifiques": ["RC professionnelle (corporels 1 500 000 €)", "Responsabilité civile décennale"]}),
    (_fait("assurances_specifiques", ["Responsabilité civile"], ["Responsabilité civile décennale"]),
     {"assurances_specifiques": ["Responsabilité civile", "Responsabilité civile décennale"]}),
    (_fait("assurances_specifiques", ["Responsabilité décennale lorsqu'elle est applicable"], ["Responsabilité décennale (lorsqu'elle est requise)", "RC"]),
     {"assurances_specifiques": ["Responsabilité décennale lorsqu'elle est applicable", "RC"]}),
    (_fait("assurances_specifiques", ["Décennale, le cas échéant"], ["Décennale"]), {"assurances_specifiques": ["Décennale"]}),
    (_fait("assurances_specifiques", ["RC de 5 M€"], ["Assurances RC et décennale", "Tous risques chantier"]),
     {"assurances_specifiques": ["RC de 5 M€", "Assurances RC et décennale", "Tous risques chantier"]}),
    # une phrase cède à celle qui la contient
    (_fait("assurances_specifiques", ["Dommages corporels sans limite"], ["Couverture de toutes les prestations, dommages corporels sans limite", "Couverture de toutes les prestations"]),
     {"assurances_specifiques": ["Couverture de toutes les prestations, dommages corporels sans limite"]}),
    ([{"objet": "École"}, {}, None], {"objet": "École"}), ([], {}),
])
def test_une_piece_qui_ne_dit_rien_d_un_fait_n_en_cache_aucune_autre(lus, attendu):
    assert fusionner_infos_marche([faits_lus(lu) for lu in lus]) == attendu


@pytest.mark.parametrize("fait, reglement, ccap", [
    ("penalites_retard", "1/1000 par jour", "1/3000 par jour"), ("retenue_garantie_pct", 3, 5), ("caution_remplacante", False, True),
    ("caution_remplacante", True, False), ("conditions_sous_traitance", "Selon la loi de 1975", "Agrément préalable"),
])
def test_le_ccap_l_emporte_sur_ce_que_fixe_le_contrat(fait, reglement, ccap):
    lus = _fait(fait, reglement, None, ccap)
    assert fusionner_infos_marche(lus, du_ccap=[1, 2]) == {fait: ccap}
    assert fusionner_infos_marche(lus) == {fait: reglement}
    assert fusionner_infos_marche([{"duree_marche": "6 mois"}, {"duree_marche": "7 mois"}], du_ccap=[1]) == {"duree_marche": "6 mois"}


@pytest.mark.parametrize("phrase", [
    NON_TRANSMIS, "Non précisé", "non précisée.", "Non mentionné dans le RC", "Non explicitement indiqué", "Information non disponible", "Non applicable",
    "Non spécifié à l'article 4.3 du CCAP", "Pas de pénalité mentionnée", "Aucune visite obligatoire mentionnée", "Aucune information", "Aucune mention de visite",
    "Le document ne précise pas ce point", "Le CCAP ne le mentionne pas", "Sans objet", "Néant", "NC", "N/A", "n.c.", "null", "-", "…", "(non renseigné)",
])
def test_ce_que_l_ia_ecrit_pour_dire_qu_elle_n_a_rien_lu(phrase):
    lu = faits_lus({"penalites_retard": phrase, "visite_site": {"obligatoire": False, "details": phrase}, "conditions_paiement": {"acomptes": phrase}})
    assert lu == {"penalites_retard": None, "visite_site": {"obligatoire": False, "details": None}, "conditions_paiement": {"acomptes": None}}
    assert fusionner_infos_marche([lu]) == {}


@pytest.mark.parametrize("phrase", [
    "1/3000 du montant par jour", "Non plafonnées, 150 € par jour", "Non précisée, 2 mois à titre indicatif", "Voir le CCAP", "À compléter par le candidat",
    "Pas de pénalité sous 1 000 €", "Aucune visite n'est prévue", "Aucune avance", "Visite obligatoire ; la date n'est pas précisée", "Nantes Métropole",
    "Non soumis à révision", "Ne pas dépasser le planning", "Néanmoins, un acompte mensuel", "Nord Habitat", "Informations sur demande",
])
def test_une_phrase_qui_dit_quelque_chose_est_gardee(phrase):
    assert faits_lus({"penalites_retard": phrase}) == {"penalites_retard": phrase}


def test_les_questions_a_l_acheteur_viennent_de_chaque_piece():
    """Huit au plus en tout : celles du règlement ne prennent pas toute la place."""
    def questions(piece, combien):
        return {"points_a_eclaircir": [{"question": f"Pourriez-vous préciser le point {n} du {piece} ?", "pourquoi": "flou"} for n in range(combien)]}
    lues = [p["question"] for p in fusionner_infos_marche([questions("règlement", 8), questions("CCAP", 3), {}])["points_a_eclaircir"]]
    assert (len(lues), sum("CCAP" in q for q in lues)) == (8, 3)


@pytest.mark.parametrize("grilles, retenue", [
    ([[], [("Prix", 60), ("Technique", 40)]], 1), ([[("Prix", 60), ("Technique", 40)], [("Prix", 100)]], 0),
    ([[("Prix", None), ("Technique", None)], [("Prix", 60), ("Technique", 40)]], 1),                       # cités d'abord, pondérés plus loin
    ([[("Prix", None), ("Technique", None)], None], 0), ([[("Prix", 60), ("Technique", None)], [("Prix", None)]], 0), ([[], None], 0), ([], None),
])
def test_les_criteres_retenus_sont_ceux_qui_ont_leur_poids(grilles, retenue):
    lues = [[{"nom": nom, "poids": poids} for nom, poids in grille or []] for grille in grilles]
    assert dce_analyzer._grille(lues) == (lues[retenue] if lues else [])


# ─── Du dépôt aux écrans ──────────────────────────────────────────────────────

def test_le_reglement_est_lu_d_abord_et_l_acte_d_engagement_en_dernier():
    """Une archive rangée par noms dépose « Acte d'engagement.pdf » en premier."""
    types = ["acte_engagement_template", "additif", "ccap", "ccp", "cctp", "pieces_reunies", "rc", "dpgf_template"]
    pieces = [ProjectDocument(id=t, type=t, file_name=f"{t}.pdf", extracted_text=f"Texte {t}", related_lots=["all"], uploaded_at=datetime(2027, 1, 4)) for t in types]
    texte, _ = analysis._build_pass1_text(pieces)
    assert sorted((t for t in types if f"Texte {t}" in texte), key=lambda t: texte.index(f"Texte {t}")) == [
        "rc", "pieces_reunies", "ccap", "ccp", "acte_engagement_template", "additif"]


def test_un_ccap_se_reconnait_a_son_en_tete():
    en_tetes = {t: analysis._entete(ProjectDocument(type=t, file_name="CCAP.pdf")) for t in PROJECT_DOC_TYPES}
    assert {t for t, en_tete in en_tetes.items() if en_tete.startswith(ENTETE_CCAP)} == {"ccap", "ccp"}


class _LecteurParPiece(client_du_sdk.FauxClient):
    """Le client du SDK : rend, pour chaque appel, ce que l'IA relève de la partie du dossier qu'il porte."""

    def __init__(self, releves):
        super().__init__()
        self.releves, self.lues = releves, []

    def _stream(self, **params):
        texte = params["messages"][0]["content"][0]["text"]
        lue = next((partie for partie in self.releves if partie in texte), None)
        with self._garde:
            self.lues.append(lue)
        flux = super()._stream(**params)
        flux.text_stream = iter([json.dumps({"requirements": [], **self.releves.get(lue, {})})])
        return flux


@pytest.fixture
def ia_lit(ao, monkeypatch):  # noqa: F811
    """Ce que l'IA relève de chaque partie d'un acte d'engagement, d'un CCAP lu en deux fois et d'un règlement."""
    lecteur = _LecteurParPiece({
        "Je m'engage": {"infos_marche": {**MUETTE, **_paiement(45), "penalites_retard": None, "duree_marche": "À compléter par le candidat"}, "criteres_jugement": []},
        "Début du CCAP": {"infos_marche": {**MUETTE, **_paiement(30), "penalites_retard": NON_TRANSMIS}, "criteres_jugement": []},
        "Fin du CCAP": {"infos_marche": {**MUETTE, **_paiement(None, 5), "penalites_retard": "300 € HT par jour"}, "criteres_jugement": []},
        "RÈGLEMENT": {"infos_marche": {**LE_12, **_paiement(), "duree_marche": "8 mois", "penalites_retard": "1/1000 par jour"},
                      "criteres_jugement": [{"nom": "Prix", "poids": 60}, {"nom": "Technique", "poids": 40}]},
    })
    monkeypatch.setattr(dce_analyzer.anthropic, "Anthropic", lambda **_kw: lecteur)
    monkeypatch.setattr(analysis, "DCEAnalyzer", DCEAnalyzer)
    return lecteur


def test_un_reglement_seul_qui_ne_parle_d_aucune_visite(client, ao, ia_lit):  # noqa: F811
    ia_lit.releves["RÈGLEMENT"] = {"infos_marche": {**MUETTE, "duree_marche": "8 mois"}, "criteres_jugement": []}
    _analyser(client, "lot1")
    assert client.get(f"/api/projects/{AO}/critical-fields").json()["fields"]["visite_site"]["value"] == {"statut": "non_mentionnee", "date": None}


def test_l_ecran_dit_la_visite_obligatoire_et_les_penalites(client, ao, ia_lit):  # noqa: F811
    """Les pièces sont déposées dans l'ordre de leurs noms : l'acte d'engagement d'abord, le règlement en dernier."""
    depot = ao.query(ProjectDocument).filter_by(project_id=AO, type="rc").one().uploaded_at
    ccap = "Début du CCAP.\n" + "Clause inventée pour le test, sans rien de plus.\n" * 900 + "Fin du CCAP."
    ao.add_all(ProjectDocument(project_id=AO, type=type_, file_name=nom, file_url=f"/uploads/{nom}", related_lots=["all"], extracted_text=texte,
                               uploaded_at=depot - timedelta(minutes=minutes))
               for nom, type_, texte, minutes in (("AE.pdf", "acte_engagement_template", "Je m'engage", 2), ("CCAP.pdf", "ccap", ccap, 1)))
    ao.commit()

    _analyser(client, "lot1")
    assert ia_lit.lues[0] == "RÈGLEMENT" and sorted(filter(None, ia_lit.lues)) == ["Début du CCAP", "Fin du CCAP", "Je m'engage", "RÈGLEMENT"]
    champs = client.get(f"/api/projects/{AO}/critical-fields").json()["fields"]
    assert champs["visite_site"]["value"] == {"statut": "obligatoire", "date": "2027-02-12"}
    assert (champs["penalites"]["value"]["retard"], champs["delai_execution"]["value"]) == ("300 € HT par jour", "8 mois")
    assert [c["poids"] for c in champs["criteres"]["value"]] == [60, 40]
    tresorerie = {ligne["id"]: ligne["valeur"] for ligne in client.get(f"/api/projects/{AO}/tresorerie").json()["lignes"]}
    assert tresorerie["avance"].startswith("5 %") and tresorerie["delai_paiement"] == "30 jours" and tresorerie["penalites"].startswith("300 € HT")
    ao.expire_all()
    assert "Non précisé" not in json.dumps(ao.get(Project, AO).infos_marche, ensure_ascii=False)
