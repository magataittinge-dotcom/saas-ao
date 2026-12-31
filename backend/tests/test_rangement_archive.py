"""Une archive rangée par dossiers (services/rangement_archive.py). Un AO garde ses pièces à plat : « Lot 1/CCTP.pdf » et « Lot 2/CCTP.pdf »
devenaient « CCTP.pdf » et « CCTP (2).pdf », lus tous deux pour chaque lot, et « Plans/A-101.pdf » restait à classer.

Noms et contenus inventés, aucun appel extérieur."""
import time

import pytest
from sqlalchemy import event

import routers.projects as projets
from database import engine
from services.file_storage import NOM_MAX
from services.rangement_archive import nommer
from tests.pdf_fabrique import pdf_texte
from tests.test_depot_memes_noms import (  # noqa: F401 — ao : fixture
    CCTP, CCTP_LOT2, CCTP_MODIFIE, RC, _archive, _contenu, _couples, _pieces, _remplacer, _seule, _sur_le_disque, _zip, ao)

# Par archive : ce que chaque fichier devient. « a = b » : le même fichier, rangé à deux endroits.
ARCHIVES = {
    "un dossier par lot": ("DCE", {
        "Lot 1/CCTP.pdf": "CCTP - Lot 1.pdf", "LOT 02 - FACADES/CCTP.pdf": "CCTP - Lot 2.pdf", "LOT 02 - FACADES/DPGF.xlsx": "DPGF - Lot 2.xlsx",
        "LOT 00 - GENERALITES/CCTP.pdf": "CCTP.pdf", "RC.pdf": "RC.pdf", "Lot 1/Plans/A-101.pdf": "A-101.pdf", "Lot 1/CCTP communs.pdf": "CCTP communs.pdf",
        "Lot 1/Document1.pdf": "Document1 - Lot 1.pdf", "Lot 1/CCTP (1).pdf": "CCTP - Lot 1 (1).pdf"}),
    "un lot 00 qui a un nom": ("DCE", {
        "Lot 00 - Désamiantage/CCTP.pdf": "CCTP - Lot 0.pdf", "Lot 00/CCTP.pdf": "CCTP.pdf", "Lot 1/CCTP.pdf": "CCTP - Lot 1.pdf"}),
    "les pièces de tous, copiées dans chaque lot": ("DCE", {
        "Lot 1/RC.pdf = Lot 2/RC.pdf": "RC.pdf", "Lot 1/AE.docx = Lot 2/AE.docx": "AE.docx",
        "Lot 1/CCTP.pdf": "CCTP - Lot 1.pdf", "Lot 2/CCTP.pdf": "CCTP - Lot 2.pdf"}),
    "une pièce de deux lots sur trois": ("DCE", {
        "Lot 3/CCTP.pdf = Lot 4/CCTP.pdf": "CCTP - Lots 3 et 4.pdf", "Lot 5/CCTP.pdf = Lot 5/PDF/CCTP.pdf": "CCTP - Lot 5.pdf"}),
    "un règlement par lot": ("DCE", {"Lot 1/RC.pdf = Lot 2/RC.pdf": "RC - Lots 1 et 2.pdf", "Lot 3/RC.pdf": "RC - Lot 3.pdf"}),
    "deux bâtiments": ("DCE", {
        "02 - Bâtiment A/Prix/DPGF.xlsx": "DPGF - Bâtiment A.xlsx", "03 - Bâtiment B/Prix/DPGF.xlsx": "DPGF - Bâtiment B.xlsx",
        "02 - Bâtiment A/CCTP Lot 2.pdf": "CCTP Lot 2 - Bâtiment A.pdf", "03 - Bâtiment B/CCTP Lot 2.pdf": "CCTP Lot 2 - Bâtiment B.pdf",
        "02 - Bâtiment A/CCAP.pdf": "CCAP.pdf"}),
    "deux bâtiments d'un lot": ("DCE", {
        "Lot 1/Bâtiment A/DPGF.xlsx": "DPGF - Bâtiment A - Lot 1.xlsx", "Lot 1/Bâtiment B/DPGF.xlsx": "DPGF - Bâtiment B - Lot 1.xlsx",
        "Lot 2/Bâtiment A/DPGF.xlsx": "DPGF - Lot 2.xlsx"}),
    "par nature": ("DCE", {
        "03 - CCTP/Lot 01 Gros œuvre.pdf": "Lot 01 Gros œuvre - CCTP.pdf", "04 - DPGF/Lot 01 Gros œuvre.pdf": "Lot 01 Gros œuvre - DPGF.pdf",
        "05 - Plans/RDC.pdf": "RDC.pdf"}),
    # Un dossier qui sépare deux pièces ne change ni leur lot, ni leur type : elles se numérotent alors, « RC.pdf » et « RC (2).pdf »
    "des dossiers qui trompent": ("DCE", {
        "3e étage/CCTP Lot 2.pdf": "CCTP Lot 2.pdf", "4e étage/CCTP Lot 2.pdf": "CCTP Lot 2 - 4e étage.pdf", "Additif 1/RC.pdf": "RC.pdf", "RC.pdf": "RC.pdf"}),
    "l'archive d'un seul lot": ("Lot 3 - Façades", {
        "CCTP.pdf": "CCTP - Lot 3.pdf", "AE.docx": "AE - Lot 3.docx", "RC.pdf": "RC.pdf", "Commun/CCTP.pdf": "CCTP.pdf"}),
    "le dossier d'un seul lot dans l'archive": ("DCE", {
        "Lot 3 - Façades/CCTP.pdf": "CCTP - Lot 3.pdf", "Lot 3 - Façades/Commun/CCTP.pdf": "CCTP.pdf", "Lot 3 - Façades/Prix/DPGF.xlsx": "DPGF - Lot 3.xlsx"}),
    "l'archive au nom d'un lot, avec les pièces des autres": ("Ecole lot 5", {
        "CCTP Lot 1.pdf": "CCTP Lot 1.pdf", "CCTP Lot 5.pdf": "CCTP Lot 5.pdf", "AE.docx": "AE.docx"}),
    "le même, dans un dossier de ce nom": ("Ecole lot 5", {
        "Ecole lot 5/CCTP Lot 1.pdf": "CCTP Lot 1.pdf", "Ecole lot 5/CCTP Lot 5.pdf": "CCTP Lot 5.pdf", "Ecole lot 5/AE.docx": "AE.docx"}),
    "l'archive de trois lots": ("Lots 1 à 3", {
        "CCTP Lot 1.pdf": "CCTP Lot 1.pdf", "AE.docx": "AE.docx", "Lot 2/AE.docx": "AE - Lot 2.docx"}),
    "des lots en lettres, des sous-lots": ("DCE", {
        "Lot A/CCTP.pdf": "CCTP - Lot A.pdf", "Lot B/CCTP.pdf": "CCTP - Lot B.pdf", "Lot 7.1/CCTP.pdf": "CCTP - Lot 7.1.pdf"}),
    # Le dossier des ouvrages exécutés d'un chantier fini : ses lots et ses cahiers techniques ne sont pas ceux du marché
    "des ouvrages existants": ("DCE Ecole", {
        "RC.pdf": "RC.pdf", "Lot 1/CCTP.pdf": "CCTP - Lot 1.pdf", "Lot 2/CCTP.pdf": "CCTP - Lot 2.pdf", "DOE Bat 3/Lot 6/CCTP.pdf": "CCTP - DOE.pdf",
        "DOE Bat 3/Lot 6/762.pdf": "762 - DOE.pdf", "Dossier des ouvrages exécutés/DPGF Lot 4.xls": "DPGF Lot 4 - DOE.xls",
        "Lot 1/A-101.pdf = DOE Bat 3/A-101.pdf": "A-101.pdf"}),
    "une archive qui parle d'ouvrages exécutés, et porte un règlement": ("Refonte des DOE", {"RC.pdf": "RC.pdf", "CCTP Lot 1.pdf": "CCTP Lot 1.pdf"}),
    "des dossiers sans lettre": ("DCE", {"1/CCTP.pdf": "CCTP - 1.pdf", "2/CCTP.pdf": "CCTP - 2.pdf"}),
}


