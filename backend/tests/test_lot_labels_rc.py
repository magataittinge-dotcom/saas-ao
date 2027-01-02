"""
Tranche « lots sans libellé » — bug réel constaté sur le DCE Gueux.

Fixture au FORMAT EXACT du RC réel (« 2829 - RDC.pdf », tableau PDF aplati
verticalement : LOT⏎INTITULE⏎01⏎Démolition…) — cité verbatim du corpus.

  1. La regex RC extrait les 13 lots NOMMÉS de ce format vertical.
  2. « MARCHE PASSE PAR LOTS SEPARES » ne crée PAS de lot fantôme « Lot S ».
  3. Rapprochement systématique : un lot venu des fichiers/Excel hérite du
     libellé RC par numéro (le RC est la source de vérité des noms).
  4. Un lot au libellé générique (« Lot 06 » nu) après rapprochement + filet
     n'est JAMAIS affiché (anomalie loggée).
"""
from services.ai.lot_fallback import drop_unlabeled
from services.lot_detector import _detect_lots_from_rc_text, _merge_detections, _noms_du_rc, _sans_bords_de_page, LotDetection

# Verbatim du RC réel (extraction PDF, tableau aplati)
RC_GUEUX = """Restructuration de l‘école élémentaire de GUEUX
MARCHE DE TRAVAUX
RÈGLEMENT DE LA CONSULTATION
MARCHE PASSE EN PROCEDURE ADAPTEE
MARCHE PASSE PAR LOTS SEPARES

Cette opération de travaux est divisée en 13 lots définis ci-dessous.

LOT
INTITULE
01
Démolition – GO – Charpente bois  - Ossature bois
02
Etanchéité - Couverture
03
Menuiseries extérieures PVC
04
Menuiseries extérieures alu – Serrurerie - Metallerie
05
Revêtement de façade – ITE
06
Plaquisterie – Menuiserie intérieure – Faux-plafonds
07
Chape – Carrelage – Faïence
08
Peinture – Sol souple
09
Electricité
10
Plomberie sanitaires
11
Chauffage – Ventilation
12
Ascenseur
13
Panneaux photovoltaïques
1.2 DECOMPOSITION EN TRANCHES
Il est prévu une décomposition en tranches.
"""


def test_vertical_table_format_extracts_all_13_labels():
    dets = _detect_lots_from_rc_text(RC_GUEUX, "rc")
    by_id = {d.id: d for d in dets}

    assert "lot6" in by_id, sorted(by_id)
    assert "Plaquisterie" in by_id["lot6"].nom
    assert "lot8" in by_id and "Peinture" in by_id["lot8"].nom
    assert "lot12" in by_id and "Ascenseur" in by_id["lot12"].nom
    named = [d for d in dets if d.id.startswith("lot") and "—" in d.nom]
    assert len(named) >= 13


def test_lots_separes_is_not_a_lot():
    dets = _detect_lots_from_rc_text(RC_GUEUX, "rc")
    assert not any(d.id in ("lots", "lot_s") or d.nom.startswith("Lot S")
                   for d in dets), [d.nom for d in dets]


def test_merge_inherits_rc_label_by_number():
    """Lot venu des fichiers/Excel sans nom → hérite du libellé RC."""
    rc = [LotDetection(id="lot6", nom="Lot 06 — Plaquisterie – Menuiserie intérieure",
                       confidence=90, sources=["rc_text"])]
    excel = [LotDetection(id="lot6", nom="Lot 06", confidence=75, sources=["excel"])]
    fname = [LotDetection(id="lot6", nom="Lot 06", confidence=55, sources=["filename"])]

    merged = _merge_detections(excel, rc, fname)
    lot6 = next(d for d in merged if d.id == "lot6")
    assert "Plaquisterie" in lot6.nom
    assert "rc_text" in lot6.sources


