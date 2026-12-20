"""Suivi des erreurs : les erreurs du serveur et de l'interface partent vers un service compatible Sentry (audit de
décembre, point 18 : une panne d'analyse ou de mémoire en production n'alertait personne).

Éteint tant que `SENTRY_DSN` est vide : le SDK n'est alors pas même importé. Allumé, il couvre l'API (routes et fils
détachés d'analyse et de mémoire), le worker et le beat : toute exception non rattrapée, toute réponse 5xx et toute
ligne de journal de niveau ERROR. Le journal du serveur reste le relevé complet ; ici, c'est l'alerte.

Ce qui part est décidé dans ce fichier, pas par les réglages par défaut du SDK (depuis sa version 3 ils envoient les
variables locales, donc les jetons et les cookies de la requête, les corps, l'identité de l'utilisateur et le contenu
des appels à l'IA) :

- des erreurs seulement : ni traces de performance, ni journaux, ni sessions, ni fil d'Ariane (quota du service, et
  le journal porte encore des données de clients) ;
- d'une requête, la méthode et le chemin ; jamais la chaîne de requête (signature des adresses de fichiers), les
  en-têtes, les cookies, le corps ni l'adresse IP ; de l'utilisateur, l'identifiant de son organisation ;
- l'événement est reconstruit champ par champ (`reduire`) : un champ que le SDK ajoutera demain ne part pas ;
- les textes libres (message d'une exception, ligne de journal) sont masqués et coupés (`masquer`) ;
- une même erreur part au plus 5 fois par heure et 10 fois par jour (MAX_PAR_ERREUR), et l'ensemble a un plafond par
  heure et par jour (PLAFONDS) : une panne en boucle ne vide pas le quota du mois. Ces plafonds sont comptés dans
  Redis, donc communs à l'API, au worker, à ses processus enfants et au beat, et gardés d'un redémarrage à l'autre ;
  Redis muet, chaque processus applique les mêmes plafonds à lui seul. Les erreurs d'interface, que n'importe qui
  peut envoyer, ont leur propre plafond : elles ne prennent jamais la place de celles du serveur.
"""
import hashlib
import logging
import re
import threading
import time
from collections import deque
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from config import get_settings

logger = logging.getLogger(__name__)

_HEURE, _JOUR = 3600, 86400
# Envois au plus par fenêtre (secondes) : pour un même endroit du code, puis par famille. Au pire, 160 événements
# partent par jour, 4 960 en un mois de 31 jours : sous les 5 000 erreurs mensuelles de l'offre gratuite du service
# (lu le 20/12/2026).
MAX_PAR_ERREUR = ((_HEURE, 5), (_JOUR, 10))
PLAFONDS = {
    "serveur": ((_HEURE, 60), (_JOUR, 100)),
    "interface": ((_HEURE, 20), (_JOUR, 60)),
}
LONGUEUR_TEXTE = 300      # un message d'exception ou une ligne de journal, après masquage
_ERREURS_SUIVIES = 512    # endroits du code gardés en mémoire pour le plafond
DELAI_REDIS_S = 0.5       # pour la connexion, puis pour la réponse : l'erreur n'attend jamais plus
PAUSE_REDIS_S = 60        # après un échec de Redis, ce processus compte seul pendant une minute

_actif = False


class ErreurVolontaire(RuntimeError):
    """Levée exprès par l'essai de la chaîne d'alerte (`POST /api/ops/erreur-volontaire`) : la voir arriver chez le
    service de suivi prouve que le suivi est branché."""

# ─── Masquage des textes libres ──────────────────────────────────────────────────────────────

