"""
Classement déterministe du coffre-fort (0 € API) — catégories + états honnêtes.

Principe : « valid » signifie « reconnu, et daté s'il doit l'être », jamais
« fichier reçu ». Un fichier non reconnu reste "unclassified" tant que personne
ne l'a rangé.
"""
import unicodedata
from datetime import date, datetime
from typing import Optional

from services.equipe_dossier import SS3, SS4
from services.heure_paris import aujourdhui
from services.mots_cles import motif

EXPIRING_SOON_DAYS = 30

# C11 — durée de validité par type (dérivée de la date d'émission quand
# aucune date de fin explicite n'est fournie).
#   Attestations sociales/fiscales : 6 mois · KBIS : 3 mois.
#   Chiffre d'affaires et effectifs : 1 an. Ils portent sur les trois derniers
#   exercices et les trois dernières années (arrêté du 22 mars 2019, art. 2 et 3).
#   Assurances : pas de dérivation — seule la date de fin d'attestation vaut.
VALIDITY_MONTHS_BY_TYPE: dict = {
    "urssaf": 6,
    "fiscal": 6,
    "pro_btp": 6,
    "cibtp": 6,
    "kbis": 3,
    "chiffre_affaires": 12,
    "effectifs": 12,
}

# Ces pièces n'ont pas de date de fin : rien à dater, elles sont prêtes dès qu'elles sont reconnues. Une date saisie quand même
# (un pouvoir donné jusqu'à un jour précis) compte.
TYPES_SANS_DATE_DE_FIN = frozenset({
    "rib", "pouvoir", "declaration_honneur", "dume", "organigramme_doc", "attestation_travaux",
})

# Deux contrats peuvent courir ensemble (deux activités, deux assureurs) : l'un ne remplace l'autre qu'une fois celui-ci fini.
_ASSURANCES = frozenset({"decennale", "rc_civile"})

# type de document → catégorie du coffre-fort
TYPE_TO_CATEGORY: dict = {
    # Attestations sociales & fiscales
    "urssaf": "attestations_sociales_fiscales",
    "fiscal": "attestations_sociales_fiscales",
    "pro_btp": "attestations_sociales_fiscales",
    "cibtp": "attestations_sociales_fiscales",
    # Documents légaux
    "kbis": "documents_legaux",
    "rib": "documents_legaux",
    "pouvoir": "documents_legaux",
    "declaration_honneur": "documents_legaux",
    "dume": "documents_legaux",
    # Assurances
    "decennale": "assurances",
    "rc_civile": "assurances",
    "trc": "assurances",
    "dommages_ouvrage": "assurances",
    # Qualifications / habilitations
    "qualibat": "qualifications",
    "rge": "qualifications",
    "caces": "qualifications",
    "amiante_ss4": "qualifications",
    # Capacités / références / moyens
    "chiffre_affaires": "references_moyens",
    "effectifs": "references_moyens",
    "organigramme_doc": "references_moyens",
    "attestation_travaux": "references_moyens",
    # Classement manuel volontaire hors cases
    "autre": "autres",
}

# Cascade de mots-clés (sur le nom de fichier normalisé sans accents).
# Ordre = priorité : les motifs les plus spécifiques d'abord.
_KEYWORD_RULES: list = [
    ("urssaf", ["urssaf", "vigilance"]),
    ("pro_btp", ["pro btp", "probtp", "pro-btp", "pro_btp"]),
    ("cibtp", ["cibtp", "conges payes", "caisse conges"]),
    ("fiscal", ["fiscal", "impots", "regularite"]),
    ("kbis", ["kbis", "k-bis", "k bis", "extrait k"]),
    ("rib", ["rib", "iban", "releve d'identite bancaire", "releve identite bancaire"]),
    ("pouvoir", ["pouvoir", "delegation de signature"]),
    ("declaration_honneur", ["declaration sur l'honneur", "declaration honneur"]),
    ("dume", ["dume"]),
    ("decennale", ["decennale", "garantie decennale"]),
    ("dommages_ouvrage", ["dommages ouvrage", "dommages-ouvrage"]),
    ("trc", ["trc", "tous risques chantier"]),
    ("rc_civile", ["rc pro", "rc_pro", "rc-pro", "responsabilite civile", "rc civile", "rc_civile"]),
    ("qualibat", ["qualibat"]),
    ("rge", ["rge", "reconnu garant"]),
    ("caces", ["caces"]),
    ("amiante_ss4", ["amiante", "ss4", "sous-section 4", "sous section 4"]),
    ("chiffre_affaires", ["chiffre d'affaires", "chiffre affaires", "chiffres d'affaires"]),
    ("effectifs", ["effectif"]),
    ("organigramme_doc", ["organigramme"]),
    ("attestation_travaux", ["attestation de travaux", "attestation travaux"]),
]


_REGLES = [(doc_type, motif(mots)) for doc_type, mots in _KEYWORD_RULES]


def _normalize(text: str) -> str:
    """minuscules + accents retirés — la détection tolère « décennale »/« decennale »."""
    nfkd = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c))


# Le coffre-fort n'a pas de type pour la sous-section 3 : elle se disait « Amiante SS4 »
def _ss3_seule(nom: str) -> bool:
    return bool(SS3.search(nom)) and not SS4.search(nom)


