import hashlib
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean, Column, String, Integer, Date, DateTime, Text,
    ForeignKey, CheckConstraint, Enum as SAEnum, JSON,
)
from sqlalchemy.orm import deferred, relationship, validates
from database import Base

# Templates fournis vierges dans le DCE — l'utilisateur doit les compléter.
DCE_TEMPLATE_TYPES = [
    "dc1_template",
    "dc2_template",
    "acte_engagement_template",
    "dpgf_template",
    "bpu_template",
    "dqe_template",
    "cadre_reponse",
    "attestation_visite_template",
    "dc4_template",             # la déclaration de sous-traitance, souvent en annexe de l'acte d'engagement
]

# Documents de référence du DCE — fournis par l'acheteur, jamais re-exportés.
DCE_REFERENCE_TYPES = [
    "rc", "cctp", "ccap", "plan",
    "ccp",             # clauses administratives et techniques en un seul cahier : CCP, CCATP, « CCAP-CCTP.pdf »
    "pieces_reunies",  # le règlement et d'autres pièces en un seul fichier : « DCE.pdf »
    "diagnostic",   # DAT, CREP, G2PRO, contrôles techniques (APAVE, SOCOTEC…)
    "notice",       # notices accessibilité / sécurité / acoustique / PC / EP
    "dt",           # DT concessionnaires (ENEDIS, GRDF, ORANGE, SIEM, CUGR…)
    "pgc_sps",      # Plan Général de Coordination SPS
    "planning",     # planning prévisionnel / travaux / DCE / chantier
    "additif",      # additif, rectificatif, réponses aux questions : publié pendant la consultation (services/additifs.py)
    "avis",         # l'avis de publicité (AAPC) : ce qu'en dit le règlement, en plus court
    "information",  # le reste, connu : liste des pièces, liste des lots
    "autre",        # à classer par le client
]

PROJECT_DOC_TYPES = DCE_REFERENCE_TYPES + DCE_TEMPLATE_TYPES

# ── Types de pièces : source unique (B2) ─────────────────────────────────────
# Les chaînes héritées « acte_engagement » et « dpgf » ne sont pas des types
# valides (CHECK project_documents_type_check) : le code passe par ces noms.
TYPE_AE = "acte_engagement_template"
TYPE_DPGF = "dpgf_template"
TYPE_ADDITIF = "additif"
TYPE_CADRE = "cadre_reponse"        # le cadre de mémoire que l'acheteur impose de suivre
TYPE_CCP = "ccp"
TYPE_REUNIES = "pieces_reunies"
# Un fichier en réunit parfois plusieurs : chacune y est cherchée, comme dans un fichier à elle.
PIECES_REUNIES = {TYPE_CCP: ("ccap", "cctp"), TYPE_REUNIES: ("rc", "ccap", "cctp")}
# Grilles de prix : leur texte brut ne part jamais à l'IA (décision de Mohamed,
# 25/10/2026 : jamais le tableur brut, jamais une colonne de prix ou de montant).
TYPES_GRILLES_DE_PRIX = frozenset({TYPE_DPGF, "bpu_template", "dqe_template"})
# Pièces lues dès la première phase d'extraction, quelle que soit leur taille.
TYPES_PIECES_CLES = frozenset({"rc", "ccap", "cctp", TYPE_AE, TYPE_DPGF, TYPE_ADDITIF, *PIECES_REUNIES})
# Dessinées, à remplir à la main ou pour information : l'analyse ne les lit pas, une image sans texte y suffit.
TYPES_SANS_TEXTE = frozenset({"plan", "planning", "avis", "information", "dt", "dc1_template", "dc2_template", "dc4_template", "attestation_visite_template"})


def types_portant(*pieces: str) -> tuple[str, ...]:
    """Les types des fichiers où lire l'une de ces pièces : les siens d'abord, puis ceux qui la réunissent à d'autres."""
    return (*pieces, *(type_ for type_, reunies in PIECES_REUNIES.items() if not set(reunies).isdisjoint(pieces)))


