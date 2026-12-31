"""Le format demandé pour un tableau de prix : dit sur sa ligne avec sa source, et la seconde version rappelée.

Un règlement sur deux le précise (« sous format xls et pdf », « au format Excel et non en PDF »). L'exigence était relevée, rien ne la
montrait là où le tableau se dépose : l'offre partait dans un seul format, ou dans celui que l'acheteur refuse. Textes inventés."""
import io

import pytest

from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.project import Project, ProjectDocument
from services.format_des_prix import a_remplacer, du_tableau, format_du_fichier, lire
from tests.pdf_fabrique import pdf_texte
from tests.test_pieces_par_lot import AO, DPGF, _deposer, _lignes, _liste, _ouvrir, _refaire, _zip, ao  # noqa: F401
from tests.test_pieces_par_lot import moteur  # noqa: F401 — clés étrangères contrôlées

T, P = "tableur", "pdf"
URL = f"/api/projects/{AO}"


def _lu(texte, **options):
    return [(sorted(l["sortes"]), l["formats"], l["souhaite"], l["exclu"]) for l in lire(texte, **options)]


@pytest.mark.parametrize("texte, formats, souhaite, exclu", [
    ("Fournir la DPGF signée, aux formats xls et pdf.", [T, P], None, None),
    ("Fournir la DPGF au format .xls et non au format pdf.", [T], None, P),
    ("Remettre la DPGF en PDF, pas en Excel", [P], None, T),
    ("Remettre la DPGF en Excel (le PDF n’est pas accepté).", [T], None, P),
    ("Remettre pour le lot l’annexe financière (DPGF) obligatoirement au format Excel", [T], None, None),
    ("La décomposition du prix global (DPGF), xls non verrouillé et pdf", [T, P], None, None),          # « non » ne vise pas le PDF
    ("Joindre de préférence, en plus du PDF, une version tableur (.xls ou .calc) de l’annexe financière.", [P], T, None),
    ("DPGF en PDF et, si possible, en Excel", [P], T, None),
    ("Les candidats sont invités à remettre la DPGF au format .xlsx", [], T, None),
    ("Remettre sa DPGF au format .xis", [T], None, None),                                              # lu sur un scan
    ("Conserver au format Excel les bordereaux de prix à renseigner.", [T], None, None),               # le format avant le tableau
    ("Remettre l’acte d’engagement en PDF et la DPGF en Excel", [T], None, None),                       # chaque format à sa pièce
    ("Remettre la DPGF en Excel et le mémoire technique en PDF", [T], None, None),
    ("Remettre la DPGF et l’acte d’engagement au format PDF", [P], None, None),
])
def test_ce_qu_un_passage_demande(texte, formats, souhaite, exclu):
    [(_, *lu)] = _lu(texte)
    assert lu == [formats, souhaite, exclu]


@pytest.mark.parametrize("texte", [
    "Utiliser uniquement les formats de fichiers .doc, .odt, .xls, .ppt, .pdf ou .zip.",
    "Transmettre la DPGF et le mémoire aux formats docx, xlsx et pdf",      # ce que la plateforme accepte
    "Remettre la DPGF au format xls ou pdf",                               # au choix
    "Remettre la DPGF. Les fichiers sont au format pdf.",                  # une autre phrase, d'autres fichiers
    "Remettre le mémoire technique au format PDF",
    "Éviter les macros Excel dans les fichiers transmis.",
    "version Excel de manière obligatoire)",                               # rien ne dit que c'est le tableau de prix
    "Nommer ainsi les fichiers : 01-DC1.pdf 04-CDPGF.pdf",
    "Remettre la DPGF complétée", "", None,
])
def test_dans_le_doute_rien_n_est_dit(texte):
    assert lire(texte) == []


def test_l_exigence_rattachee_au_tableau_n_a_pas_a_le_nommer():
    assert _lu("version Excel de manière obligatoire)", d_un_tableau=True) == [([], [T], None, None)]
    assert lire("Remettre le mémoire technique au format PDF", d_un_tableau=True) == []


def test_une_priorite_souhaitee_vaut_un_souhait():
    assert _lu("Remettre la DPGF au format Excel", souhait=True) == [(["dpgf_template"], [], T, None)]
    assert _lu("Remettre la DPGF aux formats Excel et PDF", souhait=True) == [(["dpgf_template"], [T, P], None, None)]


def test_deux_tableaux_deux_formats():
    assert _lu("Fournir le BPU au format Excel et le DQE en PDF.") == [(["bpu_template"], [T], None, None), (["dqe_template"], [P], None, None)]