@pytest.mark.parametrize("cas", ARCHIVES)
def test_le_nom_dit_ce_que_disait_le_dossier(cas):
    archive, attendus = ARCHIVES[cas]
    chemins = [[tuple(chemin.split("/")) for chemin in cle.split(" = ")] for cle in attendus]
    donnes = nommer([(places[0][-1], [(archive, *dossiers) for *dossiers, _ in places]) for places in chemins])
    assert dict(zip(attendus, [nom for nom, _ in donnes])) == attendus


def test_une_etiquette_garde_l_extension_et_tient_dans_la_colonne():
    ((nom, _),) = nommer([("é" * (NOM_MAX - 4) + ".pdf", [("DCE", "Lot 2")])])
    assert len(nom) == NOM_MAX and nom.endswith(" - Lot 2.pdf")
    batiments = nommer([("DPGF.xlsx", [("DCE", f"Bâtiment {lettre} " + "très long " * 11)]) for lettre in "AB"])
    assert [nom for nom, _ in batiments] == [f"DPGF - Bâtiment {lettre} très long très long très long très long très.xlsx" for lettre in "AB"]


def test_des_dossiers_hostiles_ne_ralentissent_pas():
    motifs = ("lot ", "lots 1, ", "pieces ", "commun ", "1 - ", "a.", "plan ", " " * 4)
    pieces = [("CCTP.pdf", [("DCE", *[(motif * 30)[:120]] * 8, str(i))]) for i, motif in enumerate(motifs * 25)]
    debut = time.perf_counter()
    nommer(pieces)
    assert time.perf_counter() - debut < 5