# Le texte d'un gros PDF pas encore lu commence ainsi, jusqu'à la fin de sa lecture.
TEXTE_PROVISOIRE = "[document volumineux"


def empreinte_du_texte(texte: Optional[str]) -> Optional[str]:
    """La même pour deux pièces au même texte. None : rien à analyser (pièce pas encore lue, sans texte, ou texte provisoire)."""
    if not texte or texte.startswith(TEXTE_PROVISOIRE):
        return None
    return hashlib.md5(texte.encode(), usedforsecurity=False).hexdigest()


# Pipeline of project.status values. Two distinct semantics share this column:
#   - business outcomes: "soumis", "gagné", "perdu", "sans_suite" (analysé
#     puis écarté en connaissance — un état de SUCCÈS produit, pas un échec)
#   - workflow markers: "brouillon" (initial), "en_cours" (analysis launched),
#     "analyzed" (compliance items extracted, ready for candidature)
# The frontend maps each value to a label/colour in STATUS_MAP.

# L'AO se prépare encore : les statuts « en cours » des écrans (STATUTS_EN_COURS, frontend/src/lib/echeance.ts).
STATUTS_OUVERTS = ("brouillon", "en_cours", "analyzed")
# Le dossier est parti chez l'acheteur : ses pièces sont celles qui y sont.
STATUTS_REMIS = ("soumis", "gagné", "perdu")


class Project(Base):
    __tablename__ = "projects"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    organization_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    name = Column(String(500), nullable=False)
    status = Column(
        SAEnum(
            "brouillon", "en_cours", "analyzed", "sans_suite",
            "soumis", "gagné", "perdu",
            name="project_status",
        ),
        nullable=False,
        default="brouillon",
        index=True,
    )
    # Date de remise saisie (report de l'acheteur) ou venue d'un avis ; vide, celle du dossier vaut (services/echeance.py)
    deadline = Column(Date, nullable=True)
    deadline_heure = Column(String(5), nullable=True)            # « 14h00 », comme l'heure lue dans le règlement
    maitre_ouvrage = Column(String(255), nullable=True)
    current_step = Column(Integer, default=1)
    completed_steps = Column(JSON, nullable=True, default=dict)  # {"1": true, "2": true, ...}
    criteres_jugement = Column(JSON, nullable=True)   # [{nom, poids, sous_criteres}]
    infos_marche = Column(JSON, nullable=True)         # {objet, maitre_ouvrage, ...}
    lots_detectes = Column(JSON, nullable=True)        # [{id, nom, confidence, sources, ...}] cached lot list
    lots_announced = Column(Integer, nullable=True)    # nb de lots annoncé dans le RC (C3)
    # R9 — lots cités dans le dossier mais non proposés : {"hors_liste": n, "sans_intitule": m} (comptes seuls, jamais de nom) ;
    # {"non_alloti": {"selon": "le règlement", "lots_selon": "le CCAP"}} quand les pièces ne s'accordent pas (services/allotissement.py)
    lots_ecartes = Column(JSON, nullable=True)
    # C5 — bandeau critique : champs structurés PAR LOT analysé
    # {"lot1": {date_limite_remise: {value, source}, ...}, "_all": {...}}
    critical_fields = Column(JSON, nullable=True)
    # C14 — date de dépôt réelle (posée au passage en 'soumis') ;
    # base du taux de réussite et de la relance à J+30.
    depose_at = Column(DateTime, nullable=True)
    selected_lot = Column(String(50), nullable=True)   # "lot1"
    selected_lot_name = Column(String(255), nullable=True)  # "Lot 1 — Gros œuvre"
    # L'avancée des lots qui ne sont pas ouverts ; `current_step` et `completed_steps` sont celle du lot ouvert (services/lots_suivis.py)
    lots_suivis = Column(JSON(none_as_null=True), nullable=True)
    processing_status = Column(Text, nullable=True)   # uploading|extracting_text|detecting_lots|analyzing|generating|ready|error
    activite_lots = Column(JSON(none_as_null=True), nullable=True)     # les lots de l'analyse ou de la rédaction, en cours ou arrêtée ; vide : le dossier
    processing_progress = Column(Integer, default=0)
    processing_detail = Column(Text, nullable=True)   # "45/93 documents traités"
    # R5 — ids des consommations de quota du run d'analyse EN COURS (JSON
    # list). Posé au lancement, effacé à la livraison/échec. Sert à la
    # réconciliation au démarrage : un run laissé 'analyzing' par un crash
    # process est remboursé EXACTEMENT via ces ids, puis rouvert.
    active_run_consumptions = Column(Text, nullable=True)
    # Les pièces que l'analyse a lues, lot par lot (services/pieces_lues.py) ; à part, la liste des appels d'offres s'en passe.
    lectures = deferred(Column(JSON(none_as_null=True), nullable=True))
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    deleted_at = Column(DateTime, nullable=True, index=True)  # soft-delete

    # Relationships
    organization = relationship("Organization", back_populates="projects")
    documents = relationship("ProjectDocument", back_populates="project", cascade="all, delete-orphan")
    compliance_items = relationship("ComplianceItem", back_populates="project", cascade="all, delete-orphan")
    checklist_items = relationship("ChecklistItem", back_populates="project", cascade="all, delete-orphan")
    memoires = relationship("MemoireTechnique", back_populates="project", cascade="all, delete-orphan")


