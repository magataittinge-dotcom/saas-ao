"""Le total du tableau de prix est-il écrit dans l'acte d'engagement déposé (`services/montant_offre.py`) ? Montants inventés."""
import io

import docx
import openpyxl
import pytest

from models.checklist_item import ChecklistItem
from models.project import Project, ProjectDocument
from services import extraction_processus
from services import montant_offre as mo

PID = "p-montant"
ACTE = "Montant hors taxes arrêté en chiffres à : ………\nMontant TTC arrêté en chiffres à : ………\nAvance si le marché dépasse 50 000 € HT."


@pytest.mark.parametrize("ecrit, total", [
    ("Montant HT : 124 500,00 €", 124500), ("Montant HT : 124\u00a0500 €", 124500), ("Montant HT : 124\u202f500,5 €", 124500.5),
    ("Montant HT : 124.500,00 €", 124500), ("Montant HT : 124500.00 €", 124500), ("Montant HT : 124500", 124500),
    ("Montant HT ……124 500,00……… Euros", 124500), ("Lot 2  124 500,00 24 900,00 149 400,00", 124500), ("1 234 567,89", 1234567.89),
    ("Solution de base : 100 000,00 €\nPSE 1 : 4 500,00 €\nPSE 2 : 20 000,00 €", 124500)])
def test_un_montant_se_reconnait_comme_il_s_ecrit(ecrit, total):
    assert mo._ecrit(total, mo.lire(ecrit)["nombres"])


@pytest.mark.parametrize("ecrit", ["Montant HT : 124 499,00 €", "Montant HT : 1 124 50 €", "SIRET : 123 456 782 00012", "Montant HT : 24 500,00 €", "Montant HT : 1 124 500,00 €",
                                   "Montant HT : 0,124500"])
def test_un_autre_nombre_n_est_pas_ce_montant(ecrit):
    assert not mo._ecrit(124500, mo.lire(ecrit)["nombres"])


def test_les_nombres_imprimes_par_l_acheteur_ne_comptent_pas():
    assert mo.lire(ACTE, ACTE) == {"nombres": [], "demande": True, "lettres": []}
    assert mo.lire(ACTE.replace("………", "124 500,00 €", 1), ACTE)["nombres"] == [124500.0]
    assert mo.lire("Accord-cadre à bons de commande") == {"nombres": [], "demande": False, "lettres": []}
    assert mo.lire(" \n ") is None                                             # un scan : rien n'est lu, rien n'est dit


def test_un_acte_qui_renvoie_a_l_annexe_financiere_n_a_pas_de_place_pour_un_montant():
    """Le tableau du groupement y dit « Montant HT de la prestation » : ce n'est pas une demande, le prix est dans l'annexe."""
    groupement = "\nNature de la prestation\nMontant HT de la prestation\n"
    for renvoi in ("aux prix indiqués dans l’annexe financière jointe au présent document.", "aux prix indiqués détaillés dans l’annexe financière",
                   "Aux prix du bordereau des prix unitaires,"):
        assert mo.lire(renvoi + groupement)["demande"] is False
        assert mo.lire("aux prix indiqués ci-dessous ;" + groupement + renvoi)["demande"] is True          # le modèle du ministère : l'un ou l'autre
    assert mo.lire("ou aux prix indiqués ci-dessous ou dans l’annexe financière" + groupement)["demande"] is True
    assert mo.lire(groupement)["demande"] is True


@pytest.mark.parametrize("phrase", [
    "Les prix indiqués dans l’acte d’engagement devront correspondre aux prix indiqués dans la D.P.G.F.",
    "Ces montants sont identiques aux prix portés au bordereau.",
    "La révision se fait par application aux prix du marché d’un coefficient Cn."])
def test_un_acte_qui_veut_les_memes_prix_que_le_tableau_les_demande_bien(phrase):
    """L'acheteur donne les cases du montant, puis dit que les deux pièces doivent s'accorder : ce n'est pas un renvoi à une annexe."""
    cases = "LOT 5\tMontant H.T.\tMontant T.V.A.\nMontant tranche ferme\t………\t………\n"
    assert mo.lire(cases + phrase)["demande"] is True


def test_un_texte_hostile_se_lit_en_temps_lineaire():
    import time
    debut = time.perf_counter()
    mo.lire("1 111" * 60_000 + "montant " * 60_000)
    mo._ecrit(10 ** 7, [100.0 + i for i in range(mo._NOMBRES_MAX)])
    assert time.perf_counter() - debut < 2


# ── Du dépôt à l'écran ────────────────────────────────────────────────────────

