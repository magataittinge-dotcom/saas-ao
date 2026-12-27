"""Ce que la rédaction reçoit de l'entreprise, avec les mots de l'écran : ni nom de champ, ni identifiant, ni option d'export. Le profil de
« Mon entreprise », ses références, puis ce qu'elle a fixé pour ce chantier. Module pur : ni base, ni fichier, ni modèle.

Les personnes de l'équipe n'y sont pas : seules partent celles que le plan coche (``plan_fiches``), et la politique de confidentialité le
dit."""
from __future__ import annotations

from collections.abc import Collection, Iterable
from datetime import date
from typing import Any, Optional

from services.accords import accord, jour_en_lettres
from services.moyens_declares import MATERIEL, VEHICULES, dits, du_profil, elements
from services.nom_client import nom_du_client
from services.veille.metiers import LIBELLES
from services.visuels.gantt import phases_valides, semaines

_VIDES = (None, "", [], {})

# ── Le profil ─────────────────────────────────────────────────────────────────

# Champ de memoire_configs -> ce qu'en lit la rédaction ; avec, pour les plus anciens, le champ de l'organisation qui sert à défaut.
_TEXTES = (
    ("date_creation", "date de création", None),
    ("gerant_nom", "dirigeant", None),
    ("gerant_titre", "fonction du dirigeant", None),
    ("zone_intervention", "zone d'intervention", None),
    ("historique", "historique", "historique"),
    ("activites", "activités", "activites"),
    ("organigramme_description", "organisation de l'équipe", "organigramme"),
    ("moyens_informatiques", "moyens informatiques", "moyens_informatiques"),
    ("demarche_qualite", "démarche qualité", None),
    ("procedure_demarrage", "démarrage d'un chantier", None),
    ("gestion_securite", "organisation de la sécurité", None),
    ("traitement_dechets", "gestion des déchets", None),
    ("mesures_environnementales", "mesures environnementales", None),
    ("sav_garantie", "service après-vente et garantie de parfait achèvement", None),
    ("fournisseurs_principaux", "fournisseurs", "fournisseurs"),
    ("sous_traitance_partenaires", "sous-traitants habituels et travaux confiés", None),
)
_MOYENS = {MATERIEL: "matériel", VEHICULES: "véhicules"}
_CORRIGEABLES = {**{champ: nom for champ, nom, _ in _TEXTES}, **_MOYENS, "nom": "nom"}      # à l'étape « Rédiger », pour ce mémoire

_CATEGORIES = {"encadrement": "encadrement", "chef_equipe": "chefs d'équipe", "ouvrier": "ouvriers et compagnons",
               "administratif": "administratif", "apprenti": "apprentis"}
_HABILITATIONS = {"sst": "sauveteurs secouristes du travail (SST)", "caces": "CACES", "habilitation_electrique": "habilitation électrique",
                  "amiante_ss3": "amiante sous-section 3", "amiante_ss4": "amiante sous-section 4", "travail_hauteur": "travail en hauteur",
                  "aipr": "intervention à proximité des réseaux (AIPR)"}
_ROLES = {"sous_traitance": "en sous-traitance", "cotraitance": "en groupement"}


def _lignes(valeur: Any) -> list[dict]:
    return [ligne for ligne in valeur if isinstance(ligne, dict)] if isinstance(valeur, list) else []


def _nombre(valeur: Any) -> int:
    try:
        return max(int(valeur), 0)
    except (TypeError, ValueError):
        return 0


def _jour(valeur: Any) -> Optional[date]:
    if isinstance(valeur, date):
        return valeur
    try:
        return date.fromisoformat(str(valeur or "")[:10])
    except ValueError:
        return None


def _valable(fin: Optional[date]) -> str:
    return f"valable jusqu'au {fin:%d/%m/%Y}" if fin else ""


