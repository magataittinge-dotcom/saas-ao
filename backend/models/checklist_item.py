import uuid
from datetime import datetime
from sqlalchemy import (
    Boolean, Column, DateTime, Integer, String, Text, ForeignKey,
    CheckConstraint, Enum as SAEnum,
)
from sqlalchemy.orm import relationship
from database import Base

# "warning" (C10) = pièce présente mais problème : doc du coffre expiré,
# non vérifié (unverified) ou non classé — distinct de présent/manquant.
CHECKLIST_STATUSES = ["present", "manquant", "expire", "expiration_proche", "warning", "non_applicable"]

# Origine de la pièce attendue pour cet item de checklist :
#  - "vault"        → l'entreprise doit la fournir depuis son coffre-fort
#  - "dce_template" → l'utilisateur doit compléter un template fourni dans le DCE
CHECKLIST_SOURCE_KINDS = ["vault", "dce_template"]


class ChecklistItem(Base):
    __tablename__ = "checklist_items"
    __table_args__ = (
        CheckConstraint(
            "source_kind IN ('" + "', '".join(CHECKLIST_SOURCE_KINDS) + "')",
            name="checklist_items_source_kind_check",
        ),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id = Column(String, ForeignKey("projects.id"), nullable=False, index=True)
    document_type_required = Column(String(255), nullable=False)
    source_kind = Column(String(20), nullable=False, default="vault", server_default="vault")
    linked_document_id = Column(String, ForeignKey("documents.id"), nullable=True, index=True)
    template_project_doc_id = Column(String, ForeignKey("project_documents.id"), nullable=True, index=True)
    completed_project_doc_id = Column(String, ForeignKey("project_documents.id"), nullable=True, index=True)
    status = Column(
        SAEnum(*CHECKLIST_STATUSES, name="checklist_status"),
        nullable=False,
        default="manquant",
    )
    details = Column(Text, nullable=True)
    source_in_rc = Column(String(500), nullable=True)
    # C12 — confirmation explicite « Je confirme avoir signé ». Demandée
    # seulement si checklist_matcher.signature_requise le dit (DC1, DC2, DUME,
    # AE : si le RC l'exige ; déclaration sur l'honneur : toujours) ; sans elle,
    # la pièce ne compte alors pas conforme dans le score.
    signature_confirmed = Column(Boolean, nullable=False, default=False, server_default="false")
    # C13b — position de l'exigence dans le RC (ordre de l'analyse) :
    # la numérotation des pièces du ZIP d'export suit cet ordre.
    rc_position = Column(Integer, nullable=True)
    # Pièce commune (NULL) ou spécifique d'un lot ('lotN') — multi-lots
    lot = Column(Text, nullable=True)
    # Typologie métier (4 groupes) : 'fournir' (coffre) | 'completer' (formulaire
    # à signer) | 'synorix' (produit par Synorix, jalon) | 'workflow' (DPGF/BPU).
    # Le score de conformité ne compte que 'fournir' + 'completer'.
    document_group = Column(String(20), nullable=False, default="fournir", server_default="fournir")
    # « Déposé le … par … » (bloc 9) : instant (UTC) et auteur du geste qui a posé
    # la pièce (choix au coffre ou formulaire rempli déposé) ; effacés au retrait.
    depose_le = Column(DateTime, nullable=True)
    depose_par_id = Column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    # Ce que l'analyse a lu dans le dossier (services/pieces_demandees.py) : « depot » | « attribution », et la condition qui rend la
    # pièce nécessaire. NULL : elle n'en a rien dit, l'extrait source_in_rc en décide (checklist_matcher.lire_phase, lire_obligation).
    quand = Column(String(12), nullable=True)
    condition = Column(String(20), nullable=True)
    # D'où l'extrait source_in_rc a été lu (bloc 9, tranche 4) : document cité, page, article
    # qui porte le passage (lu dans le texte du document, jamais deviné) et exigence d'origine
    # (le panneau « Voir dans le DCE » s'y ancre).
    source_document = Column(Text, nullable=True)
    source_page = Column(Integer, nullable=True)
    source_article = Column(String(200), nullable=True)
    source_exigence_id = Column(String, ForeignKey("compliance_items.id", ondelete="SET NULL"), nullable=True, index=True)

    # Relationships
    project = relationship("Project", back_populates="checklist_items")
    linked_document = relationship("Document", back_populates="checklist_items")
    template_project_doc = relationship(
        "ProjectDocument", foreign_keys=[template_project_doc_id]
    )
    completed_project_doc = relationship(
        "ProjectDocument", foreign_keys=[completed_project_doc_id]
    )
    deposant = relationship("User", foreign_keys=[depose_par_id])

    # Ce que le mémoire répond au cadre de réponse de l'acheteur (`services/cadre_tableur.recaler`) : lu, jamais gardé.
    cadre = None

    @property
    def depose_par(self):
        """Nom de l'auteur du dépôt (lu par le schéma de réponse) ; il se dit avec sa date."""
        return self.deposant.name if self.depose_le is not None and self.deposant is not None else None

    @property
    def depot_nom(self):
        """Le formulaire rempli déposé sur la ligne, « À relire » compris : son nom de fichier."""
        return self.completed_project_doc.file_name if self.completed_project_doc is not None else None

    @property
    def motif(self):
        """Pourquoi le formulaire déposé est « À relire » ; ``details`` reste le nom de la pièce."""
        return self.completed_project_doc.motif if self.completed_project_doc is not None else None

    @property
    def tableau(self):
        """Le contrôle de forme du tableau de prix déposé sur la ligne (`dpgf_checker`)."""
        return (self.completed_project_doc.controle or {}).get("tableau") if self.completed_project_doc is not None else None

    @property
    def montants(self):
        """Les nombres de l'acte d'engagement déposé (`services/montant_offre.lire`)."""
        return (self.completed_project_doc.controle or {}).get("montants") if self.completed_project_doc is not None else None

    @property
    def montants_en_lettres(self):
        """Ceux de l'acte d'engagement déposé qu'aucun nombre n'y redit."""
        return (self.montants or {}).get("lettres", [])

    def marquer_depose(self, user) -> None:
        self.depose_le = datetime.utcnow()
        self.depose_par_id = user.id

    def effacer_depot(self) -> None:
        """Le fichier s'en va ou change : sa date, son auteur, et la signature confirmée, qui était la sienne."""
        self.depose_le = None
        self.depose_par_id = None
        self.signature_confirmed = False
