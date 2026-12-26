"""Copie de toutes les données d'une entreprise, en une archive ZIP.

Promise au client (CGV § 7.3 et 7.4, politique de confidentialité § 8) et due par la loi : portabilité (RGPD, article
20), récupération des données avant de quitter un service en ligne (règlement européen 2023/2854, articles 25 et 30).

Les lignes à copier se déduisent des modèles, comme pour la suppression du compte : une table ajoutée demain part
d'office. Ce qui ne part pas est écrit ici, avec sa raison, et `LISEZMOI.txt` le dit au client.

Rien n'est assemblé sur le disque ni en mémoire (un seul DCE peut peser 2 Go) : l'archive s'écrit au fil du
téléchargement. Un fichier illisible n'interrompt pas l'envoi : `LISEZMOI.txt`, écrit en dernier, le nomme. Une erreur
de la base, elle, coupe le téléchargement : une archive amputée ne doit pas passer pour complète.
"""
from __future__ import annotations

import enum
import hashlib
import hmac
import io
import json
import logging
import re
import threading
import time
import unicodedata
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Iterator, NamedTuple, Optional
from urllib.parse import urlencode

from sqlalchemy import select
from sqlalchemy.orm import Session

from config import get_settings
from services import file_storage
from services.heure_paris import PARIS
from services.journaux import motif
from services.lots_suivis import nom_du_lot
from services.suppression_compte import lignes_de_l_organisation

logger = logging.getLogger(__name__)

# Table → (fichier JSON, ce qu'il contient). Une table liée à une entreprise figure ici ou dans TABLES_INTERNES
# (tests/test_export_donnees.py) ; oubliée, elle part quand même, sous son nom de table.
SUJETS = {
    "organizations": ("entreprise", "identité, présentation, moyens et offre de votre entreprise"),
    "users": ("comptes", "les personnes qui se connectent à Synorix"),
    "team_members": ("equipe", "les personnes présentées dans vos mémoires"),
    "memoire_configs": ("profil-memoire", "le profil lu à chaque rédaction : moyens, qualité, sécurité, environnement"),
    "references": ("references-chantiers", "vos références de chantiers"),
    "qualifications": ("certifications", "vos qualifications et certifications"),
    "documents": ("coffre-fort", "les documents du coffre-fort et leurs dates de validité"),
    "fiches_entreprise": ("fiches", "vos réglages des fiches de l’entreprise"),
    "styles_entreprise": ("style-de-redaction", "le style relevé dans un ancien mémoire"),
    "lectures_depot": ("lectures", "ce que Synorix a lu dans les documents déposés dans Mon entreprise"),
    "propositions_profil": ("propositions", "les informations proposées pour votre profil et vos réponses"),
    "projects": ("appels-d-offres", "vos appels d’offres : acheteur, dates, critères, lot, avancement"),
    "project_documents": ("pieces-des-dossiers", "les pièces de chaque dossier"),
    "compliance_items": ("exigences", "les exigences relevées dans chaque dossier, avec leur source"),
    "checklist_items": ("pieces-a-fournir", "les pièces demandées par chaque dossier et leur état"),
    "plans_memoire": ("plans-de-memoire", "le plan retenu pour chaque mémoire"),
    "memoires_techniques": ("memoires", "le texte de chaque mémoire, partie par partie"),
    "memoire_templates": ("modeles-de-memoire", "vos modèles de mémoire"),
    "preferences_veille": ("veille", "vos réglages de la veille des avis"),
    "notifications": ("notifications", "les notifications reçues"),
    "quota_consumptions": ("consommation", "les analyses et les mémoires décomptés"),
    "audit_logs": ("journal-des-actions", "qui a fait quoi dans votre espace, et quand"),
}
TABLES_INTERNES = {
    "couts_ia": "ce que chaque tâche coûte à Synorix : une donnée de l'éditeur, pas du client",
}
COLONNES_ECARTEES = {
    ("users", "password_hash"): "un secret, même haché",
    ("project_documents", "extracted_text"): "le texte lu dans une pièce qui est elle-même dans l'archive",
    ("project_documents", "empreinte_texte"): "calculée sur ce texte",
    ("projects", "lectures"): "les empreintes des pièces que l'analyse a lues",
    ("project_documents", "pdf_preview_url"): "un aperçu fabriqué à partir de cette pièce",
    ("memoires_techniques", "docx_export_url"): "jamais rempli : le Word de l'archive est refait à partir du texte",
}
# Dans le contenu d'un mémoire. Les autres clés en « _ » sont au client : le plan suivi, les parties à refaire, les
# valeurs qu'il a corrigées (`critical_fields._all`).
CLES_ECARTEES = {"_generation_meta": "les modèles appelés et leur consommation : ce que la rédaction coûte à Synorix"}
# Colonne qui désigne un fichier → (colonne de son nom d'origine, nom donné s'il n'en a pas gardé).
COLONNES_FICHIERS = {
    ("documents", "file_url"): ("file_name", "Document"),
    ("project_documents", "file_url"): ("file_name", "Pièce"),
    ("organizations", "logo_url"): (None, "Logo"),
    ("fiches_entreprise", "logo_path"): (None, "Logo des fiches"),
    ("team_members", "cv_url"): (None, "CV"),
}