def test_rc_label_wins_over_excel_by_source():
    """Conflit réel (lot 11 Gueux) : Excel dit « CHAPE CARRELAGE FAIENCE »,
    le RC dit « Chauffage – Ventilation » → le RC prime PAR SOURCE."""
    excel = [LotDetection(id="lot11", nom="Lot 11 — CHAPE CARRELAGE FAIENCE",
                          confidence=75, sources=["excel"])]
    rc = [LotDetection(id="lot11", nom="Lot 11 — Chauffage – Ventilation",
                       confidence=90, sources=["rc_text"])]
    merged = _merge_detections(excel, rc, [])
    lot11 = next(d for d in merged if d.id == "lot11")
    assert "Chauffage" in lot11.nom, lot11.nom


def test_ghost_lots_dropped_when_rc_list_complete(caplog):
    """RC nomme 13 lots (liste complète) → un lot hors liste venu d'un Excel
    mal étiqueté (lot17 « ASCENSEUR », lot1a titre de classeur) est écarté."""
    from services.ai.lot_fallback import drop_ghosts

    lots = [
        {"id": "lot12", "nom": "Lot 12 — Ascenseur", "sources": ["rc_text", "filename"]},
        {"id": "lot17", "nom": "Lot 17 — ASCENSEUR", "sources": ["excel"]},
        {"id": "lot1a", "nom": "Lot 1a — Réhabilitation du groupe…", "sources": ["excel", "filename"]},
        {"id": "lot14", "nom": "Lot 14 — Ajouté par IA", "sources": ["ia_fallback"]},
    ]
    with caplog.at_level("WARNING"):
        out = drop_ghosts(lots, announced=1)  # liste RC "complète" (1 lot rc_text ≥ 1)
    ids = [l["id"] for l in out]
    assert "lot12" in ids and "lot14" in ids          # rc_text + ia_fallback gardés
    assert "lot17" not in ids and "lot1a" not in ids  # fantômes écartés
    assert sum("fantôme" in r.message for r in caplog.records) == 2


def test_ghosts_kept_when_rc_list_incomplete():
    """Sans liste RC complète, on ne supprime RIEN (pas de sur-filtrage)."""
    from services.ai.lot_fallback import drop_ghosts

    lots = [
        {"id": "lot1", "nom": "Lot 1 — GO", "sources": ["excel"]},
        {"id": "lot2", "nom": "Lot 2 — Peinture", "sources": ["filename"]},
    ]
    assert drop_ghosts(lots, announced=5) == lots     # 0 lot rc_text < 5
    assert drop_ghosts(lots, announced=None) == lots


def test_annexe_prescriptions_never_a_lot():
    """« Lot 00 — ANNEXE AUX PRESCRIPTIONS COMMUNES » (doc général) n'est
    jamais détecté comme lot — bug réel : il venait d'une mention inline
    dans un CCTP et survivait à drop_ghosts."""
    txt = ("CCTP\nLOT 00 ANNEXE AUX PRESCRIPTIONS COMMUNES GÉNÉRALES\n"
           "Le présent document s'applique à tous les lots.\n"
           "Lot 03 Menuiseries extérieures PVC : voir CCTP dédié.\n")
    dets = _detect_lots_from_rc_text(txt, "autre")
    ids = [d.id for d in dets]
    assert "lot0" not in ids, [d.nom for d in dets]
    assert "lot3" in ids


def test_rc_table_is_the_ghost_reference():
    """Le TABLEAU du RC (source rc_table) est la référence : un lot avec un
    rc_text inline (CCTP) hors de la liste complète est écarté."""
    from services.ai.lot_fallback import drop_ghosts

    lots = [
        {"id": "lot1", "nom": "Lot 01 — Démolition", "sources": ["rc_table", "rc_text"]},
        {"id": "lot2", "nom": "Lot 02 — Etanchéité", "sources": ["rc_table", "rc_text", "excel"]},
        {"id": "lot0", "nom": "Lot 00 — ANNEXE AUX PRESCRIPTIONS", "sources": ["rc_text", "filename"]},
    ]
    out = drop_ghosts(lots, announced=2)
    assert [l["id"] for l in out] == ["lot1", "lot2"]


