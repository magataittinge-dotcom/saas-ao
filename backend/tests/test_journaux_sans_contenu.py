"""Une ligne de journal ne cite pas un client (audit de décembre, points 18 et 23) : ni nom de fichier, ni onglet, ni
texte d'exigence, ni SIRET, ni recherche. Les masques du journal (test_journaux_audit_18_23.py) rattrapent les formes
qu'ils connaissent ; ici, les appels eux-mêmes sont propres : `caplog` lit le texte d'avant les masques.

- Une règle sur le code : aucun appel au journal ne nomme une variable qui porte un contenu, et une exception y passe
  par `journaux.motif`. Une ligne de plus l'enfreint, ce fichier le dit.
- De vraies pannes, avec un nom inventé dans tout ce qui vient du client.
"""
import ast
import asyncio
import logging
import re
import smtplib
import zipfile
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from services import journaux
from services.journaux import fichier_sans_nom, mot_cle, motif

BACKEND = Path(__file__).resolve().parents[1]
AO, PIECE = "5d5a3b2e-6f1b-4a52-9d2e-0123456789ab", "c0ffee00-1234-4567-89ab-cdef01234567"
SECRET = "Dupont"
SIRET = "35600000000048"


# ═══ 1. La règle, lue dans le code ═════════════════════════════════════════════════════════════

NIVEAUX = {"debug", "info", "warning", "error", "exception", "critical"}
# Ce que ces fonctions rendent ne cite rien : un nombre, un type, une forme sans nom.
SURES = {"len", "type", "sum", "round", "motif", "mot_cle", "fichier_sans_nom", "chemin_sans_nom"}
# Noms de variables, d'attributs ou de clés qui portent ce qu'un client a écrit ou déposé.
CONTENUS = {
    "filename", "file_name", "fname", "safe_name", "nom_fichier", "file_path", "file_url", "source_path", "path", "chemin", "url",
    "name", "nom", "raison_sociale", "adresse", "email", "mail", "telephone", "prenom", "full_name", "siret", "siren",
    "exigence", "exigence_text", "intitule", "libelle", "titre", "title", "description", "details", "extrait",
    "excerpt", "source_excerpt", "texte", "text", "content", "contenu", "corps", "value", "valeur", "ligne", "line",
    "lines", "sheet_names", "onglets", "tranches", "lots", "selected_lot_name", "maitre_ouvrage", "query", "requete",
    "raw", "brut", "prompt", "message", "instruction", "passage", "payload", "last_error",
}
# Exceptions dont le texte est une phrase à nous, ou fixe chez le fournisseur de l'IA : jamais un contenu.
TEXTES_A_NOUS = {
    "SortieIllisible", "TravailPdfiumEchoue", "PdfConversionError", "BillingError", "VeilleErreur", "PrixInconnu",
    "APITimeoutError", "APIConnectionError",
}
RELUS = {      # (fichier, nom) : porte un de ces noms, pas un contenu
    ("services/budget_ia.py", "nom"): "nom d'un réglage",
    ("services/plafonds_ia.py", "nom"): "nom d'un réglage",
    ("services/visuels/assemblage.py", "nom"): "nom d'un visuel, écrit dans ce fichier",
    ("services/ai/veille_modeles.py", "texte"): "phrase sur un modèle d'IA",
    ("services/ai/veille_modeles.py", "titre"): "nombres de modèles",
    ("services/insee_service.py", "last_error"): "phrase de SireneUnavailableError : un code, jamais le SIRET",
    ("routers/stripe_billing.py", "payload"): "offre choisie, dans une liste fermée",
    ("routers/erreurs_interface.py", "value"): "masqué par suivi_erreurs.reduire",
    ("routers/erreurs_interface.py", "url"): "masqué par suivi_erreurs.reduire",
    ("routers/erreurs_interface.py", "filename"): "fichier de l'interface, pas d'un client",
}


