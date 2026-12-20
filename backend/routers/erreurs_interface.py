"""Réception des erreurs de l'interface (``POST /api/erreurs-interface``).

Une erreur d'écran dans le navigateur d'un client arrive au journal du serveur et au suivi des erreurs
(``services/suivi_erreurs.py``) sans service tiers ni script de plus dans le navigateur : la CSP du front reste
``connect-src 'self'``, et ce qui part vers le suivi est décidé à un seul endroit, côté serveur.

Publique (l'erreur peut survenir avant la connexion, ou parce que la session est cassée), donc bornée comme
``/api/csp-rapport`` :
- corps plafonné à 16 Ko, lu par morceaux et abandonné au premier octet de trop ; 413 au-delà ;
- ``application/json`` seulement (415 sinon) ; validé par Pydantic (400 si illisible) ;
- limite de débit par adresse IP, puis plafonds par heure et par jour du suivi pour la famille « interface », à part
  de ceux du serveur : un flot d'erreurs inventées ne couvre jamais les erreurs du serveur ;
- rien de ce qui arrive n'est cru : nom de l'erreur, fonctions et fichiers de la pile réduits à une liste fermée de
  caractères, textes masqués et coupés (``suivi_erreurs.masquer``), adresses réduites à leur chemin ;
- RGPD : ni adresse IP, ni cookie, ni jeton, ni autre en-tête ne sont lus ; du navigateur, la famille et la version
  majeure seulement.
Réponse : 204, sans corps, que le suivi soit allumé ou non (le journal garde toujours une ligne).
"""
import json
import logging
import re
from typing import List, Literal, Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from config import get_settings
from services import suivi_erreurs
from services.rate_limit import limiter

logger = logging.getLogger(__name__)
router = APIRouter()

MAX_CORPS_OCTETS = 16 * 1024
LIMITE_DEBIT = "20/minute"
MAX_CADRES = 50
MAX_LIGNES_COMPOSANTS = 40

# Trois origines : l'écran d'erreur de l'appli (une erreur de rendu), une erreur de script non rattrapée, une promesse
# rejetée sans suite. Le mécanisme est le nom que le service de suivi donne à chacune.
MECANISMES = {"ecran": "react.errorboundary", "script": "onerror", "promesse": "onunhandledrejection"}


class _Signalement(BaseModel):
    model_config = ConfigDict(extra="ignore")
    nom: str = Field("Error", max_length=100)
    message: str = Field("", max_length=2000)
    pile: str = Field("", max_length=8000)
    composants: str = Field("", max_length=4000)
    page: str = Field("", max_length=500)
    origine: Literal["ecran", "script", "promesse"] = "script"


# ─── Valeurs sûres ───────────────────────────────────────────────────────────────────────────

_NOM = re.compile(r"^[A-Za-z_$][\w$]{0,63}$")
_HORS_FONCTION = re.compile(r"[^\w$.<> \[\]*-]")
_HORS_CHEMIN = re.compile(r"[^\w\-./~%@+]")
_HORS_HOTE = re.compile(r"[^a-z0-9.:-]")
_BLANCS = re.compile(r"\s+")
# Caractères de commande, marques invisibles et de sens d'écriture : ni au journal ni au suivi.
_INVISIBLES = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]")
_HORS_COMPOSANT = re.compile(r"[^\w$.<> \[\]*/:()@-]")
_ADRESSE = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s)]+?(?P<position>(?::\d{1,7}){0,2})(?=[\s)]|$)", re.I)
# « at fonction (adresse:ligne:colonne) » ou « at adresse:ligne:colonne » (Chrome, Edge), « fonction@adresse:ligne:colonne »
# (Firefox, Safari).
_CADRE_V8 = re.compile(r"^at (?:(?P<fonction>.+?) \()?(?P<adresse>[^()\s]+?):(?P<ligne>\d{1,7}):(?P<colonne>\d{1,7})\)?$")
_CADRE_GECKO = re.compile(r"^(?P<fonction>[^@]*)@(?P<adresse>.+?):(?P<ligne>\d{1,7}):(?P<colonne>\d{1,7})$")
_NAVIGATEURS = (("Edge", re.compile(r"\bEdg(?:e|A|iOS)?/(\d{1,4})(?!\d)")), ("Opera", re.compile(r"\bOPR/(\d{1,4})(?!\d)")),
                ("Firefox", re.compile(r"\b(?:Firefox|FxiOS)/(\d{1,4})(?!\d)")),
                ("Chrome", re.compile(r"\b(?:Chrome|CriOS)/(\d{1,4})(?!\d)")),
                ("Safari", re.compile(r"\bVersion/(\d{1,4})(?:\.[\d.]*)? (?:Mobile/\w+ )?Safari/")))