_FICHIERS = "pdf|docx?|xlsx?|ods|odt|pptx?|rtf|csv|txt|zip|rar|7z|png|jpe?g"
_MASQUES = (
    (re.compile(r"\[parameters: .*", re.S), "[parameters: masqués]"),                      # SQLAlchemy : valeurs liées
    (re.compile(r"input_value=.*?(?=, input_type=|\]|$)", re.S), "input_value=[masqué]"),  # Pydantic : valeur refusée
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[e-mail]"),
    (re.compile(r"(?i)\bbearer\s+[\w.~+/=-]+"), "Bearer [jeton]"),
    (re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}(?:\.[\w-]*)?"), "[jeton]"),                    # jeton de session (JWT)
    (re.compile(r"\b(?:sk|pk|rk|whsec)[-_][\w-]{12,}"), "[clé]"),                          # clés des fournisseurs
    (re.compile(r"(?i)([?&](?:sig|signature|token|jeton|exp|key|cle)=)[^&\s\"']+"), r"\1[masqué]"),
    (re.compile(rf"(?i)(['\"«]\s?)[^'\"«»\n]+\.({_FICHIERS})(?=\s?['\"»])"), r"\1[fichier].\2"),  # nom de fichier cité
    # Nom d'un fichier déposé, hors guillemets : son dernier mot, et ceux d'avant tant qu'ils commencent par une
    # majuscule ou un chiffre (« URSSAF Jean Dupont.pdf »).
    (re.compile(rf"(?:[A-ZÀ-ÖØ-Þ0-9][^\s/\\\"'«»()]*[ \u00a0]){{0,6}}[^\s/\\\"'«»()]+\.(?i:({_FICHIERS}))\b"),
     r"[fichier].\1"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "[adresse IP]"),
    (re.compile(r"(?i)\b(?:[0-9a-f]{1,4}:){3,7}[0-9a-f]{1,4}\b"), "[adresse IP]"),
    (re.compile(r"(?<![\w-])(?:\+?\d[ .]?){9,}(?![\w-])"), "[numéro]"),                    # SIREN, SIRET, téléphone, IBAN
)


def masquer(texte, limite: int = LONGUEUR_TEXTE) -> str:
    """Un texte libre sans ce qui désigne une personne ou ouvre un accès (adresse e-mail, numéro long, jeton, clé,
    signature d'adresse, nom de fichier déposé, valeurs d'une requête SQL), coupé à `limite` caractères."""
    propre = str(texte or "")
    for motif, remplacement in _MASQUES:
        propre = motif.sub(remplacement, propre)
    return propre if len(propre) <= limite else propre[:limite] + "…"


# ─── Réduction d'un événement à une liste fermée de champs ──────────────────────────────────

_CHAMPS = ("event_id", "timestamp", "level", "platform", "logger", "transaction", "release", "environment",
           "server_name", "fingerprint", "sdk")
_CHAMPS_CADRE = ("filename", "abs_path", "module", "function", "lineno", "colno", "in_app",
                 "pre_context", "context_line", "post_context")
_CHAMPS_MECANISME = ("type", "handled", "exception_id", "parent_id", "source", "is_exception_group")
_ETIQUETTES = ("role", "org", "genre")
_CONTEXTES = {"browser": ("name", "version"), "react": ("componentStack",)}   # erreurs d'interface seulement


def _pile(pile) -> Optional[dict]:
    """Une pile d'appels sans les variables locales : l'endroit du code et ses lignes de source."""
    cadres = [{c: cadre[c] for c in _CHAMPS_CADRE if c in cadre}
              for cadre in ((pile or {}).get("frames") or []) if isinstance(cadre, dict)]
    return {"frames": cadres} if cadres else None


