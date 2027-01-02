"""Un formulaire que l'acheteur a fait pour ce marché devient la trame de la pièce que son règlement demande ; un cadre à rédiger, le mémoire.

Vu sur un vrai marché de voirie : le « Plan d'action environnemental (PAE) », noté sur dix et éliminatoire s'il manque, était demandé deux
fois (« PAE » au CCAP), sans que rien ne dise que son modèle était dans le dossier. Textes inventés."""
import io

import pytest

from models.compliance_item import ComplianceItem
from models.project import Project, ProjectDocument
from services.checklist_builder import generate_checklist_from_db
from services.checklist_typology import ChecklistLine, plan_checklist
from services.formulaires_acheteur import avec_ceux_qui_se_disent, avec_les_formulaires, avec_leur_titre
from services.titre_de_piece import apres_lecture

AO = "ao-formulaires"
INSERTION, PAE = "Formulaire d'engagement d'insertion par l'activité économique", "Plan d'action environnemental (PAE)"


def _ligne(nom, group="fournir", type_="autre", scope=None, trame=None):
    return ChecklistLine(scope, group, type_, nom, "", None, quand="depot", trame_id=trame)


def _piece(nom, type_="autre", lots=("all",)):
    return ProjectDocument(id=nom, type=type_, file_name=nom, related_lots=list(lots))


def _trames(lignes, *pieces, lot=None, lots=()):
    return [(l.group, l.trame_id) for l in avec_les_formulaires(lignes, list(pieces), lot_ouvert=lot, lots_du_rc=list(lots))]


@pytest.mark.parametrize("demande, fichier", [
    (INSERTION, "26-032 Engagement d'insertion.odt"), (PAE, "26-032 PAE.odt"), ("Plan d'actions environnementales", "Annexe 3 - PAE.docx"),
    ("PAE", "Trame PAE entreprise.xlsx"), ("PAE", "Annexe 3 - PAE chantier et abords.docx"), ("DUME du groupement", "Annexe DUME.docx"),
    ("Attestation Sanctions Russie", "Attestation Sanctions Russie_contrats.docx"),
    ("Attestation sur l'honneur sanctions Russie (règlement UE 2022/576)", "Attestation Sanctions Russie_Post-attribution_Contrats à notifier (1).docx"),
    ("Fiche contacts de l'entreprise", "02. Fiche contacts ENTREPRISE.docx"), ("Charte de chantier vert signée", "Charte chantier vert à compléter.pdf"),
    ("Document unique de candidature, déclaration sur l’honneur comprise", "DOCUMENT UNIQUE DE CANDIDATURE 26B07.docx"),
    ("Formulaire de candidature", "3 - Formulaire_unique_de_candidature.docx"),
])
def test_le_nom_du_fichier_dit_la_piece(demande, fichier):
    assert _trames([_ligne(demande)], _piece(fichier)) == [("completer", fichier)]


@pytest.mark.parametrize("demande, fichier", [
    (INSERTION, "Engagement de confidentialité.docx"), (INSERTION, "Engagement.docx"), ("Notice de sécurité", "Notice acoustique.docx"),
    ("Certificat de capacité", "Certificat.docx"), (PAE, "Plan.docx"),
    ("Attestation sur l'honneur de validité des informations du DUME réutilisé", "DUME modèle - 05.06.19.pdf"), ("Planning détaillé", "Plan de masse.docx"),
    ("Charte de chantier vert signée", "Charte chantier vert.pdf"),             # un PDF qui ne se dit pas à remplir se lit
    ("Document unique de candidature", "Document unique.docx"), ("Dossier de candidature", "Document unique de candidature.docx"),
    ("Formulaire à compléter", "Modèle.docx"), ("Attestation de formation incendie", "Attestation formation secourisme.docx"),
])
def test_un_doute_ne_rapproche_rien(demande, fichier):
    assert _trames([_ligne(demande)], _piece(fichier)) == [("fournir", None)]


