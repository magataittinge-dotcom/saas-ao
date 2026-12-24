"""Les pièces du dossier que l'acheteur a remises, sans les formulaires que l'entreprise a remplis et déposés.

Les deux sont dans `project_documents` (`is_user_completed` les distingue). Un formulaire rempli porte l'identité, les prix et la
signature de l'entreprise : il ne se lit pas, ne part pas à l'IA, ne sert de source à aucune exigence et ne se montre pas à
l'écran Dépôt. Il vit sur la ligne de la liste des pièces où il est déposé (`ChecklistItem.completed_project_doc_id`).

Toute lecture du dossier passe par ici ; `tests/test_formulaires_remplis_a_part.py` tient la liste fermée des autres."""
from sqlalchemy.orm import Query, Session

from models.project import ProjectDocument


def pieces_recues(db: Session, project_id: str, *colonnes) -> Query:
    """La requête, à compléter (`options`, `filter`, `order_by`) ; `colonnes` : les seules à lire, sinon la pièce entière."""
    return db.query(*(colonnes or (ProjectDocument,))).filter(
        ProjectDocument.project_id == project_id, ProjectDocument.is_user_completed.is_(False))
