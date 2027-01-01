"""Le tableau de prix rendu est-il encore celui de l'acheteur (`services/trame_des_prix.py`) ? Tableaux inventés."""
import time
from types import SimpleNamespace

import docx
import pytest

from models.checklist_item import ChecklistItem
from models.project import Project, ProjectDocument
from services import dpgf_checker, extraction_processus, trame_des_prix
from services.dpgf_checker import check_dpgf
from services.pdfium_processus import TravailPdfiumEchoue
from tests.test_controle_tableau_de_prix import ENTETE, FACADE
from tests.test_tableurs_lecture import _ods, _xlsx

VIERGE = [[*l[:4], *([None] * (len(l) - 4))] for l in FACADE]
# Deux chapitres aux mêmes ouvrages, comme dans tout tableau de réseaux ; les prix sont sur les lignes de l'entreprise.
RESEAUX = [ENTETE, ["1", "EAUX USÉES"], ["17", "Fouilles en tranchée", "m³", 210], ["18", "Canalisation fonte DN 200", "ml", 60],
           ["21", "Remblai", "m³", 90], ["2", "EAUX PLUVIALES"], ["17", "Fouilles en tranchée", "m³", 150],
           ["18", "Canalisation fonte DN 200", "ml", 80], ["21", "Remblai", "m³", 90], ["24", "Enrobés", "m²", 12.5]]


def _chiffre(lignes):
    return [[*l, 10, l[3] * 10] if len(l) == 4 else l for l in lignes]


@pytest.fixture
def face_a(tmp_path):
    """Ce que la comparaison ajoute au rapport : (à relire, à savoir)."""
    def comparer(rendu, trame, ecrire=(_xlsx, "xlsx"), chez_l_acheteur=(_xlsx, "xlsx")):
        fichiers = []
        for nom, lignes, (ecrivain, suffixe) in (("rendu", rendu, ecrire), ("trame", trame, chez_l_acheteur)):
            fichiers.append(tmp_path / f"{nom}.{suffixe}")
            fichiers[-1].write_bytes(ecrivain(lignes if isinstance(lignes, dict) else {"DPGF": lignes}))
        seul, compare = check_dpgf(fichiers[0]), check_dpgf(fichiers[0], None, fichiers[1])
        assert {**compare, "valid": 0, "warnings": 0, "notes": 0} == {**seul, "valid": 0, "warnings": 0, "notes": 0}
        assert compare["valid"] == (not compare["warnings"])
        return [w for w in compare["warnings"] if w not in seul["warnings"]], [n for n in compare["notes"] if n not in seul["notes"]]
    return comparer


@pytest.mark.parametrize("rendu, trame", [(FACADE, VIERGE), (_chiffre(RESEAUX), RESEAUX), (_chiffre(RESEAUX), _chiffre(RESEAUX))])
def test_le_tableau_de_l_acheteur_rempli_ne_recoit_aucune_remarque(face_a, rendu, trame):
    assert face_a(rendu, trame) == ([], [])
    assert face_a(rendu, trame, ecrire=(_ods, "ods")) == ([], [])


def test_une_quantite_changee_se_dit_a_sa_ligne(face_a):
    """« Fouilles » revient dans chaque chapitre : la remarque vise le bon."""
    rendu = [list(l) for l in RESEAUX]
    rendu[6][3] = 210
    assert face_a(_chiffre(rendu), RESEAUX) == (["1 quantité différente de celle de l'acheteur : ligne 7 (Fouilles en tranchée : 210 au lieu de 150)"], [])
    rendu[9][3] = 1250
    dites, _ = face_a(_chiffre(rendu), RESEAUX)
    assert dites == ["2 quantités différentes de celles de l'acheteur : ligne 7 (Fouilles en tranchée : 210 au lieu de 150), "
                     "ligne 10 (Enrobés : 1\u00a0250 au lieu de 12,5)"]


def test_une_quantite_que_l_acheteur_laisse_vide_est_a_l_entreprise(face_a):
    trame = [l if i != 2 else [*l[:3], None] for i, l in enumerate(RESEAUX)]
    assert face_a(_chiffre(RESEAUX), trame) == ([], [])