def test_chaque_formulaire_va_a_une_ligne_la_plus_proche():
    lignes = [_ligne("Engagement d'insertion et de formation"), _ligne("Engagement d'insertion")]
    assert _trames(lignes, _piece("Engagement insertion.docx")) == [("fournir", None), ("completer", "Engagement insertion.docx")]


def test_ce_qui_a_deja_sa_piece_ou_vient_du_coffre_ne_change_pas():
    lignes = [_ligne("DC1", "completer", "dc1", trame="t"), _ligne("Extrait Kbis société", type_="kbis"), _ligne("Mémoire technique", "synorix", "memoire_technique")]
    pieces = [_piece("DC1.docx"), _piece("Extrait Kbis société.docx"), _piece("Mémoire technique.docx")]
    assert _trames(lignes, *pieces) == [("completer", "t"), ("fournir", None), ("synorix", None)]
    honneur = _ligne("Déclaration sur l'honneur", "completer", "declaration_honneur")
    assert _trames([honneur], _piece("Déclaration sur l'honneur.docx")) == [("completer", "Déclaration sur l'honneur.docx")]
    assert _trames([honneur], _piece("Déclaration sur l'honneur.docx", "cadre_reponse")) == [("completer", None)]


def test_le_formulaire_d_un_autre_lot_ne_sert_pas():
    ligne, du_lot_2 = _ligne("Engagement d'insertion"), _piece("Engagement insertion.docx", lots=["2"])
    assert _trames([ligne], du_lot_2, lot="lot1", lots=["lot1", "lot2"]) == [("fournir", None)]
    assert _trames([ligne], du_lot_2, lot="lot2", lots=["lot1", "lot2"]) == [("completer", "Engagement insertion.docx")]


# ── Celui qui se dit à remplir ───────────────────────────────────────────────

ANNEXE = "ECOLE_PRO_LOT 05_ANNEXE MATERIAUX.xlsx"
TITRE = "LISTE DES PROPOSITIONS DU SOUMISSIONNAIRE (à remplir obligatoirement)"
NOM = "Liste des propositions du soumissionnaire"


@pytest.mark.parametrize("demande, rendue", [
    ("Annexe matériaux du CCTP complétée (marques et types de produits)", True), ("Annexe « Matériaux »", True), ("L'annexe n° 2 des matériaux", True),
    ("Annexe sécurité du CCTP complétée", False), ("Annexe complétée", False), ("Échantillons de matériaux", False),
])
def test_l_annexe_porte_le_nom_que_le_dossier_lui_donne(demande, rendue):
    """Vu sur un vrai marché de façades : le cahier commun demandait « l'annexe matériaux », le fichier portait en plus le nom du projet."""
    assert _trames([_ligne(demande)], _piece(ANNEXE, lots=["5"]), lot="lot5", lots=["lot5", "lot6"]) == [("completer", ANNEXE) if rendue else ("fournir", None)]


def _dites(texte, nom=ANNEXE, lignes=(), lot="lot5", lots=("lot5", "lot6"), du_lot="5"):
    ajoutees = avec_ceux_qui_se_disent(list(lignes), [(_piece(nom, lots=[du_lot]), texte)], lot_ouvert=lot, lots_du_rc=list(lots))[len(lignes):]
    return [(l.group, l.label, l.trame_id, l.source_excerpt, l.source_document) for l in ajoutees]


@pytest.mark.parametrize("titre, nom", [
    (TITRE, NOM), ("PRO DCE\nLot 05\n" + TITRE, NOM), ("Fiche des matériaux : à compléter par l’entreprise", "Fiche des matériaux"),
    ("Tableau des marques proposées - à renseigner impérativement", "Tableau des marques proposées"),
])
def test_un_formulaire_dont_le_titre_dit_a_remplir_a_sa_ligne(titre, nom):
    (ligne,) = _dites(titre + "\n\nREMARQUES")
    assert ligne == ("completer", nom, ANNEXE, titre.splitlines()[-1], ANNEXE)


