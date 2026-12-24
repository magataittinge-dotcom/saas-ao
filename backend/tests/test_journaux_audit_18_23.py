"""Audit de décembre, points 18 et 23 : après une intrusion, les journaux disent quelles organisations sont touchées, par
qui et quand ; ils ne gardent ni nom de fichier, ni signature d'adresse, ni adresse e-mail, ni valeur d'une requête SQL."""
import json
import logging
import os
import re
import shlex
import signal
import socket
import subprocess
import sys
import sysconfig
import time
from pathlib import Path

import httpx
import pytest

from services import journaux
from services.journaux import LONGUEUR_LIGNE, chemin_sans_nom, masquer, masquer_journal

BACKEND = Path(__file__).resolve().parents[1]
UNITE_API = BACKEND.parent / "deploy" / "systemd" / "synorix-api.service"
ORG = "0a1b2c3d-1111-4222-8333-444455556666"
UTILISATEUR = "7e8f9a0b-aaaa-4bbb-8ccc-ddddeeeeffff"
AO = "5d5a3b2e-6f1b-4a52-9d2e-0123456789ab"
PIECE = "c0ffee00-1234-4567-89ab-cdef01234567"
EMAIL = "jean.dupont@exemple.fr"
FICHIER = "URSSAF Jean Dupont.pdf"
IP = "203.0.113.9"


# ─── Masques ─────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("ligne", [
    f"INFO:     services.checklist_builder — Checklist {AO} : {{'coffre': 12}} (entrée=87 exigences)",
    "jetons etape=passe1 modele=x-4-6 entree=187423 cache_lecture=100000 cache_ecriture=0 sortie=12044",
    "WARNING:  services.libreoffice_isole — PDF converti en 3.2 s (412 Ko, réseau : landlock+seccomp, tmp privé)",
    # L'origine d'une attaque reste lisible, quelle que soit la longueur de l'adresse.
    f"WARNING:  routers.file_serve — Signature refusée depuis {IP}",
    "WARNING:  routers.file_serve — Signature refusée depuis 198.151.100.107, puis 198.51.100.7.",
    "WARNING:  routers.file_serve — Signature refusée depuis 2001:db8:0:1:1:1:1:1",
    '  File "/srv/synorix/backend/services/ai/dce_analyzer.py", line 742, in _analyser',
    "",
])
def test_une_ligne_sans_donnee_de_client_reste_telle_quelle(ligne):
    assert masquer_journal(ligne) == ligne


@pytest.mark.parametrize("brut, attendu", [
    (f"Envoi échoué pour {EMAIL} : 550", "Envoi échoué pour [e-mail] : 550"),
    (f"Fichier protégé : {FICHIER}", "Fichier protégé : [fichier].pdf"),
    ("Sirene indisponible pour 12345678901234", "Sirene indisponible pour [numéro]"),
    ("rappeler le 06.12.34.56.78 ou le +33 6 12 34 56 78, SIREN 123.456.789",
     "rappeler le [numéro] ou le [numéro], SIREN [numéro]"),
    ("GET /x?org=1&exp=1766500000&sig=abcdef HTTP/1.1", "GET /x?org=1&exp=[masqué]&sig=[masqué] HTTP/1.1"),
    # PostgreSQL : la valeur refusée, une ligne entière ou un morceau de requête, retours à la ligne compris.
    ('duplicate key value violates unique constraint "ix"\nDETAIL:  Key (name)=(Jean Dupont) already exists.\n',
     'duplicate key value violates unique constraint "ix"\nDETAIL: [masqué]\n'),
    ("null value in column \"x\"\nDETAIL:  Failing row contains (1, Jean\n\nDupont, null).\n\n[SQL: INSERT INTO t]\n"
     "[parameters: {'nom': 'Jean Dupont'}]\n(Background on this error)",
     "null value in column \"x\"\nDETAIL: [masqué]\n[SQL: INSERT INTO t]\n[parameters: masqués]\n"
     "(Background on this error)"),
    ("invalid input syntax\nLINE 1: SELECT 1 WHERE nom = 'Jean Dupont'\n                          ^\nHINT:  Vérifiez.",
     "invalid input syntax\nLINE 1: [masqué]\nHINT:  Vérifiez."),
    ("E: doublon\nDETAIL:  Key (nom)=(Jean Dupont) already exists.\n\n\nThe above exception was the direct cause of the "
     "following exception:\n\nTraceback (most recent call last):\n  File \"x.py\", line 3, in y",
     "E: doublon\nDETAIL: [masqué]\nThe above exception was the direct cause of the "
     "following exception:\n\nTraceback (most recent call last):\n  File \"x.py\", line 3, in y"),
    ("    | sqlalchemy.exc.IntegrityError: doublon\n    | DETAIL:  Key (nom)=(Jean\n    | Dupont) already exists.\n"
     "    | \n    | [SQL: INSERT INTO t]\n    +------------------------------------",
     "    | sqlalchemy.exc.IntegrityError: doublon\n    | DETAIL: [masqué]\n    | [SQL: INSERT INTO t]\n"
     "    +------------------------------------"),
], ids=["e-mail", "fichier", "siret", "telephone", "signature", "sql-doublon", "sql-ligne-refusee", "sql-requete",
        "erreur-chainee", "groupe-d-exceptions"])