def test_une_ligne_sans_unite_chez_l_acheteur_n_est_pas_un_oubli_de_l_entreprise(tmp_path):
    """Vu sur trois vrais tableaux : « Soffites » a une unité au premier bâtiment et n'en a pas au dernier, où rien n'est à chiffrer."""
    def batiment(n, *soffites):
        return [[f"{n}", f"BATIMENT {n}"], [f"{n}.1", "Plafonds", "m²", 20], [f"{n}.2", "Soffites", *soffites]]
    trame = [ENTETE, *batiment(1, "m²", 5), *batiment(2, "m²", 8), *batiment(3)]
    rendu = _chiffre(trame)
    for nom, lignes in (("trame", trame), ("rendu", rendu), ("vierge", [ENTETE, *batiment(1), *batiment(2), *batiment(3)])):
        (tmp_path / f"{nom}.xlsx").write_bytes(_xlsx({"DPGF": lignes}))
    oubliee = "1 ligne sans prix : ligne 10 (Soffites)"
    assert check_dpgf(tmp_path / "rendu.xlsx")["warnings"] == [oubliee]                     # sans le fichier de l'acheteur, rien ne le dit
    compare = check_dpgf(tmp_path / "rendu.xlsx", None, tmp_path / "trame.xlsx")
    assert (compare["warnings"], compare["nb_lignes"], compare["nb_lignes_vides"]) == ([], 5, 0)
    assert oubliee in check_dpgf(tmp_path / "rendu.xlsx", None, tmp_path / "vierge.xlsx")["warnings"]     # l'acheteur n'a mis d'unité nulle part


def test_une_ligne_retiree_se_dit_a_son_numero_chez_l_acheteur(face_a):
    rendu = [l for i, l in enumerate(_chiffre(RESEAUX)) if i != 6]
    assert face_a(rendu, RESEAUX) == (
        ["1 ligne du fichier de l'acheteur ne se retrouve pas dans ce tableau : ligne 7 (Fouilles en tranchée)"], [])
    long = [ENTETE, *([str(n), f"Ouvrage {chr(65 + n)}", "u", n] for n in range(1, 21))]
    rendu = [l for i, l in enumerate(_chiffre(long)) if i not in (2, 3, 4, 9)]
    assert face_a(rendu, long)[0] == ["4 lignes du fichier de l'acheteur ne se retrouvent pas dans ce tableau : lignes 3 à 5 et 10 de son fichier"]


def test_une_quantite_seule_sous_son_intitule_se_retrouve_par_lui(face_a):
    """L'unité et la quantité sur leur propre ligne, sous l'intitulé (logiciels de métré) : la ligne retirée se nomme."""
    trame = [ENTETE, *(l for n, nom in enumerate(("Installation", "Formation", "DOE"), 1) for l in ([f"1.{n}", nom], [None, None, "ENS", 1]))]
    assert face_a(_chiffre(trame), trame) == ([], [])
    rendu = [l for i, l in enumerate(_chiffre(trame)) if i not in (3, 4)]
    assert face_a(rendu, trame)[0] == ["1 ligne du fichier de l'acheteur ne se retrouve pas dans ce tableau : ligne 5 (Formation)"]


def test_une_ligne_passee_dans_un_autre_chapitre_n_y_change_pas_les_autres(face_a):
    """Autant de « Fouilles » des deux côtés : appariées sans leur chapitre, les deux quantités sembleraient changées."""
    rendu = [l for i, l in enumerate(RESEAUX) if i != 2]
    rendu.insert(6, ["17", "Fouilles en tranchée", "m³", 40])
    assert face_a(_chiffre(rendu), RESEAUX)[0] == ["1 quantité différente de celle de l'acheteur : ligne 7 (Fouilles en tranchée : 40 au lieu de 210)"]


def test_une_designation_completee_n_est_pas_changee(face_a):
    rendu = _chiffre(RESEAUX)
    rendu[3] = ["18", "Canalisation fonte DN 200 - Marque proposée : Exemple", *rendu[3][2:]]
    assert face_a(rendu, RESEAUX) == ([], [])
    rendu[3] = ["18", "Canalisation PVC DN 200", *rendu[3][2:]]
    assert face_a(rendu, RESEAUX) == (["1 libellé différent de celui de l'acheteur : ligne 4 (Canalisation PVC DN 200)"], [])
    sans_numero = [[None, *l[1:]] for l in RESEAUX]
    assert face_a([[None, *l[1:]] for l in rendu], sans_numero)[0] == ["1 libellé différent de celui de l'acheteur : ligne 4 (Canalisation PVC DN 200)"]


def test_une_ligne_ajoutee_est_a_savoir(face_a):
    """Beaucoup de règlements le permettent : rien à relire."""
    rendu = _chiffre([*RESEAUX, ["25", "Signalisation provisoire", "ft", 1]])
    assert face_a(rendu, RESEAUX) == ([], ["1 ligne ajoutée à celles de l'acheteur : ligne 11 (Signalisation provisoire)"])


def test_le_devis_de_l_entreprise_n_est_pas_le_tableau_de_l_acheteur(face_a):
    devis = [ENTETE, ["A", "Terrassements généraux", "ens", 1, 10, 10], ["B", "Réseaux enterrés", "ens", 1, 10, 10]]
    fin = "de celui de l'acheteur : vérifiez que c'est bien le sien, dans sa dernière version, que vous avez rempli"
    assert face_a(devis, RESEAUX) == ([f"Ce tableau ne reprend aucune des 7 lignes {fin}"], [])
    assert face_a([*devis, ["18", "Canalisation fonte DN 200", "ml", 60, 10, 600]], RESEAUX) == ([f"Ce tableau reprend 1 des 7 lignes {fin}"], [])


