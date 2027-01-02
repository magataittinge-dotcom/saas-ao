"""Les 32 cas de lots du banc G2 (nuit du 25/10), en tests — textes inventés.

Banc G2 sur l'ancien code : 6 cas conformes sur 32. Chaque cas : une entrée
réaliste, ce qu'on attend. Un cas encore à corriger est marqué
`xfail(strict=True)` avec sa raison : quand il est corrigé, la marque tombe dans
le même commit (un xfail strict qui passe fait échouer la suite).
Aucun appel IA : should_trigger dit seulement si le filet payant SERAIT déclenché.
"""
from types import SimpleNamespace

import openpyxl
import pytest

from services import document_tagger as DT
from services import lot_detector as LD
from services import lots_tableur
from services.ai import lot_fallback as LF

A_CORRIGER = pytest.mark.xfail(strict=True)


def ids(dets):
    return [d.id for d in dets]


# ─── RC : texte ──────────────────────────────────────────────────────────────

RC_VERTICAL = ("REGLEMENT DE LA CONSULTATION\nLOT\nINTITULE\n01\nTerrassements – VRD\n02\nMaçonnerie\n"
               "03\nÉtanchéité\n04\nSerrurerie\n")


def test_cas01_rc_tableau_vertical_temoin():
    assert ids(LD._detect_lots_from_rc_text(RC_VERTICAL, "rc")) == ["lot1", "lot2", "lot3", "lot4"]


def test_cas03_rc_vertical_intitule_sur_deux_lignes():
    rc = ("REGLEMENT DE LA CONSULTATION\nLOT\nINTITULE\n01\nTerrassements – VRD\n02\nCloisons – Doublages –\n"
          "Faux plafonds\n03\nÉtanchéité\n04\nSerrurerie\n05\nPeinture\n")
    d = LD._detect_lots_from_rc_text(rc, "rc")
    assert ids(d) == ["lot1", "lot2", "lot3", "lot4", "lot5"]
    assert d[1].nom == "Lot 02 — Cloisons – Doublages – Faux plafonds"


def test_cas04_rc_vertical_coupe_par_un_saut_de_page():
    rc = ("REGLEMENT DE LA CONSULTATION\nLOT\nINTITULE\n01\nTerrassements\n02\nMaçonnerie\n03\nÉtanchéité\n"
          "4417 – RC TRAVAUX\n5\n04\nSerrurerie\n05\nPeinture\n")
    d = LD._detect_lots_from_rc_text(rc, "rc")
    assert ids(d) == ["lot1", "lot2", "lot3", "lot4", "lot5"]


RC_SOMMAIRE = ("REGLEMENT DE LA CONSULTATION\nSOMMAIRE\n1\nOBJET DE LA CONSULTATION\n2\nCONDITIONS DE LA CONSULTATION\n"
               "3\nPRESENTATION DES OFFRES\n4\nJUGEMENT DES OFFRES\n"
               "Le marché est alloti en 2 lots :\nLot 1 : Maçonnerie\nLot 2 : Couverture\n")


def test_cas05_sommaire_du_rc_n_est_pas_un_tableau_de_lots():
    d = LD._detect_lots_from_rc_text(RC_SOMMAIRE, "rc")
    assert [x.nom for x in d] == ["Lot 1 — Maçonnerie", "Lot 2 — Couverture"]


def test_cas06_sommaire_puis_drop_ghosts():
    lots = [x.to_dict() for x in LD._detect_lots_from_rc_text(RC_SOMMAIRE, "rc")]
    annonce = LD.extract_announced_lot_count(RC_SOMMAIRE)
    assert [l["nom"] for l in LF.drop_ghosts(lots, annonce)] == ["Lot 1 — Maçonnerie", "Lot 2 — Couverture"]


RC_TRANCHES = ("REGLEMENT DE LA CONSULTATION\nLe marché n'est pas alloti. Il comporte une tranche ferme et deux "
               "tranches optionnelles.\nTranche 1 : rénovation du gymnase\nTranche 2 : création d'un préau\n")


def test_cas07_marche_non_alloti_a_tranches_aucun_lot():
    assert LD._detect_lots_from_rc_text(RC_TRANCHES, "rc") == []


def test_cas08_n_est_pas_alloti_ne_mentionne_pas_d_allotissement():
    assert LD.mentions_allotissement(RC_TRANCHES) is False


def test_cas09_non_alloti_sans_lot_pas_de_filet_ia_payant():
    mention = LD.mentions_allotissement("Le marché n'est pas alloti (lot unique).")
    assert LF.should_trigger([], None, mention)[0] is False