DUREE_DU_LIEN = 120        # secondes : le navigateur l'ouvre aussitôt, et il donne TOUTES les données de l'entreprise
MORCEAU = 1024 * 1024
LIGNES_PAR_LECTURE = 50

# Un Word prend environ une seconde de calcul : deux exports lancés ensemble ne se disputent pas l'API.
_UN_WORD_A_LA_FOIS = threading.Lock()


# ── Ce que l'archive contiendra ──────────────────────────────────────────────

class Fichier(NamedTuple):
    chemin: Path
    nom: str          # sa place dans l'archive
    taille: int
    modifie_le: float


@dataclass
class Contenu:
    entreprise: str = ""
    tables: list[tuple] = field(default_factory=list)              # [(table, condition)]
    fichiers: list[Fichier] = field(default_factory=list)
    memoires: list[tuple[str, str]] = field(default_factory=list)  # [(mémoire, place dans l'archive)]
    places: dict[tuple, str] = field(default_factory=dict)         # (table, ligne, colonne) → place dans l'archive
    non_joints: list[str] = field(default_factory=list)

    @property
    def octets(self) -> int:
        return sum(f.taille for f in self.fichiers)

    @property
    def nombre(self) -> int:
        return len(self.fichiers) + len(self.memoires)


_INTERDITS = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*]+')
_RESERVES = re.compile(r"(?i)(?:con|prn|aux|nul|com\d|lpt\d)(?:\.|$)")     # noms que Windows refuse


class _Noms:
    """Noms de l'archive : lisibles, acceptés par Windows et macOS, jamais deux fois le même (casse ignorée)."""

    def __init__(self):
        self._pris: set[str] = {"appels d'offres/corbeille"}      # un appel d'offres peut porter ce nom
        self._dernier: dict[str, int] = {}

    def donner(self, dossier: str, voulu: Optional[str], extension: str = "") -> str:
        tige = " ".join(_INTERDITS.sub(" ", unicodedata.normalize("NFC", voulu or "")).split())
        tige = tige[:70].strip(" .") or "Sans titre"
        if _RESERVES.match(tige):
            tige = f"_{tige}"
        base = f"{dossier}/{tige}"
        rang = self._dernier.get(base.lower(), 1)
        nom = f"{base}{extension}" if rang == 1 else f"{base} ({rang}){extension}"
        while nom.lower() in self._pris:
            rang += 1
            nom = f"{base} ({rang}){extension}"
        self._pris.add(nom.lower())
        self._dernier[base.lower()] = rang
        return nom


def _sur_le_disque(adresse, org_id: str, projets) -> Optional[Path]:
    """Le fichier désigné par une ligne, s'il est dans un dossier de cette entreprise. Une adresse enregistrée n'est
    jamais crue sur parole : elle pourrait mener aux fichiers d'une autre."""
    racine = file_storage.UPLOADS_ROOT.resolve()
    try:
        chemin = (racine / str(adresse).removeprefix("/uploads/").lstrip("/")).resolve()
        dossiers = chemin.relative_to(racine).parts
        chez_elle = (dossiers[:2] == ("organizations", org_id)
                     or (dossiers[:1] == ("projects",) and dossiers[1:2] and dossiers[1] in projets)
                     or (dossiers[:1] and dossiers[0] in projets))      # dépôts d'avant avril 2026 : <AO>/completed/
        return chemin if chez_elle and chemin.is_file() else None
    except (ValueError, OSError):
        return None


def _dossier(table: str, ligne, dossiers_ao: dict[str, str]) -> str:
    if table == "projects":
        return dossiers_ao[ligne.id]
    if table == "project_documents":
        return f"{dossiers_ao[ligne.project_id]}/{'Pièces remplies' if ligne.is_user_completed else 'Dossier reçu'}"
    if table == "documents":
        return "Coffre-fort/Corbeille" if ligne.deleted_at else "Coffre-fort"
    return "Entreprise"