def test_vertical_table_tags_rc_table():
    dets = _detect_lots_from_rc_text(RC_GUEUX, "rc")
    lot6 = next(d for d in dets if d.id == "lot6")
    assert "rc_table" in lot6.sources


def test_no_ai_call_when_rc_parsing_complete(monkeypatch):
    """Après filtrage, détectés == annoncés → ZÉRO appel IA (la lenteur
    mesurée : 10,8 s d'appel Sonnet inutile sur écart brut pré-filtrage)."""
    from services.ai import lot_fallback as lf

    def forbidden(*a, **k):
        raise AssertionError("appel Claude alors que le parsing RC est complet")
    monkeypatch.setattr(lf, "_call_claude", forbidden)

    lots = [{"id": f"lot{i}", "nom": f"Lot {i} — Intitulé {i}",
             "sources": ["rc_table", "rc_text"]} for i in range(1, 14)]
    out, ia_used = lf.run_fallback_if_needed({"rc.pdf": "alloti en 13 lots"}, lots, announced=13)
    assert ia_used is False
    assert len(out) == 13


def test_un_nom_de_lot_coupe_a_son_tiret():
    """La page de garde coupe « Maçonnerie – Pierre de taille » au tiret ; le titre du document, lui, n'est pas la suite d'un nom."""
    def nom(suite):
        [lot] = _detect_lots_from_rc_text(f"SITE DU MONT-ESSAI\nLot 6 – Maçonnerie –\n{suite}\nDate limite de remise des offres : 6 janvier", "rc")
        return lot.nom
    assert nom("Pierre de taille").endswith("Maçonnerie – Pierre de taille")
    for suite in ("Règlement de la consultation (RC)", "CCTP commun", "", "1. Objet", "pour mémoire", "Les variantes sont interdites."):
        assert nom(suite).endswith("Maçonnerie"), suite


def test_generic_label_never_displayed(caplog):
    lots = [
        {"id": "lot6", "nom": "Lot 06 — Plaquisterie", "sources": ["rc_text"]},
        {"id": "lot8", "nom": "Lot 08", "sources": ["filename"]},   # générique
        {"id": "lot9", "nom": "", "sources": ["excel"]},            # vide
    ]
    with caplog.at_level("WARNING"):
        out = drop_unlabeled(lots)
    assert [l["id"] for l in out] == ["lot6"]
    assert sum("écarté" in r.message for r in caplog.records) == 2


def test_une_colonne_etroite_ne_coupe_pas_le_nom_de_la_liste():
    """Le tableau des codes CPV réécrit les lots en minuscules, à la ligne dans sa colonne : « Ravalement de », puis « façade »."""
    rc = ("REGLEMENT DE LA CONSULTATION\nLa présente consultation est divisée en 3 lots.\nLot 1 - DEMOLITION\nLot 2 - RAVALEMENT DE FACADE\n"
          "Lot 3 - MENUISERIES EXTERIEURES ALUMINIUM\nNomenclature\nLot 1 : Démolition 45111000-1 : Travaux de démolition\nLot 2 : Ravalement de \n"
          "façade 45443000-4 : Travaux de façade\nLot 3 : Menuiseries \nextérieures \n45421000-4 : Travaux de menuiserie\n")
    assert [lot.nom for lot in _detect_lots_from_rc_text(rc, "rc")] == [
        "Lot 1 — Démolition", "Lot 2 — RAVALEMENT DE FACADE", "Lot 3 — MENUISERIES EXTERIEURES ALUMINIUM"]


def _noms(rc: str) -> list:
    return [lot.nom for lot in _detect_lots_from_rc_text("REGLEMENT DE LA CONSULTATION\n" + rc, "rc")]