def test_cas10_sous_lots_7_1_et_7_2():
    rc = "REGLEMENT DE LA CONSULTATION\nLot 7.1 : Plomberie\nLot 7.2 : Ventilation\nLot 8 : Électricité\n"
    assert len(LD._detect_lots_from_rc_text(rc, "rc")) == 3


def test_cas11_lots_par_lettres():
    rc = "REGLEMENT DE LA CONSULTATION\nLot A – Terrassements\nLot B – Maçonnerie\nLot C – Couverture\n"
    assert len(LD._detect_lots_from_rc_text(rc, "rc")) == 3


def test_cas12_lots_sans_numero():
    rc = ("REGLEMENT DE LA CONSULTATION\nLe marché est alloti :\n- Lot Maçonnerie\n- Lot Couverture zinc\n"
          "- Lot Peinture\n")
    assert len(LD._detect_lots_from_rc_text(rc, "rc")) == 3


def test_cas13_deux_lots_sur_une_ligne():
    rc = ("REGLEMENT DE LA CONSULTATION\nLe marché comporte 3 lots.\nLots 1 et 2 : voir CCTP commun.\n"
          "Lot 3 et 4 : Menuiseries\n")
    assert not any("et 4" in x.nom for x in LD._detect_lots_from_rc_text(rc, "rc"))


def test_cas14_pse_rattachees_a_un_lot():
    rc = ("REGLEMENT DE LA CONSULTATION\nLot 2 – Maçonnerie\nPSE n°1 : enduit à la chaux\nLot 3 – Couverture\n"
          "PSE 2 – Lot 3 : chéneaux zinc\n")
    assert ids(LD._detect_lots_from_rc_text(rc, "rc")) == ["lot2", "lot3"]


# ─── Nombre de lots annoncé ──────────────────────────────────────────────────

def test_cas15_nombre_annonce_divisee_en_lots():
    assert LD.extract_announced_lot_count("La consultation est divisée en 9 lots.") == 9


def test_cas16_nombre_annonce_tranches_et_lots():
    assert LD.extract_announced_lot_count("Le marché comprend 2 tranches et 4 lots.") == 4


def test_cas17_nombre_annonce_lots_separes():
    assert LD.extract_announced_lot_count("Allotissement : 5 lots séparés") == 5


def test_cas18_nombre_annonce_decomposition_en_lots():
    assert LD.extract_announced_lot_count("Il est prévu une décomposition en lots : 6 lots.") == 6


# ─── Noms de fichiers ────────────────────────────────────────────────────────

def test_cas19_ilot_et_pilote_ne_sont_pas_des_lots():
    assert LD._detect_lots_from_filenames(["PLAN ILOT A.pdf", "ARCH PILOTE.pdf", "Notice îlot B.pdf"]) == []


# ─── Rattachement des pièces (document_tagger) ───────────────────────────────

@pytest.mark.parametrize("cas,nom,type_,attendu", [
    ("cas20", "CCTP Lot 10 Plomberie sanitaires.pdf", "cctp", ["10"]),
    ("cas21", "CCTP_Lot05_Facade_ITE.pdf", "cctp", ["5"]),
    ("cas22", "CCTP Lot 08 Portes coupe-feu.pdf", "cctp", ["8"]),
    ("cas23", "CCTP Lot 06 Plafonds acoustiques.pdf", "cctp", ["6"]),
    ("cas24", "CCTP Lot 11 Niveau 2 - Electricité.pdf", "cctp", ["11"]),
    ("cas25", "CCTP lot 00 Généralités.pdf", "cctp", ["all"]),
    pytest.param("cas26", "CCTP Lot 02 et 03 Menuiseries.pdf", "cctp", ["2", "3"]),
    ("cas27", "CCTP ilot 2 - lot 05 façades.pdf", "cctp", ["5"]),
    ("cas28", "Diagnostic plomb.pdf", "diagnostic", ["info"]),
    ("cas29", "PGC SPS.pdf", "pgc_sps", ["info"]),
])
def test_cas20_a_29_rattachement(cas, nom, type_, attendu):
    assert DT.assign_document_lots(nom, type_) == attendu


def test_cas30_sous_lot_01a_rattache_au_lot_01():
    nom = "DPGF Lot 01a GO.xlsx"
    docs = [SimpleNamespace(file_name=nom, related_lots=DT.assign_document_lots(nom, "dpgf_template"))]
    # Le RC ne définit que le lot 01 (décision du 25/10).
    assert [x.file_name for x in DT.get_documents_for_lot(docs, "lot1", ["lot1", "lot2"])] == [nom]


# ─── Classeurs (DPGF) ────────────────────────────────────────────────────────