def detect_vault_type(filename: str) -> str:
    """Détecte le type de document coffre-fort depuis le nom de fichier.

    Retourne "autre" si rien n'est reconnu — l'appelant traduit alors en
    catégorie/statut "unclassified", JAMAIS en « valide »."""
    name = _normalize(filename or "")
    for doc_type, mots in _REGLES:
        if mots.search(name) and not (doc_type == "amiante_ss4" and _ss3_seule(name)):
            return doc_type
    return "autre"


def category_for_type(doc_type: str) -> str:
    return TYPE_TO_CATEGORY.get(doc_type, "autres")


def _add_months(d: date, months: int) -> date:
    """d + N mois calendaires (jour clampé en fin de mois)."""
    import calendar
    month_index = d.month - 1 + months
    year = d.year + month_index // 12
    month = month_index % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def effective_expiry_date(doc_type: Optional[str], expiry_date: Optional[date],
                          issued_date: Optional[date] = None) -> Optional[date]:
    """Date de fin de validité effective (C11).

    Une date de fin EXPLICITE prime toujours ; sinon elle est dérivée de la
    date d'émission selon la durée réglementaire du type (URSSAF 6 mois,
    KBIS 3 mois…). Types sans règle (assurances…) → pas de dérivation."""
    if expiry_date is not None:
        return expiry_date
    months = VALIDITY_MONTHS_BY_TYPE.get(doc_type or "")
    if months and issued_date is not None:
        return _add_months(issued_date, months)
    return None


def compute_document_status(doc_type: Optional[str], expiry_date: Optional[date],
                            today: Optional[date] = None,
                            issued_date: Optional[date] = None,
                            category: Optional[str] = None) -> str:
    """État honnête d'un document du coffre-fort.

    • type non reconnu ("autre"/None), pas encore rangé → "unclassified"
    • type daté sans date exploitable → "unverified" (date à saisir)
    • une date (explicite ou dérivée C11) → valid / expiring_soon / expired
    • sans date de fin par nature, ou rangé à la main dans « Autres » → valid : rien ne reste à confirmer
    """
    inconnu = not doc_type or doc_type == "autre"
    if inconnu and category in (None, "unclassified"):
        return "unclassified"
    effective = effective_expiry_date(doc_type, expiry_date, issued_date)
    if effective is None:
        return "valid" if inconnu or doc_type in TYPES_SANS_DATE_DE_FIN else "unverified"
    days_left = (effective - (today or aujourdhui())).days
    if days_left < 0:
        return "expired"
    if days_left <= EXPIRING_SOON_DAYS:
        return "expiring_soon"
    return "valid"


def _effective_expiry_of(doc) -> Optional[date]:
    return effective_expiry_date(
        getattr(doc, "type", None), getattr(doc, "expiry_date", None),
        getattr(doc, "issued_date", None),
    )


def is_document_expired(doc, today: Optional[date] = None) -> bool:
    """B1 — la pièce n'est plus valable AUJOURD'HUI.

    La date de fin effective (explicite, ou dérivée de la date d'émission —
    C11) fait foi : le statut stocké n'est recalculé qu'à l'écriture et une
    fois par jour (tasks/check_expiry), il peut donc encore dire « valid »
    pour une attestation dont la date de fin vient de passer. Sans date
    connue, seul le statut stocké « expired » compte."""
    effective = _effective_expiry_of(doc)
    if effective is not None:
        return effective < (today or aujourdhui())
    return getattr(doc, "status", None) == "expired"


def remplacees(documents, today: Optional[date] = None) -> set[str]:
    """Les pièces dont la suivante est déjà au coffre-fort (identifiants) : elles n'y sont plus « à renouveler ».

    ``documents`` : ceux d'UNE entreprise. Seule une pièce datée remplace ou se remplace ; celles de la corbeille, jamais.
      • attestations, Kbis, chiffres de l'année : une seule sert à la fois, celle dont la fin est la plus lointaine ;
      • décennale et responsabilité civile : une attestation finie est remplacée par toute autre encore valable ;
      • le reste (CACES, qualifications, chantiers…) : une pièce par personne ou par objet, jamais remplacée."""
    jour = today or aujourdhui()
    par_type: dict[str, list[tuple]] = {}
    for doc in documents:
        fin = _effective_expiry_of(doc)
        if fin and (doc.type in VALIDITY_MONTHS_BY_TYPE or doc.type in _ASSURANCES) and getattr(doc, "deleted_at", None) is None:
            par_type.setdefault(doc.type, []).append((fin, doc.uploaded_at or datetime.min, doc.id))
    anciennes = set()
    for type_, datees in par_type.items():
        derniere = max(datees)
        anciennes |= {id_ for fin, _, id_ in datees
                      if id_ != derniere[2] and (type_ in VALIDITY_MONTHS_BY_TYPE or fin < jour <= derniere[0])}
    return anciennes


def current_document_status(doc, today: Optional[date] = None) -> str:
    """Statut du document à la date du jour : la règle du job quotidien,
    appliquée au moment de la lecture. Une pièce à dater dont aucune date
    n'est connue garde son statut stocké."""
    stored = getattr(doc, "status", None) or "unclassified"
    if getattr(doc, "type", None) is None:
        return stored
    status = compute_document_status(
        doc.type, getattr(doc, "expiry_date", None), today=today,
        issued_date=getattr(doc, "issued_date", None), category=getattr(doc, "category", None),
    )
    return stored if status == "unverified" and stored != "unclassified" else status
