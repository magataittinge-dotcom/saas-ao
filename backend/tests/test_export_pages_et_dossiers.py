"""Recette du 2/11 : R27 (pages annoncées à l'export) et R28 (dossiers vides dans le ZIP). Contenu inventé.

R27 — l'écran d'export annonçait 38 pages pour un PDF de 46 (et 35 pour 43 sur le mémoire réel du 2/11) : il les
estimait au nombre de mots. Elles sont comptées (`services/pages_memoire.py`) : ce sont celles du PDF du ZIP.
R28 — le ZIP ne crée plus de dossier vide (« 01_Candidature/ », « 03_Technique/ » sans fichier)."""
import io
import zipfile

import pytest

from models.memoire import MemoireTechnique
from models.project import Project
from services.pdf_export import soffice_available
from services.pdf_lecture import lire_pages


@pytest.mark.skipif(not soffice_available(), reason="LibreOffice absent de cet environnement")
def test_les_pages_annoncees_sont_celles_du_pdf_remis(client, db_session, test_org):
    """Avec ses dessins : l'organigramme, l'équipe et le planning sur sa page en paysage."""
    texte = "Les supports sont sondés au marteau, puis les zones creuses purgées jusqu'au support sain avant toute reprise. " * 9
    db_session.add(Project(id="proj-r27", organization_id=test_org.id, name="AO fictif R27"))
    db_session.add(MemoireTechnique(
        project_id="proj-r27", version=1,
        variables={"nb_ouvriers": 4, "gantt_phases": [{"nom": "Installation", "duree_semaines": 2}, {"nom": "Ravalement", "duree_semaines": 30}]},
        content_json={"preambule": texte, "partie_a": {"historique": f"{texte}\n\n{texte}"}, "partie_b": {"demarrage": "- " + texte},
                      "partie_c": {"methodologie": f"{texte}\n\n| Phase | Ce qui est fait |\n|---|---|\n| Une | {texte} |", "delai": texte}}))
    db_session.commit()
    annonce = client.get("/api/projects/proj-r27/export/detail").json()["memoire_info"]
    remis = zipfile.ZipFile(io.BytesIO(client.get("/api/projects/proj-r27/export/zip").content))
    pdf = next(n for n in remis.namelist() if n.endswith("Memoire_technique.pdf"))
    assert (annonce["pages"], len(lire_pages(remis.read(pdf)))) == (6, 6)


def test_zip_sans_dossier_vide(client, db_session, test_org):
    db_session.add(Project(id="proj-r28", organization_id=test_org.id, name="AO fictif R28",
                           selected_lot_name="Lot fictif"))
    db_session.add(MemoireTechnique(id="mem-r28", project_id="proj-r28", version=1, content_json={
        "preambule": "Préambule fictif.", "partie_a": {"implantation": "Siège fictif."},
        "partie_b": {}, "partie_c": {}}))
    db_session.commit()
    resp = client.get("/api/projects/proj-r28/export/zip")
    assert resp.status_code == 200, resp.text
    noms = zipfile.ZipFile(io.BytesIO(resp.content)).namelist()
    dossiers = [n for n in noms if n.endswith("/")]
    for d in dossiers:
        assert any(n.startswith(d) and n != d for n in noms), f"dossier vide dans le ZIP : {d}"
    assert any("/02_Offre/01_Memoire_technique." in n for n in noms)
    assert not any("01_Candidature" in n or "03_Technique" in n for n in noms)