def test_cas31_onglets_nommes_par_metier_sans_numero_invente(tmp_path):
    classeur = openpyxl.Workbook()
    classeur.active.title = "Page de garde"
    for nom in ("Electricité", "Plomberie", "Sécurité incendie", "Récapitulatif"):
        classeur.create_sheet(nom)["A1"] = "Désignation"
    chemin = tmp_path / "dpgf_onglets_metiers.xlsx"
    classeur.save(chemin)
    trouves = [x["id"] for x in LD.detect_lots_from_excel(str(chemin))]
    assert not any(i in ("lot5", "lot13") for i in trouves), trouves


def test_cas32_ferme_de_charpente_n_est_pas_une_tranche(tmp_path):
    classeur = openpyxl.Workbook()
    feuille = classeur.active
    feuille.title = "Lot 03 Charpente"
    feuille["A1"] = "DPGF – Lot 03 Charpente bois"
    feuille["A3"] = "Fermes bois lamellé-collé"
    feuille["A4"] = "Ferme type F1 portée 12 m"
    chemin = tmp_path / "dpgf_charpente.xlsx"
    classeur.save(chemin)
    assert all(not x.get("tranches") for x in LD.detect_lots_from_excel(str(chemin)))


@pytest.mark.parametrize("reglement, lots", [
    ("■ Allotissement et structure de la consultation :\nLa consultation n’est pas décomposée en lots pour les motifs suivants : impossible d'identifier des prestations distinctes.", []),
    ("Le marché est alloti. En cas de groupement, la consultation n'est pas décomposée en lots techniques.", ["lot1"]),      # il dit les deux
    ("Les offres sont remises en euros.", ["lot1"])])
def test_l_onglet_d_un_marche_sans_lots_n_en_fait_pas_un(tmp_path, reglement, lots):
    """Un département : « La consultation n'est pas décomposée en lots », et un DQE aux onglets « Lot 01 GC. T.F. » et « Lot 01 GC. T.O.1 »."""
    classeur = openpyxl.Workbook()
    for feuille, tranche in ((classeur.active, "T.F."), (classeur.create_sheet(), "T.O.1")):
        feuille.title, feuille["A1"], feuille["A3"] = f"Lot 01 GC. {tranche}", "Détail estimatif - TRANCHE FERME", "DESIGNATION DES OUVRAGES"
    (tmp_path / "dce").mkdir()
    classeur.save(tmp_path / "dce" / "DQE.xlsx")
    docs = [SimpleNamespace(id="1", file_name="RC.pdf", file_url="/uploads/dce/RC.pdf", type="rc", related_lots=None, extracted_text=reglement),
            SimpleNamespace(id="2", file_name="DQE.xlsx", file_url="/uploads/dce/DQE.xlsx", type="dqe_template", related_lots=None, extracted_text="")]
    assert [d["id"] for d in LD.LotDetector().detect(docs, tmp_path)] == lots


# ─── Bugs prioritaires (sprint Ozcan) ────────────────────────────────────────

def test_signature_a_paris_le_n_est_pas_le_lot_a():
    """« A Paris, le 12 mars » sous un tableau de lots : la lettre A de la
    préposition ne devient pas la ligne « lot A »."""
    rc = ("REGLEMENT DE LA CONSULTATION\nListe des lots\n2 Maçonnerie\n3 Couverture\n\n"
          "A Paris, le 12 mars 2026\nLe maître d'ouvrage\n")
    assert ids(LD._detect_lots_from_rc_text(rc, "rc")) == ["lot2", "lot3"]


def test_signature_a_paris_le_seule_sous_un_en_tete_de_lots():
    rc = "REGLEMENT DE LA CONSULTATION\nListe des lots\nA Paris, le 12 mars 2026\nLe maître d'ouvrage\n"
    assert LD._detect_lots_from_rc_text(rc, "rc") == []


def test_un_numero_coupe_en_fin_de_ligne_n_est_pas_un_lot_n():
    """La page de garde d'une annexe, en colonnes : « CCTP Lot N ⏎ ° 06.1 »."""
    rc = "REGLEMENT DE LA CONSULTATION\nLot 1 : Gros œuvre\nLot 6 : Menuiseries\n"
    annexe = "Annexe Lot N°06 –\nTableau des portes\nCommune de Valfleury\nBureau d'études - Tél : 02 00 00 00 00 CCTP Lot N\n° 06.1\nLot N \nLOT N°: 1\nLot N° à préciser\n"
    trouves = LD.detect_all_lots([SimpleNamespace(file_name="RC.pdf", type="rc", file_url=None, extracted_text=rc),
                                  SimpleNamespace(file_name="CCTP Lot n°06.1 Annexe portes.pdf", type="cctp", file_url=None, extracted_text=annexe)], None)
    assert {lot["id"] for lot in trouves} == {"lot1", "lot6"}


