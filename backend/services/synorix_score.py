"""
Synorix Score go/no-go (C18) — déterministe, 0 € API, AUCUN LLM.

Croisement factuel : exigences extraites du DCE × profil de l'entreprise
(Mon entreprise + coffre-fort). Quatre composantes, chacune ok/warning/ko/
non_evaluable + explication factuelle + source ; `profil` : le point a été
comparé à ce que l'entreprise a rempli.

1.7 — Aucun critère de prix : la composante « pondération prix / technique »
(qui commentait le poids du prix) est retirée ; la fiche de décision montre
des conditions vérifiées et laisse la décision au patron.

Règles d'honnêteté :
  • Profil incomplet → composante "non_evaluable", EXCLUE du score (jamais
    pénalisante à tort) avec action « compléter mon profil ».
  • Le verdict lit le contrat et le profil — il ne commente JAMAIS le prix
    de l'utilisateur ni ne donne de conseil de chiffrage.
"""
import re
import unicodedata
from datetime import date
from typing import List, Optional

from services.accords import mot
from services.equipe_dossier import CERTIFICATS_A_CODES, SS3, SS4, codes_non_ecrits, habilitations_citees, intitule_du_certificat, nom_du_certificat
from services.heure_paris import aujourdhui
from services.mots_cles import motif
from services.pieces_demandees import AU_CHOIX, CAPACITES_TIERS, GROUPEMENT, SOUS_TRAITANCE
from services.vault_classifier import current_document_status

# Poids des composantes dans le score /100 (pondération simple).
_WEIGHTS = {"ca": 25, "qualifications": 25, "delai": 20, "penalites": 10}
_STATUS_POINTS = {"ok": 1.0, "warning": 0.5, "ko": 0.0}

_QUAL_KEYWORDS = {
    "qualibat": motif(["qualibat"]),
    "qualifelec": motif(["qualifelec"]),
    "fntp": motif(["fntp"]),
    "rge": motif(["rge", "reconnu garant de l'environnement"]),
    "caces": motif(["caces"]),
    # « Diagnostic amiante », « lot 1 désamiantage » : le mot seul ne demande aucune qualification.
    "amiante_ss3": SS3,
    # « Amiante SS3 » n'est pas la SS4 : le retrait, et non l'intervention.
    # Aucun certificat d'État ne l'atteste : « la compétence de dépollution plomb », « son habilitation à intervenir en contexte plomb ».
    "plomb": re.compile(r"\b(?:competences?|qualifications?|habilitations?|certifi(?:e|cat|cation)s?|formations?)\b[^.;]{0,60}\bplomb\b(?! doux)"),
    "amiante_ss4": re.compile(rf"{SS4.pattern}|^(?!.*(?:{SS3.pattern})).*\b(?:formations?|habilitations?|attestations? de (?:competence|formation))\b[^.;]{{0,40}}\bamiante\b"),
}
# Ce que seul un sous-traitant, un cotraitant ou un tiers remettrait n'est pas exigé de l'entreprise.
_POUR_UN_AUTRE = frozenset({SOUS_TRAITANCE, GROUPEMENT, CAPACITES_TIERS})
# « Qualibat 2112 ou trois références analogues » : sans le certificat, l'offre se défend autrement.
_AUTREMENT = re.compile(r"\bequivalen|\btout (?:autre )?moyen|\bou (?:\w+ |d.){0,4}(?:references?|certificats?|attestations?|justificatifs?)\b")
_QUAL_LABELS = {"qualibat": "Qualibat", "qualifelec": "Qualifelec", "fntp": "FNTP", "rge": "RGE", "caces": "CACES", "amiante_ss3": "Amiante SS3",
                "amiante_ss4": "Amiante SS4", "plomb": "Dépollution plomb"}