def effectifs_dits(cfg: Any) -> list[str]:
    return [f"{_CATEGORIES.get(ligne.get('categorie'), ligne.get('categorie'))}"
            + (f", {specialite}" if (specialite := str(ligne.get("specialite") or "").strip()) else "") + f" : {n}"
            for ligne in _lignes(getattr(cfg, "effectifs_par_categorie", None)) if (n := _nombre(ligne.get("effectif")))]


def _habilitations(cfg: Any, jour: date) -> list[str]:
    """Une habilitation dont la date est passée ne part pas : le mémoire la dirait en cours de validité."""
    dites = []
    for ligne in _lignes(getattr(cfg, "habilitations", None)):
        n, fin = _nombre(ligne.get("nombre")), _jour(ligne.get("valide_jusqu"))
        type_, libelle = _HABILITATIONS.get(ligne.get("type"), ""), str(ligne.get("libelle") or "").strip()
        nom = f"{type_} ({libelle})" if type_ and libelle else type_ or libelle
        if n and nom and not (fin and fin < jour):
            dites.append(" ; ".join(filter(None, (f"{nom} : {accord(n, 'personne', 'personnes')}", _valable(fin)))))
    return dites


def _qualifications(qualifications: Iterable[Any], jour: date, *, assurances: bool) -> list[str]:
    """Le numéro d'un contrat d'assurance n'apprend rien à la rédaction : il ne part pas."""
    dites = []
    for q in qualifications:
        fin = _jour(q.date_fin)
        if (q.famille == "assurance") != assurances or (fin and fin < jour):
            continue
        numero = f"n° {q.numero}" if q.numero and not assurances else None
        dites.append(" ; ".join(x.strip() for x in (q.intitule, q.organisme, numero, q.perimetre, _valable(fin)) if x and x.strip()))
    return dites


def _chiffre_d_affaires(cfg: Any) -> list[str]:
    dites = []
    for ligne in _lignes(getattr(cfg, "chiffre_affaires", None)):
        annee, montant, domaine = (str(ligne.get(cle) or "").strip() for cle in ("annee", "montant", "montant_domaine"))
        effectif = _nombre(ligne.get("effectif_moyen"))
        faits = [montant, f"dont {domaine} dans le domaine du marché" if domaine else "", f"effectif moyen : {effectif}" if effectif else ""]
        if annee and any(faits):
            dites.append(f"{annee} : " + " ; ".join(filter(None, faits)))
    return dites


def _postes(cfg: Any) -> list[str]:
    return [" — ".join(faits) for ligne in _lignes(getattr(cfg, "postes_cles", None))
            if (faits := [x for cle in ("poste", "nom", "role") if (x := str(ligne.get(cle) or "").strip())])]