def reduire(event: dict) -> dict:
    """L'événement tel qu'il part : seuls les champs nommés ici, textes libres masqués."""
    propre = {c: event[c] for c in _CHAMPS if event.get(c) is not None}
    if propre.get("transaction"):
        propre["transaction"] = masquer(propre["transaction"])
    exceptions = []
    for exc in ((event.get("exception") or {}).get("values") or []):
        une = {"type": exc.get("type"), "value": masquer(exc.get("value"))}
        if exc.get("module"):
            une["module"] = exc["module"]
        if isinstance(exc.get("mechanism"), dict):
            une["mechanism"] = {c: exc["mechanism"][c] for c in _CHAMPS_MECANISME if c in exc["mechanism"]}
        if (pile := _pile(exc.get("stacktrace"))) is not None:
            une["stacktrace"] = pile
        exceptions.append(une)
    if exceptions:
        propre["exception"] = {"values": exceptions}
    fils = [{"stacktrace": pile, "crashed": bool(fil.get("crashed")), "current": bool(fil.get("current"))}
            for fil in ((event.get("threads") or {}).get("values") or [])
            if isinstance(fil, dict) and (pile := _pile(fil.get("stacktrace"))) is not None]
    if fils:
        propre["threads"] = {"values": fils}
    journal = event.get("logentry") if isinstance(event.get("logentry"), dict) else {}
    if texte := (journal.get("formatted") or journal.get("message") or event.get("message")):
        propre["logentry"] = {"formatted": masquer(texte)}
    requete = event.get("request") if isinstance(event.get("request"), dict) else {}
    if requete.get("url"):
        propre["request"] = {"url": masquer(urlsplit(str(requete["url"])).path)}   # ni hôte, ni requête, ni fragment
        if requete.get("method"):
            propre["request"]["method"] = requete["method"]
    etiquettes = event.get("tags") if isinstance(event.get("tags"), dict) else {}
    if gardees := {c: str(etiquettes[c])[:64] for c in _ETIQUETTES if etiquettes.get(c) is not None}:
        propre["tags"] = gardees
    contextes = event.get("contexts") if isinstance(event.get("contexts"), dict) else {}
    gardes = {nom: {c: masquer(contextes[nom][c], 4000) for c in champs if contextes[nom].get(c) is not None}
              for nom, champs in _CONTEXTES.items() if isinstance(contextes.get(nom), dict)}
    if gardes := {nom: valeurs for nom, valeurs in gardes.items() if valeurs}:
        propre["contexts"] = gardes
    return propre


# ─── Plafonds ────────────────────────────────────────────────────────────────────────────────

_verrou = threading.Lock()
_envois: dict = {}                                    # endroit du code -> instants des envois de la journée
_par_famille: dict = {famille: deque() for famille in PLAFONDS}
_redis_muet_jusqu_a = 0.0


def _cle(event: dict, hint: dict) -> tuple:
    """L'endroit du code d'où vient l'erreur : la ligne de journal, sinon le dernier cadre de notre code."""
    ligne = (hint or {}).get("log_record")
    valeurs = (event.get("exception") or {}).get("values") or []
    if ligne is not None and not valeurs:
        return ("journal", getattr(ligne, "pathname", ""), getattr(ligne, "lineno", 0))
    derniere = valeurs[-1] if valeurs else {}
    cadres = ((derniere.get("stacktrace") or {}).get("frames") or [])
    cadre = next((c for c in reversed(cadres) if c.get("in_app")), cadres[-1] if cadres else {})
    return (event.get("platform"), derniere.get("type") or event.get("logger"),
            cadre.get("abs_path") or cadre.get("filename"), cadre.get("function"), cadre.get("lineno"), cadre.get("colno"))


def _sous(instants, fenetres, instant: float) -> bool:
    return all(sum(1 for t in instants if t > instant - fenetre) < maximum for fenetre, maximum in fenetres)


def laisser_passer(cle: tuple, famille: str = "serveur", maintenant: Optional[float] = None) -> bool:
    """Vrai si cette erreur peut encore partir de ce processus (et la compte) : ni son endroit du code ni sa famille
    n'y ont atteint leur plafond."""
    instant = time.monotonic() if maintenant is None else maintenant
    with _verrou:
        de_la_famille, file = _par_famille[famille], _envois.get(cle)
        for instants in (de_la_famille, file):
            while instants and instants[0] <= instant - _JOUR:
                instants.popleft()
        if not (_sous(de_la_famille, PLAFONDS[famille], instant) and _sous(file or (), MAX_PAR_ERREUR, instant)):
            return False
        if file is None:
            if len(_envois) >= _ERREURS_SUIVIES:      # ne restent que les endroits vus dans la journée
                for ancienne in [c for c, f in _envois.items() if not f or f[-1] <= instant - _JOUR]:
                    del _envois[ancienne]
            file = _envois[cle] = deque()
        file.append(instant)
        de_la_famille.append(instant)
        return True