def preparer(db: Session, org_id: str) -> Contenu:
    """Ce que l'archive contiendra : les tables, et chaque fichier avec sa place. Aucun fichier n'est ouvert ici."""
    tables = [(t, c) for t, c in lignes_de_l_organisation(db, org_id) if t.name not in TABLES_INTERNES]
    par_nom = {t.name: (t, c) for t, c in tables}
    contenu, noms, dossiers_ao, aos = Contenu(tables=tables), _Noms(), {}, {}

    org, condition = par_nom["organizations"]
    contenu.entreprise = db.execute(select(org.c.name).where(condition)).scalar() or ""
    if "projects" in par_nom:
        ao, condition = par_nom["projects"]
        utiles = (ao.c.id, ao.c.name, ao.c.deleted_at, ao.c.selected_lot, ao.c.selected_lot_name, ao.c.lots_detectes, ao.c.lots_suivis)
        for ligne in db.execute(select(*utiles).where(condition).order_by(ao.c.created_at)):
            aos[ligne.id] = ligne
            dossiers_ao[ligne.id] = noms.donner("Appels d'offres/Corbeille" if ligne.deleted_at else "Appels d'offres",
                                                ligne.name)

    for (nom_table, colonne), (colonne_nom, a_defaut) in COLONNES_FICHIERS.items():
        if nom_table not in par_nom:
            continue
        table, condition = par_nom[nom_table]
        utiles = {"id", "project_id", "deleted_at", "is_user_completed", colonne, colonne_nom}
        lignes = db.execute(select(*(c for c in table.c if c.name in utiles))
                            .where(condition, table.c[colonne].isnot(None), table.c[colonne] != "").order_by(table.c.id))
        for ligne in lignes:
            chemin = _sur_le_disque(getattr(ligne, colonne), org_id, dossiers_ao)
            origine = getattr(ligne, colonne_nom) if colonne_nom else None
            if chemin is None:
                contenu.non_joints.append(origine or f"{SUJETS[nom_table][0]}, {ligne.id}")
                continue
            etat = chemin.stat()
            place = noms.donner(_dossier(nom_table, ligne, dossiers_ao), Path(origine or a_defaut).stem, chemin.suffix)
            contenu.fichiers.append(Fichier(chemin, place, etat.st_size, etat.st_mtime))
            contenu.places[(nom_table, ligne.id, colonne)] = place

    if "memoires_techniques" in par_nom:
        memoire, condition = par_nom["memoires_techniques"]
        for ligne in db.execute(select(memoire.c.id, memoire.c.project_id, memoire.c.lot).where(condition).order_by(memoire.c.lot)):
            nom = ", ".join(filter(None, ("Mémoire technique", nom_du_lot(aos[ligne.project_id], ligne.lot))))
            contenu.memoires.append((ligne.id, noms.donner(dossiers_ao[ligne.project_id], nom, ".docx")))
    return contenu


# ── L'archive, morceau par morceau ───────────────────────────────────────────

class _Tuyau(io.RawIOBase):
    """Une sortie sans retour en arrière : ce que zipfile y écrit repart aussitôt vers le navigateur."""

    def __init__(self):
        super().__init__()
        self._morceaux: list[bytes] = []

    def writable(self) -> bool:
        return True

    def write(self, octets) -> int:
        self._morceaux.append(bytes(octets))
        return len(octets)

    def vider(self) -> bytes:
        octets, self._morceaux = b"".join(self._morceaux), []
        return octets


def _entree(nom: str, *, taille: int = 0, instant: Optional[float] = None, niveau: int = 6) -> zipfile.ZipInfo:
    # Un ZIP écrit ses dates sans fuseau : l'heure de Paris, celle que le client lit. Il ne date rien avant 1980.
    quand = datetime.fromtimestamp(time.time() if instant is None else instant, PARIS)
    info = zipfile.ZipInfo(nom, max(quand.timetuple()[:6], (1980, 1, 1, 0, 0, 0)))
    info.compress_type, info._compresslevel = zipfile.ZIP_DEFLATED, niveau
    info.external_attr = 0o644 << 16
    info.file_size = taille          # au-delà de 2 Go, zipfile passe de lui-même au format ZIP64
    return info


def _valeur(v):
    if isinstance(v, dict):
        return {k: _valeur(x) for k, x in v.items() if k not in CLES_ECARTEES}
    if isinstance(v, (list, tuple, set)):
        return [_valeur(x) for x in v]
    if isinstance(v, enum.Enum):
        return v.value
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v if v is None or isinstance(v, (str, bool, int, float)) else str(v)