CONSIGNE = "Ce fichier Excel doit être joint à la remise de l’offre avec les deux bordereaux en PDF signé"


@pytest.mark.parametrize("texte, formats, souhaite, exclu", [
    (f"1.6.4\tPlus-value de nuit\tHeure\t1\t0\t{CONSIGNE} \n1.7\tMESURES D’HYGIENE", [T, P], None, None),
    ("NOTA : à remettre obligatoirement au format Excel\nLot 1", [T], None, None),
    ("Document à rendre au format .xls et non au format pdf", [T], None, P),
    ("Veuillez transmettre ce tableau en PDF et, si possible, en Excel", [P], T, None),
])
def test_la_consigne_ecrite_dans_le_tableau_de_l_acheteur(texte, formats, souhaite, exclu):
    [lu] = du_tableau(texte)
    assert (lu["formats"], lu["souhaite"], lu["exclu"]) == (formats, souhaite, exclu)


@pytest.mark.parametrize("texte", [
    "En cas d’écart, le PDF signé fait foi sur le fichier Excel",
    "Ne pas modifier ce fichier Excel, qui doit être remis complet",
    "Ce tableau ne doit pas être remis en PDF",                                                        # ce qu'il faut n'y est pas
    "Le candidat doit remettre ce tableau complété\tFichier Excel établi par la maîtrise d’œuvre",     # deux cases
    "Le candidat doit remettre ce tableau\nVersion PDF du 12 mai",                                    # deux lignes
    "Formats acceptés : ce document doit être remis en .doc, .xls ou .pdf",
    "Dossier des ouvrages exécutés remis en PDF", "", None,
])
def test_ce_qui_n_est_pas_une_consigne_de_remise(texte):
    assert du_tableau(texte) == []


def test_le_fichier_a_remplacer():
    demande = lambda formats, souhaite=None, exclu=None: {"formats": formats, "souhaite": souhaite, "exclu": exclu}  # noqa: E731
    assert a_remplacer(demande([T]), "DPGF.pdf") == "L’acheteur demande ce tableau au format Excel : déposez votre fichier Excel à la place du PDF."
    assert a_remplacer(demande([P], exclu=T), "DPGF.XLSX").endswith("déposez votre fichier PDF à la place du fichier Excel.")
    for d, nom in [(None, "DPGF.pdf"), (demande([T]), "DPGF.ods"), (demande([T, P]), "DPGF.pdf"), (demande([], T), "DPGF.pdf"),
                   (demande([T], P), "DPGF.pdf"), (demande([P]), "DPGF.xlsx"), (demande([T]), "BPU.docx")]:
        assert a_remplacer(d, nom) is None, (d, nom)
    assert [format_du_fichier(n) for n in ("a.XLS", "a.pdf", "a.docx", None)] == [T, P, None, None]


# ─── Sur l'AO ────────────────────────────────────────────────────────────────

def _exige(db, texte, *, id_="fmt", lot="_commun", categorie="offre", page=7, **champs):
    db.add(ComplianceItem(id=id_, project_id=AO, exigence_text=texte, category=categorie, priority="obligatoire", status="non_couvert", lot=lot,
                          source_excerpt="", source_document="RC.pdf", source_page=page, piece={"type": "aucune"}, **champs))
    db.commit()


def _demande(client, type_=DPGF):
    [ligne] = _lignes(client, type_)
    return ligne.get("format_demande")


def _controle(client):
    return [(l["fichier"], l["source"]) for l in client.get(f"{URL}/export/controle-fichiers").json()["lignes"] if l["type"] == "a_joindre"]


def _remplir(client, nom):
    """La DPGF déposée sur sa ligne : un classeur, ou un PDF qui nomme l'entreprise."""
    [ligne] = _lignes(client, DPGF)
    if not nom.endswith(".pdf"):
        return _deposer(client, ligne, nom)
    pdf = pdf_texte(["Synorix Test BTP", "Total HT 10 000,00"])
    reponse = client.post(f"{URL}/checklist/{ligne['id']}/upload-completed", files={"file": (nom, io.BytesIO(pdf), "application/pdf")})
    assert reponse.status_code == 200, reponse.text
    return reponse.json()


def test_le_format_se_lit_sur_la_ligne_avec_sa_source(client, ao):  # noqa: F811
    assert _demande(client) is None
    _exige(ao, "Fournir la DPGF aux formats xls et pdf.")
    attendu = {"formats": [T, P], "souhaite": None, "exclu": None, "document": "RC.pdf", "page": 7, "reste": None}
    assert _demande(client) == attendu
    detail = client.get(f"{URL}/export/detail").json()
    assert [l["format_demande"] for l in detail["checklist_items"] if l["document_type_required"] == DPGF] == [attendu]
    assert all(l.get("format_demande") is None for l in _liste(client) if l["document_type_required"] != DPGF)


