"""Journaux du serveur : qui a fait quoi, sans donnée de client (audit de décembre, points 18 et 23).

Après une intrusion ou une erreur d'accès, la première question est « quelles organisations, par qui, depuis quand » :
la réponse conditionne l'information des clients et la notification à la CNIL sous 72 heures. Deux sortes de lignes
arrivent au journal de systemd :

- la ligne d'accès (`FormatAcces`), une par requête : adresse IP, organisation, utilisateur, méthode, chemin, code,
  durée. Un fichier n'y est désigné que par son identifiant, jamais par son nom (« URSSAF Jean Dupont.pdf ») ni par la
  signature qui l'ouvre ;
- toutes les autres (`FormatJournal`, et `proteger` pour Celery) : leur texte et leur pile d'appels passent par les
  mêmes masques que le suivi des erreurs (`masquer`). C'est un filet : une ligne ne cite pas de donnée de client. Elle
  désigne un fichier par `fichier_sans_nom` et une erreur par `motif` (`tests/test_journaux_sans_contenu.py`).

uvicorn charge ce module avant l'appli (`log_config.json`) : il n'importe que la bibliothèque standard et uvicorn.
"""
import logging
import os
import re
import time
import traceback
from contextvars import ContextVar
from copy import copy
from typing import Optional
from urllib.parse import unquote

from uvicorn.logging import AccessFormatter, DefaultFormatter

# httpx écrit au niveau INFO chaque adresse qu'il appelle, paramètres compris : l'adresse d'un siège ou d'un chantier
# (géocodage), un SIRET, l'identifiant d'un compte supprimé.
logging.getLogger("httpx").setLevel(logging.WARNING)

# ─── Masquage des textes libres ──────────────────────────────────────────────────────────────

LONGUEUR_TEXTE = 300       # un message d'exception ou une ligne de journal qui part vers le suivi des erreurs
LONGUEUR_LIGNE = 2000      # une ligne du journal du serveur
_MOTS_D_UN_NOM = 7         # un nom de fichier se reconnaît sur 7 mots au plus (masque ci-dessous)

_FICHIERS = "pdf|docx?|xls[xm]?|ods|odt|pptx?|rtf|csv|txt|zip|rar|7z|png|jpe?g"
# PostgreSQL recopie sous son message la valeur refusée, la ligne entière ou un morceau de la requête, retours à la ligne
# compris : tout part jusqu'à la rubrique suivante, la requête ajoutée par SQLAlchemy ou l'erreur d'après. La marge est
# celle d'un groupe d'exceptions (« | »), forme de toute erreur qui traverse les middlewares.
_MARGE = r"[ \t|+-]*"
_DETAIL_SQL = (
    re.compile(rf"^({_MARGE}(?:DETAIL|CONTEXT|QUERY|LINE \d+)): .*?(?=\n{_MARGE}(?:(?:HINT|DETAIL|CONTEXT|QUERY|LINE \d+): "
               r"|\[SQL: |Traceback |The above |During )|\n?\Z)", re.M | re.S),
    r"\1: [masqué]")