def test_lots_par_lettres_en_tableau_restent_detectes():
    rc = "REGLEMENT DE LA CONSULTATION\nListe des lots\nA Terrassements\nB Maçonnerie\nC Couverture\n"
    assert [x.nom for x in LD._detect_lots_from_rc_text(rc, "rc")] == [
        "Lot A — Terrassements", "Lot B — Maçonnerie", "Lot C — Couverture"]


def _det(lot, nom, conf, sources):
    return LD.LotDetection(id=lot, nom=nom, confidence=conf, sources=list(sources))


def test_fusion_le_tableau_du_rc_prime_sur_une_phrase_plus_longue_du_ccap():
    """Le libellé du tableau du RC (rc_table) l'emporte sur une mention du CCAP
    plus longue : le plus long ne gagne plus."""
    rc = [_det("lot2", "Lot 2 — Maçonnerie", 90, ["rc_table", "rc_text"])]
    ccap = [_det("lot2", "Lot 2 — Maçonnerie et gros œuvre selon article 3", 80, ["rc_text"])]
    assert LD._merge_detections(ccap, rc)[0].nom == "Lot 2 — Maçonnerie"
    assert LD._merge_detections(rc, ccap)[0].nom == "Lot 2 — Maçonnerie"


def test_fusion_le_nom_de_l_onglet_prime_sur_le_texte_d_une_cellule():
    onglet = [_det("lot3", "Lot 3 — Charpente", 85, ["excel"])]
    cellule = [_det("lot3", "Lot 3 — Charpente bois lamellé-collé bordereau", 65, ["excel"])]
    assert LD._merge_detections(cellule, onglet)[0].nom == "Lot 3 — Charpente"


def test_fusion_nom_vide_ne_gagne_jamais_et_complete_un_nom_plus_court():
    nu = [_det("lot4", "Lot 4", 75, ["excel"])]
    nomme = [_det("lot4", "Lot 4 — Étanchéité", 55, ["filename"])]
    assert LD._merge_detections(nu, nomme)[0].nom == "Lot 4 — Étanchéité"


def test_fusion_a_confiance_egale_le_rc_prime_sur_le_ccap():
    """Deux tableaux (RC et CCAP) de même confiance : le RC est la référence."""
    rc = _det("lot5", "Lot 5 — Peinture", 90, ["rc_table", "rc_text"])
    rc.nom_confidence = 95   # posé par detect_all_lots pour une pièce de type RC
    ccap = _det("lot5", "Lot 5 — Peinture intérieure et extérieure", 90, ["rc_table", "rc_text"])
    assert LD._merge_detections([ccap], [rc])[0].nom == "Lot 5 — Peinture"


def test_rc_vertical_le_texte_apres_le_tableau_n_est_pas_colle_au_dernier_lot():
    rc = ("REGLEMENT DE LA CONSULTATION\nLOT\nINTITULE\n01\nTerrassements\n02\nMaçonnerie\n03\nPeinture –\n"
          "Les variantes ne sont pas autorisées.\nArticle 2\n")
    assert [x.nom for x in LD._detect_lots_from_rc_text(rc, "rc")][-1] == "Lot 03 — Peinture"


def test_allotissement_positif_et_negatif():
    assert LD.mentions_allotissement("Le marché est alloti en 9 lots.") is True
    assert LD.mentions_allotissement("Le marché n’est pas passé en lot unique : il est alloti.") is True
    assert LD.mentions_allotissement("Marché non alloti.") is False
    assert LD.mentions_allotissement("Le marché est passé sans allotissement.") is False


@pytest.mark.parametrize("phrase", [
    "1.4 ALLOTISSEMENT\nCompte tenu de la nature des travaux, il n’est pas\nprévu de décomposition en lots.",
    "Allotissement\tNON\t1.2", "Allotissement : sans objet", "Structure Lot unique",
    "La consultation n’est pas décomposée en lots pour les motifs suivants :", "Les travaux ne sont pas divisés en plusieurs lots.",
    "Les opérateurs économiques souhaitant candidater au lot unique de la consultation",
    "La présente consultation ne fait pas l’objet d’allotissement.", "Ce marché ne fait pas l’objet d’une division en lots.",
    "3.4.1 Allotissement\nLa présente consultation porte sur un marché unique de travaux de peinture.",
    "La consultation donnera lieu à l’attribution \nd’un marché unique.",
])
def test_un_dossier_qui_dit_n_avoir_pas_de_lots_n_appelle_pas_l_ia(phrase):
    """La phrase est souvent dans une seule pièce ; les autres parlent de lots par habitude, l'acte d'engagement laisse un blanc à remplir."""
    autres = {"CCTP.pdf": "Le titulaire du lot concerné fournit ses fiches. L'allotissement des végétaux est homogène.",
              "AE.docx": "En cas d’allotissement, un formulaire par lot.\nau lot n°……. ou aux lots n°…………… (en cas d’allotissement) ;"}
    assert LF.filet_necessaire({"CCAP.pdf": phrase, **autres}, [], None) is False
    assert LF.filet_necessaire({"CCAP.pdf": "Les travaux sont décrits au CCTP.", **autres}, [], None) is True