def _ecrire_dans_le_tableau(db, texte):
    [ligne] = db.query(ChecklistItem).filter(ChecklistItem.document_type_required == DPGF, ChecklistItem.lot == "lot1").all()
    trame = db.get(ProjectDocument, ligne.template_project_doc_id)
    trame.extracted_text = f"Désignation\tPrix\n{texte}"
    db.commit()
    return trame.file_name


def test_le_format_ecrit_dans_le_tableau_de_l_acheteur_se_dit_sur_sa_ligne(client, ao):  # noqa: F811
    nom = _ecrire_dans_le_tableau(ao, CONSIGNE)
    assert _demande(client) == {"formats": [T, P], "souhaite": None, "exclu": None, "document": nom, "page": None, "reste": None}
    _remplir(client, "DPGF.xlsx")
    assert _demande(client)["reste"] == P and [source["document"] for _, source in _controle(client)] == [nom]


def test_le_tableau_complete_ce_que_dit_le_reglement(client, ao):  # noqa: F811
    nom = _ecrire_dans_le_tableau(ao, CONSIGNE)
    _exige(ao, "Remettre la DPGF au format Excel")
    assert (_demande(client)["formats"], _demande(client)["document"]) == ([T, P], nom)     # la source qui dit les deux
    ao.query(ComplianceItem).filter(ComplianceItem.id == "fmt").update({"exigence_text": "Remettre la DPGF aux formats Excel et PDF"})
    ao.commit()
    assert (_demande(client)["document"], _demande(client)["page"]) == ("RC.pdf", 7)        # le règlement d'abord


def test_le_format_dit_dans_l_extrait_ou_dans_le_passage_de_la_ligne(client, ao, test_org):  # noqa: F811
    _exige(ao, "Remettre l’annexe financière du lot")
    ao.query(ComplianceItem).filter(ComplianceItem.id == "fmt").update({"source_excerpt": "son annexe financière en version Excel de manière obligatoire"})
    ao.commit()
    assert _demande(client)["formats"] == [T]
    ao.query(ComplianceItem).filter(ComplianceItem.id == "fmt").delete()
    ao.query(ChecklistItem).filter(ChecklistItem.document_type_required == DPGF).update({"source_in_rc": "Le bordereau - sous format xls et pdf"})
    ao.commit()
    assert _demande(client)["formats"] == [T, P]


def test_la_seconde_version_se_rappelle_jusqu_a_son_depot(client, ao):  # noqa: F811
    _exige(ao, "Fournir la DPGF aux formats xls et pdf.")
    assert _controle(client) == []                                                  # rien n'est déposé : la ligne « À remplir » suffit
    _remplir(client, "DPGF.xlsx")
    assert _demande(client)["reste"] == P
    [(nom, source)] = _controle(client)
    assert nom.endswith(", version PDF") and source == {"type": "exigence", "document": "RC.pdf", "page": 7}

    autre = client.post(f"{URL}/checklist", json={"nom": "Attestation", "dossier": "offre", "origine": "fichier"}).json()
    version = client.post(f"{URL}/checklist", json={"nom": nom, "dossier": "offre", "origine": "fichier"}).json()
    pdf = lambda nom="signe": {"file": (f"{nom}.pdf", io.BytesIO(pdf_texte(["Prix"])), "application/pdf")}  # noqa: E731
    client.post(f"{URL}/checklist/{autre['id']}/upload-completed", files=pdf("autre"))
    assert _demande(client)["reste"] == P                                           # un PDF, mais pas du tableau
    assert client.post(f"{URL}/checklist/{version['id']}/upload-completed", files=pdf()).status_code == 200
    assert _demande(client)["reste"] is None and _controle(client) == []
    ao.query(ChecklistItem).filter(ChecklistItem.id == autre["id"]).update({"rc_position": 900_000})
    ao.commit()                                                                     # l'autre pièce passerait devant sans ce rangement
    noms, _ = _zip(client)
    offre = sorted(n for n in noms if n.startswith("02_Offre/"))
    rang = next(k for k, n in enumerate(offre) if n.endswith("DPGF.xlsx"))
    assert offre[rang + 1].endswith("DPGF.pdf") and any(n.endswith(("autre.pdf", "Attestation.pdf")) for n in offre[rang + 2:]), offre     # juste après

    client.post(f"{URL}/checklist/{version['id']}/non-concerne", json={"non_concerne": True})
    assert _demande(client)["reste"] == P                                           # écartée, elle ne part plus


