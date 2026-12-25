from .organization import Organization
from .user import User
from .document import Document
from .team_member import TeamMember
from .reference import Reference
from .project import Project, ProjectDocument
from .compliance_item import ComplianceItem
from .checklist_item import ChecklistItem
from .memoire import MemoireTechnique
from .memoire_template import MemoireTemplate
from .plan_memoire import PlanMemoire
from .memoire_config import MemoireConfig
from .audit_log import AuditLog
from .quota_consumption import QuotaConsumption
from .notification import Notification
from .avis_veille import AvisVeille
from .preferences_veille import PreferencesVeille
from .qualification import Qualification
from .fiche_entreprise import FicheEntreprise
from .depot_entreprise import LectureDepot, PropositionProfil, CoutIA
from .style_entreprise import StyleEntreprise  # C4, éteinte par défaut (migration 0036)
from .essai_consomme import EssaiConsomme  # audit 2c, migration 0038
from .depense_ia_anonyme import DepenseIAAnonyme  # suite de 1d et 2d, migration 0039
from .version_ia import VersionIA  # versions d'IA adoptées ou écartées en service, migration 0050

# R14 — MemoireConfig était OMIS ici : `import models` (utilisé par alembic
# env.py) ne l'enregistrait donc pas avec Base.metadata, alors que l'app le
# voyait via l'import des routers. Résultat : autogenerate croyait devoir
# SUPPRIMER la table memoire_configs. Enregistré ici → metadata complète et
# cohérente entre l'app et alembic.
__all__ = [
    "EssaiConsomme",
    "DepenseIAAnonyme",
    "Organization",
    "User",
    "Document",
    "TeamMember",
    "Reference",
    "Project",
    "ProjectDocument",
    "ComplianceItem",
    "ChecklistItem",
    "MemoireTechnique",
    "MemoireTemplate",
    "PlanMemoire",
    "MemoireConfig",
    "AuditLog",
    "QuotaConsumption",
    "Notification",
    "AvisVeille",
    "PreferencesVeille",
    "Qualification",
    "FicheEntreprise",
    "LectureDepot",
    "PropositionProfil",
    "CoutIA",
    "StyleEntreprise",
    "VersionIA",
]