def _noms(expression: ast.AST) -> set:
    """Les noms lus par une expression, sauf ce que rendent les fonctions sûres."""
    if isinstance(expression, ast.Call):
        fonction = expression.func
        if (fonction.attr if isinstance(fonction, ast.Attribute) else getattr(fonction, "id", "")) in SURES:
            return set()
        lus = [*expression.args, *(k.value for k in expression.keywords)]      # ni le nom de la fonction appelée
        return set().union(*map(_noms, lus + ([fonction.value] if isinstance(fonction, ast.Attribute) else [])))
    if isinstance(expression, ast.IfExp):          # « a if test else b » : le test ne s'écrit pas
        return _noms(expression.body) | _noms(expression.orelse)
    trouves = set()
    if isinstance(expression, ast.Name):
        trouves.add(expression.id)
    elif isinstance(expression, ast.Attribute):
        trouves.add(expression.attr)
    elif isinstance(expression, ast.Constant) and isinstance(expression.value, str):
        trouves.add(expression.value)              # clé d'un dictionnaire : lot["nom"], lot.get("nom")
    for enfant in ast.iter_child_nodes(expression):
        trouves |= _noms(enfant)
    return trouves


def _valeurs(appel: ast.Call):
    for argument in appel.args:
        if isinstance(argument, ast.JoinedStr):
            yield from (v.value for v in argument.values if isinstance(v, ast.FormattedValue))
        elif isinstance(argument, ast.BinOp):      # f"…" + f"…"
            yield from (v.value for v in ast.walk(argument) if isinstance(v, ast.FormattedValue))
        elif not isinstance(argument, ast.Constant):
            yield argument


def _fautes(source: str, fichier: str = "essai.py", relus=frozenset()) -> list:
    """Les valeurs écrites au journal qui citent un contenu, ou une exception telle quelle."""
    fautes = []
    contenus = CONTENUS - {nom for f, nom in relus if f == fichier}

    def visiter(noeud, exceptions: dict):
        if isinstance(noeud, ast.ExceptHandler) and noeud.name:
            types = noeud.type.elts if isinstance(noeud.type, ast.Tuple) else [noeud.type]
            exceptions = {**exceptions, noeud.name: {t.attr if isinstance(t, ast.Attribute) else getattr(t, "id", "") for t in types}}
        if isinstance(noeud, ast.Call):
            f = noeud.func
            journal = isinstance(f, ast.Attribute) and f.attr in NIVEAUX and noeud.args
            if journal or (isinstance(f, ast.Name) and f.id == "print"):
                for valeur in _valeurs(noeud):
                    ecrit = ast.unparse(valeur)
                    if cites := _noms(valeur) & contenus:
                        fautes.append(f"{fichier}:{noeud.lineno} : {ecrit} ({', '.join(sorted(cites))})")
                    elif isinstance(valeur, ast.Name) and valeur.id in exceptions and not exceptions[valeur.id] <= TEXTES_A_NOUS:
                        fautes.append(f"{fichier}:{noeud.lineno} : {ecrit} (exception telle quelle : journaux.motif)")
        for enfant in ast.iter_child_nodes(noeud):
            visiter(enfant, exceptions)

    visiter(ast.parse(source), {})
    return fautes


def _fichiers_du_serveur():
    for dossier in ("services", "routers", "tasks", "models", "schemas", "config"):
        yield from sorted((BACKEND / dossier).rglob("*.py"))
    yield from (BACKEND / "main.py", BACKEND / "database.py")


def test_aucun_appel_au_journal_ne_nomme_un_contenu():
    sources = {f.relative_to(BACKEND).as_posix(): f.read_text(encoding="utf-8") for f in _fichiers_du_serveur()}
    assert len(sources) > 150
    assert [faute for fichier, source in sources.items() for faute in _fautes(source, fichier, RELUS)] == []
    for fichier, nom in RELUS:                    # une exception qui ne sert plus sort de la liste
        assert _fautes(sources[fichier], fichier, RELUS.keys() - {(fichier, nom)}), (fichier, nom)


