"""Un règlement limite parfois le nombre de lots qu'une même entreprise peut demander, ou se voir attribuer : à savoir avant de choisir."""
import time
from types import SimpleNamespace

import pytest

from models.project import Project, ProjectDocument
from services.lots_au_plus import lots_au_plus


def _lu(texte, nb=5, type_="rc"):
    return lots_au_plus([SimpleNamespace(type=type_, extracted_text=texte)], nb)


@pytest.mark.parametrize("phrase, presenter, attribuer", [
    ("Un même candidat pourra se voir attribuer un nombre maximal de 2 lots.", None, 2),
    ("Possibilité de présenter une offre pour un nombre maximal de 2 lots.", 2, None),
    ("Le nombre maximal de lots pouvant être attribués au même soumissionnaire est fixé à 3.", None, 3),
    ("Nombre maximal de lots pouvant être attribués à un seul soumissionnaire : 2.", None, 2),
    ("Un candidat ne pourra se voir attribuer plus de deux (2) lots.", None, 2),
    ("Chaque candidat ne peut soumissionner que pour un seul lot.", 1, None),
    ("Les candidats peuvent présenter une offre pour tous les lots, mais chacun ne pourra être titulaire que de 2 lots au maximum.", None, 2),
    ("Les candidats peuvent répondre à 3 lots au plus.", 3, None),
    ("Le nombre de lots attribués à une même entreprise est limité à 3 lots.", None, 3),
])
def test_les_facons_de_l_ecrire(phrase, presenter, attribuer):
    assert _lu(f"Les prestations sont réparties en 5 lots.\n{phrase}\nLes offres sont jugées lot par lot.") == {
        "presenter": presenter, "attribuer": attribuer, "phrase": phrase}


@pytest.mark.parametrize("phrase", [
    "Les candidats ont la possibilité de soumettre des offres pour tous les lots.",
    "Les entreprises peuvent répondre à un ou plusieurs lots.",
    "Une remise est consentie si l'entreprise obtient plus de 2 lots.",                                   # rien n'y est interdit
    "Le candidat classé 1er pourra se voir attribuer les 2 lots de son choix.",
    "Le nombre maximal de lots pouvant être attribués à une même entreprise est précisé sous 15 jours.",
    "La visite dure 2 lots au maximum.",                                                                    # de qui parle-t-on ?
    "Un candidat ne peut se voir attribuer plus de 2 lots. Un candidat ne peut se voir attribuer plus de 3 lots.",
])
def test_au_moindre_doute_rien(phrase):
    assert _lu(phrase) is None


def test_une_limite_qui_couvre_tous_les_lots_n_en_est_pas_une():
    phrase = "Un même candidat pourra se voir attribuer un nombre maximal de 2 lots."
    assert _lu(phrase, 2) is None and _lu(phrase, 3)["attribuer"] == 2
    assert _lu(phrase, type_="cctp") is None
    deux = _lu(f"Possibilité de présenter une offre pour un nombre maximal de 4 lots. {phrase}", 4)
    assert (deux["presenter"], deux["attribuer"], deux["phrase"]) == (None, 2, phrase)                   # la phrase de la limite qui compte


def test_l_ecran_des_lots_le_recoit(client, db_session, test_org, monkeypatch):
    import routers.projects as projects_mod
    db_session.add(Project(id="p-limite", organization_id=test_org.id, name="AO"))
    doc = {"id": "rc-limite", "file_name": "RC.pdf", "file_url": "/uploads/projects/p-limite/RC.pdf", "type": "rc", "related_lots": None,
           "extracted_text": "Un même candidat pourra se voir attribuer un nombre maximal de 2 lots.\nSeuls les lots 1, 2 et 3 font l’objet de la présente consultation."}
    db_session.add(ProjectDocument(project_id="p-limite", **doc))
    db_session.commit()
    monkeypatch.setattr(projects_mod.lot_detector, "detect",
                        lambda *a, **k: [{"id": f"lot{n}", "nom": f"Lot {n} — Ouvrage inventé {n}", "confidence": 100, "sources": ["rc_table"]} for n in range(1, 6)])
    projects_mod._run_lot_detection_background("p-limite", [doc], projects_mod.UPLOADS_ROOT, sans_ia=False)
    ecartes = client.get("/api/projects/p-limite/lots").json()["ecartes"]
    assert ecartes["lots_au_plus"] == {"presenter": None, "attribuer": 2, "phrase": "Un même candidat pourra se voir attribuer un nombre maximal de 2 lots."}


@pytest.mark.parametrize("motif", ["nombre maximal de lots ", "attribuer plus de ", "maximum de 2 lots ", "candidat ne "])
def test_un_texte_enorme_se_lit_vite(motif):
    debut = time.perf_counter()
    _lu(motif * (300_000 // len(motif)))
    assert time.perf_counter() - debut < 3