def test_la_seconde_version_se_reconnait_au_nom_du_tableau(client, ao):  # noqa: F811
    """« Annexe 2 de l'acte d'engagement » ne dit pas que c'est un prix : la version que l'écran nomme d'après elle est bien la sienne."""
    _exige(ao, "Fournir la DPGF aux formats xls et pdf.")
    _remplir(client, "DPGF.xlsx")
    ao.query(ChecklistItem).filter(ChecklistItem.document_type_required == DPGF).update({"details": "Annexe 2 de l’acte d’engagement"})
    ao.commit()
    for nom, reste in [("Annexe 3, version PDF", P), ("Annexe 2 de l’acte d’engagement, version PDF", None)]:
        ligne = client.post(f"{URL}/checklist", json={"nom": nom, "dossier": "offre", "origine": "fichier"}).json()
        client.post(f"{URL}/checklist/{ligne['id']}/upload-completed", files={"file": ("signe.pdf", io.BytesIO(pdf_texte(["Prix"])), "application/pdf")})
        assert _demande(client)["reste"] == reste, nom


def test_une_version_souhaitee_se_propose_sans_point_a_revoir(client, ao):  # noqa: F811
    _exige(ao, "Joindre de préférence, en plus du PDF, une version tableur de l'annexe financière.", page=12)
    _remplir(client, "DPGF.pdf")
    assert (_demande(client)["reste"], _demande(client)["souhaite"]) == (T, T)
    assert _controle(client) == []


def test_un_pdf_quand_l_acheteur_veut_l_excel_est_a_relire(client, ao):  # noqa: F811
    _exige(ao, "Fournir la DPGF au format .xls et non au format pdf.")
    ligne = _remplir(client, "DPGF.pdf")
    assert ligne["a_relire"] and ligne["motif"] == "L’acheteur demande ce tableau au format Excel : déposez votre fichier Excel à la place du PDF."
    assert _demande(client)["reste"] is None                                        # dit une fois, par le motif
    ligne = _remplir(client, "DPGF.xlsx")
    assert "format Excel" not in (ligne["motif"] or "")


def test_sans_format_demande_un_pdf_nomme_reste_pret(client, ao):  # noqa: F811
    assert not _remplir(client, "DPGF.pdf")["a_relire"]


def test_le_format_d_un_autre_lot_ou_d_apres_l_attribution_ne_compte_pas(client, ao, test_org):  # noqa: F811
    _exige(ao, "Fournir la DPGF au format PDF", id_="l2", lot="lot2")
    _exige(ao, "Joindre à la demande la DPGF actualisée sous format Excel", id_="ccap", categorie="technique")
    assert _demande(client) is None
    _ouvrir(client, "lot2")
    assert _demande(client)["formats"] == [P]


def test_deux_exigences_se_completent_et_la_ligne_en_porte_une(client, ao):  # noqa: F811
    _exige(ao, "Remettre l’annexe financière (DPGF) au format Excel", id_="a", page=9)
    _exige(ao, "Joindre la DPGF signée en PDF", id_="b", page=10)
    assert (_demande(client)["formats"], _demande(client)["page"]) == ([T, P], 9)


def test_l_autre_tableau_garde_son_format(client, ao, test_org):  # noqa: F811
    from tests.test_pieces_par_lot import _trames
    ao.add(ComplianceItem(id="bpu", project_id=AO, exigence_text="Remettre le BPU complété", category="offre", priority="obligatoire", status="non_couvert",
                          lot="_commun", source_excerpt="5.4 Remettre le BPU complété"))
    _trames(ao, ("BPU lot 1.xlsx", "bpu_template", ["1"]))
    _refaire(ao, test_org)
    _exige(ao, "Fournir le BPU au format Excel et la DPGF en PDF.")
    assert (_demande(client)["formats"], _demande(client, "bpu_template")["formats"]) == ([P], [T])


def test_un_autre_ao_ne_prete_pas_ses_formats(client, ao, test_org):  # noqa: F811
    ao.add(Project(id="ao-2", organization_id=test_org.id, name="Autre"))
    ao.flush()
    _exige(ao, "Fournir la DPGF au format PDF")
    ao.query(ComplianceItem).filter(ComplianceItem.id == "fmt").update({"project_id": "ao-2"})
    ao.commit()
    assert _demande(client) is None