def _lignes_json(sessions, table, condition, places: dict) -> Iterator[bytes]:
    """Les lignes d'une table, de la plus ancienne à la plus récente. Aucune connexion à la base n'est tenue pendant
    l'envoi : un client qui télécharge lentement en priverait les autres."""
    colonnes = [c for c in table.c if (table.name, c.name) not in COLONNES_ECARTEES]
    dates = [table.c[nom] for nom in ("created_at", "uploaded_at") if nom in table.c]
    with sessions() as db:
        ids = db.execute(select(table.c.id).where(condition).order_by(*dates, table.c.id)).scalars().all()
    separateur = "[\n"
    for debut in range(0, len(ids), LIGNES_PAR_LECTURE):
        lus = ids[debut:debut + LIGNES_PAR_LECTURE]
        with sessions() as db:
            lignes = {ligne.id: ligne for ligne in db.execute(select(*colonnes).where(condition, table.c.id.in_(lus)))}
        for ligne in (lignes[i] for i in lus if i in lignes):
            donnees = {c.name: _valeur(v) for c, v in zip(colonnes, ligne)}
            for nom_table, colonne in COLONNES_FICHIERS:
                if nom_table == table.name:
                    donnees[colonne] = places.get((table.name, donnees["id"], colonne))
            yield (separateur + json.dumps(donnees, ensure_ascii=False, indent=1)).encode()
            separateur = ",\n"
    if separateur != "[\n":
        yield b"\n]\n"


def _memoire_word(sessions, memoire_id: str) -> bytes:
    from models.memoire import MemoireTechnique
    from models.organization import Organization
    from routers.memoire import build_project_memoire_docx

    with _UN_WORD_A_LA_FOIS, sessions() as db:
        memoire = db.get_one(MemoireTechnique, memoire_id)
        ao = memoire.project
        # Sans la carte : elle interroge le service de l'IGN, une fois par mémoire. Ni le cadre de l'acheteur : il passe par LibreOffice.
        return build_project_memoire_docx(ao, memoire, db.get(Organization, ao.organization_id), db, carte=False, cadre=False)


def archive(contenu: Contenu, sessions=None) -> Iterator[bytes]:
    """Les octets de l'archive, dans l'ordre. Un fichier devenu illisible s'ajoute à `contenu.non_joints`. `sessions` :
    la fabrique de sessions (celle de l'appli par défaut)."""
    if sessions is None:
        from database import SessionLocal as sessions
    ecrites = []
    tuyau = _Tuyau()

    def renoncer(nom: str, exc: Exception) -> None:
        contenu.non_joints.append(nom)
        logger.warning("Export des données : un fichier n'est pas joint (%s)", motif(exc))

    with zipfile.ZipFile(tuyau, "w", zipfile.ZIP_DEFLATED) as zf:
        for fichier in contenu.fichiers:
            try:
                source = open(fichier.chemin, "rb")
            except OSError as exc:
                renoncer(fichier.nom, exc)
                continue
            # Niveau 0 : un PDF, un Word ou un ZIP sont déjà compressés ; les recompresser ne gagnerait que de l'attente.
            entree = _entree(fichier.nom, taille=fichier.taille, instant=fichier.modifie_le, niveau=0)
            with source, zf.open(entree, "w") as sortie:
                reste = fichier.taille
                while reste > 0:
                    try:
                        octets = source.read(min(MORCEAU, reste))
                    except OSError as exc:
                        renoncer(fichier.nom, exc)
                        break
                    if not octets:
                        break
                    sortie.write(octets)
                    reste -= len(octets)
                    yield tuyau.vider()

        for memoire_id, nom in contenu.memoires:
            try:
                octets = _memoire_word(sessions, memoire_id)
            except Exception as exc:
                renoncer(nom, exc)
                continue
            zf.writestr(_entree(nom, taille=len(octets), niveau=0), octets)
            yield tuyau.vider()

        for table, condition in contenu.tables:
            lignes = _lignes_json(sessions, table, condition, contenu.places)
            premiere = next(lignes, None)
            if premiere is None:
                continue
            nom, sujet = SUJETS.get(table.name, (table.name, table.name))
            ecrites.append((nom, sujet))
            with zf.open(_entree(f"Données/{nom}.json"), "w") as sortie:
                sortie.write(premiere)
                for octets in lignes:
                    sortie.write(octets)
                    yield tuyau.vider()

        zf.writestr(_entree("LISEZMOI.txt"), _lisez_moi(contenu.entreprise, ecrites, contenu.non_joints))
    yield tuyau.vider()