def test_un_marche_alloti_dont_une_piece_parle_de_lot_unique_garde_le_filet():
    rc = "Le marché est alloti. Chaque lot fait l’objet d’un marché.\nLot Maçonnerie, lot Couverture"
    assert LF.filet_necessaire({"RC.pdf": rc, "CCAP.pdf": "Marché non alloti."}, [], None) is True
    assert LF.filet_necessaire({"RC.pdf": "La consultation porte sur un marché unique par lot. Lot n° 1 et lot n° 2."}, [], None) is True
    assert LF.filet_necessaire({"RC.pdf": "Les prestations sont réparties en deux lots", "CCAP.pdf": "Lot unique"}, [], None) is True


def test_un_acte_d_engagement_seul_ne_fait_pas_chercher_des_lots():
    ae = ("En cas d’allotissement, un formulaire ATTRI1 peut être établi pour chaque lot.\n"
          "à l’ensemble du marché public (en cas de non-allotissement) ;\nau lot n°……. ou aux lots n°…………… du marché public ;")
    assert LF.filet_necessaire({"AE.docx": ae}, [], None) is False


def test_une_tranche_mentionnee_avec_des_lots_ne_change_pas_les_lots():
    rc = "REGLEMENT DE LA CONSULTATION\nLot 1 : Maçonnerie (tranche ferme)\nLot 2 : Couverture\nTranche 3 : préau\n"
    assert ids(LD._detect_lots_from_rc_text(rc, "rc")) == ["lot1", "lot2"]


def test_sous_lots_ont_chacun_leur_identifiant():
    rc = "REGLEMENT DE LA CONSULTATION\nLot 7.1 : Plomberie\nLot 7.2 : Ventilation\nLot 8 : Électricité\n"
    d = LD._detect_lots_from_rc_text(rc, "rc")
    assert ids(d) == ["lot7a", "lot7b", "lot8"]
    assert [x.nom for x in d][:2] == ["Lot 7.1 — Plomberie", "Lot 7.2 — Ventilation"]


def test_deux_lots_sur_une_ligne_portent_la_meme_designation():
    rc = "REGLEMENT DE LA CONSULTATION\nLot 3 et 4 : Menuiseries\nLot 5 : Peinture\n"
    d = LD._detect_lots_from_rc_text(rc, "rc")
    assert [(x.id, x.nom) for x in d] == [("lot3", "Lot 3 — Menuiseries"), ("lot4", "Lot 4 — Menuiseries"),
                                          ("lot5", "Lot 5 — Peinture")]


def test_un_lot_cite_dans_une_phrase_sans_numero_n_est_pas_une_liste():
    rc = "REGLEMENT DE LA CONSULTATION\nLe lot Maçonnerie est réalisé en entreprise.\nLot unique\n"
    assert LD._detect_lots_from_rc_text(rc, "rc") == []


def test_fichier_sous_lot_et_deux_lots_dans_le_nom():
    assert DT.assign_document_lots("DPGF Lot 7.1 Plomberie.xlsx", "dpgf_template") == ["7a"]
    assert DT.assign_document_lots("CCTP Lot 5 & 6.pdf", "cctp") == ["5", "6"]
    assert DT.assign_document_lots("CCTP Lot 5 et 12 pièces.pdf", "cctp") == ["5", "12"]


def test_famille_en_mots_entiers():
    assert LD._famille("Electricité courants forts") == 15
    assert LD._famille("Façade ITE") == 5
    assert LD._famille("Maçonnerie") == 2


def test_onglet_de_metier_rejoint_le_lot_du_rc_qui_porte_le_meme_metier():
    rc = LD.LotDetection(id="lot9", nom="Lot 09 — Électricité courants forts", confidence=90,
                         sources=["rc_table", "rc_text"])
    onglet = lots_tableur._sheet_to_detection("Electricité")
    assert onglet.id.startswith("lot_sheet_")
    fusion = LD._rapprocher_onglets(LD._merge_detections([onglet], [rc]))
    assert ids(fusion) == ["lot9"] and "excel" in fusion[0].sources


def test_onglet_de_metier_ambigu_reste_a_part():
    a = LD.LotDetection(id="lot9", nom="Lot 9 — Électricité", confidence=90, sources=["rc_table", "rc_text"])
    b = LD.LotDetection(id="lot10", nom="Lot 10 — Électricité courants faibles et éclairage", confidence=90,
                        sources=["rc_table", "rc_text"])
    onglet = lots_tableur._sheet_to_detection("Electricité")
    assert any(d.id.startswith("lot_sheet_") for d in LD._rapprocher_onglets(LD._merge_detections([onglet], [a, b])))