def test_une_donnee_de_client_est_masquee_et_le_reste_de_l_erreur_se_lit(brut, attendu):
    assert masquer_journal(brut) == attendu


def test_le_suivi_des_erreurs_masque_aussi_les_lignes_de_detail_et_les_adresses_ip():
    texte = f"doublon depuis {IP}\nDETAIL:  Key (nom)=(Jean Dupont) already exists."
    assert masquer(texte) == "doublon depuis [adresse IP]\nDETAIL: [masqué]"


def test_une_ligne_trop_longue_est_coupee_sans_laisser_la_moitie_d_un_nom():
    """La fenêtre lue tombe au milieu de l'adresse et du nom : ils partent en entier, jamais à moitié."""
    fenetre = 2 * LONGUEUR_LIGNE + 200
    for cite in (EMAIL, "Attestation URSSAF Jean Dupont 2026.pdf"):
        for recul in range(1, len(cite)):
            # 2 300 caractères disparaissent au masquage : sans le retrait des derniers mots, la fin de la fenêtre
            # resterait dans les 2 000 gardés.
            debut = "[jeton] eyJ" + "a" * 2300 + ".bbbbbbbbb "
            ligne = debut + "m " * ((fenetre - len(debut) - recul) // 2)
            ligne = ligne.ljust(fenetre - recul) + cite + " fin " * 50
            propre = masquer_journal(ligne)
            assert len(propre) <= LONGUEUR_LIGNE + 1 and propre.endswith("…")
            assert not any(mot in propre for mot in ("jean", "Jean", "Dupont", "URSSAF", "Attestation")), recul


@pytest.mark.parametrize("texte", ["x" * 4200, "a1-_" * 1050, "a.b" * 1400, "AB.c" * 1050, "Ab " * 1400, "1 2 3.4" * 600],
                         ids=["un-mot", "tirets", "points", "majuscules", "mots", "chiffres"])
def test_aucun_masque_ne_coute_le_carre_de_la_longueur_d_un_mot(texte):
    """Un seul processus sert tout le monde : une ligne de 4 000 caractères l'arrêtait jusqu'à 375 ms, 2 ms désormais."""
    for motif, remplacement in journaux._MASQUES_SUIVI:
        essais = []
        for _ in range(3):
            debut = time.perf_counter()
            motif.sub(remplacement, texte)
            essais.append(time.perf_counter() - debut)
        assert min(essais) < 0.015, motif.pattern


@pytest.mark.parametrize("texte", ["x" * 1_000_000, " " * 1_000_000, "erreur\nDETAIL:  Key (" + "x\n" * 100_000],
                         ids=["un-mot", "espaces", "detail-sql"])
def test_un_message_d_un_megaoctet_n_arrete_pas_le_serveur(texte):
    debut = time.perf_counter()
    assert len(masquer_journal(texte)) <= LONGUEUR_LIGNE + 10 and len(masquer(texte)) <= journaux.LONGUEUR_TEXTE + 1
    assert time.perf_counter() - debut < 0.25


# ─── Adresses de fichiers ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("chemin, attendu", [
    (f"/api/files/view/projects/{AO}/dce/{PIECE}-URSSAF%20Jean%20Dupont.pdf?org={ORG}&exp=1766500000&sig=abcdef",
     f"/api/files/view/projects/{AO}/dce/{PIECE}-*"),
    (f"/api/files/view/organizations/{ORG}/vault/{PIECE}-Kbis%2520Dupont.pdf?org={ORG}&exp=1&sig=a",
     f"/api/files/view/organizations/{ORG}/vault/{PIECE}-*"),
    (f"/api/files/view/projects/{AO}/completed/{PIECE}_DC1%20Dupont.docx?sig=a",
     f"/api/files/view/projects/{AO}/completed/{PIECE}-*"),
    (f"/api/files/sign?path=%2Fuploads%2Fprojects%2F{AO}%2Fdce%2F{PIECE}-CCTP%20Dupont.pdf",
     f"/api/files/sign?path=projects/{AO}/dce/{PIECE}-*"),
    (f"/api/files/sign?path=%2Fuploads%2Fprojects%252F{AO}%252Fdce%252F{PIECE}-CCTP%2520Dupont.pdf",
     f"/api/files/sign?path=projects/{AO}/dce/{PIECE}-*"),
    # Une copie de toutes les données d'une entreprise : la ligne se reconnaît, elle ne permet pas de recommencer.
    (f"/api/files/export?org={ORG}&compte={UTILISATEUR}&exp=1766500000&sig=abcdef", "/api/files/export"),
    ("/api/files//export?sig=abcdef", "/api/files/*"),
    # Une tentative reste reconnaissable, sans recopier ce que son auteur a écrit.
    (f"/api/files/view/projects/{AO}/../../etc/passwd?sig=a", f"/api/files/view/projects/{AO}/../../*/*"),
    ("/api/files/view/Dupont/Jean%0AINFO:%20faux.pdf", "/api/files/view/*/*"),
    ("/api/files/sign", "/api/files/sign?path=*"),
    ("/api/files/autre/Dupont.pdf", "/api/files/*"),
    ("//api//files/view/Dupont.pdf?sig=abcdef", "/api/files/view/*"),
    ("/autre/Dupont.pdf?org=1&sig=abcdef", "/api/files/*"),
    # Les autres adresses ne portent que des identifiants : elles restent entières.
    (f"/api/projects/{AO}/compliance?lot=02", f"/api/projects/{AO}/compliance?lot=02"),
    ("/api/veille/avis?q=%C3%A9tanch%C3%A9it%C3%A9&limite=20", "/api/veille/avis?q=%C3%A9tanch%C3%A9it%C3%A9&limite=20"),
])
def test_l_adresse_d_un_fichier_dit_lequel_sans_son_nom_ni_sa_signature(chemin, attendu):
    assert chemin_sans_nom(chemin) == attendu