# ── Par la route ─────────────────────────────────────────────────────────────

def _rangees(db):
    return {nom: (d.type, d.related_lots) for nom, d in _pieces(db).items()}


def test_chaque_piece_garde_son_lot_et_son_type(client, db_session, ao):  # noqa: F811
    muet = pdf_texte(["CAHIER DES CLAUSES TECHNIQUES PARTICULIERES\nLot inventé"])
    r = _archive(client, ("DCE/Lot 1/CCTP.pdf", CCTP), ("DCE/Lot 2/CCTP.pdf", CCTP_LOT2), ("DCE/Lot 1/RC.pdf", RC), ("DCE/Lot 2/RC.pdf", RC),
                 ("DCE/Lot 2/Document1.pdf", muet), ("DCE/Plans/A-101.pdf", pdf_texte(["Niveau 1"])),
                 ("__MACOSX/DCE/Lot 1/._CCTP.pdf", b"x"), ("DCE/Lot 1/.cache/CCTP.pdf", CCTP),
                 ("DCE/Lot 1/~$CCTP.docx", b"x"), ("DCE/.DS_Store", b"x"), ("DCE/.~lock.CCTP.docx#", b"x"))
    assert r["deja_presentes"] == ["RC.pdf"] and r["extracted_count"] == 5 and r["ecartes"] == []
    assert _rangees(db_session) == {
        "CCTP - Lot 1.pdf": ("cctp", ["1"]), "CCTP - Lot 2.pdf": ("cctp", ["2"]), "RC.pdf": ("rc", ["all"]), "A-101.pdf": ("plan", ["info"]),
        "Document1 - Lot 2.pdf": ("cctp", ["2"])}, "le type de la dernière vient de son texte, son lot de son dossier"


def test_un_point_en_tete_du_nom_ne_cache_pas_une_piece(client, db_session, ao):  # noqa: F811
    """« . NOTES COMMUNES À TOUS LES CORPS D'ÉTAT.pdf », rangée ainsi pour passer avant les CCTP : sans un mot, elle n'entrait pas dans l'AO."""
    r = _archive(client, ("DCE/. CCTP/. NOTES COMMUNES.pdf", CCTP), ("DCE/. CCTP/.CCAP.pdf", pdf_texte(["CAHIER DES CLAUSES ADMINISTRATIVES"])))
    assert r["extracted_count"] == 2 and r["ecartes"] == []
    assert _rangees(db_session) == {"NOTES COMMUNES.pdf": ("cctp", ["all"]), "CCAP.pdf": ("ccap", ["all"])}