@pytest.mark.parametrize("ligne, en_faute", [
    ('logger.warning("x %s", doc.file_name)', True),
    ('logger.warning(f"x {filename}: {len(texte)}")', True),
    ('_log.error("x %s", lot["nom"])', True),
    ('_logging.getLogger(__name__).info("x %r", lot.get("nom"))', True),
    ('print(f"x {nom[:80]}", flush=True)', True),
    ('print("x " + f"{org.name}")', True),
    ('try:\n    f()\nexcept Exception as e:\n    logger.error("x %s", e)', True),
    ('try:\n    f()\nexcept (BillingError, ValueError) as e:\n    logger.error(f"x {e}")', True),
    ('try:\n    f()\nexcept BillingError as e:\n    logger.error("x %s", e)', False),
    ('try:\n    f()\nexcept Exception as e:\n    logger.error("x %s %s", type(e).__name__, motif(e))', False),
    ('logger.info("x %s %d %s", doc.id, len(texte), fichier_sans_nom(path))', False),
    ('logger.info("x %s", "tous" if nom else "aucun")', False),
])
def test_la_regle_reconnait_une_ligne_qui_cite_un_contenu(ligne, en_faute):
    assert bool(_fautes(ligne)) is en_faute


# ═══ 2. Dire une erreur, un fichier, un mot ════════════════════════════════════════════════════

def _lever(exc):
    try:
        raise exc
    except BaseException as levee:
        return levee


@pytest.mark.parametrize("exc, dit", [
    (ValueError(f"valeur refusée : {SECRET}"), "ValueError"),
    (FileNotFoundError(2, "No such file or directory", f"/uploads/URSSAF {SECRET}.pdf"),
     "FileNotFoundError ; No such file or directory"),
    (smtplib.SMTPAuthenticationError(535, f"refus pour {SECRET}@exemple.fr".encode()), "SMTPAuthenticationError ; code 535"),
    (smtplib.SMTPRecipientsRefused({f"{SECRET}@exemple.fr": (550, b"inconnu")}), "SMTPRecipientsRefused"),
    (httpx.HTTPStatusError(f"Client error for url https://geo.exemple/?q={SECRET}", request=httpx.Request("GET", "https://geo.exemple"),
                           response=httpx.Response(403)), "HTTPStatusError ; code 403"),
])
def test_motif_dit_le_type_et_le_code_jamais_le_texte(exc, dit):
    assert motif(exc) == dit
    assert re.fullmatch(re.escape(type(exc).__name__) + r" ; test_journaux_sans_contenu\.py:\d+" + re.escape(dit[len(type(exc).__name__):]),
                        motif(_lever(exc)))          # levée : l'endroit du code en plus


def test_motif_garde_la_reponse_des_api_et_les_causes():
    import anthropic
    texte = ("Error code: 400 - {'type': 'error', 'error': {'type': 'invalid_request_error', 'message': 'Your credit balance "
             "is too low'}, 'request_id': 'req_011CSHoEeqs5C35K2UUqR7Fy'}")
    refus = anthropic.APIStatusError(texte, body=None, response=httpx.Response(400, request=httpx.Request("POST", "https://api.exemple")))
    assert motif(refus) == f"APIStatusError ; code 400 ; {texte}"
    enveloppe = RuntimeError(f"échec pour {SECRET}")
    enveloppe.__cause__ = refus
    assert motif(enveloppe) == f"RuntimeError ; cause : {motif(refus)}"
    boucle = ValueError(SECRET)
    boucle.__cause__ = boucle                       # une cause qui se mord la queue ne bloque pas le journal
    assert motif(boucle) == "ValueError ; cause : ValueError ; cause : ValueError"


def test_motif_d_un_refus_de_la_base_nomme_la_contrainte_sans_citer_la_ligne():
    from sqlalchemy.exc import IntegrityError, OperationalError

    class ForeignKeyViolation(Exception):
        diag = SimpleNamespace(constraint_name="plans_memoire_project_id_fkey", table_name="plans_memoire")

    refus = IntegrityError("DELETE FROM projects WHERE id = %(id)s", {"id": "projet-xyz"},
                           ForeignKeyViolation('Key (id)=(projet-xyz) is still referenced from table "plans_memoire".'))
    assert motif(refus) == "IntegrityError ; cause : ForeignKeyViolation ; plans_memoire_project_id_fkey ; plans_memoire"
    # La connexion elle-même : la première ligne du pilote dit la cause (mot de passe, disque plein), sans valeur.
    pilote = type("OperationalError", (Exception,), {})(f"FATAL: too many connections\nDETAIL: {SECRET}")
    assert motif(OperationalError("SELECT 1", {"nom": SECRET}, pilote)) == (
        "OperationalError ; cause : OperationalError ; FATAL: too many connections")