def test_chaque_onglet_se_compare_au_sien(face_a):
    """Un classeur de tous les lots, où seul le lot de l'entreprise est rempli ; un onglet renommé ; une feuille de calcul de l'entreprise."""
    trame = {"Lot 1": VIERGE, "Lot 2": RESEAUX}
    assert face_a({"Lot 1": VIERGE, "Lot 2": _chiffre(RESEAUX)}, trame)[0] == []
    rendu = _chiffre(RESEAUX)
    rendu[2] = [*rendu[2][:3], 200, 10, 2000]
    attendu = "1 quantité différente de celle de l'acheteur : ligne 3 (Fouilles en tranchée : 200 au lieu de 210)"
    assert face_a({"Voirie Exemple": rendu}, trame)[0] == [attendu]
    sous_detail = [ENTETE, ["x", "Main-d'œuvre", "h", 12, 40, 480]]
    assert face_a({"Lot 2": rendu, "Sous-détail": sous_detail}, trame)[0] == [f"Onglet « Lot 2 » : {attendu}"]


def test_un_tableau_word_se_compare_aussi(face_a, tmp_path):
    def _word(feuilles):
        doc = docx.Document()
        for lignes in feuilles.values():
            tableau = doc.add_table(0, 6)
            for ligne in lignes:
                for cellule, valeur in zip(tableau.add_row().cells, [*ligne, *[None] * 6]):
                    cellule.text = "" if valeur is None else str(valeur)
        doc.save(tmp_path / "x.docx")
        return (tmp_path / "x.docx").read_bytes()
    word = (_word, "docx")
    rendu = [l for i, l in enumerate(_chiffre(RESEAUX)) if i != 9]
    assert face_a(_chiffre(RESEAUX), RESEAUX, word, word) == ([], [])
    assert face_a(rendu, RESEAUX, word, word) == (["1 ligne du fichier de l'acheteur ne se retrouve pas dans ce tableau : « Enrobés »"], [])
    assert face_a(rendu, RESEAUX, word) == ([], [])                                      # l'un en Word, l'autre en tableur : non comparés


def test_le_fichier_de_l_acheteur_ne_fait_jamais_echouer_le_controle(face_a, tmp_path, monkeypatch):
    assert face_a(FACADE, VIERGE, chez_l_acheteur=(lambda _: b"abime", "xlsx")) == ([], [])
    vrai = extraction_processus.lire_hors_api

    def trop_long(fonction, chemin, trame=None, **k):
        if trame:
            raise TravailPdfiumEchoue("delai")
        return vrai(fonction, chemin, trame, **k)
    monkeypatch.setattr(dpgf_checker.extraction_processus, "lire_hors_api", trop_long)
    assert face_a(FACADE, VIERGE) == ([], [])


def test_vingt_mille_lignes_se_comparent_vite():
    def ligne(n, q):
        return SimpleNamespace(numero=n, libelle="Fouilles", cle="fouilles", numero_de_prix="1", quantites=(q,), a_chiffrer=True)
    debut = time.perf_counter()
    ecarts = trame_des_prix.comparer([ligne(n, n % 7) for n in range(19_000)], [ligne(n, n % 5) for n in range(20_000)])
    assert time.perf_counter() - debut < 3 and len(ecarts.retirees) == 1000


def test_au_depot_le_tableau_se_compare_a_celui_du_dossier(client, db_session, test_org, tmp_path, monkeypatch):
    import routers.candidature as candidature
    from services import file_storage
    monkeypatch.setattr(candidature, "UPLOADS_ROOT", tmp_path)
    monkeypatch.setattr(file_storage, "UPLOADS_ROOT", tmp_path)
    (tmp_path / "dpgf.xlsx").write_bytes(_xlsx({"DPGF": RESEAUX}))
    db_session.add(Project(id="p-trame", organization_id=test_org.id, name="Réseaux"))
    db_session.flush()
    db_session.add(ProjectDocument(id="vierge", project_id="p-trame", type="dpgf_template", file_url="/uploads/dpgf.xlsx", file_name="DPGF.xlsx"))
    db_session.add(ChecklistItem(id="prix", project_id="p-trame", document_type_required="dpgf_template", source_kind="dce_template", status="manquant",
                                 document_group="workflow", template_project_doc_id="vierge"))
    db_session.commit()

    def deposer(lignes):
        reponse = client.post("/api/projects/p-trame/checklist/prix/upload-completed", files={"file": ("DPGF.xlsx", _xlsx({"DPGF": lignes}))})
        assert reponse.status_code == 200, reponse.text
        return reponse.json()

    assert (deposer(_chiffre(RESEAUX))["status"], deposer(_chiffre(RESEAUX))["motif"]) == ("present", None)
    rendu = deposer(_chiffre([l for l in RESEAUX if l[1] != "Enrobés"]))
    assert rendu["status"] == "warning" and "ligne 10 (Enrobés)" in rendu["motif"]