# Compte et vérifie d'un seul geste : deux processus ne passent jamais ensemble sous le même plafond.
_SCRIPT_PLAFONDS = """
for i, cle in ipairs(KEYS) do
  if tonumber(redis.call('GET', cle) or '0') >= tonumber(ARGV[i]) then return 0 end
end
for i, cle in ipairs(KEYS) do
  redis.call('INCR', cle)
  redis.call('EXPIRE', cle, ARGV[#KEYS + i])
end
return 1
"""


def plafond_commun(cle: tuple, famille: str = "serveur", maintenant: Optional[float] = None) -> bool:
    """Vrai si cette erreur reste sous les plafonds comptés dans Redis (et l'y compte). Ils sont communs à tous les
    processus et survivent à un redémarrage : une API qui redémarre en boucle sur la même erreur ne repart pas de
    zéro. Redis muet : vrai, les plafonds du processus s'appliquent seuls."""
    global _redis_muet_jusqu_a
    if time.monotonic() < _redis_muet_jusqu_a:
        return True
    client = None
    try:
        import redis
        instant = time.time() if maintenant is None else maintenant
        lieu = hashlib.sha256(repr(cle).encode("utf-8", "replace")).hexdigest()[:16]
        fenetres = ([(famille, f, m) for f, m in PLAFONDS[famille]] + [(f"lieu:{lieu}", f, m) for f, m in MAX_PAR_ERREUR])
        cles = [f"synorix:suivi:{nom}:{fenetre}:{int(instant // fenetre)}" for nom, fenetre, _ in fenetres]
        client = redis.Redis.from_url(get_settings().REDIS_URL, socket_connect_timeout=DELAI_REDIS_S,
                                      socket_timeout=DELAI_REDIS_S)
        return bool(client.eval(_SCRIPT_PLAFONDS, len(cles), *cles, *(m for _, _, m in fenetres),
                                *(2 * f for _, f, _ in fenetres)))
    except Exception:  # noqa: BLE001 — Redis arrêté, plein ou mal réglé : jamais d'erreur dans le chemin de l'erreur
        _redis_muet_jusqu_a = time.monotonic() + PAUSE_REDIS_S
        return True
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass


def avant_envoi(event: dict, hint: dict) -> Optional[dict]:
    """Dernier passage avant le réseau (`before_send`) : plafonds du processus, plafonds communs, puis réduction.
    Un événement illisible ne part pas."""
    try:
        famille = "interface" if event.get("platform") == "javascript" else "serveur"
        cle = _cle(event, hint)
        return reduire(event) if laisser_passer(cle, famille) and plafond_commun(cle, famille) else None
    except Exception:  # noqa: BLE001 — jamais d'envoi brut, jamais d'erreur dans le chemin de l'erreur
        return None


# ─── Allumage ────────────────────────────────────────────────────────────────────────────────

def version_deployee(depot: Optional[Path] = None) -> Optional[str]:
    """Le commit déployé, lu dans `.git` sans lancer git : le service ne tourne pas sous le compte qui possède le
    dépôt, et git refuse alors de répondre."""
    depot = depot or Path(__file__).resolve().parents[2] / ".git"
    try:
        tete = (depot / "HEAD").read_text(encoding="ascii").strip()
        if tete.startswith("ref: "):
            ref = tete[5:].strip()
            fichier = depot / ref
            if fichier.is_file():
                tete = fichier.read_text(encoding="ascii").strip()
            else:
                tete = next((ligne.split()[0] for ligne in (depot / "packed-refs").read_text(encoding="ascii").splitlines()
                             if ligne.endswith(" " + ref)), "")
    except (OSError, ValueError):
        return None
    return tete if re.fullmatch(r"[0-9a-f]{40}", tete) else None