@pytest.mark.parametrize("chemin, dit", [
    (f"/srv/synorix/backend/uploads/projects/{AO}/dce/{PIECE}-URSSAF {SECRET}.pdf", f"projects/{AO}/dce/{PIECE}-*"),
    (f"projects/{AO}/completed/{PIECE}_{SECRET}.xlsx", f"projects/{AO}/completed/{PIECE}-*"),
    (Path("/tmp/lots") / f"{SECRET}.xlsx", "*/*/*"),
    (f"{SECRET}.pdf", "*"), ("", "*"),
])
def test_un_fichier_se_dit_par_ses_dossiers_et_son_identifiant(chemin, dit):
    assert fichier_sans_nom(chemin) == dit


@pytest.mark.parametrize("valeur, dit", [("dce_modele", "dce_modele"), (SECRET, "[texte]"), ("Jean Dupont", "[texte]"),
                                         ("a" * 41, "[texte]"), (None, "[texte]"), (12, "[texte]")])
def test_un_mot_invente_par_le_modele_ne_s_ecrit_que_s_il_ressemble_a_une_cle(valeur, dit):
    assert mot_cle(valeur) == dit


# ═══ 3. De vraies pannes ═══════════════════════════════════════════════════════════════════════

@pytest.fixture
def journal(caplog):
    caplog.set_level(logging.DEBUG)

    def lire(*attendus):
        texte = caplog.text
        assert SECRET.lower() not in texte.lower(), texte
        for attendu in attendus:
            assert attendu in texte, texte
        return texte
    return lire


@pytest.fixture
def depot(tmp_path):
    """Un fichier déposé, à sa place et sous son nom sur le disque du serveur."""
    def ecrire(contenu: bytes, extension: str) -> Path:
        chemin = tmp_path / "uploads" / "projects" / AO / "dce" / f"{PIECE}-DPGF {SECRET}{extension}"
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_bytes(contenu)
        return chemin
    return ecrire


@pytest.mark.parametrize("extension", [".pdf", ".docx", ".xlsx", ".xls", ".ods"])
def test_une_piece_illisible_ne_donne_pas_son_nom(journal, extension):
    from services.document_processor import DocumentProcessor
    _, _, avertissement = DocumentProcessor().extract_ex(b"ceci n'est pas un document", f"Attestation {SECRET}{extension}")
    assert avertissement
    journal("PDF non extrait" if extension == ".pdf" else f"pièce {extension} non extrait")


def test_un_tableur_se_dit_par_son_identifiant_et_ses_nombres(journal, depot, tmp_path):
    import openpyxl
    from services.lot_detector import detect_lots_from_excel
    classeur = openpyxl.Workbook()
    classeur.active.title = f"Lot 1 {SECRET}"
    classeur.active.append([f"Tranche ferme {SECRET}", "Désignation"])
    chemin = tmp_path / "classeur.xlsx"
    classeur.save(chemin)
    lots = detect_lots_from_excel(str(depot(chemin.read_bytes(), ".xlsx")))
    assert SECRET in str(lots)                       # l'écran, lui, garde les intitulés
    lu = f"projects/{AO}/dce/{PIECE}-*"
    journal(f"Tableur {lu} : 1 onglet(s)", f"Tableur {lu} : 1 tranche(s) détectée(s)")


@pytest.mark.parametrize("extension", [".xlsx", ".xls", ".ods"])
def test_un_tableur_casse_ne_donne_pas_son_nom(journal, depot, extension):
    from services.dpgf_checker import check_dpgf
    from services.lot_detector import detect_lots_from_excel
    chemin = depot(b"PK\x03\x04 ceci n'est pas un classeur", extension)
    assert detect_lots_from_excel(str(chemin)) == [] and check_dpgf(chemin)["valid"] is False
    journal(f"projects/{AO}/dce/{PIECE}-*")