def _lisez_moi(entreprise: str, sujets: list[tuple[str, str]], non_joints: list[str]) -> bytes:
    maintenant = datetime.now(PARIS)
    lignes = [
        "VOS DONNÉES SYNORIX",
        f"{entreprise}, archive du {maintenant:%d/%m/%Y à %H:%M}.".removeprefix(", "),
        "",
        "Appels d'offres/ : un dossier par appel d’offres, avec les pièces reçues, les pièces remplies et le mémoire de chaque lot, en Word.",
        "Coffre-fort/ : vos documents.",
        "Entreprise/ : votre logo.",
        "Données/ : tout ce qui est enregistré dans votre espace, au format JSON (texte UTF-8), un fichier par sujet :",
        *(f"  - {nom}.json : {sujet} ;" for nom, sujet in sujets),
        "",
        "Pour relire ces données dans un autre logiciel : chaque élément porte un identifiant « id », et un champ qui finit",
        "par « _id » désigne l’élément d’un autre fichier. Les dates sont à l’heure universelle (UTC). Un champ qui désigne",
        "un fichier donne sa place dans cette archive.",
        "",
        "Les éléments supprimés que Synorix garde encore sont dans les dossiers « Corbeille ».",
        "",
        "Ailleurs :",
        "  - vos factures sont dans Paramètres, rubrique Abonnement ;",
        "  - la carte de situation et les numéros de page du sommaire s’ajoutent au mémoire quand vous le téléchargez",
        "    depuis l’étape Exporter de l’appel d’offres.",
        "Ne sont pas joints : le texte et les aperçus que Synorix tire de vos pièces (les pièces le sont), et ce que chaque",
        "tâche coûte à Synorix.",
        "",
        "Cette archive contient des données personnelles et confidentielles : gardez-la dans un endroit sûr.",
    ]
    if non_joints:
        lignes += ["", f"Fichiers cités dans les données que Synorix n’a pas pu joindre ({len(non_joints)}) :",
                   *(f"  - {nom}" for nom in non_joints),
                   "Écrivez à support@synorix.tech : nous les chercherons avec vous."]
    return "\r\n".join(lignes).encode("utf-8-sig")


def nom_de_l_archive(entreprise: str) -> str:
    from services.export_naming import _sanitize_segment, nom_propre
    qui = nom_propre(_sanitize_segment(entreprise), 60) if entreprise.strip() else "entreprise"
    return f"Synorix_{qui}_{datetime.now(PARIS):%Y-%m-%d}.zip"


# ── Le lien que le navigateur ouvre ──────────────────────────────────────────

def _signature(org_id: str, compte_id: str, exp: int) -> str:
    message = "\0".join(("export-donnees", org_id, compte_id, str(exp)))
    return hmac.new(get_settings().SECRET_KEY.encode(), message.encode(), hashlib.sha256).hexdigest()


def lien(org_id: str, compte_id: str) -> str:
    """Une adresse que le navigateur ouvre lui-même (il n'y joint pas la session), pour écrire droit sur le disque du
    client une archive qui peut peser des gigaoctets."""
    exp = int(time.time()) + DUREE_DU_LIEN
    return "/api/files/export?" + urlencode({"org": org_id, "compte": compte_id, "exp": exp,
                                             "sig": _signature(org_id, compte_id, exp)})


def lien_valide(org_id: Optional[str], compte_id: Optional[str], exp: Optional[str], sig: Optional[str]) -> bool:
    if not (org_id and compte_id and sig) or not (exp or "").isdecimal() or time.time() > int(exp):
        return False
    return hmac.compare_digest(_signature(org_id, compte_id, int(exp)).encode(), sig.encode())


def prevenir(org_id: str, auteur: Optional[str]) -> None:
    """L'entreprise sait qu'une copie de toutes ses données est partie, même si c'est d'une session volée."""
    from database import SessionLocal
    from services.notifications import notify

    maintenant = datetime.now(PARIS)
    with SessionLocal() as db:
        notify(db, org_id, "export_donnees", titre="Copie de toutes vos données demandée", send_email=True,
               corps=f"{auteur or 'Un administrateur'} a demandé une copie de toutes les données de votre entreprise le "
                     f"{maintenant:%d/%m/%Y à %H:%M}. Si cette demande ne vient pas de vous, écrivez tout de suite à "
                     "support@synorix.tech.")
        db.commit()