def test_chaque_dossier_ou_l_appli_range_un_fichier_est_reconnu():
    """Un dossier nouveau doit entrer dans `_DOSSIER`, sinon les journaux écrivent « * » à sa place."""
    sources = "\n".join(f.read_text(encoding="utf-8") for f in (BACKEND / "routers").glob("*.py"))
    dossiers = set(re.findall(r'f"(?:projects|organizations)/\{[^}]+\}/([a-z_]+)"', sources))
    dossiers |= set(re.findall(r'Path\("projects"\) / project_id / "([a-z_]+)"', sources))
    assert dossiers >= {"vault", "dce", "fiches", "completed"}
    dossiers.add("dpgf_remplie")        # l'appli n'y range plus rien depuis le 24/12/2026 ; les fichiers déjà là y restent
    assert not [d for d in dossiers if not journaux._DOSSIER.fullmatch(d)]


# ─── Le vrai serveur, lancé comme sur le VPS ─────────────────────────────────────────────────

def _commande_de_l_unite(port: int) -> list:
    """La commande `ExecStart` de l'unité systemd, avec l'appli du banc, un port libre et les chemins d'ici."""
    unite = UNITE_API.read_text(encoding="utf-8").replace("\\\n", " ")
    mots = shlex.split(re.search(r"^ExecStart=(.+)$", unite, re.M).group(1))
    assert mots[0].endswith("/bin/uvicorn") and mots[1] == "main:app"
    mots[0], mots[1] = str(Path(sysconfig.get_path("scripts")) / "uvicorn"), "tests.banc_journaux:app"
    mots[mots.index("--port") + 1] = str(port)
    return [m.replace("/srv/synorix/backend", str(BACKEND)) for m in mots]