def nom_sur(brut: str) -> str:
    """Le nom d'une erreur JavaScript (« TypeError »), ou « Error » s'il n'en a pas la forme."""
    nom = (brut or "").strip()
    return nom if _NOM.match(nom) else "Error"


def texte_sur(brut: str) -> str:
    """Un texte libre sur une seule ligne, sans caractère invisible, masqué et coupé."""
    return suivi_erreurs.masquer(_BLANCS.sub(" ", _INVISIBLES.sub(" ", brut or "")).strip())


def chemin_sur(brut: str, limite: int = 200) -> str:
    """Le chemin d'une adresse : ni hôte, ni paramètres, ni fragment, liste fermée de caractères, masqué."""
    try:
        chemin = urlsplit((brut or "").strip()).path
    except ValueError:
        return "/"
    return suivi_erreurs.masquer(_HORS_CHEMIN.sub("_", chemin)[:limite], limite) if chemin.startswith("/") else "/"


def _hote(parts) -> str:
    """L'hôte d'une adresse et son port, sans les identifiants qu'elle pourrait porter (« nom:secret@hôte »)."""
    try:
        port = parts.port
    except ValueError:
        port = None
    hote = _HORS_HOTE.sub("_", parts.hostname or "")[:100]
    return f"{hote}:{port}" if hote and port else hote


def _hote_du_front() -> str:
    try:
        return _hote(urlsplit(get_settings().FRONTEND_URL or ""))
    except ValueError:
        return ""


def _fichier(adresse: str) -> tuple[str, Optional[str], bool]:
    """(fichier affiché, adresse complète pour notre code, est-ce notre code ?) pour l'adresse d'un cadre de pile.

    Notre code : servi par l'origine du front. Son adresse complète est refaite depuis `FRONTEND_URL` (jamais recopiée),
    pour que le service de suivi puisse un jour y rattacher les cartes de source. Tout autre script (Clerk, Stripe,
    extension du navigateur) garde son hôte devant le chemin."""
    try:
        parts = urlsplit(adresse)
    except ValueError:
        return "?", None, False
    hote = _hote(parts)
    chemin = _HORS_CHEMIN.sub("_", parts.path or "")[:200]
    if not chemin.startswith("/"):                    # « <anonymous> », « native » : jamais la chaîne de requête
        return (chemin or _HORS_CHEMIN.sub("_", parts.scheme)[:200] or "?"), None, False
    front = _hote_du_front()
    if hote and hote == front:
        return chemin, f"{get_settings().FRONTEND_URL.rstrip('/')}{chemin}", True
    return (f"{hote}{chemin}" if hote else chemin), None, False


def cadres_de_pile(pile: str) -> List[dict]:
    """La pile d'une erreur JavaScript en cadres, du plus ancien au plus récent (l'ordre attendu par le suivi)."""
    cadres = []
    for ligne in (pile or "").splitlines():
        ligne = ligne.strip()
        trouve = _CADRE_V8.match(ligne) or _CADRE_GECKO.match(ligne)
        if not trouve:
            continue
        fichier, adresse, a_nous = _fichier(trouve["adresse"])
        cadre = {"filename": fichier, "lineno": int(trouve["ligne"]), "colno": int(trouve["colonne"]), "in_app": a_nous}
        if adresse:
            cadre["abs_path"] = adresse
        if fonction := _HORS_FONCTION.sub("", _BLANCS.sub(" ", trouve["fonction"] or "")).strip()[:80]:
            cadre["function"] = fonction
        cadres.append(cadre)
        if len(cadres) >= MAX_CADRES:
            break
    cadres.reverse()
    return cadres