@pytest.mark.parametrize("texte", [
    None, "", "Liste des matériaux", "Liste des matériaux (à remplir)", "(à remplir obligatoirement)", "Un\nDeux\nTrois\n" + TITRE,
    "Fiche des matériaux, à remplir par l'entreprise titulaire", "Fiche de suivi du chantier, à compléter par l'entreprise après attribution",
    "Fiche des matériaux, à compléter par le maître d'œuvre",
])
def test_un_doute_n_ajoute_rien(texte):
    assert _dites(texte) == []


def test_ni_deux_fois_ni_pour_un_autre_lot_ni_en_pdf():
    prise = _ligne("Annexe matériaux", "completer", trame=ANNEXE)
    assert _dites(TITRE, lignes=[prise]) == _dites(TITRE, du_lot="6") == _dites(TITRE, nom="Annexe matériaux.pdf") == _dites(TITRE, lot=None) == []
    assert _dites(TITRE, lot=None, lots=("lot5",))[0][1] == NOM              # un marché sans autre lot, ouvert en entier


# ── Le même nom, et son sigle ────────────────────────────────────────────────

def _demandes(*noms):
    return [ComplianceItem(id=str(n), exigence_text=nom, source_excerpt=nom, source_document=f"{n}.pdf", lot="_commun",
                           piece={"type": "autre", "nom": nom, "quand": "depot", "si": None}) for n, nom in enumerate(noms)]


@pytest.mark.parametrize("noms, attendus", [
    (["PAE", PAE], [PAE]), ([PAE, "PAE"], [PAE]), ([PAE, "Plan d'Actions Environnementale (PAE)", "Plan d'actions environnementales (PAE)"], [PAE]), ([PAE, "Plan d'action environnemental"], [PAE]),
    (["Schéma d'organisation et de gestion des déchets (SOGED)", "SOGED"], ["Schéma d'organisation et de gestion des déchets (SOGED)"]),
    (["Certificat fluides (RGE)", "Certificat isolation (RGE)", "RGE"], None), (["PAE", "PIC"], None), (["Note de calcul", "Note acoustique"], None),
])
def test_un_sigle_et_son_nom_sont_une_piece(noms, attendus):
    assert sorted(l.label for l in plan_checklist(_demandes(*noms)).lines) == sorted(attendus or noms)


FDES = "Fiches FDES des produits proposés"


@pytest.mark.parametrize("noms, attendus", [
    ([FDES + " (individuelles, collectives ou DED)", FDES], 1), ([FDES, FDES + " (individuelles, collectives ou DED)"], 1),
    (["Note de calcul (structure)", "Note de calcul"], 2), (["Note de calcul (structure et charpente)", "Note acoustique"], 2),
])
def test_une_piece_precisee_entre_parentheses_est_la_meme(noms, attendus):
    lignes = plan_checklist(_demandes(*noms)).lines
    assert len(lignes) == attendus and (attendus > 1 or lignes[0].label == FDES + " (individuelles, collectives ou DED)")


def test_la_piece_du_lot_rejoint_celle_de_la_consultation():
    commune, du_lot = _demandes("PAE", PAE)
    du_lot.lot = "lot3"
    assert [(l.scope, l.label) for l in plan_checklist([commune, du_lot]).lines] == [(None, "PAE")]


# ── Ce que l'acte d'engagement promet ────────────────────────────────────────

_PROMESSE = "M’engage sans réserve, à produire, dans les conditions fixées au règlement de la consultation (RC),"


def _promis(id_, type_, nom, extrait, doc="AE.pdf", page=7, quand="depot", categorie="candidature"):
    return ComplianceItem(id=id_, exigence_text=f"Produire : {nom}", source_excerpt=extrait, source_document=doc, source_page=page, lot="_commun",
                          category=categorie, piece={"type": type_, "nom": nom, "quand": quand, "si": None})


def _quand(*demandes):
    return {l.label: (l.quand, l.source_document) for l in plan_checklist(list(demandes)).lines}