def test_un_tableur_protege_ou_disparu_ne_donne_pas_son_nom(journal, depot, monkeypatch):
    import openpyxl
    from services.lot_detector import detect_lots_from_excel
    chemin = depot(b"", ".xlsx")
    with zipfile.ZipFile(chemin, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")

    def _protege(*a, **k):
        raise ValueError(f"{SECRET} : password required")
    monkeypatch.setattr(openpyxl, "load_workbook", _protege)
    assert detect_lots_from_excel(str(chemin))[0]["id"] == "!!"
    chemin.unlink()
    assert detect_lots_from_excel(str(chemin)) == []
    journal("protégé par mot de passe", "introuvable", f"projects/{AO}/dce/{PIECE}-*")


def test_les_ouvrages_illisibles_disent_l_identifiant_de_la_piece(journal, depot, tmp_path, monkeypatch):
    from services import dpgf_ouvrages
    chemin = depot(b"PK\x03\x04 casse", ".xlsx")
    piece = SimpleNamespace(id=PIECE, file_name=f"DPGF {SECRET}.xlsx", type="dpgf_template", related_lots=None,
                            file_url="/uploads/" + str(chemin.relative_to(tmp_path / "uploads")), is_user_completed=False)
    monkeypatch.setattr(dpgf_ouvrages, "_candidats", lambda documents, lot, lots_du_rc=None: documents)
    assert dpgf_ouvrages.texte_ouvrages_du_lot([piece], None, tmp_path / "uploads") == ""
    journal(f"Ouvrages DPGF illisibles (pièce {PIECE})")


def test_les_taches_de_fond_du_depot_disent_l_identifiant_de_la_piece(journal, depot, tmp_path, monkeypatch, db_session, test_org):
    from models.project import Project, ProjectDocument
    from routers import projects
    monkeypatch.setattr(projects, "UPLOADS_ROOT", tmp_path / "uploads")
    adresse, nom = f"/uploads/projects/{AO}/dce/{PIECE}-{SECRET}.docx", f"{SECRET}.docx"
    db_session.add(Project(id=AO, organization_id=test_org.id, name="AO"))
    db_session.add(ProjectDocument(id=PIECE, project_id=AO, file_url=adresse, file_name=nom))
    db_session.commit()

    def lire(url: str) -> None:
        db_session.query(ProjectDocument).update({"extracted_text": None})
        db_session.commit()
        projects._extract_text_from_url_background(PIECE, url, nom)
    projects._convert_to_pdf_background(PIECE, adresse, nom)                      # fichier disparu
    lire(adresse)
    lire(f"https://ailleurs.exemple/{nom}")
    depot(b"casse", ".docx")
    en_place = f"/uploads/projects/{AO}/dce/{PIECE}-DPGF {SECRET}.docx"

    def _panne(*a, **k):
        raise ValueError(f"panne sur {nom}")
    monkeypatch.setattr(projects, "_extraire_piece", _panne)
    monkeypatch.setattr(projects.PdfConverter, "convert_to_pdf", _panne)
    lire(en_place)
    projects._convert_to_pdf_background(PIECE, en_place, nom)
    texte = journal("introuvable pour conversion", "introuvable pour extraction", "URL non locale", "(disque) échouée",
                    "Erreur conversion PDF background")
    assert texte.count(f"pièce {PIECE}") >= 5


def test_une_lecture_interrompue_dit_l_identifiant_et_la_raison(journal, monkeypatch):
    from routers import projects
    from services import extraction_processus
    from services.pdfium_processus import TravailPdfiumEchoue

    def _interrompue(*a, **k):
        raise TravailPdfiumEchoue("delai", "arrêté au bout de 120 s")
    monkeypatch.setattr(extraction_processus, "actif", lambda: True)
    monkeypatch.setattr(extraction_processus, "extraire_en_processus", _interrompue)
    projects._extraire_piece(Path("/x"), f"{SECRET}.pdf", PIECE)
    journal(f"Lecture interrompue (pièce {PIECE})", "120 s")


def test_l_analyse_ne_recopie_ni_exigence_ni_nom_de_piece(journal, monkeypatch):
    from routers import analysis
    from services.ai.dce_analyzer import DCEAnalyzer
    base = {"exigence": f"Attestation de {SECRET}", "category": "candidature"}
    gardees = DCEAnalyzer._validate_requirements([
        {**base, "source_kind": f"pièce de {SECRET}"}, {**base, "source_kind": "coffre"},
        {**base, "source_kind": "dce_template", "expected_template_type": f"modèle {SECRET}"},
        {**base, "source_kind": "vault", "expected_template_type": "dc1_template"},
        {**base, "category": f"catégorie de {SECRET}"}], "passe1-admin")
    assert len(gardees) == 5
    monkeypatch.setattr(analysis, "_SAFETY_MAX_CHARS", 10)
    coupes = []
    analysis._safety(SimpleNamespace(id=PIECE, extracted_text="x" * 11, file_name=f"{SECRET}.pdf"), coupes)
    assert coupes == [f"{SECRET}.pdf"]                # l'écran nomme la pièce coupée
    journal("source_kind=[texte]", "source_kind=coffre", "expected_template_type=[texte]", "category=[texte]", f"pièce {PIECE} : 11 chars")


def test_les_lots_ecartes_se_disent_par_leur_numero(journal, monkeypatch):
    from services.ai import lot_fallback
    reels = [{"id": f"lot{i}", "nom": f"Lot {i} — {SECRET}", "sources": ["rc_table"]} for i in (1, 2)]
    lot_fallback.drop_ghosts(reels + [{"id": "lot9", "nom": f"Lot 9 — {SECRET}", "sources": ["excel"]}], 2)
    lot_fallback.drop_unlabeled([{"id": "lot6", "nom": "Lot 06", "sources": ["excel"]}])

    def _panne(*a, **k):
        raise ValueError(f"réponse illisible : {SECRET}")
    monkeypatch.setattr(lot_fallback, "_call_claude", _panne)
    lot_fallback.run_fallback_if_needed({"rc": f"Le marché est alloti : lot 1 {SECRET}, lot 2 peinture"}, [], 2)
    journal("lot9", "lot6", "appel Claude échoué (ValueError")


def test_les_modeles_en_double_se_disent_par_leur_identifiant(journal, db_session, test_org):
    from models.project import Project, ProjectDocument
    from services.ai.checklist_matcher import match_requirement_to_checklist_item
    db_session.add(Project(id=AO, organization_id=test_org.id, name=f"AO {SECRET}"))
    for i in (1, 2):
        db_session.add(ProjectDocument(id=f"dc1-{i}", project_id=AO, type="dc1_template", file_url=f"/uploads/{i}.pdf",
                                       file_name=f"DC1 {SECRET} {i}.pdf"))
    db_session.commit()
    match_requirement_to_checklist_item({"exigence": f"DC1 de {SECRET}", "source_kind": "dce_template",
                                         "expected_template_type": "dc1_template"}, AO, db_session)
    journal("2 templates of type=dc1_template", "(dc1-")


def test_le_siret_verifie_ne_va_pas_au_journal(journal, monkeypatch):
    from services import insee_service
    monkeypatch.setattr(insee_service.time, "sleep", lambda s: None)
    monkeypatch.setattr(insee_service.httpx, "get", lambda *a, **k: httpx.Response(503))
    with pytest.raises(insee_service.SireneUnavailableError):
        insee_service.lookup_siret(SIRET)
    assert SIRET not in journal("API Sirene indisponible", "503")


def test_un_e_mail_refuse_dit_le_code_pas_l_adresse(journal, db_session, test_org, monkeypatch):
    from models.notification import NOTIFICATION_TYPES
    from models.user import User
    from services import file_emails, notifications
    db_session.add(User(id="u-journal", clerk_id="clerk-journal", organization_id=test_org.id, name=f"Jean {SECRET}",
                        email=f"jean.{SECRET.lower()}@exemple.fr"))
    db_session.commit()
    monkeypatch.setattr(notifications, "_smtp_configured", lambda: True)

    def _refus(destinataires, *a):
        raise smtplib.SMTPSenderRefused(553, b"refus", destinataires[-1])
    monkeypatch.setattr(notifications, "_send_email", _refus)
    notifications.notify(db_session, test_org.id, sorted(NOTIFICATION_TYPES)[0], titre=f"Mémoire de {SECRET}", send_email=True)
    db_session.commit()
    assert file_emails.passer(db_session)["remis"] == 1
    journal("SMTPSenderRefused", "code 553")


def test_une_recherche_ne_va_pas_au_journal(journal, monkeypatch):
    from services.rag import retriever
    monkeypatch.setattr(retriever, "_embed_query", lambda q: [0.0])
    monkeypatch.setattr(retriever, "_dense_search", lambda *a: ["R1"])
    monkeypatch.setattr(retriever, "_fts_search", lambda *a: [])
    monkeypatch.setattr(retriever, "_fetch_chunks", lambda db, refs: [{"article_ref": "R1", "contenu": "x", "contexte": None}])

    def _panne(q, *a, **k):
        raise ValueError(q)
    monkeypatch.setattr(retriever, "_rerank", _panne)
    assert retriever.retrieve(None, f"Attestation de {SECRET}")
    monkeypatch.setattr(retriever, "_fetch_chunks", lambda db, refs: [])
    assert retriever.retrieve(None, f"Attestation de {SECRET}") == []
    journal("rerank indisponible (ValueError", "1 résultats", "0 résultat,")


def test_le_profil_ecrit_par_l_utilisateur_ne_va_pas_au_journal(journal, monkeypatch):
    from services.ai import profile_structurer
    from services.depot_extraction import _valider
    monkeypatch.setattr(profile_structurer, "_call_haiku", lambda texte: (
        {"activites": f"Couverture par {SECRET} et zinguerie", f"Gérant {SECRET}": "x", "capital_social": "x"},
        {"input_tokens": 1, "output_tokens": 1}))
    propose, _ = asyncio.run(profile_structurer.structure_profile_text("Nous faisons de la peinture."))
    assert propose == {}
    assert _valider("kbis", {f"Gérant {SECRET}": "x", "capital_libere": "x"}) == {}
    journal("valeur inventée écartée (activites)", "écarté : [texte]", "écarté : capital_social",
            "écartée (kbis) : [texte]", "écartée (kbis) : capital_libere")


def test_une_erreur_non_rattrapee_ne_donne_ni_le_nom_ni_la_signature_du_fichier(journal):
    import main
    from starlette.requests import Request
    requete = Request({"type": "http", "method": "GET", "path": f"/api/files/view/projects/{AO}/dce/{PIECE}-{SECRET}.pdf",
                       "query_string": b"sig=abc", "headers": [], "scheme": "https", "server": ("synorix.exemple", 443)})
    try:
        raise OSError(5, "Input/output error")
    except OSError as panne:
        reponse = asyncio.run(main.global_exception_handler(requete, panne))
    assert reponse.status_code == 500
    journal(f"Unhandled exception on GET /api/files/view/projects/{AO}/dce/{PIECE}-*", "Input/output error")


def test_httpx_n_ecrit_pas_les_adresses_appelees(caplog):
    """Sa ligne « HTTP Request: GET …?q=12 rue… » part au niveau INFO, celui du journal du serveur."""
    caplog.set_level(logging.INFO)
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))) as client:
        assert client.get("https://geo.exemple/search", params={"q": f"12 rue {SECRET}"}).status_code == 200
    assert caplog.text == "" and logging.getLogger("httpx").level == logging.WARNING
    assert journaux.logging.getLogger("httpx").isEnabledFor(logging.WARNING)       # ses vraies alertes, si


def test_une_erreur_sql_ne_recopie_pas_les_valeurs_de_la_requete():
    from database import build_engine_kwargs, engine
    from sqlalchemy import text
    from sqlalchemy.exc import SQLAlchemyError
    with engine.connect() as connexion, pytest.raises(SQLAlchemyError) as levee:
        connexion.execute(text("INSERT INTO table_absente (nom) VALUES (:nom)"), {"nom": SECRET})
    assert SECRET not in str(levee.value) and "table_absente" in str(levee.value)
    assert all(build_engine_kwargs(u)["hide_parameters"] is True for u in ("postgresql://u:p@h/b", "sqlite:///x.db"))