def test_la_colonne_des_numeros_puis_celle_des_noms():
    """Le PDF rend le tableau colonne par colonne. Sans la seconde, le lot 1 prenait son nom d'une phrase lue bien plus loin."""
    rc = ("Le CCTP comporte 3 lots :\nLots NATURE DES TRAVAUX\nLOT N°01 \nLOT N°02\nLOT N°03\nDESAMIANTAGE\nGROS OEUVRE\nCOUVERTURE ARDOISES\n"
          "Les entreprises peuvent répondre à un ou plusieurs lots.\n")
    exige = "-Pour le lot 01 – Désamiantage et 03 – Couverture Ardoise : l’entreprise devra fournir une \ncertification\n"
    attendus = ["Lot 01 — DESAMIANTAGE", "Lot 02 — GROS OEUVRE", "Lot 03 — COUVERTURE ARDOISES"]
    assert _noms(rc) == attendus and _noms(rc + exige) == attendus
    assert _noms(rc.replace("DESAMIANTAGE", "Désamiantage").replace("GROS OEUVRE", "Gros œuvre")) == [
        "Lot 01 — Désamiantage", "Lot 02 — Gros œuvre", "Lot 03 — COUVERTURE ARDOISES"]


def test_une_colonne_de_noms_qui_n_a_pas_le_compte_ne_se_recoud_pas():
    """Un nom sur deux lignes décalerait tous les suivants : mieux vaut aucun nom."""
    rc = "LOT N°01\nLOT N°02\nLOT N°03\nDESAMIANTAGE\nMENUISERIES INTERIEURES\nET EXTERIEURES\nPEINTURE\nLes entreprises répondent.\n"
    assert _noms(rc)[:2] == ["Lot 01", "Lot 02"]


def test_le_nom_du_premier_lot_s_arrete_au_second_que_la_phrase_cite():
    assert _noms("Pour le lot 01 – Désamiantage et 04 – Couverture : une certification est demandée\n") == ["Lot 01 — Désamiantage"]
    assert _noms("Lot 2 : Voirie et réseaux, 3 : Espaces verts\n") == ["Lot 2 — Voirie et réseaux"]
    assert _noms("Lot 2 : Chauffage et 12 radiateurs\n") == ["Lot 2 — Chauffage et 12 radiateurs"]


def test_le_delai_et_le_montant_d_un_lot_ne_sont_pas_des_lots():
    """Un tableau « Type | Objet | Délais » rendu par un PDF : « 12 mois » et « 90 000,00 € HT » passaient pour les lots 12 et 90, et l'IA
    était appelée pour les nommer."""
    rc = ("REGLEMENT DE LA CONSULTATION\nLa consultation est décomposée en 3 lots :\nType Objet Délais\n"
          "Lot Lot n°1 - Ateliers municipaux : Ateliers municipaux - Département des \nMonts d'Argile. - montant maximum 120 000,00 € HT\n"
          "(CPV 45262522-6 : Travaux de maçonnerie)\n12 mois à compter de la \nnotification du contrat\n"
          "Lot Lot n°2 - Logements - Agence Plaine et Bois - montant maximum \n90 000,00 € HT\n"
          "(CPV 45262522-6 : Travaux de maçonnerie)\n12 mois à compter de la \nnotification du contrat\n"
          "Lot Lot n°3 - Logements - Agence Centre - montant \nmaximum 45 000,00 € HT\n"
          "(CPV 45262522-6 : Travaux de maçonnerie)\n12 mois à compter de la \nnotification du contrat\n")
    assert [(lot.id, lot.nom) for lot in _detect_lots_from_rc_text(rc, "rc")] == [
        ("lot1", "Lot 1 — Ateliers municipaux - Département des Monts d'Argile"), ("lot2", "Lot 2 — Logements - Agence Plaine et Bois"),
        ("lot3", "Lot 3 — Logements - Agence Centre")]