def _adresse_courte(trouve: re.Match) -> str:
    position = trouve["position"]
    return _fichier(trouve.group(0)[:len(trouve.group(0)) - len(position)])[0] + position


def composants_surs(brut: str) -> str:
    """La pile des composants React, une ligne par composant, chaque adresse réduite à son fichier."""
    lignes = []
    for ligne in (brut or "").splitlines():
        ligne = _HORS_COMPOSANT.sub("", _ADRESSE.sub(_adresse_courte, _BLANCS.sub(" ", ligne).strip()))[:160]
        if ligne:
            lignes.append(ligne)
        if len(lignes) >= MAX_LIGNES_COMPOSANTS:
            break
    return "\n".join(lignes)


def navigateur(agent: str) -> tuple[str, str]:
    """(famille, version majeure) depuis l'en-tête User-Agent, qui n'est ni gardé ni transmis."""
    agent = (agent or "")[:400]
    for famille, motif in _NAVIGATEURS:
        if trouve := motif.search(agent):
            return (famille + " mobile" if "Mobi" in agent else famille), trouve.group(1)
    return "autre", ""


# ─── Lecture bornée du corps ────────────────────────────────────────────────────────────────

async def _lire_corps_borne(request: Request) -> bytes:
    declare = request.headers.get("content-length")
    if declare and declare.isdigit() and int(declare) > MAX_CORPS_OCTETS:
        raise HTTPException(status_code=413, detail="Signalement trop volumineux.")
    morceaux: List[bytes] = []
    total = 0
    async for morceau in request.stream():
        total += len(morceau)
        if total > MAX_CORPS_OCTETS:
            raise HTTPException(status_code=413, detail="Signalement trop volumineux.")
        morceaux.append(morceau)
    return b"".join(morceaux)


def evenement(signalement: _Signalement, agent: str = "") -> dict:
    """L'événement du suivi pour une erreur d'interface : tout y est déjà réduit et masqué."""
    exception = {
        "type": nom_sur(signalement.nom),
        "value": texte_sur(signalement.message),
        "mechanism": {"type": MECANISMES[signalement.origine], "handled": False},
    }
    if cadres := cadres_de_pile(signalement.pile):
        exception["stacktrace"] = {"frames": cadres}
    famille, version = navigateur(agent)
    contextes = {"browser": {"name": famille, "version": version}}
    if composants := composants_surs(signalement.composants):
        contextes["react"] = {"componentStack": composants}
    return {
        "platform": "javascript",
        "level": "error",
        "logger": "interface",
        "exception": {"values": [exception]},
        "request": {"url": chemin_sur(signalement.page)},
        "tags": {"genre": signalement.origine},
        "contexts": contextes,
    }


@router.post("/erreurs-interface", status_code=204)
@limiter.limit(LIMITE_DEBIT)
async def recevoir_erreur_interface(request: Request) -> Response:
    type_contenu = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if type_contenu != "application/json":
        raise HTTPException(status_code=415, detail="Type de contenu non accepté.")
    corps = await _lire_corps_borne(request)
    try:
        signalement = _Signalement.model_validate(json.loads(corps))
    except (ValueError, RecursionError):              # JSON illisible ou trop imbriqué, refus de Pydantic
        raise HTTPException(status_code=400, detail="Signalement illisible.")
    a_envoyer = evenement(signalement, request.headers.get("user-agent") or "")
    erreur = a_envoyer["exception"]["values"][0]
    cadres = (erreur.get("stacktrace") or {}).get("frames") or []
    cadre = next((c for c in reversed(cadres) if c["in_app"]), cadres[-1] if cadres else None)   # le dernier de notre code
    # WARNING, pas ERROR : une ligne ERROR deviendrait à son tour une erreur du serveur dans le suivi.
    logger.warning("Erreur d'interface (%s) : %s : %s ; page=%s fichier=%s navigateur=%s %s",
                   signalement.origine, erreur["type"], erreur["value"], a_envoyer["request"]["url"],
                   f"{cadre['filename']}:{cadre['lineno']}:{cadre['colno']}" if cadre else "?",
                   *a_envoyer["contexts"]["browser"].values())
    suivi_erreurs.envoyer(a_envoyer, "interface")
    return Response(status_code=204)