def test_tranche_citee_dans_un_classeur_reste_detectee(tmp_path):
    classeur = openpyxl.Workbook()
    feuille = classeur.active
    feuille.title = "Lot 02 Maçonnerie"
    feuille["A1"] = "Tranche ferme : école"
    feuille["A2"] = "Tranche optionnelle 1 : préau"
    chemin = tmp_path / "dpgf_tranches.xlsx"
    classeur.save(chemin)
    lots = LD.detect_lots_from_excel(str(chemin))
    assert lots[0]["tranches"] == ["Tranche ferme : école", "Tranche optionnelle 1 : préau"]


def test_les_tranches_se_lisent_jusqu_en_bas_du_tableau(tmp_path):
    """Chaque tranche ouvre sa section : l'écran n'en disait qu'une, la première."""
    classeur = openpyxl.Workbook()
    feuille = classeur.active
    feuille.title = "Lot 1"
    for ligne in ["LOT 1 - VENTILATION", "Tranche ferme : salle 101", *["Gaine"] * 40, "TOTAL TF", "Tranche optionnelle 1", *["Gaine"] * 40,
                  "TOTAL TO 1", "Tranche optionnelle n° 2", "Pose en deux tranches", "Tranche ferme, rappel"]:
        feuille.append([None, ligne])
    chemin = tmp_path / "dpgf.xlsx"
    classeur.save(chemin)
    assert LD.detect_lots_from_excel(str(chemin))[0]["tranches"] == ["Tranche ferme : salle 101", "Tranche optionnelle 1", "Tranche optionnelle n° 2"]


def test_rc_vertical_un_numero_peut_manquer():
    """Liste de visite obligatoire : 11 puis 13 (le lot 12 n'y figure pas)."""
    rc = ("REGLEMENT DE LA CONSULTATION\nLOT\nINTITULE\n10\nPlomberie\n11\nChauffage\n13\nPanneaux photovoltaïques\n"
          " \n- \nMercredi 25 mars à 14h00\n")
    assert ids(LD._detect_lots_from_rc_text(rc, "rc")) == ["lot10", "lot11", "lot13"]


@pytest.mark.parametrize("entete", ["LOT\nINTITULE", "NUMERO LOT\nINTITULE", "N° LOT\nDÉSIGNATION", "Lot n°\nIntitulé du lot"])
def test_rc_vertical_formes_d_entete(entete):
    rc = f"REGLEMENT DE LA CONSULTATION\n{entete}\n01\nTerrassements\n02\nMaçonnerie\n03\nÉtanchéité\n"
    assert ids(LD._detect_lots_from_rc_text(rc, "rc")) == ["lot1", "lot2", "lot3"]


# ─── Vus sur de vrais dossiers (24/12), textes inventés ──────────────────────

@pytest.mark.parametrize("entete", ["Lot(s) Désignation ", "LOT INTITULÉ", "Lots Libellé du lot", "Lot(s)\tDésignation\tMontant"])
def test_rc_tableau_sous_lot_s_designation(entete):
    rc = f"REGLEMENT DE LA CONSULTATION\nLes prestations sont réparties en 2 lots : \n{entete}\n01 VOIRIE \n02 SERRURERIE \n \nChaque lot est un marché.\n"
    d = LD._detect_lots_from_rc_text(rc, "rc")
    assert [x.nom for x in d] == ["Lot 01 — VOIRIE", "Lot 02 — SERRURERIE"] and "rc_table" in d[0].sources


def test_rc_des_lots_designes_dans_une_phrase_n_ouvrent_pas_un_tableau():
    rc = "REGLEMENT DE LA CONSULTATION\nLes lots désignés plus bas sont attribués séparément.\n3 exemplaires sont remis.\n12 jours de délai.\n"
    assert LD._detect_lots_from_rc_text(rc, "rc") == []


def test_rc_numero_colle_au_mot_lot():
    rc = "REGLEMENT DE LA CONSULTATION\nLes travaux sont répartis en deux lots :\n− LOT1 : VOIRIE\n− LOT2 : EAUX USÉES, et LOT3 : ESPACES VERTS\n"
    assert [x.nom for x in LD._detect_lots_from_rc_text(rc, "rc")] == ["Lot 1 — VOIRIE", "Lot 2 — EAUX USÉES", "Lot 3 — ESPACES VERTS"]