# Le coffre-fort n'a pas de type pour celles-ci : le nom du fichier, ou la qualification déclarée avec lui, le dit.
_SANS_TYPE = ("qualifelec", "fntp", "plomb")
_AMIANTE = ("amiante_ss3", "amiante_ss4")
# Les autres que nomme une pièce demandée : « Qualification OPQIBI 1901 », « Certificat Qualipaysage ». « Certificats de qualification
# professionnelle » n'en nomme aucune.
_NOM_PROPRE = re.compile(r"\b(?!BTP\b|DCE\b|CCTP\b|CCAP\b|DC\d)[A-Z][A-Z0-9]{2,}\b|\bQuali(?!fi|t|dad)\w{3,}|\bQualit['’]\w+")
_GRANDS_MOTS = re.compile(r"[a-z]{4,}")

_CA_REQ_RE = re.compile(r"\bchiffres?\s+d\W{0,2}affaires")
_CA_MINIMUM_RE = re.compile(r"\bminim(?:um|al)|\bau moins egal|\bsuperieur|\bseuil\b|\bplancher\b|\bfois le (?:montant|marche)")
_AMOUNT_RE = re.compile(r'(\d{1,3}(?:[  .]\d{3})+|\d{4,})\s*(?:€|euros?)', re.IGNORECASE)
_MULTIPLIER_RE = re.compile(r'(\d(?:[.,]\d)?)\s*fois\s+le\s+montant', re.IGNORECASE)
_PENALTY_AMOUNT_RE = re.compile(r'(\d[\d\s .,]*)\s*€')

_HEAVY_PENALTY_THRESHOLD = 1000  # €/jour


def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def parse_amount(raw: str) -> Optional[int]:
    """« 1 200 000 € HT », « 600000 euros » → 1200000 / 600000."""
    if not raw:
        return None
    m = _AMOUNT_RE.search(raw)
    digits = m.group(1) if m else None
    if digits is None:
        # Montant sans symbole € (ex. champ profil « 1 200 000 »)
        stripped = re.sub(r'[  .]', '', raw.strip())
        return int(stripped) if stripped.isdigit() else None
    return int(re.sub(r'[  .]', '', digits))


def _source_of(req) -> Optional[dict]:
    doc = getattr(req, "source_document", None)
    if not doc:
        return None
    return {"document": doc, "page": getattr(req, "source_page", None), "excerpt": getattr(req, "source_excerpt", None)}


def _comp(cid: str, label: str, statut: str, explication: str,
          source: Optional[dict] = None, action: Optional[str] = None, profil: bool = False) -> dict:
    return {
        "id": cid, "label": label, "statut": statut,
        "explication": explication, "source": source, "action": action, "profil": profil,
    }


# ─── Composantes ──────────────────────────────────────────────────────────────

def _condition(req) -> Optional[str]:
    """La condition de la pièce que demande l'exigence (`services/pieces_demandees`) ; None : toujours, ou aucune pièce."""
    return (getattr(req, "piece", None) or {}).get("si")