@pytest.fixture
def ao(client, db_session, test_org, tmp_path, monkeypatch):
    """Un acte d'engagement et un tableau de prix à rendre ; rend de quoi les déposer et relire la ligne de l'acte."""
    import routers.candidature as candidature
    monkeypatch.setattr(candidature, "UPLOADS_ROOT", tmp_path)
    monkeypatch.setattr(extraction_processus, "actif", lambda: False)
    db_session.add(Project(id=PID, organization_id=test_org.id, name="Halle"))
    db_session.flush()
    db_session.add(ProjectDocument(id="trame", project_id=PID, type=mo.ACTE, file_url="/uploads/ae.docx", file_name="AE.docx", extracted_text=ACTE))
    for cle, type_, groupe, lot in (("ae", mo.ACTE, "completer", None), ("prix", "dpgf_template", "workflow", None), ("dqe", "dqe_template", "workflow", None),
                                    ("prix-2", "dpgf_template", "workflow", "2")):
        db_session.add(ChecklistItem(id=cle, project_id=PID, document_type_required=type_, source_kind="dce_template", status="manquant",
                                     document_group=groupe, lot=lot, template_project_doc_id="trame" if cle == "ae" else None))
    db_session.commit()

    def deposer(cle: str, contenu: bytes, nom: str):
        r = client.post(f"/api/projects/{PID}/checklist/{cle}/upload-completed", files={"file": (nom, contenu)})
        assert r.status_code == 200, r.text

    def ligne(chemin: str = "checklist") -> dict:
        reponse = client.get(f"/api/projects/{PID}/{chemin}").json()
        return next(l for l in (reponse if chemin == "checklist" else reponse["checklist_items"]) if l["id"] == "ae")

    return deposer, ligne


def _acte(montant: str) -> bytes:
    doc = docx.Document()
    for texte in ("Candidat : Synorix Test BTP", *ACTE.replace("………", montant, 1).split("\n")):
        doc.add_paragraph(texte)
    sortie = io.BytesIO()
    doc.save(sortie)
    return sortie.getvalue()


def _tableau(total: int) -> bytes:
    classeur = openpyxl.Workbook()
    for rangee in (["N°", "Désignation des ouvrages", "Unité", "Quantité", "Prix unitaire HT", "Montant HT"],
                   ["1.1", "Terrassement", "m3", 10, total / 20, total / 2], ["1.2", "Béton armé", "m3", 10, total / 20, total / 2],
                   [None, "TOTAL HT", None, None, None, total]):
        classeur.active.append(rangee)
    sortie = io.BytesIO()
    classeur.save(sortie)
    return sortie.getvalue()


@pytest.mark.parametrize("montant, ecrit", [("124 500,00 €", True), ("142 500,00 €", False), ("………", False)])
def test_la_ligne_de_l_acte_dit_si_le_total_y_est(ao, montant, ecrit):
    deposer, ligne = ao
    deposer("ae", _acte(montant), "AE signé.docx")
    assert ligne().get("montant_offre") is None                              # pas encore de tableau
    deposer("prix", _tableau(124500), "DPGF.xlsx")
    attendu = {"total_ht": 124500.0, "tableaux": ["DPGF.xlsx"], "ecrit": ecrit}
    assert ligne()["montant_offre"] == ligne("export/detail")["montant_offre"] == attendu
    assert ligne()["status"] == "present" and "montants" not in ligne()       # jamais bloquant, et les nombres lus ne sortent pas


def test_un_montant_en_lettres_qui_ne_dit_pas_les_chiffres(ao):
    """Sans attendre le tableau de prix ; écrit en lettres seulement, le total du tableau y est quand même."""
    deposer, ligne = ao
    deposer("ae", _acte("124 500,00 € (cent quarante-deux mille cinq cents euros)"), "AE.docx")
    assert ligne()["montants_en_lettres"] == ligne("export/detail")["montants_en_lettres"] == [142500.0] and ligne()["status"] == "present"
    deposer("ae", _acte("124 500,00 € (cent vingt-quatre mille cinq cents euros)"), "AE.docx")
    assert ligne()["montants_en_lettres"] == []
    deposer("ae", _acte("cent vingt-quatre mille cinq cents euros"), "AE.docx")
    deposer("prix", _tableau(124500), "DPGF.xlsx")
    assert ligne()["montants_en_lettres"] == [124500.0] and ligne()["montant_offre"]["ecrit"] is True


def test_un_acte_qui_ne_demande_aucun_montant_n_en_reclame_pas(ao, db_session):
    """Un accord-cadre au bordereau : ses prix sont ailleurs. Une pièce écartée n'est pas comparée non plus."""
    deposer, ligne = ao
    deposer("ae", _acte("142 500,00 €"), "AE.docx")
    deposer("prix", _tableau(124500), "DPGF.xlsx")
    assert ligne()["montant_offre"]["ecrit"] is False
    db_session.query(ChecklistItem).filter_by(id="ae").update({"status": "non_applicable"})
    db_session.commit()
    assert ligne().get("montant_offre") is None
    doc = docx.Document()
    doc.add_paragraph("Accord-cadre à bons de commande, signé par Synorix Test BTP")
    sortie = io.BytesIO()
    doc.save(sortie)
    deposer("ae", sortie.getvalue(), "AE.docx")
    assert ligne().get("montant_offre") is None and ligne()["status"] == "present"


def test_un_estimatif_ou_le_tableau_d_un_autre_lot_ne_se_reclament_pas(ao):
    deposer, ligne = ao
    deposer("ae", _acte("142 500,00 €"), "AE.docx")
    deposer("prix-2", _tableau(99000), "DPGF lot 2.xlsx")
    deposer("dqe", _tableau(124500), "DQE.xlsx")
    assert ligne().get("montant_offre") is None
    deposer("ae", _acte("124 500,00 €"), "AE.docx")
    assert ligne()["montant_offre"] == {"total_ht": 124500.0, "tableaux": ["DQE.xlsx"], "ecrit": True}