@pytest.mark.parametrize("guillemets", ["“{}”", '"{}"', "« {} »"])
def test_rc_intitule_entre_guillemets(guillemets):
    rc = f"REGLEMENT DE LA CONSULTATION\nLot 1 : {guillemets.format('GROS ŒUVRE')}\nLot 2 : {guillemets.format('PEINTURE')}\n"
    assert [x.nom for x in LD._detect_lots_from_rc_text(rc, "rc")] == ["Lot 1 — GROS ŒUVRE", "Lot 2 — PEINTURE"]


def test_rc_intitule_en_sigle():
    rc = "REGLEMENT DE LA CONSULTATION\nLot 1 : V.R.D.\nLot 2 : C.V.C. Le lot comprend la dépose.\nLot 3 : Peinture. Hors façade.\n"
    assert [x.nom for x in LD._detect_lots_from_rc_text(rc, "rc")] == ["Lot 1 — V.R.D.", "Lot 2 — C.V.C.", "Lot 3 — Peinture"]


@pytest.mark.parametrize("texte, nombre", [
    ("Les travaux sont répartis en deux lots :", 2), ("Le marché est divisé en dix-sept lots.", 17), ("alloti en 5 (cinq) lots", 5),
    ("La consultation comporte trois (3) lots", 3), ("comprend une tranche ferme et quatre lots", 4), ("Il y a sept lots distincts.", 7),
    ("Le candidat répond à un ou deux lots.", None),
])
def test_nombre_annonce_en_toutes_lettres(texte, nombre):
    assert LD.extract_announced_lot_count(texte) == nombre


def test_un_nombre_de_lots_en_toutes_lettres_parle_d_allotissement():
    assert LD.mentions_allotissement("Les prestations sont réparties en deux lots") is True


@pytest.mark.parametrize("nom, lot", [
    ("DPGF - Lot N°02 MACONNERIE.xlsx", "2"), ("CCTP LOT n° 3.pdf", "3"), ("CCTP_Lot_N_04.pdf", "4"), ("CCTP Lot Nº05.pdf", "5"),
    ("CCTP lot No 6.pdf", "6"), ("CCTP lot n.7.pdf", "7"), ("CCTP LOT°8.pdf", "8"), ("CCTP lot-9.pdf", "9"),
])
def test_le_numero_de_lot_d_un_fichier(nom, lot):
    assert [d.id for d in LD._detect_lots_from_filenames([nom])] == [f"lot{lot}"]
    assert DT.assign_document_lots(nom, "cctp") == [lot]


@pytest.mark.parametrize("nom, attendu", [("CCTP Lot B.pdf", ["lot2"]), ("CCTP Lot N° B.pdf", ["lot2"]), ("CCTP Lot N°.pdf", []), ("Lots.pdf", []),
                                          ("Lot NORD.pdf", [])])
def test_un_lot_en_lettre_dans_un_nom_de_fichier(nom, attendu):
    assert [d.id for d in LD._detect_lots_from_filenames([nom])] == attendu


@pytest.mark.parametrize("intitule, est_un_lot", [
    ("CAHIER DES CLAUSES TECHNIQUES COMMUNES", False), ("C.C.T.C.", False), ("Clauses techniques communes", False), ("Dispositions communes", False),
    ("Prescriptions valables pour tous les lots", False), ("Tous corps d'état", False), ("TCE", False), ("Désamiantage", True),
])
def test_le_lot_00_des_clauses_communes_n_est_pas_un_lot(intitule, est_un_lot):
    d = LD._detect_lots_from_rc_text(f"DCE\nLot 00 : {intitule}\nLot 01 : Maçonnerie\n", "autre")
    assert ids(d) == (["lot0", "lot1"] if est_un_lot else ["lot1"])
    assert (lots_tableur._sheet_to_detection(f"Lot 00 - {intitule}") is not None) is est_un_lot


def test_un_marche_tous_corps_d_etat_reste_un_lot():
    d = LD._detect_lots_from_rc_text("REGLEMENT DE LA CONSULTATION\nLot 1 : Tous corps d'état\nLot 2 : Ascenseur\n", "rc")
    assert ids(d) == ["lot1", "lot2"]


def test_la_piece_du_lot_00_n_en_fait_pas_un():
    assert LD._detect_lots_from_filenames(["CCTP lot 00.pdf", "Lot 0 - Généralités.pdf"]) == []