def _eval_ca(compliance_items, memoire_config, infos_marche) -> dict:
    label = "Chiffre d'affaires exigé"
    ca_reqs = [r for r in compliance_items if _CA_REQ_RE.search(_norm(getattr(r, "exigence_text", ""))) and _condition(r) not in _POUR_UN_AUTRE]
    if not ca_reqs:
        return _comp("ca", label, "ok", "Le RC n'exige pas de chiffre d'affaires minimum.")

    # « Déclarer le chiffre d'affaires des trois derniers exercices » se remplit ; un minimum élimine.
    req = next((r for r in ca_reqs if parse_amount(r.exigence_text) or _CA_MINIMUM_RE.search(_norm(r.exigence_text))), None)
    if req is None:
        return _comp("ca", label, "ok", "Le RC demande de déclarer votre chiffre d'affaires, sans fixer de minimum.", _source_of(ca_reqs[0]))
    req_text = req.exigence_text
    required = parse_amount(req_text)
    if required is None:
        m = _MULTIPLIER_RE.search(req_text)
        if m:
            montant = parse_amount((infos_marche or {}).get("montant_estime") or "")
            if montant:
                required = int(float(m.group(1).replace(",", ".")) * montant)
    if required is None:
        return _comp(
            "ca", label, "non_evaluable",
            "Le RC exige un chiffre d'affaires minimum mais son montant n'a "
            "pas pu être déterminé — vérifiez la clause.",
            _source_of(req),
        )

    ca_rows = getattr(memoire_config, "chiffre_affaires", None) if memoire_config else None
    if not ca_rows:
        return _comp(
            "ca", label, "non_evaluable",
            f"Le RC exige un CA d'au moins {required:,} € — renseignez votre "
            "chiffre d'affaires dans Mon entreprise pour évaluer ce point.".replace(",", " "),
            _source_of(req), action="completer_profil",
        )
    latest = max(ca_rows, key=lambda row: str(row.get("annee", "")))
    ca_org = parse_amount(str(latest.get("montant", "")))
    if ca_org is None:
        return _comp(
            "ca", label, "non_evaluable",
            "Votre chiffre d'affaires renseigné n'est pas exploitable — "
            "corrigez-le dans Mon entreprise.",
            _source_of(req), action="completer_profil",
        )

    required_txt = f"{required:,} €".replace(",", " ")
    ca_txt = f"{ca_org:,} €".replace(",", " ")
    if ca_org >= required:
        statut, verdict_txt = "ok", "votre CA couvre l'exigence"
    elif ca_org >= 0.8 * required:
        statut, verdict_txt = "warning", "votre CA est proche du seuil exigé"
    else:
        statut, verdict_txt = "ko", "votre CA est en dessous du seuil exigé"
    return _comp(
        "ca", label, statut,
        f"CA exigé : {required_txt} · votre CA ({latest.get('annee', '?')}) : {ca_txt} — {verdict_txt}.",
        _source_of(req), profil=True,
    )