def test_l_acte_promet_des_pieces_il_ne_les_demande_pas_avec_l_offre():
    """Vu sur un vrai marché de l'État : le règlement ne demandait ces pièces qu'au candidat retenu, l'écran les réclamait au dépôt."""
    actes = [_promis("1", "fiscal", "Attestation fiscale", _PROMESSE), _promis("2", "kbis", "Extrait Kbis", "R.2143-10 du code, ainsi que")]
    vu = _quand(*actes, _promis("3", "rib", "RIB", "joindre un RIB", page=12), _promis("4", "autre", "Notice du lot", "la notice du lot", categorie="offre"))
    assert [q for q, _ in vu.values()] == ["attribution", "attribution", "depot", "depot"]
    vu = _quand(*actes, _promis("5", "kbis", "Extrait Kbis", "Un extrait Kbis", doc="RC.pdf", page=3))
    assert vu["Extrait Kbis"] == ("depot", "RC.pdf")               # le règlement le demande au dépôt : c'est lui qui le dit


@pytest.mark.parametrize("extrait", ["Je m'engage à fournir les attestations avec mon offre", "Le candidat produit, dans les conditions fixées au règlement, un Kbis"])
def test_une_autre_phrase_reste_une_demande_au_depot(extrait):
    assert [q for q, _ in _quand(_promis("1", "kbis", "Extrait Kbis", extrait)).values()] == ["depot"]


def test_les_attestations_nommees_par_leur_article_tiennent_en_une_ligne():
    visees = [_promis(n, "autre", f"Attestation visée à l'article 2.12.{n} du CCAP", "les attestations visées aux articles 2.12.1, 2.12.2 et 2.12.3") for n in "123"]
    assert list(_quand(*visees)) == ["Attestations visées aux articles 2.12.1, 2.12.2 et 2.12.3 du CCAP"]
    assert list(_quand(visees[0])) == ["Attestation visée à l'article 2.12.1 du CCAP"]


# ── Un Word à rédiger, qui sera noté ─────────────────────────────────────────

_CONSIGNE = "Plan d'actions environnementales\nLes entreprises, dans leur dossier d’appel d’offre, devront produire ce plan d’actions complété.\n"


@pytest.mark.parametrize("nom, texte, attendu", [
    ("PAE.odt", _CONSIGNE + "Il constituera un critère d’analyse des offres.\n1- La propreté du chantier :", "cadre_reponse"),
    ("Annexe 4.docx", "Volet social\nCe volet est rédigé par le candidat (2 pages). Il sert au jugement des offres.", "cadre_reponse"),
    ("PAE.odt", _CONSIGNE, "autre"),                                                          # rien ne dit qu'il est noté
    ("Charte.docx", "Charte de chantier\nLe respect de la charte est un critère de jugement.", "autre"),       # rien n'est à écrire
    ("PAE.pdf", _CONSIGNE + "Il constituera un critère d’analyse des offres.", "autre"),       # en PDF, ce peut être celui d'une entreprise
])
def test_un_word_a_rediger_et_note_est_un_cadre_du_memoire(nom, texte, attendu):
    assert apres_lecture(nom, "autre", texte) == attendu


# ── À travers l'API ──────────────────────────────────────────────────────────

@pytest.fixture
def ao(client, db_session, test_org, tmp_path, monkeypatch):
    import routers.candidature
    import routers.export
    import routers.projects
    import services.file_storage
    for module in (routers.candidature, routers.export, routers.projects, services.file_storage):
        monkeypatch.setattr(module, "UPLOADS_ROOT", tmp_path)
    db_session.add(Project(id=AO, organization_id=test_org.id, name="AO", processing_status="ready", lots_detectes=[], critical_fields={"_all": {}}))
    db_session.flush()
    for n, (nom, categorie) in enumerate([(INSERTION, "candidature"), (PAE, "offre"), ("Note acoustique", "offre")]):
        db_session.add(ComplianceItem(id=f"e{n}", project_id=AO, exigence_text=f"Joindre : {nom}", source_excerpt=nom, category=categorie, priority="obligatoire",
                                      status="non_couvert", lot="_commun", piece={"type": "autre", "nom": nom, "quand": "depot", "si": None}))
    for nom in ("Engagement d'insertion.odt", "PAE.odt"):
        db_session.add(ProjectDocument(id=nom, project_id=AO, type="autre", file_name=nom, file_url=f"/uploads/{nom}", related_lots=["all"], extracted_text=""))
    db_session.commit()
    generate_checklist_from_db(db_session, AO, test_org.id)
    return db_session