def test_le_plan_d_une_parcelle_n_est_pas_la_piece_d_un_lot_du_marche():
    """Un lotissement a ses « lots » : quatre parcelles de deux esquisses se disaient des lots du marché oubliés par le règlement."""
    from services.ai.lot_fallback import finaliser_lots
    lus = LD._detect_lots_from_filenames(["Esquisse lot 6 et 7.pdf", "Plan lot 8.pdf", "CCTP lot 4.pdf", "Lot 5 - Plomberie.pdf", "Plan lot 4.pdf"])
    assert {d.id: d.sources for d in lus} == {"lot6": ["nom_de_plan"], "lot7": ["nom_de_plan"], "lot8": ["nom_de_plan"], "lot4": ["filename"], "lot5": ["filename"]}
    lots = [{"id": f"lot{n}", "nom": f"Lot {n} — Travaux {n}", "sources": ["rc_table"]} for n in (1, 2)] + [{"id": d.id, "nom": d.nom, "sources": d.sources} for d in lus]
    assert finaliser_lots({}, lots, 2, ia_permise=False)[2]["hors_liste"] == 2
    assert LD.detect_all_lots([SimpleNamespace(file_name="DPGF lot 00.xlsx", type="dpgf_template", file_url="", extracted_text="")]) == []


def _classeur(chemin, onglets):
    classeur = openpyxl.Workbook()
    classeur.remove(classeur.active)
    for nom, lignes in onglets.items():
        feuille = classeur.create_sheet(nom)
        for ligne in lignes:
            feuille.append(ligne)
    classeur.save(chemin)
    return chemin


def _numerotes(dets):
    return [d["id"] for d in dets if not d["id"].startswith("lot_sheet_")]


ENTETE = ["Désignation", "U", "Qté", "PU"]


def test_le_titre_d_un_tableau_prime_sur_le_nom_de_son_onglet(tmp_path):
    """Une trame reprise d'un autre dossier : l'onglet s'appelle encore « lot 04 »."""
    chemin = _classeur(tmp_path / "a.xlsx", {"lot 04": [["LOT 02 - SERRURERIE"], ENTETE, ["Portail", "u", 1]], "Feuil2": []})
    assert [(d["id"], d["nom"]) for d in LD.detect_lots_from_excel(str(chemin))] == [("lot2", "Lot 02 — SERRURERIE")]


def test_le_nom_du_fichier_prime_sur_le_seul_onglet(tmp_path):
    def lots(nom, onglets):
        _classeur(tmp_path / nom, onglets)
        return _numerotes(LD.detect_all_lots([SimpleNamespace(file_name=nom, type="dpgf_template", file_url=f"/uploads/{nom}", extracted_text="")], tmp_path))

    assert lots("DPGF LOT 02.xlsx", {"lot 04": [ENTETE, ["Portail", "u", 1]]}) == ["lot2"]
    assert lots("DPGF lot 1 à 3.xlsx", {f"Lot {n}": [ENTETE] for n in (1, 2, 3)}) == ["lot1", "lot2", "lot3"]
    assert lots("DPGF lot 02 bis.xlsx", {"Lot 02A": [ENTETE]}) == ["lot2", "lot2a"]


def test_un_lot_cite_dans_un_ouvrage_n_en_est_pas_un(tmp_path):
    ouvrages = [["DPGF - LOT 02 - SERRURERIE"], ENTETE, ["Réservations du lot 5", "u", 2], *[[f"Garde-corps {i}", "ml", i] for i in range(1, 20)],
                ["Raccordement sur attente du lot 13", "u", 1]]
    recap = [["RÉCAPITULATIF"], *[[""]] * 20, ["LOT 01 - VRD"], ["Lot n° 3 : Peinture"]]
    assert _numerotes(LD.detect_lots_from_excel(str(_classeur(tmp_path / "a.xlsx", {"DPGF": ouvrages, "Tableau": ouvrages})))) == ["lot2"]
    assert _numerotes(LD.detect_lots_from_excel(str(_classeur(tmp_path / "b.xlsx", {"Tableau": recap})))) == ["lot1", "lot3"]


CADRE = "MÉMOIRE TECHNIQUE\nLot n°\nIntitulé du lot\nNom du candidat\n1 – Mode opératoire et organisation\n2 - Moyens humains\n3 – Planning d'intervention"


@pytest.mark.parametrize("extension", ["docx", "pdf"])
def test_un_cadre_de_memoire_ne_nomme_pas_les_lots(extension):
    """Ses titres numérotés se lisaient comme le tableau des lots : le lot 1 s'appelait « Mode opératoire et organisation »."""
    rc = SimpleNamespace(file_name=f"RC.{extension}", type="rc", file_url="", extracted_text="REGLEMENT DE LA CONSULTATION\nLot n°1 : Terrassement\nLot n°2 : Maçonnerie\n")
    pieces = [SimpleNamespace(file_name=f"Cadre mémoire technique.{extension}", type="cadre_reponse", file_url="", extracted_text=CADRE), rc]
    lots = LD.detect_all_lots(pieces)
    assert [l["nom"] for l in lots] == ["Lot 1 — Terrassement", "Lot 2 — Maçonnerie"]
    assert LF.filet_necessaire({rc.file_name: rc.extracted_text}, lots, LD.extract_announced_from_docs(pieces)) is False