def _eval_qualifications(compliance_items, vault_docs, declares: Optional[dict] = None) -> dict:
    """`declares` : identifiant du document du coffre-fort → ce que « Mon entreprise » dit de cette qualification (intitulé, codes)."""
    label = "Qualifications exigées"
    required: dict = {}                 # la qualification → la première exigence qui l'impose, sinon la première qui la cite
    fermes: set = set()
    codes: dict[str, set] = {}          # « 1312 », « MGTI ET » : ceux qu'impose le dossier, sinon ceux qu'il cite
    a_lire = {qual: [qual] for qual in _SANS_TYPE}
    sans_nom = None                     # « les certificats de qualification professionnelle » : demandés, sans dire lesquels
    for req in compliance_items:
        text, piece = _norm(getattr(req, "exigence_text", "")), getattr(req, "piece", None) or {}
        condition, nom = _condition(req), str(piece.get("nom") or "")
        if condition in _POUR_UN_AUTRE:
            continue
        quals = [qual for qual, mots in _QUAL_KEYWORDS.items() if mots.search(text)]
        if not quals and piece.get("type") == "qualification" and (propres := _NOM_PROPRE.findall(nom)):
            quals, a_lire[nom] = [nom], list(map(_norm, propres))
        # « Certificat Aménagements paysagers - confirmé ou équivalent » : ni sigle ni marque, mais un intitulé
        if not quals and piece.get("type") == "qualification" and (lu := intitule_du_certificat(nom)):
            quals, a_lire[lu] = [lu], _GRANDS_MOTS.findall(_norm(lu))
        if not quals and piece.get("type") == "qualification":
            sans_nom = sans_nom or req
        for qual in quals:
            cites = habilitations_citees(req.exigence_text).get(qual, set()) if qual in CERTIFICATS_A_CODES else set()
            impose = condition != AU_CHOIX and not _AUTREMENT.search(text)
            if impose and qual not in fermes:
                fermes.add(qual)
                required[qual], codes[qual] = req, set()
            required.setdefault(qual, req)
            if impose or qual not in fermes:
                codes.setdefault(qual, set()).update(cites)
    if not required and sans_nom:
        return _comp("qualifications", label, "ok",
                     "Le dossier demande vos certificats de qualification, sans en nommer un en particulier.", _source_of(sans_nom))
    if not required:
        return _comp("qualifications", label, "ok",
                     "Aucune qualification spécifique exigée dans le DCE.")

    noms = {q: nom_du_certificat(_QUAL_LABELS.get(q, q), codes[q]) for q in required}
    if not vault_docs:
        quals = ", ".join(noms.values())
        return _comp(
            "qualifications", label, "non_evaluable",
            f"Le DCE {'exige' if fermes else 'demande'} : {quals}. Votre coffre-fort est vide — ajoutez vos "
            "qualifications pour évaluer ce point.",
            _source_of(next(iter(required.values()))), action="completer_profil",
        )

    declares = declares or {}

    def _ecrit(doc) -> str:
        """Le nom du fichier et ce que Mon entreprise dit de ce justificatif."""
        return f"{getattr(doc, 'file_name', '') or ''} {declares.get(getattr(doc, 'id', None), '')}"

    def _est_celle(doc, qual: str) -> bool:
        ecrit = _norm(_ecrit(doc))
        if qual in _AMIANTE:            # le coffre-fort range toutes les attestations d'amiante sous un même type : leur nom dit laquelle
            ss3, ss4 = (bool(_QUAL_KEYWORDS[q].search(ecrit)) for q in _AMIANTE)
            return ss3 if qual == "amiante_ss3" else doc.type == qual and (ss4 or not ss3)
        if doc.type == qual:
            return True
        # « Entretien d'aménagements paysagers confirmé » n'est pas « Aménagements paysagers confirmé » : le plus précis des deux l'emporte
        dits = [set(a_lire[q]) for q in required if q in a_lire and all(mot in ecrit for mot in a_lire[q])]
        return qual in a_lire and set(a_lire[qual]) in dits and not any(set(a_lire[qual]) < autre for autre in dits)

    missing, replaceable, warning_quals, code_a_voir, ok_quals = [], [], [], [], []
    for qual, nom in noms.items():
        docs = [d for d in vault_docs if _est_celle(d, qual)]
        # statut jugé à la date du jour (current_document_status), pas le statut stocké rafraîchi une fois par jour ; un document sans type
        # reconnu n'a pas de date suivie : il compte pour présent
        en_cours = [d for d in docs if d.type not in (qual, *_AMIANTE) or current_document_status(d) in ("valid", "expiring_soon")]
        if not docs:
            (missing if qual in fermes else replaceable).append(nom)
        elif not en_cours:
            warning_quals.append(nom)
        elif codes_non_ecrits(codes[qual], " ".join(map(_ecrit, en_cours))):
            code_a_voir.append(nom)
        else:
            ok_quals.append(nom)

    # Tout ce qui reste à regarder, le plus grave d'abord : une qualification imposée ne cache pas celle que l'acheteur accepte de remplacer.
    dits = [(cites, phrase) for cites, phrase in (
        (missing, f"{mot(len(missing), 'Qualification exigée', 'Qualifications exigées')}, pas encore dans votre coffre-fort : {', '.join(missing)}."),
        (replaceable, f"{mot(len(replaceable), 'Qualification demandée', 'Qualifications demandées')}, ou un équivalent (références, autre "
                      f"justificatif) : {', '.join(replaceable)}. Pas encore dans votre coffre-fort."),
        (warning_quals, f"{mot(len(warning_quals), 'Qualification', 'Qualifications')} à renouveler ou à vérifier : {', '.join(warning_quals)} — "
                        "mettez le justificatif à jour avant le dépôt."),
        (code_a_voir, f"{mot(len(code_a_voir), 'Qualification demandée', 'Qualifications demandées')} : {', '.join(code_a_voir)}. Vérifiez que le "
                      "certificat de votre coffre-fort porte bien ce code."),
    ) if cites] or [(ok_quals, f"Toutes les qualifications demandées sont dans votre coffre-fort : {', '.join(ok_quals)}.")]
    premiere = next(req for qual, req in required.items() if noms[qual] == dits[0][0][0])
    return _comp("qualifications", label, "ko" if missing else "ok" if dits[0][0] is ok_quals else "warning",
                 " ".join(phrase for _, phrase in dits), _source_of(premiere), profil=True)