def test_une_liste_coupee_par_le_haut_de_la_page_suivante():
    """Le pied et l'en-tête de la page séparaient le lot 3 du lot 4 : les derniers lots prenaient le nom, coupé, de leur onglet."""
    haut = "\n\n\nVersion 2 du 17/12/2026\nRèglement de consultation : réhabilitation du café – VILLE INVENTÉE\nPage {} sur 5\n"
    lots = ("01- TERRASSEMENTS - VRD", "02 - GROS-OEUVRE", "03 - CHARPENTE", "04 - PEINTURE - REVETEMENTS MURAUX", "05 - ELECTRICITE - CFO/CFA")
    corps = ("ARTICLE 3 – DECOMPOSITION EN LOTS SEPARES\nLe marché est alloti.\nLes prestations sont divisées en 5 lots. Chaque lot fera l’objet d’un marché.\n"
             "00 - PRESCRIPTIONS COMMUNES A TOUS LES CORPS D'ETAT\n" + "\n".join(lots[:3]) + "\n" + haut.format(3) + "\n".join(lots[3:]) + "\nARTICLE 4 – MODE DE PASSATION\n")
    texte = "RÈGLEMENT DE CONSULTATION\n" + haut.format(1) + "Objet\n" + haut.format(2) + corps + haut.format(4) + "Critères\n" + haut.format(5) + "Recours\n"
    assert [(lot.id, lot.nom) for lot in _detect_lots_from_rc_text(texte, "rc")] == [
        (f"lot{n}", f"Lot {nom[:2]} — {nom[2:].lstrip(' -')}") for n, nom in enumerate(lots, 1)]


def test_une_ligne_ecrite_sur_deux_pages_n_est_pas_leur_en_tete():
    deux = "Peinture extérieure\n\n\nPeinture extérieure\n\n\nSols souples"
    assert _sans_bords_de_page(deux) == deux and _sans_bords_de_page(f"{deux}\n\n\nPeinture extérieure").split() == ["Sols", "souples"]


def test_une_ligne_de_lot_repetee_en_haut_de_page_reste():
    page = "\n\n\nLot 1 : Gros œuvre\nLot 2 : Peinture\nArticle {}\n"
    texte = "RÈGLEMENT DE CONSULTATION\n" + "".join(page.format(n) for n in range(1, 5))
    assert [lot.id for lot in _detect_lots_from_rc_text(texte, "rc")] == ["lot1", "lot2"]


def test_le_numero_du_lot_redit_dans_sa_cellule():
    """« 1 | LOT 01 Échafaudages », « 2 | LOT 02 - Dépollution » : le nom s'affichait « Lot 1 — LOT 01 Échafaudages »."""
    texte = ("RÈGLEMENT DE CONSULTATION\nN° | Désignation du lot\n1\nLOT 01 Échafaudages & parapluie\n2\nLOT 02 - Dépollution\n3\nLot n° 3 : Charpente\n4\nLotissement du bourg\n"
             "Article 4 Durée\n")
    assert [lot.nom for lot in _detect_lots_from_rc_text(texte.replace("N° | Désignation du lot", "Lot\nDésignation"), "rc")] == [
        "Lot 1 — Échafaudages & parapluie", "Lot 2 — Dépollution", "Lot 3 — Charpente", "Lot 4 — Lotissement du bourg"]


def test_le_nom_du_reglement_passe_avant_le_tableau_d_une_note():
    """« Déroulé général » redit les lots en tableau, à sa façon : le règlement, qui les écrit en ligne, fait foi."""
    noms = {}
    for type_, texte in (("rc", "Le marché est divisé en deux lots :\nLOT 01 Échafaudages & parapluie\nLOT 02 Dépollution & déblaiement\n"),
                         ("autre", "Lot\nDésignation\n1\nEchafaudage\n2\nDépollution et gravats\n3\nCharpente\n")):
        noms[type_] = _detect_lots_from_rc_text(texte, type_)
        _noms_du_rc(noms[type_], type_)
    assert [lot.nom for lot in _merge_detections(*noms.values())] == ["Lot 01 — Échafaudages & parapluie", "Lot 02 — Dépollution & déblaiement", "Lot 3 — Charpente"]