_MASQUES = (
    (re.compile(r"\[parameters: .*", re.S), "[parameters: masqués]"),                      # SQLAlchemy : valeurs liées
    (re.compile(r"input_value=.*?(?=, input_type=|\]|$)", re.S), "input_value=[masqué]"),  # Pydantic : valeur refusée
    # `(?<!…)`, ici et pour les noms de fichiers : la recherche ne part que du début d'un mot. Repartir de chacun de ses
    # caractères coûtait le carré de sa longueur (375 ms pour un mot de 4 000 caractères).
    (re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[e-mail]"),
    (re.compile(r"(?i)\bbearer\s+[\w.~+/=-]+"), "Bearer [jeton]"),
    (re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}(?:\.[\w-]*)?"), "[jeton]"),                    # jeton de session (JWT)
    (re.compile(r"\b(?:sk|pk|rk|whsec)[-_][\w-]{12,}"), "[clé]"),                          # clés des fournisseurs
    (re.compile(r"(?i)([?&](?:sig|signature|token|jeton|exp|key|cle)=)[^&\s\"']+"), r"\1[masqué]"),
    (re.compile(rf"(?i)(['\"«]\s?)[^'\"«»\n]+\.({_FICHIERS})(?=\s?['\"»])"), r"\1[fichier].\2"),  # nom de fichier cité
    # Nom d'un fichier déposé, hors guillemets : son dernier mot, et ceux d'avant tant qu'ils commencent par une
    # majuscule ou un chiffre (« URSSAF Jean Dupont.pdf »).
    (re.compile(rf"(?<![^\s/\\\"'«»()])(?:[A-ZÀ-ÖØ-Þ0-9][^\s/\\\"'«»()]*[ \u00a0]){{0,6}}[^\s/\\\"'«»()]+"
                rf"\.(?i:({_FICHIERS}))\b"), r"[fichier].\1"),
    # SIREN, SIRET, téléphone, IBAN ; une adresse IP n'en est pas un.
    (re.compile(r"((?<![\w.-])(?:\d{1,3}\.){3}\d{1,3}(?![\w-]|\.\d))|(?<![\w-])(?:\+?\d[ .]?){9,}(?![\w-])"),
     lambda trouve: trouve.group(1) or "[numéro]"),
)
_ADRESSES_IP = (
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "[adresse IP]"),
    (re.compile(r"(?i)\b(?:[0-9a-f]{1,4}:){3,7}[0-9a-f]{1,4}\b"), "[adresse IP]"),
)
_MASQUES_SUIVI = (_DETAIL_SQL, *_MASQUES[:-1], *_ADRESSES_IP, _MASQUES[-1])


def _appliquer(texte: str, masques, limite: int) -> str:
    """Le texte masqué, coupé à `limite` caractères. Une erreur SQL peut peser des mégaoctets : les masques ne lisent pas
    beaucoup plus que ce qui sera gardé. Les derniers mots lus sont alors retirés, car la coupe a pu tomber au milieu
    d'un nom ou d'une adresse, que son masque ne reconnaîtrait plus."""
    fenetre = 2 * limite + 200
    propre = texte if len(texte) <= fenetre else "".join(texte[:fenetre].rsplit(maxsplit=_MOTS_D_UN_NOM)[:1])
    for motif, remplacement in masques:
        propre = motif.sub(remplacement, propre)
    if len(propre) > limite:
        return propre[:limite] + "…"
    return propre if len(texte) <= fenetre else propre + "…"


def masquer(texte, limite: int = LONGUEUR_TEXTE) -> str:
    """Un texte libre sans ce qui désigne une personne ou ouvre un accès (adresse e-mail ou IP, numéro long, jeton, clé,
    signature d'adresse, nom de fichier déposé, valeurs d'une requête SQL), coupé à `limite` caractères."""
    return _appliquer(str(texte or ""), _MASQUES_SUIVI, limite)


def masquer_journal(texte: str) -> str:
    """Les mêmes masques, ligne par ligne (la suite d'une pile d'appels survit à une ligne masquée). Les adresses IP
    restent : l'origine d'une signature refusée ou d'une attaque se lit ici, et la ligne d'accès les porte déjà."""
    texte = _DETAIL_SQL[0].sub(_DETAIL_SQL[1], texte)
    return "\n".join(_appliquer(ligne, _MASQUES, LONGUEUR_LIGNE) for ligne in texte.split("\n"))


class FormatJournal(DefaultFormatter):
    """Format des lignes de l'appli et d'uvicorn (`log_config.json`)."""

    def format(self, record: logging.LogRecord) -> str:
        return masquer_journal(super().format(record))