@pytest.fixture(scope="module")
def serveur(tmp_path_factory):
    dossier = tmp_path_factory.mktemp("journaux")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    environnement = {
        **{c: v for c, v in os.environ.items() if not c.startswith(("SENTRY_", "SYNORIX_"))},
        "DATABASE_URL": f"sqlite:///{dossier / 'banc.db'}", "SECRET_KEY": "cle-du-banc-" + "k" * 32, "DEBUG": "true",
        "ANTHROPIC_API_KEY": "test", "CLERK_SECRET_KEY": "test", "FRONTEND_URL": "http://localhost:3000",
        "CLERK_JWKS_URL": "https://example.clerk.accounts.dev/.well-known/jwks.json",
        "REDIS_URL": "redis://127.0.0.1:1/0", "SYNORIX_EXTRACTION_PROCESSUS": "0", "SENTRY_DSN": "",
        "BANC_ORG": ORG, "BANC_UTILISATEUR": UTILISATEUR, "BANC_AO": AO, "BANC_EMAIL": EMAIL, "BANC_FICHIER": FICHIER,
        "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1",
    }
    sorties = {nom: dossier / f"{nom}.txt" for nom in ("stdout", "stderr")}
    with sorties["stdout"].open("wb") as out, sorties["stderr"].open("wb") as err:
        processus = subprocess.Popen(_commande_de_l_unite(port), cwd=BACKEND, env=environnement, stdout=out, stderr=err)
        try:
            def get(chemin: str, **options):        # connexion neuve : uvicorn la ferme après une erreur imprévue
                return httpx.get(f"http://127.0.0.1:{port}{chemin}", trust_env=False, timeout=30, **options)

            for _ in range(300):
                try:
                    if get("/api/health/live").status_code == 200:
                        break
                except httpx.TransportError:
                    assert processus.poll() is None, sorties["stderr"].read_text(encoding="utf-8")[-3000:]
                    time.sleep(0.1)
            anonyme = {"X-Forwarded-For": IP}
            connecte = {**anonyme, "Authorization": "Bearer bon"}
            reponses = {
                "moi": get("/api/auth/me", headers=connecte),
                "sans_jeton": get("/api/auth/me", headers=anonyme),
                "mauvais_jeton": get("/api/auth/me", headers={**anonyme, "Authorization": "Bearer faux"}),
                "autre_ao": get(f"/api/projects/{PIECE}", headers=connecte),
                "signer": get("/api/files/sign", headers=connecte, params={
                    "path": f"/uploads/projects/{AO}/dce/{PIECE}-{FICHIER}"}),
                "exporter": httpx.post(f"http://127.0.0.1:{port}/api/users/me/export", headers=connecte, trust_env=False,
                                       timeout=30),
                "journal": get("/api/banc/journal", headers=connecte),
                "erreur": get("/api/banc/erreur", headers=connecte),
                "sql": get("/api/banc/sql", headers=connecte),
                "postgres": get("/api/banc/postgres", headers=connecte),
                "flux": get("/api/banc/flux", headers=connecte),
            }
            adresse = reponses["signer"].json()["url"]
            # Une balise <img> ou un onglet n'envoie pas de jeton : la signature seule dit l'organisation.
            reponses["voir"] = get(adresse, headers=anonyme)
            reponses["signature_fausse"] = get(adresse[:-4] + "0000", headers=anonyme)
            export = reponses["exporter"].json()["url"]
            reponses["archive"] = get(export, headers=anonyme)
            reponses["archive_refusee"] = get(export[:-4] + "0000", headers=anonyme)
        finally:
            processus.send_signal(signal.SIGTERM)
            processus.wait(timeout=30)
    return {"reponses": reponses, "adresse": adresse,
            **{nom: chemin.read_text(encoding="utf-8") for nom, chemin in sorties.items()}}