def test_la_meme_archive_n_ajoute_rien(client, db_session, ao):  # noqa: F811
    membres = [("Lot 1/CCTP.pdf", CCTP), ("Lot 2/CCTP.pdf", CCTP_LOT2), ("Bât A/DPGF.pdf", RC), ("Bât B/DPGF.pdf", CCTP_MODIFIE), ("Lot 1/RC.pdf", RC), ("Lot 2/RC.pdf", RC)]
    premiere = _archive(client, *membres)
    seconde = _archive(client, *membres)
    assert premiere["extracted_count"] == 5 and seconde["documents"] == [] and seconde["remplacements"] == []
    assert sorted(seconde["deja_presentes"]) == ["CCTP.pdf", "CCTP.pdf", "DPGF.pdf", "DPGF.pdf", "RC.pdf", "RC.pdf"]
    assert len(_sur_le_disque(ao)) == 5


def test_une_piece_corrigee_ne_remplace_que_celle_de_son_dossier(client, db_session, ao):  # noqa: F811
    _archive(client, ("Lot 1/CCTP.pdf", CCTP), ("Lot 2/CCTP.pdf", CCTP_LOT2), ("Bât A/DPGF.pdf", CCTP), ("Bât B/DPGF.pdf", RC))
    r = _archive(client, ("Lot 1/CCTP.pdf", CCTP), ("Lot 2/CCTP.pdf", CCTP_MODIFIE), ("Bât A/DPGF.pdf", CCTP_MODIFIE), ("Bât B/DPGF.pdf", RC))
    assert _couples(db_session, r) == [("CCTP - Lot 2 (2).pdf", "CCTP - Lot 2.pdf"), ("DPGF - Bât A (2).pdf", "DPGF - Bât A.pdf")]


def test_un_fichier_sorti_de_l_archive_s_y_reconnait(client, db_session, ao):  # noqa: F811
    """Le client dépose le dossier de l'acheteur, puis un seul de ses fichiers, qui a gardé son nom."""
    _archive(client, ("Lot 1/CCTP.pdf", CCTP), ("Lot 2/CCTP.pdf", CCTP_LOT2))
    assert _seule(client, "CCTP.pdf", CCTP_LOT2)["file_name"] == "CCTP - Lot 2.pdf"
    # Modifié : rien ne dit de quel lot il est. Il entre, sans question.
    r = _seule(client, "CCTP.pdf", CCTP_MODIFIE)
    assert (r["file_name"], r["deja_presentes"], r["remplacements"]) == ("CCTP.pdf", [], [])


@pytest.mark.parametrize("seul_d_abord", [True, False])
def test_le_seul_cctp_du_dossier_se_corrige_d_un_depot_a_l_autre(client, db_session, ao, seul_d_abord):  # noqa: F811
    """« CCTP.pdf » déposé seul, et celui de « Lot 2 » dans l'archive : l'un remplace peut-être l'autre."""
    seule, archive = (lambda contenu: _seule(client, "CCTP.pdf", contenu)), (lambda contenu: _archive(client, ("Lot 2/CCTP.pdf", contenu)))
    premier, second = (seule, archive) if seul_d_abord else (archive, seule)
    premier(CCTP)
    couple = ("CCTP - Lot 2.pdf", "CCTP.pdf")
    assert _couples(db_session, second(CCTP_MODIFIE)) == [couple if seul_d_abord else couple[::-1]]


def test_une_piece_connue_pour_un_lot_entre_pour_un_autre(client, db_session, ao):  # noqa: F811
    """Le même cahier, d'abord reçu pour le lot 1, vaut aussi pour le lot 2 : tenue pour déjà là, il n'y serait jamais lu."""
    _archive(client, ("Lot 1/CCTP.pdf", CCTP))
    r = _archive(client, ("Lot 1/CCTP.pdf", CCTP), ("Lot 2/CCTP.pdf", CCTP))
    assert r["deja_presentes"] == ["CCTP.pdf"]
    assert _rangees(db_session) == {"CCTP - Lot 1.pdf": ("cctp", ["1"]), "CCTP - Lot 2.pdf": ("cctp", ["2"])}