class _FormatProtege(logging.Formatter):
    """Un format existant, dont la sortie est masquée."""

    def __init__(self, format_d_origine: Optional[logging.Formatter]):
        super().__init__()
        self._origine = format_d_origine or logging.Formatter()

    def format(self, record: logging.LogRecord) -> str:
        return masquer_journal(self._origine.format(record))


def proteger(journal: logging.Logger) -> None:
    """Masque ce qu'écrivent les sorties d'un journal qui a son propre format (Celery pose les siennes)."""
    for sortie in journal.handlers:
        if not isinstance(sortie.formatter, (FormatJournal, _FormatProtege)):
            sortie.setFormatter(_FormatProtege(sortie.formatter))


# ─── Dire une erreur, un fichier, un mot, sans citer un client ───────────────────────────────

_CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + os.sep
_API_LISIBLES = ("anthropic", "stripe")


def _texte_lisible(exc: BaseException) -> str:
    """Le texte d'une erreur quand il dit la cause sans pouvoir citer un client : la réponse des API de l'IA et du
    paiement (clé refusée, crédit épuisé), et ce que la base oppose à la connexion elle-même (arrêtée, disque plein)."""
    if type(exc).__module__.split(".")[0] in _API_LISIBLES:
        return masquer(exc, 500)
    if not hasattr(exc, "orig") and any(c.__name__ == "OperationalError" for c in type(exc).__mro__):
        return masquer(str(exc).strip().split("\n")[0])
    return ""


def _dire(exc: BaseException) -> str:
    dits = [type(exc).__name__]
    dits += [f"{os.path.basename(cadre.f_code.co_filename)}:{ligne}"
             for cadre, ligne in traceback.walk_tb(exc.__traceback__)
             if cadre.f_code.co_filename.startswith(_CODE) and "site-packages" not in cadre.f_code.co_filename][-1:]
    if isinstance(exc, OSError) and exc.strerror:
        dits.append(exc.strerror)
    if code := getattr(getattr(exc, "response", None), "status_code", None) or getattr(exc, "smtp_code", None):
        dits.append(f"code {code}")
    diag = getattr(exc, "diag", None)
    dits += [str(nom) for nom in (getattr(diag, "constraint_name", None), getattr(diag, "table_name", None)) if nom]
    if texte := _texte_lisible(exc):
        dits.append(texte)
    return " ; ".join(dits)


def motif(exc: BaseException) -> str:
    """Ce qu'une ligne de journal dit d'une erreur. Son texte peut citer un fichier, une adresse, une ligne de la base :
    restent son type, l'endroit du code, le libellé du système, le code d'une réponse HTTP ou SMTP, la contrainte et la
    table que la base a opposées, les textes de `_texte_lisible`, et les causes qu'on lui a données (deux au plus)."""
    maillons, suivante = [], exc
    while suivante is not None and len(maillons) < 3:
        maillons.append(_dire(suivante))
        suivante = suivante.__cause__ or getattr(suivante, "orig", None)    # SQLAlchemy : l'erreur du pilote de la base
    return " ; cause : ".join(maillons)


def mot_cle(valeur) -> str:
    """Un mot que le modèle a inventé (clé hors schéma, catégorie inconnue), s'il a la forme d'un identifiant."""
    return valeur if isinstance(valeur, str) and re.fullmatch(r"[a-z0-9_]{1,40}", valeur) else "[texte]"


# ─── Ligne d'accès : qui, quoi, quand ────────────────────────────────────────────────────────

_fiche: ContextVar[Optional[dict]] = ContextVar("fiche_de_requete", default=None)