def entreprise_dite(organisation: Any, cfg: Any, raison_sociale: Optional[str], *, qualifications: Iterable[Any] = (),
                    corrections: Optional[dict[str, Any]] = None, materiel_ecarte: Collection[str] = (), lot: Optional[str] = None,
                    jour: date) -> dict[str, Any]:
    """Le profil de « Mon entreprise », sans ses cases vides, et sans rien de périmé au ``jour`` dit.

    ``raison_sociale`` : lue par sa règle unique (services/raison_sociale), jamais ``organisation.name``, qui a longtemps porté le nom de
    l'utilisateur (décision du 2/11) ; inconnue, le nom est omis. ``corrections`` : ce que l'étape « Rédiger » a changé pour ce mémoire, et
    pour lui seul. ``materiel_ecarte`` : le matériel que le plan montre et ne coche nulle part ; ``lot``, le nom de celui que traite le mémoire."""
    qualifications = list(qualifications)
    textes = {nom: getattr(cfg, champ, None) or (getattr(organisation, ancien, None) if ancien else None) for champ, nom, ancien in _TEXTES}
    dit = {
        "nom": getattr(cfg, "nom_entreprise", None) or raison_sociale,
        "SIRET": getattr(organisation, "siret", None),
        "adresse": getattr(organisation, "address", None),
        "présentation": getattr(organisation, "presentation", None),
        **textes,
        "métiers": [LIBELLES[code] for code in getattr(cfg, "metiers", None) or [] if code in LIBELLES],
        "départements d'intervention": ", ".join(map(str, getattr(cfg, "departements_intervention", None) or [])),
        "chiffre d'affaires hors taxes": _chiffre_d_affaires(cfg),
        "effectifs de toute l'entreprise": effectifs_dits(cfg),
        "postes clés": _postes(cfg),
        "habilitations du personnel": _habilitations(cfg, jour),
        "qualifications et certifications": _qualifications(qualifications, jour, assurances=False),
        "assurances": _qualifications(qualifications, jour, assurances=True),
        **{nom: dits(du_profil(champ, cfg, organisation, materiel_ecarte if champ == MATERIEL else (), lot)) for champ, nom in _MOYENS.items()},
    }
    if part := _nombre(getattr(cfg, "sous_traitance_part_pct", None)):
        dit["part habituelle de sous-traitance, tous chantiers confondus"] = f"{part} %"
    for champ, valeur in (corrections or {}).items():
        if valeur is not None and champ in _CORRIGEABLES:
            dit[_CORRIGEABLES[champ]] = dits(elements(None, valeur)) if champ in _MOYENS else valeur
    return {nom: valeur for nom, valeur in dit.items() if valeur not in _VIDES}


def _montant(montant: Any) -> Optional[str]:
    return f"{montant:,.0f} € HT".replace(",", " ") if montant else None


def reference_dite(r: Any) -> dict[str, Any]:
    """Un client particulier n'y figure que par ses initiales, et son chantier sans adresse, sauf accord coché (RGPD, 0031)."""
    prive = getattr(r, "client_type", None) == "particulier" and not getattr(r, "client_nom_complet", False)
    dite = {
        "chantier": r.intitule,
        "maître d'ouvrage": nom_du_client(r),
        "lieu": None if prive else getattr(r, "adresse", None),
        "maître d'œuvre": getattr(r, "maitre_oeuvre", None),
        "lot": r.lot,
        "montant": _montant(r.montant_ht),
        "année": r.annee,
        "travaux": getattr(r, "description", None),
        "réalisé": _ROLES.get(getattr(r, "mode_intervention", None)),
    }
    return {nom: valeur for nom, valeur in dite.items() if valeur not in _VIDES}


# ── Ce chantier ───────────────────────────────────────────────────────────────

_CHANTIER = {
    "nb_ouvriers": "ouvriers sur le chantier, chefs d'équipe compris, chef de chantier et conducteur de travaux en plus",
    "delai": "délai",
    "chef_chantier_nom": "chef de chantier",
    "chef_chantier_qualification": "qualification du chef de chantier",
    "conducteur_travaux_nom": "conducteur de travaux",
    "conducteur_travaux_qualification": "qualification du conducteur de travaux",
    "materiel_specifique": "matériel propre à ce chantier",
    "particularites": "contraintes particulières",
}


INFORMATIONS = "informations"      # clé, dans les variables du mémoire, des réponses données depuis la relecture (services/informations_memoire.py)


def chantier_dit(variables: dict[str, Any]) -> dict[str, Any]:
    """Les réponses données à l'étape « Rédiger », et les semaines de chaque phase, celles du planning que le mémoire porte en dessin."""
    dit = {nom: variables[cle] for cle, nom in _CHANTIER.items() if variables.get(cle)}
    if visite := _jour(variables.get("visite_le")):
        dit["visite du site, avant l'offre"] = f"faite le {jour_en_lettres(visite)}"
    if reponses := variables.get(INFORMATIONS):
        dit["informations données pour ce mémoire"] = reponses
    if phases := phases_valides(variables.get("gantt_phases")):
        dit["phases du chantier"] = [f"{semaines(p)} : {p['nom']} ({accord(p['duree'], 'semaine', 'semaines')})" for p in phases]
    return dit
