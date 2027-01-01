"""Ce que le cadre de mémoire demande de joindre (services/annexes_du_cadre.py). Pays d'Iroise, 1/01 : deux jeux de fiches demandés par la trame
du mémoire, que ni le règlement, ni la liste des pièces, ni le mémoire ne disaient. Textes inventés de même forme."""
import uuid
from types import SimpleNamespace

import pytest

from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.project import Project, ProjectDocument
from services.annexes_du_cadre import annexes_demandees, exigences_du_cadre
from services.checklist_builder import generate_checklist_from_db


def _noms(texte):
    return [nom for nom, _phrase in annexes_demandees(texte)]


@pytest.mark.parametrize("texte, noms", [
    ("Engins déployés (joindre les fiches descriptives des engins et du matériel)", ["Fiches descriptives des engins et du matériel"]),
    ("Le candidat joindra en annexe les fiches descriptives des produits nécessaires à la réalisation des prestations.", ["Fiches descriptives des produits"]),
    ("Décrire la provenance, avec présentation des fiches techniques à joindre obligatoirement", ["Fiches techniques"]),
    ("La personne présente en réunion (CV à joindre)", ["CV"]),
    ("Joindre obligatoirement les certificats de formation de l'équipe, et indiquer les dates", ["Certificats de formation de l'équipe"]),
    ("Joindre la fiche technique du mortier\nJoindre la Fiche technique du mortier", ["Fiche technique du mortier"]),
    # le choix est laissé, ou la pièce a déjà sa ligne, ou rien n'est à joindre
    ("Procédure de mise en œuvre (ou joindre la fiche procédure complète)", []),
    ("Joindre un devis détaillé. Joindre le planning et indiquer sa référence", []),
    ("Se référer à l'annexe 2 pour le matériel. Les fiches de contrôle sont décrites ici.", []),
    ("", []), (None, []),
])
def test_ce_que_le_cadre_demande_de_joindre(texte, noms):
    assert _noms(texte) == noms


def test_la_phrase_est_entiere():
    loin = "".join(f"paragraphe{n:03d} " for n in range(60))
    (_nom, phrase), = annexes_demandees(f"Titre.\n{loin}avec les fiches produits à joindre à l'offre. La suite n'en dit rien.")
    assert phrase.endswith("les fiches produits à joindre à l'offre.") and set(phrase.split()[:5]) < set(loin.split())
    (_nom, phrase), = annexes_demandees("Présenter l'équipe. Il est demandé le nom du responsable (CV à joindre). Puis le reste.")
    assert phrase == "Il est demandé le nom du responsable (CV à joindre)."


def test_le_cadre_d_un_lot_ne_vaut_que_pour_lui():
    cadre = lambda lots: SimpleNamespace(file_name="Cadre.docx", related_lots=lots, extracted_text="Joindre les fiches techniques des portes")
    lots_du_rc = ["lot1", "lot2"]
    assert [e.lot for e in exigences_du_cadre([cadre(None)], {"lot1", "lot2"}, lots_du_rc)] == [None]
    assert [e.lot for e in exigences_du_cadre([cadre(["lot2"])], {"lot1", "lot2"}, lots_du_rc)] == ["lot2"]
    assert exigences_du_cadre([cadre(["lot2"])], {"lot1"}, lots_du_rc) == []


def test_elles_entrent_dans_la_liste_une_seule_fois(db_session, test_org):
    """Demandée aussi au règlement, une pièce n'a qu'une ligne ; le fichier que l'entreprise a rempli n'en ajoute aucune."""
    projet = Project(id=str(uuid.uuid4()), organization_id=test_org.id, name="Entretien de la voirie")
    db_session.add(projet)
    db_session.flush()
    trame = "Matériel (joindre les fiches descriptives des engins)\nFournitures : fiches techniques à joindre"
    for nom, rempli, texte in (("Trame.doc", False, trame), ("Trame remplie.doc", True, "Joindre les notices des pompes")):
        db_session.add(ProjectDocument(project_id=projet.id, file_name=nom, file_url=f"x/{nom}", type="cadre_reponse", extracted_text=texte, is_user_completed=rempli))
    db_session.add(ComplianceItem(project_id=projet.id, exigence_text="Remettre les fiches techniques des matériaux", category="offre", priority="obligatoire",
                                  source_document="RC.pdf", source_page=4, source_excerpt="les fiches techniques des matériaux",
                                  piece={"type": "autre", "nom": "Fiches techniques des matériaux", "quand": "depot", "si": None}))
    db_session.commit()
    generate_checklist_from_db(db_session, projet.id, test_org.id)
    lignes = {l.details: l for l in db_session.query(ChecklistItem).filter(ChecklistItem.project_id == projet.id) if "iche" in (l.details or "") or "otice" in (l.details or "")}
    assert set(lignes) == {"Fiches descriptives des engins", "Fiches techniques des matériaux"}
    engins = lignes["Fiches descriptives des engins"]
    assert (engins.quand, engins.document_group, engins.source_document) == ("depot", "fournir", "Trame.doc")
    assert engins.source_in_rc == "Matériel (joindre les fiches descriptives des engins)"