class FicheDeRequete:
    """Middleware ASGI pur, le plus à l'extérieur de l'appli : ouvre la fiche que `identifier` remplit et que la ligne
    d'accès relit. La fiche est un objet partagé : une dépendance synchrone tourne dans un autre fil, avec sa copie du
    contexte mais la même fiche. Elle reste ouverte après une erreur : la réponse 500 est écrite plus à l'extérieur."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            _fiche.set({"debut": time.perf_counter()})
        await self.app(scope, receive, send)


def identifier(organisation, utilisateur=None) -> None:
    """Dit pour qui la requête en cours est faite : des identifiants, rien d'autre. Sans effet hors d'une requête."""
    fiche = _fiche.get()
    if fiche is not None:
        fiche["org"], fiche["user"] = organisation, utilisateur


_IDENTIFIANT = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
# « dpgf_remplie » : plus rien n'y est rangé depuis la migration 0044, les fichiers déjà là y restent.
_DOSSIER = re.compile(rf"(?:projects|organizations|vault|fiches|dce|dpgf_remplie|completed|\.\.?|{_IDENTIFIANT})")
_DEBUT_DE_FICHIER = re.compile(rf"{_IDENTIFIANT}(?=[-_])")
_MAX_DOSSIERS = 12


def fichier_sans_nom(chemin) -> str:
    """Un fichier déposé, désigné par ses dossiers et son identifiant, qui suffisent à le retrouver ; « * » pour le reste.

    `/srv/…/uploads/projects/<ao>/<id>-URSSAF Dupont.pdf` → `projects/<ao>/<id>-*`"""
    *dossiers, fichier = [m for m in str(chemin).split("/") if m] or [""]
    if "uploads" in dossiers:
        dossiers = dossiers[dossiers.index("uploads") + 1:]
    gardes = [d if _DOSSIER.fullmatch(d) else "*" for d in dossiers[:_MAX_DOSSIERS]]
    debut = _DEBUT_DE_FICHIER.match(fichier)
    return "/".join([*gardes, f"{debut.group(0)}-*" if debut else "*"])


_FICHIER_SERVI = re.compile(r"/+api/+files/+(sign|view)\b(.*)", re.S)
_EXPORT = "/api/files/export"      # toutes les données d'une entreprise : sa ligne se reconnaît, sans sa signature


def chemin_sans_nom(chemin: str) -> str:
    """Le chemin d'une requête, tel qu'il peut être gardé des mois. Seules les adresses de fichiers portent un nom et une
    signature : il en reste ce que garde `fichier_sans_nom`.

    `/api/files/view/projects/<ao>/<id>-URSSAF%20Dupont.pdf?org=…&sig=…` → `/api/files/view/projects/<ao>/<id>-*`"""
    if chemin.startswith(f"{_EXPORT}?"):
        return _EXPORT
    trouve = _FICHIER_SERVI.match(chemin)
    if not trouve:
        return "/api/files/*" if "/files/" in chemin or "sig=" in chemin else chemin
    route, reste = trouve.groups()
    # `sign` reçoit le chemin du fichier en paramètre, `view` dans son adresse ; encodé une fois, ou deux par le front.
    reste = unquote(unquote(reste.split("path=", 1)[-1] if route == "sign" else reste.split("?", 1)[0]))
    return f"/api/files/{route}{'?path=' if route == 'sign' else '/'}{fichier_sans_nom(reste)}"


class FormatAcces(AccessFormatter):
    """La ligne d'accès d'uvicorn (`log_config.json`), avec l'organisation, l'utilisateur et la durée avant réponse en
    millisecondes ; « - » quand la requête n'est au nom de personne (page publique, jeton refusé, webhook)."""

    def formatMessage(self, record: logging.LogRecord) -> str:
        adresse, methode, chemin, version, statut = record.args
        fiche = _fiche.get() or {}
        ligne = copy(record)
        ligne.args = (adresse, methode, chemin_sans_nom(chemin), version, statut)
        ligne.org = fiche.get("org") or "-"
        ligne.user = fiche.get("user") or "-"
        ligne.duree_ms = round((time.perf_counter() - fiche["debut"]) * 1000) if "debut" in fiche else "-"
        return super().formatMessage(ligne)