def _eval_delai(critical_fields, today: Optional[date]) -> dict:
    label = "Délai de remise restant"
    remise = ((critical_fields or {}).get("date_limite_remise") or {}).get("value") or {}
    if not remise.get("date"):
        return _comp("delai", label, "non_evaluable",
                     "Date limite de remise non identifiée.")
    try:
        deadline = date.fromisoformat(remise["date"])
    except ValueError:
        return _comp("delai", label, "non_evaluable",
                     "Date limite de remise illisible.")
    days = (deadline - (today or aujourdhui())).days
    source = ((critical_fields or {}).get("date_limite_remise") or {}).get("source")
    if days < 0:
        return _comp("delai", label, "ko", "La date limite de remise est passée.", source)
    if days < 7:
        reste = ("La remise a lieu aujourd'hui" if days == 0
                 else f"Il reste {days} jour" if days == 1 else f"Il reste {days} jours")
        return _comp("delai", label, "ko", f"{reste} — très court pour un dossier complet.", source)
    if days < 14:
        return _comp("delai", label, "warning",
                     f"Il reste {days} jours — planning serré mais tenable.", source)
    return _comp("delai", label, "ok", f"Il reste {days} jours pour préparer la réponse.", source)


def _eval_penalites(critical_fields) -> dict:
    label = "Pénalités"
    pen = ((critical_fields or {}).get("penalites") or {}).get("value")
    source = ((critical_fields or {}).get("penalites") or {}).get("source")
    if not pen:
        return _comp("penalites", label, "non_evaluable",
                     "Aucun montant de pénalité relevé dans les pièces lues : si le marché renvoie au CCAG Travaux, son barème s'applique.")
    retard = pen.get("retard") or ""
    plafond = pen.get("plafond")
    amount = None
    m = _PENALTY_AMOUNT_RE.search(retard)
    if m:
        digits = re.sub(r'[^\d]', '', m.group(1))
        amount = int(digits) if digits else None
    heavy = (amount is not None and amount >= _HEAVY_PENALTY_THRESHOLD) or not plafond
    if heavy:
        detail = f"{retard}" + (f", plafond {plafond}" if plafond else ", sans plafond identifié")
        return _comp("penalites", label, "warning",
                     f"Pénalités élevées au contrat : {detail}.", source)
    return _comp("penalites", label, "ok",
                 f"Pénalités contractuelles : {retard}, plafond {plafond}.", source)


# ─── Agrégation ───────────────────────────────────────────────────────────────

def build_score(
    memoire_config,
    vault_docs: List,
    compliance_items: List,
    criteres_jugement: Optional[list],
    critical_fields: Optional[dict],
    infos_marche: Optional[dict],
    today: Optional[date] = None,
    declares: Optional[dict] = None,
) -> dict:
    composantes = [
        _eval_ca(compliance_items, memoire_config, infos_marche),
        _eval_qualifications(compliance_items, vault_docs, declares),
        _eval_delai(critical_fields, today),
        _eval_penalites(critical_fields),
    ]

    evaluable = [c for c in composantes if c["statut"] != "non_evaluable"]
    if not evaluable:
        return {"score": None, "verdict": None, "composantes": composantes}

    total_weight = sum(_WEIGHTS[c["id"]] for c in evaluable)
    points = sum(_WEIGHTS[c["id"]] * _STATUS_POINTS[c["statut"]] for c in evaluable)
    score = round(points / total_weight * 100)

    if score >= 70:
        verdict = "go"
    elif score >= 45:
        verdict = "vigilance"
    else:
        verdict = "no_go"
    return {"score": score, "verdict": verdict, "composantes": composantes}