def test_remplacer_garde_le_lot_que_dit_la_nouvelle(client, db_session, ao):  # noqa: F811
    ancienne = _seule(client, "CCTP.pdf", CCTP)
    nouvelle = _archive(client, ("Lot 2/CCTP.pdf", CCTP_MODIFIE))["documents"][0]
    assert _remplacer(client, (ancienne["id"], nouvelle["id"])).status_code == 204
    assert _rangees(db_session) == {"CCTP - Lot 2.pdf": ("cctp", ["2"])}

    # La nouvelle version, déposée seule, prend la place et le nom de celle du lot
    seule = _seule(client, "CCTP.pdf", CCTP_LOT2)
    assert _remplacer(client, (nouvelle["id"], seule["id"])).status_code == 204
    assert _rangees(db_session) == {"CCTP - Lot 2.pdf": ("cctp", ["2"])} and _contenu(ao, _pieces(db_session)["CCTP - Lot 2.pdf"]) == CCTP_LOT2


def test_une_archive_par_lot_ou_dans_une_autre(client, db_session, ao):  # noqa: F811
    _archive(client, ("CCTP.pdf", CCTP), ("RC.pdf", RC), nom="Lot 1 - Gros œuvre.zip")
    r = _archive(client, ("CCTP.pdf", CCTP_LOT2), ("RC.pdf", RC), nom="Lot 2.zip")
    assert r["deja_presentes"] == ["RC.pdf"] and r["remplacements"] == []
    r = _archive(client, ("Lot 3.zip", _zip(("CCTP.pdf", CCTP_MODIFIE), ("Plans.zip", _zip(("101.pdf", pdf_texte(["Niveau 1"])))))))
    assert r["remplacements"] == [] and _rangees(db_session) == {
        "CCTP - Lot 1.pdf": ("cctp", ["1"]), "CCTP - Lot 2.pdf": ("cctp", ["2"]), "CCTP - Lot 3.pdf": ("cctp", ["3"]),
        "RC.pdf": ("rc", ["all"]), "101.pdf": ("plan", ["info"])}


def test_un_chemin_hostile_reste_dans_le_dossier_de_l_ao(client, db_session, ao):  # noqa: F811
    chemins = ["../../../etc/CCTP.pdf", "/etc/RC.pdf", "C:\\Lot 2\\DPGF.pdf", "a/" * 3000 + "Lot 3/AE.pdf", "Lot 4/" + "b" * 3000 + "/BPU.pdf", "Lot\x02 5/DQE.pdf"]
    r = _archive(client, *[(chemin, pdf_texte([str(i)])) for i, chemin in enumerate(chemins)])
    noms = {d["file_name"] for d in r["documents"]}
    assert {"CCTP.pdf", "RC.pdf", "DPGF - Lot 2.pdf", "AE - Lot 3.pdf", "BPU - Lot 4.pdf"} < noms and len(noms) == 6
    assert not any(c in nom for nom in noms for c in "\x02/\\")
    assert {p.parent for p in ao.rglob("*") if p.is_file()} == {ao / "projects" / "ao-redepose" / "dce"}


def test_une_grosse_archive_n_interroge_pas_la_base_piece_par_piece(client, db_session, ao, monkeypatch):  # noqa: F811
    monkeypatch.setattr(projets, "_extract_all_parallel", lambda *a: None)      # aucune n'est lue : redéposée, elle se fait relire
    _archive(client, ("RC.pdf", RC))
    lancees = []
    event.listen(engine, "before_cursor_execute", ecoute := lambda *a: lancees.append(a[2]))
    try:
        mesures = []
        for nombre in (3, 40):
            membres = [(f"Lot {i}/CCTP {nombre}.pdf", CCTP + b"%%%d" % i) for i in range(1, nombre + 1)]
            for nouvelles in (nombre, 0):
                lancees.clear()
                assert _archive(client, *membres)["extracted_count"] == nouvelles
                mesures.append(len(lancees))
    finally:
        event.remove(engine, "before_cursor_execute", ecoute)
    assert mesures[:2] == mesures[2:]