_COLLECTE_FERMEE = {
    "user_info": False,
    "cookies": {"mode": "off"},
    "http_headers": {"request": {"mode": "off"}},
    "http_bodies": [],
    "url_query_params": {"mode": "off"},
    "graphql": {"document": False, "variables": False},
    "gen_ai": {"inputs": False, "outputs": False},
    "mcp": {"inputs": False, "outputs": False},
    "database_query_data": False,
    "queues": False,
    "stack_frame_variables": False,
}


def actif() -> bool:
    return _actif


def initialiser(role: str) -> bool:
    """Allume le suivi pour ce processus (`api`, `worker` ou `beat`) si `SENTRY_DSN` est posé. Ne lève jamais : une
    adresse mal copiée ne doit pas empêcher le produit de démarrer."""
    global _actif
    dsn = (get_settings().SENTRY_DSN or "").strip()
    if _actif or not dsn:
        return _actif
    try:
        import sentry_sdk
        from sentry_sdk.integrations.argv import ArgvIntegration
        from sentry_sdk.integrations.logging import LoggingIntegration
        from sentry_sdk.integrations.modules import ModulesIntegration
        from sentry_sdk.integrations.stdlib import StdlibIntegration

        # Une ligne ERROR du journal devient un événement ; rien d'autre du journal ne part (ni fil d'Ariane, ni journaux).
        integrations = [LoggingIntegration(level=None, breadcrumb_level=None, event_level=logging.ERROR)]
        if role == "api":
            from sentry_sdk.integrations.fastapi import FastApiIntegration
            from sentry_sdk.integrations.starlette import StarletteIntegration
            integrations += [StarletteIntegration(), FastApiIntegration()]
        else:
            from sentry_sdk.integrations.celery import CeleryIntegration
            integrations.append(CeleryIntegration(propagate_traces=False))
        sentry_sdk.init(
            dsn=dsn,
            environment="developpement" if get_settings().DEBUG else "production",
            release=version_deployee(),
            integrations=integrations,
            # Seules les intégrations nommées ici : celles que le SDK allumerait seul lisent les appels à l'IA, les
            # requêtes SQL et HTTP sortantes. Stdlib ajoute des en-têtes aux appels sortants et des variables aux
            # processus lancés (LibreOffice, PDFium) ; Argv envoie la ligne de commande, Modules la liste des paquets.
            auto_enabling_integrations=False,
            disabled_integrations=[StdlibIntegration, ArgvIntegration, ModulesIntegration],
            data_collection=_COLLECTE_FERMEE,
            max_breadcrumbs=0,
            max_request_body_size="never",
            auto_session_tracking=False,
            send_client_reports=False,
            trace_propagation_targets=[],
            before_send=avant_envoi,
            debug=False,                 # sinon lus dans l'environnement (SENTRY_DEBUG, SENTRY_SPOTLIGHT) : le second
            spotlight=False,             # copie chaque événement, avant réduction, vers une autre adresse
            # Réglage relu : erreurs seulement, par choix. Le SDK cesse de proposer traces et journaux aux assistants de code.
            _experiments={"agent_setup_complete": True},
        )
        sentry_sdk.get_global_scope().set_tag("role", role)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Suivi des erreurs : éteint, SENTRY_DSN ou SDK inutilisable (%s)", type(exc).__name__)
        return False
    _actif = True
    logger.info("Suivi des erreurs : allumé (%s)", role)
    return True


def marquer_organisation(org_id) -> None:
    """Rattache les erreurs de la requête en cours à une organisation (son identifiant, rien d'autre)."""
    if _actif:
        import sentry_sdk
        sentry_sdk.set_tag("org", str(org_id))


def envoyer(evenement: dict, role: str) -> bool:
    """Envoie un événement construit à la main (erreur d'interface). Il part hors de tout contexte : rien de la
    requête qui le porte (chemin, organisation) ne s'y ajoute ; le plafond et la réduction s'appliquent."""
    if not _actif:
        return False
    import sentry_sdk
    etiquettes = {**(evenement.get("tags") or {}), "role": role}
    return sentry_sdk.get_client().capture_event({**evenement, "tags": etiquettes}) is not None