def _lignes(serveur, extrait: str) -> list:
    return [ligne for ligne in serveur["stdout"].splitlines() if extrait in ligne]


def test_chaque_requete_dit_l_organisation_l_utilisateur_l_adresse_et_la_duree(serveur):
    qui = f"org={ORG} user={UTILISATEUR}"
    attendues = {
        f'{IP}:0 {qui} "GET /api/auth/me HTTP/1.1" 200 OK': "moi",
        f'{IP}:0 org=- user=- "GET /api/auth/me HTTP/1.1" 401 Unauthorized': "sans_jeton",
        f'{IP}:0 {qui} "GET /api/projects/{PIECE} HTTP/1.1" 404 Not Found': "autre_ao",
        f'{IP}:0 {qui} "GET /api/files/sign?path=projects/{AO}/dce/{PIECE}-* HTTP/1.1" 200 OK': "signer",
        # La session courte des flux, et une erreur imprévue dont la réponse est écrite hors de l'appli.
        f'{IP}:0 {qui} "GET /api/banc/flux HTTP/1.1" 200 OK': "flux",
        f'{IP}:0 {qui} "GET /api/banc/erreur HTTP/1.1" 500 Internal Server Error': "erreur",
    }
    for ligne, nom in attendues.items():
        trouvees = _lignes(serveur, ligne)
        assert trouvees, (nom, serveur["reponses"][nom].status_code, serveur["stdout"])
        assert all(re.fullmatch(rf"INFO:     {re.escape(ligne)} \d+ ms", t) for t in trouvees), trouvees
    assert len(_lignes(serveur, "401 Unauthorized")) == 2             # sans jeton, et avec un faux


def test_l_ouverture_d_un_fichier_se_lit_avec_son_organisation(serveur):
    assert serveur["reponses"]["voir"].status_code == 404             # le fichier du banc n'existe pas sur le disque
    assert _lignes(serveur, f'{IP}:0 org={ORG} user=- "GET /api/files/view/projects/{AO}/dce/{PIECE}-* HTTP/1.1" 404')
    # Une fausse signature ne prouve aucune organisation : la ligne ne prétend rien.
    assert _lignes(serveur, f'{IP}:0 org=- user=- "GET /api/files/view/projects/{AO}/dce/{PIECE}-* HTTP/1.1" 403')


def test_la_copie_de_toutes_les_donnees_se_lit_avec_son_auteur(serveur):
    assert serveur["reponses"]["archive"].content.startswith(b"PK")
    assert _lignes(serveur, f'{IP}:0 org={ORG} user={UTILISATEUR} "GET /api/files/export HTTP/1.1" 200 OK')
    assert _lignes(serveur, f'{IP}:0 org=- user=- "GET /api/files/export HTTP/1.1" 403')