class ProjectDocument(Base):
    __tablename__ = "project_documents"
    __table_args__ = (
        CheckConstraint(
            "type IN ('" + "', '".join(PROJECT_DOC_TYPES) + "')",
            name="project_documents_type_check",
        ),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id = Column(String, ForeignKey("projects.id"), nullable=False, index=True)
    type = Column(String(64), nullable=False, default="autre", index=True)
    file_url = Column(String(500), nullable=False)
    file_name = Column(String(255), nullable=False)
    extracted_text = Column(Text, nullable=True)
    # Suit `extracted_text` (`_empreinte`) : une pièce se compare à une autre sans relire leurs textes.
    empreinte_texte = Column(String(32), nullable=True)
    # Audit écart #3 — plus d'échec d'extraction silencieux : message UI par
    # fichier (scanné / corrompu / .doc ancien), posé par la phase différée.
    extraction_warning = Column(String(300), nullable=True)
    file_size = Column(Integer, nullable=True)
    page_count = Column(Integer, nullable=True)
    pdf_preview_url = Column(String(500), nullable=True)  # URL du PDF converti pour prévisualisation
    related_lots = Column(JSON, nullable=True)             # ["all"] | ["info"] | ["5"] | ["5","13"]
    is_user_completed = Column(Boolean, nullable=False, default=False, server_default="false")
    # Formulaire rempli : ce que son contrôle a relevé au dépôt, {"motif": …, "tableau": …}, et la relecture qui le clôt,
    # {"relu": true} (services/formulaires_remplis.py). Pièce reçue : {"pages_annoncees": 62} si son sommaire en annonce plus (services/piece_ecourtee.py).
    controle = Column(JSON(none_as_null=True), nullable=True)
    # C16 — coffre-fort progressif : l'utilisateur a refusé (ou déjà accepté)
    # l'enregistrement de CE document au coffre → plus jamais re-proposé.
    vault_prompt_dismissed = Column(Boolean, nullable=False, default=False, server_default="false")
    uploaded_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    project = relationship("Project", back_populates="documents")

    @validates("extracted_text")
    def _empreinte(self, _cle, texte):
        self.empreinte_texte = empreinte_du_texte(texte)
        return texte

    @property
    def motif(self):
        """Pourquoi ce formulaire rempli est « À relire » ; None : son contrôle n'a rien relevé."""
        return (self.controle or {}).get("motif")

    @property
    def relu(self) -> bool:
        """« Je l'ai relu » : quelqu'un de l'entreprise l'a relu lui-même."""
        return bool((self.controle or {}).get("relu"))