def _liste(client) -> dict:
    return {l["details"]: l for l in client.get(f"/api/projects/{AO}/checklist").json()}


def test_la_ligne_se_remplit_dans_l_ao_et_part_du_bon_cote(client, ao, test_org):
    lignes = _liste(client)
    assert {nom: (l["document_group"], l.get("template_project_doc_id"), l["avec_l_offre"]) for nom, l in lignes.items()} == {
        INSERTION: ("completer", "Engagement d'insertion.odt", False), PAE: ("completer", "PAE.odt", True), "Note acoustique": ("fournir", None, True)}
    rendu = client.post(f"/api/projects/{AO}/checklist/{lignes[PAE]['id']}/upload-completed",
                        files={"file": ("pae rempli.docx", io.BytesIO(b"PK\x03\x04" + b"0" * 60), "application/octet-stream")})
    assert rendu.status_code == 200, rendu.text
    generate_checklist_from_db(ao, AO, test_org.id)                     # « Actualiser » garde le dépôt
    deposee = _liste(client)[PAE]
    assert deposee["completed_project_doc_id"] and deposee["template_project_doc_id"] == "PAE.odt" and deposee["status"] in ("present", "warning")


def test_la_declaration_sur_l_honneur_de_l_acheteur_a_sa_ligne(client, ao, test_org):
    """Le DC1 la contient ; quand l'acheteur joint son modèle, c'est ce fichier-là qu'il attend, même en PDF."""
    for n, (type_, nom) in enumerate([("dc1", "Lettre de candidature"), ("declaration_honneur", "Déclaration sur l'honneur")]):
        ao.add(ComplianceItem(id=f"h{n}", project_id=AO, exigence_text=nom, source_excerpt=nom, category="candidature", priority="obligatoire",
                              status="non_couvert", lot="_commun", piece={"type": type_, "nom": nom, "quand": "depot", "si": None}))
    ao.commit()
    generate_checklist_from_db(ao, AO, test_org.id)
    assert [nom for nom in _liste(client) if "honneur" in nom] == ["Lettre de candidature (DC1), déclaration sur l’honneur comprise"]
    ao.add(ProjectDocument(id="dsh", project_id=AO, type="autre", file_name="2-Déclaration_sur_l’honneur - Lot 6.pdf", file_url="/uploads/d", related_lots=["all"],
                           extracted_text=""))
    ao.commit()
    generate_checklist_from_db(ao, AO, test_org.id)
    lignes = _liste(client)
    [sienne] = [l for nom, l in lignes.items() if "honneur" in nom]
    assert (sienne["document_type_required"], sienne["template_project_doc_id"], sienne["signature_required"]) == ("declaration_honneur", "dsh", True)
    assert "Lettre de candidature (DC1)" in lignes


def test_le_formulaire_de_candidature_de_l_acheteur_remplace_le_dc1(client, ao, test_org):
    """« Le formulaire de candidature (qui remplace les DC1 et DC2) » : l'IA y voit un DC1, et l'écran en proposait le modèle officiel."""
    ao.add(ComplianceItem(id="fc", project_id=AO, exigence_text="Formulaire de candidature", source_excerpt="Le formulaire de candidature (qui remplace les DC1 et DC2)",
                          category="candidature", priority="obligatoire", status="non_couvert", lot="_commun",
                          piece={"type": "dc1", "nom": "Formulaire de candidature", "quand": "depot", "si": None}))
    ao.commit()
    generate_checklist_from_db(ao, AO, test_org.id)
    assert "Lettre de candidature (DC1)" in _liste(client) and "Formulaire de candidature" not in _liste(client)        # sans le sien, l'officiel
    ao.add(ProjectDocument(id="fdc", project_id=AO, type="autre", file_name="2-0_FORMULAIRE DE CANDIDATURE.docx", file_url="/uploads/f", related_lots=["all"],
                           extracted_text=""))
    ao.commit()
    generate_checklist_from_db(ao, AO, test_org.id)
    lignes = _liste(client)
    assert lignes["Formulaire de candidature"]["template_project_doc_id"] == "fdc" and "Lettre de candidature (DC1)" not in lignes