def _jouer_la_commande_de_la_doc(serveur, dossier: Path, repere: str, valeur: str) -> list:
    """Une commande de docs/DEPLOYMENT.md § 12.2, mot pour mot, sur une copie du journal du banc."""
    doc = (BACKEND.parent / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")
    [commande] = re.findall(rf"^journalctl -u synorix-api --since [^\n]*{repere}[^\n]*$", doc, re.M)
    copie = dossier / "journal.txt"
    copie.write_text(serveur["stdout"], encoding="utf-8")
    commande = re.sub(r"^journalctl [^|]*\|", f"cat {shlex.quote(str(copie))} |", commande).replace(repere, valeur)
    fait = subprocess.run(["bash", "-c", commande], capture_output=True, text=True, timeout=30, check=True)
    return fait.stdout.splitlines()


def test_les_trois_questions_d_une_intrusion_ont_leur_commande(serveur, tmp_path):
    entreprises = dict(reversed(x.split()) for x in _jouer_la_commande_de_la_doc(serveur, tmp_path, "ADRESSE", IP))
    assert int(entreprises[f"org={ORG}"]) >= 7 and int(entreprises["org=-"]) == 4 and len(entreprises) == 2
    adresses = [x.split() for x in _jouer_la_commande_de_la_doc(serveur, tmp_path, "COMPTE", UTILISATEUR)]
    assert [a for _, a in adresses] == [f"{IP}:0"] and int(adresses[0][0]) >= 7
    fichiers = _jouer_la_commande_de_la_doc(serveur, tmp_path, "ENTREPRISE", ORG)
    assert len(fichiers) == 3 and all(PIECE in ligne for ligne in fichiers[:2])      # signé par la personne, puis ouvert
    assert '"GET /api/files/export HTTP/1.1" 200' in fichiers[2]                     # la copie de toutes ses données


def test_rien_au_journal_ne_nomme_un_client_ni_n_ouvre_un_fichier(serveur):
    signature = re.search(r"sig=([0-9a-f]{64})", serveur["adresse"]).group(1)
    tout = serveur["stdout"] + serveur["stderr"]
    for interdit in (EMAIL, "Jean", "Dupont", "URSSAF", signature, signature[:60], "Bearer"):
        assert interdit not in tout, interdit
    # Les erreurs se lisent toujours : le type, l'endroit du code, ce qui a été refusé.
    erreurs = serveur["stderr"]
    assert "banc.metier — Webhook refusé pour [e-mail], pièce « [fichier].pdf », adresse 198.51.100.7" in erreurs
    assert "ValueError: valeur refusée pour [e-mail], pièce « [fichier].pdf »" in erreurs
    assert re.search(r'File ".*tests/banc_journaux\.py", line \d+, in erreur\b', erreurs)
    assert "IntegrityError" in erreurs and "[SQL parameters hidden" in erreurs      # database.py : hide_parameters
    assert re.search(r"^DETAIL: \[masqué\]$", erreurs, re.M)


def test_le_worker_celery_et_ses_taches_passent_par_les_memes_masques():
    """Celery pose ses propres sorties, avec son propre format, au démarrage du worker et du beat."""
    code = (
        "import logging, sys\n"
        "from celery.utils.log import get_task_logger\n"
        "from tasks.check_expiry import celery_app\n"
        "celery_app.log.setup(loglevel='INFO', redirect_stdouts=True)\n"       # ce que font worker et beat
        "logging.getLogger('services.notifications').warning('Envoi refusé pour %s', sys.argv[1])\n"
        "get_task_logger('tasks.veille').error('Pièce illisible : %s', sys.argv[2])\n"
        "print(f'rappel pour {sys.argv[1]}')\n"
        "try:\n    raise ValueError(sys.argv[1])\n"
        "except ValueError:\n    logging.getLogger('services.purge_ao').exception('Purge en échec')\n"
    )
    environnement = {**os.environ, "SENTRY_DSN": "", "DEBUG": "true", "PYTHONDONTWRITEBYTECODE": "1",
                     "SECRET_KEY": "cle-du-banc-" + "k" * 32}
    fait = subprocess.run([sys.executable, "-c", code, EMAIL, FICHIER], cwd=BACKEND, env=environnement,
                          capture_output=True, text=True, timeout=60)
    sortie = fait.stdout + fait.stderr
    assert fait.returncode == 0, sortie
    assert "Envoi refusé pour [e-mail]" in sortie and "Pièce illisible : [fichier].pdf" in sortie
    assert "rappel pour [e-mail]" in sortie and "ValueError: [e-mail]" in sortie
    assert EMAIL not in sortie and "Dupont" not in sortie


def test_un_journal_deja_protege_n_est_pas_masque_deux_fois():
    journal = logging.getLogger("essai.protection")
    sortie = logging.StreamHandler()
    journal.addHandler(sortie)
    try:
        journaux.proteger(journal)
        premier = sortie.formatter
        journaux.proteger(journal)
        assert sortie.formatter is premier
    finally:
        journal.removeHandler(sortie)


def test_hors_d_une_requete_identifier_ne_fait_rien():
    journaux.identifier(ORG, UTILISATEUR)          # tâche planifiée, fil détaché, script : pas de fiche ouverte
    assert journaux._fiche.get() is None


def test_la_configuration_du_journal_nomme_les_deux_formats():
    formats = json.loads((BACKEND / "log_config.json").read_text(encoding="utf-8"))["formatters"]
    assert formats["default"]["()"] == "services.journaux.FormatJournal"
    assert formats["access"]["()"] == "services.journaux.FormatAcces"