SALARIES = "(APPLICATION DES ARTICLES…)\nLISTE NOMINATIVE DES SALARIÉS ÉTRANGERS SOUMIS A AUTORISATION DE TRAVAIL\nJe, soussigné :"


@pytest.mark.parametrize("demande, debuts, attendu", [
    ("Liste nominative des salariés étrangers", [SALARIES], "f0.docx"),
    ("Liste nominative des salariés étrangers", [SALARIES, SALARIES], None),                                         # lequel ?
    ("Liste nominative des salariés étrangers", ["Fiche\nA\nB\nListe nominative des salariés étrangers"], None),   # plus bas, il ne fait qu'en parler
    ("Liste des salariés", [SALARIES], None), ("Liste nominative des sous-traitants étrangers", [SALARIES], None),
])
def test_le_titre_du_formulaire_dit_la_piece_quand_son_nom_ne_le_dit_pas(demande, debuts, attendu):
    fichiers = [(_piece(f"f{n}.docx"), debut) for n, debut in enumerate(debuts)]
    [ligne] = avec_leur_titre([_ligne(demande)], fichiers, lot_ouvert=None, lots_du_rc=[])
    assert (ligne.group, ligne.trame_id) == (("completer", attendu) if attendu else ("fournir", None))
    assert avec_leur_titre([_ligne(demande, trame="x")], fichiers, lot_ouvert=None, lots_du_rc=[])[0].trame_id == "x"


def test_un_formulaire_deja_donne_a_sa_ligne_n_en_sert_pas_une_autre():
    lignes = [_ligne("Attestation des salariés", trame="f0.docx"), _ligne("Liste nominative des salariés étrangers")]
    assert [l.trame_id for l in avec_leur_titre(lignes, [(_piece("f0.docx"), SALARIES)], lot_ouvert=None, lots_du_rc=[])] == ["f0.docx", None]


def test_un_formulaire_range_apres_coup_prend_sa_ligne(client, ao):
    ao.add(ProjectDocument(id="note", project_id=AO, type="plan", file_name="Note acoustique.docx", file_url="/uploads/n", related_lots=["all"], extracted_text=""))
    ao.commit()
    assert _liste(client)["Note acoustique"]["document_group"] == "fournir"
    assert client.patch(f"/api/projects/{AO}/documents/note", json={"type": "autre"}).status_code == 200
    assert _liste(client)["Note acoustique"]["template_project_doc_id"] == "note"


def test_reconnu_comme_un_cadre_le_formulaire_est_ecrit_avec_le_memoire(client, ao):
    reponse = client.patch(f"/api/projects/{AO}/documents/PAE.odt", json={"type": "cadre_reponse"})
    assert reponse.status_code == 200, reponse.text
    lignes = _liste(client)
    assert (lignes[PAE]["document_group"], lignes[PAE]["status"]) == ("synorix", "non_applicable")
    assert lignes[INSERTION]["document_group"] == "completer"


def test_un_formulaire_que_rien_ne_demande_a_sa_ligne_a_remplir(client, ao, test_org):
    ao.add(ProjectDocument(id="mat", project_id=AO, type="autre", file_name="PRO_ANNEXE MATERIAUX.xlsx", file_url="/uploads/m.xlsx", related_lots=["all"],
                           extracted_text=TITRE + "\nREMARQUES RELATIVES AUX PRODUITS"))
    ao.commit()
    generate_checklist_from_db(ao, AO, test_org.id)
    ligne = _liste(client)[NOM]
    assert (ligne["document_group"], ligne["template_project_doc_id"], ligne["source_in_rc"], ligne["avec_l_offre"]) == ("completer", "mat", TITRE, True)
