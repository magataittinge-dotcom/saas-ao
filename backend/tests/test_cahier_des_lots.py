"""Un CCTP de tous les lots en un seul fichier : l'analyse et la rédaction d'un lot lisent ses pages, les pages communes et ce que les autres
lots mettent à sa charge. Au moindre doute, le cahier entier. Textes inventés."""
from types import SimpleNamespace

import pytest

from routers import analysis
from services.ai.cahier_des_lots import _le_nomme, chapitre_du_lot, lots_par_page, separer
from services.ai.dtu_autorises import lot_cible, regle_dtu
from services.ai.memoire_dossier import texte_du_dossier
from services.titre_de_piece import PAGE

LOTS = {"lot1": "Lot 01 — Gros œuvre", "lot2": "Lot 02 — Peinture", "lot3": "Lot 03 — Plomberie - Chauffage",
        "lot4": "Lot 04 — Voiries Réseaux Divers - Espaces Verts"}
DETECTES = [{"id": id_, "nom": nom} for id_, nom in LOTS.items()]
_CORPS = "Les ouvrages sont livrés finis, essayés et nettoyés, selon les règles de l'art. " * 60


def _page(tete, texte="", corps=_CORPS):
    return f"Commune de Clairval - Maison de santé\n{tete}\n{texte}\n{corps}\n30/11/2026"


def _cahier(**change):
    """Trois pages communes, puis chaque lot ; la plomberie, d'un autre bureau d'études, ne dit son numéro qu'à sa couverture."""
    parties = {
        "communes": [_page(f"PRESCRIPTIONS COMMUNES\nPage {n} / 3", "ARTICLE 5 - PEINTURE\nDTU 59.1" if n == 3 else "") for n in (1, 2, 3)],
        "lot1": [_page(f"CCTP - LOT 01 - GROS ŒUVRE - Page {n} / 4", {
            2: "Le présent lot doit les attentes en façade.\nRegards de visite en sorties de façades à la charge du lot « VRD ».\nTampons fournis au lot VRD.",
            3: "Percements et rebouchages à la charge des lots techniques. DTU 21."}.get(n, "")) for n in (1, 2, 3, 4)],
        "lot2": [_page(f"CCTP - LOT 02 - PEINTURE - Page {n} / 3", "Impression et deux couches. DTU 59.1") for n in (1, 2, 3)],
        "lot3": [_page("Bureau d'études Fluides", "Lot n° 3"), *(_page(f"Lot fluides, affaire 2026-{n}", "Tubes en cuivre écroui.") for n in (1, 2, 3))],
        "lot4": [_page(f"- {n} -\nCCTP LOT 4 VRD et espaces verts", "Grave non traitée 0/31,5 sur 30 cm. DTU 64.1") for n in (1, 2, 3, 4)],
    } | change
    return PAGE.join(page for pages in parties.values() for page in pages)


def _piece(texte, nom="CCTP.pdf", type_="cctp", lots=("all",)):
    return SimpleNamespace(id=nom, type=type_, file_name=nom, extracted_text=texte, related_lots=list(lots), is_user_completed=False,
                           extraction_warning=None)


def _pour(lot, texte, **piece):
    return separer([_piece(texte, **piece)], lot_cible(lot, LOTS[lot], DETECTES))


def test_les_pages_du_lot_puis_les_pages_communes():
    siennes, communes = _pour("lot4", _cahier())
    assert (siennes.related_lots, communes.related_lots) == (["4"], ["0"])
    assert siennes.extracted_text.count("Grave non traitée") == 4 and siennes.file_name == communes.file_name == "CCTP.pdf"
    assert communes.extracted_text.count("PRESCRIPTIONS COMMUNES") == 3
    assert not any(mot in partie.extracted_text for partie in (siennes, communes) for mot in ("Impression", "cuivre"))


def test_ce_que_les_autres_lots_mettent_a_sa_charge():
    siennes, _communes = _pour("lot4", _cahier())
    _avant, _titre, ailleurs = siennes.extracted_text.partition("=== CE QUE LES CLAUSES DES AUTRES LOTS DISENT DU LOT 4")
    assert "[Page 5, clauses du lot 1]" in ailleurs and "à la charge du lot « VRD »" in ailleurs
    assert ailleurs.count("[Page ") == 1                                            # ni « présent lot », ni « lots techniques »
    assert "CLAUSES DES AUTRES LOTS" not in _pour("lot2", _cahier())[0].extracted_text


def test_ce_que_chaque_chapitre_recopie_se_lit_une_fois():
    """La liste des lots concernés par l'amiante revient en tête de chaque chapitre ; un passage qui n'est pas le même reste."""
    liste = _CORPS[:700] + "\nINTERVENTION EN SOUS-SECTION 4\nLots concernés :\nLot 03\nLot 04\n" + _CORPS[:900]
    chapitres = {f"lot{n}": [_page(f"CCTP - LOT 0{n} - Page {p} / 4", corps=liste if p == 2 else _CORPS) for p in (1, 2, 3, 4)] for n in (1, 2)}
    chapitres["lot1"][2] = _page("CCTP - LOT 01 - Page 3 / 4", corps=_CORPS[:700] + "\nRéservations à la charge du lot 04.\n" + _CORPS[:4000])
    texte = _pour("lot4", _cahier(**chapitres))[0].extracted_text
    assert texte.count("INTERVENTION EN SOUS-SECTION 4") == 1 and "[Page 5, clauses du lot 1]" in texte
    assert "Réservations à la charge du lot 04." in texte


def test_ce_que_disent_les_autres_lots_reste_borne():
    bavard = _cahier(lot1=[_page(f"CCTP - LOT 01 - GROS ŒUVRE - Page {n} / 30", "Regards à la charge du lot « VRD ».") for n in range(30)])
    ailleurs = _pour("lot4", bavard)[0].extracted_text.partition("=== CE QUE LES CLAUSES")[2]
    assert 0 < ailleurs.count("[Page ") < 10 and len(ailleurs) < 26_000


def test_le_nom_que_partagent_deux_lots_n_en_designe_aucun():
    detectes = [{"id": "lot1", "nom": "Lot 01 — Menuiseries extérieures"}, {"id": "lot2", "nom": "Lot 02 — Menuiseries intérieures"}]
    cible = lot_cible("lot2", detectes[1]["nom"], detectes)
    assert _le_nomme("Menuiseries intérieures", cible) and _le_nomme("2", cible)
    assert not _le_nomme("Menuiseries, à reboucher", cible) and not _le_nomme("Menuiseries extérieures", cible)


@pytest.mark.parametrize("tete", [
    "PRESCRIPTIONS COMMUNES AUX LOTS 03 ET 04",
    "PRESCRIPTIONS COMMUNES : les réservations demandées après le coulage des ouvrages sont réalisées par l'entreprise titulaire du lot 02, "
    "aux frais de celle qui les a demandées trop tard, après accord du maître d'œuvre",
], ids=["deux-lots", "une-phrase"])
def test_une_page_commune_qui_cite_des_lots_le_reste(tete):
    _siennes, communes = _pour("lot4", _cahier(communes=[_page(f"{tete}\nPage {n} / 3") for n in (1, 2, 3)]))
    assert communes.extracted_text.count("PRESCRIPTIONS COMMUNES") == 3


def test_un_lot_qui_ne_se_nomme_qu_a_sa_couverture_se_lit_entre_ses_voisins():
    siennes, _communes = _pour("lot3", _cahier())
    assert siennes.extracted_text.count("Tubes en cuivre") == 3 and "Impression" not in siennes.extracted_text
    # deux lots possibles entre ses voisins, ou aucun nommé : ces pages restent à tous
    muet = _cahier(lot3=[_page(f"Lot fluides, affaire 2026-{n}", "Tubes en cuivre écroui.") for n in (1, 2, 3)])
    assert "Tubes en cuivre" in _pour("lot4", muet)[1].extracted_text
    assert len(_pour("lot3", muet)) == 1


# Des titres seulement : celui du lot 1 est resté au bas de la page d'avant, celui du lot 4 n'a pas de numéro, et le sommaire se trompe de lot.
TITRES = {"lot1": "LOT 1 - GROS OEUVRE", "lot2": "LOT 2- PEINTURE", "lot3": "LOT 3 PRESCRIPTIONS TECHNIQUES GENERALES", "lot4": "Lot - VOIRIES RESEAUX DIVERS /"}


# La plomberie et la voirie, d'un autre bureau d'études, ont leur propre cahier ; il est aussi recopié à la fin du grand, où sa couverture seule le dit.
_PLOMBERIE = [_page("Bureau d'études Fluides", "Lot 03 - Plomberie - Chauffage"),
              *(_page(f"CCTP FLUIDES\n{n}", "Tubes en cuivre écroui.\nLa saignée au droit des regards est à la charge du lot 04." if n == 2 else
                      "1.2 Lots concernés\nLOT 01 GROS ŒUVRE\nLOT 02 PEINTURE\nLOT 04 VRD" if n == 3 else "Tubes en cuivre écroui.") for n in (2, 3, 4))]
_VOIRIE = [_page("Bureau d'études Extérieurs", "Lot 04 - Voiries Réseaux Divers"), *(_page(f"CCTP EXTÉRIEURS\n{n}", "Grave non traitée.") for n in (2, 3, 4))]


def _a_part(texte, lot, *pages):
    """Ce que lit le lot, qui a aussi son propre cahier."""
    sien = _piece(PAGE.join(pages), nom=f"CCTP {lot}.pdf", lots=(lot.removeprefix("lot"),))
    return separer([_piece(texte), sien], lot_cible(lot, LOTS[lot], DETECTES)), sien


def test_les_cahiers_recopies_a_la_fin_sont_a_leur_lot():
    texte = _cahier(lot3=_PLOMBERIE, lot4=_VOIRIE)
    assert lots_par_page(texte) == [None] * 3 + ["1"] * 4 + ["2"] * 3 + ["3"] * 4 + ["4"] * 4
    siennes, communes = _pour("lot1", texte)
    assert siennes.extracted_text.count("GROS ŒUVRE - Page") == 4
    assert communes.extracted_text.count(_CORPS) == 3 and "cuivre" not in communes.extracted_text


def test_un_lot_qui_a_son_cahier_ne_lit_du_grand_que_les_pages_communes():
    (ailleurs, communes, le_sien), sien = _a_part(_cahier(lot3=_PLOMBERIE, lot4=_VOIRIE), "lot4", *_VOIRIE)
    assert le_sien is sien and ailleurs.related_lots == ["4"] and communes.related_lots == ["0"]
    assert ailleurs.extracted_text.strip().startswith("=== CE QUE LES CLAUSES DES AUTRES LOTS DISENT DU LOT 4")
    assert "à la charge du lot 04" in ailleurs.extracted_text
    assert "Grave non traitée" not in ailleurs.extracted_text + communes.extracted_text          # lue une fois, dans son cahier
    assert communes.extracted_text.count(_CORPS) == 3


def test_un_lot_dont_le_cahier_n_est_pas_dans_le_grand():
    (ailleurs, communes, _sien), _ = _a_part(_cahier(lot4=[]), "lot4", *_VOIRIE)
    assert "à la charge du lot « VRD »" in ailleurs.extracted_text and communes.extracted_text.count("PRESCRIPTIONS COMMUNES") == 3


def test_un_lot_dont_personne_ne_parle_n_a_que_les_pages_communes():
    parties = {f"lot{n}": [_page(f"CCTP - LOT 0{n} - Page {p} / 4", "Ouvrages courants.") for p in range(1, 7)] for n in (1, 2)}
    (communes, le_sien), sien = _a_part(_cahier(lot3=[], lot4=[], **parties), "lot3", *_PLOMBERIE)
    assert le_sien is sien and communes.related_lots == ["0"]


@pytest.mark.parametrize("lot3, lot4", [
    (_PLOMBERIE, _VOIRIE[1:]),                                   # la couverture du lot 4 manque : ses pages seraient celles du 3
    (_VOIRIE, _PLOMBERIE),                                       # pas dans l'ordre
    (_PLOMBERIE, [*_VOIRIE, _page("Lot 03 - Plomberie")]),       # deux fois le même titre
])
def test_des_couvertures_qui_ne_disent_pas_tous_les_lots_laissent_ces_pages_communes(lot3, lot4):
    _siennes, communes = _pour("lot1", _cahier(lot3=lot3, lot4=lot4))
    assert communes.extracted_text.count(_CORPS) == 3 + len(lot3) + len(lot4)


def test_les_annexes_qui_suivent_le_dernier_cahier_restent_communes():
    _siennes, communes = _pour("lot1", _cahier(lot3=_PLOMBERIE, lot4=[*_VOIRIE, _page("ANNEXE 1 : plan de repérage")]))
    assert communes.extracted_text.count(_CORPS) == 4 and "plan de repérage" in communes.extracted_text


def test_un_lot_qui_a_son_cahier_lit_en_entier_un_grand_qui_ne_dit_que_peu_de_lots():
    """Deux lots sur cinq s'y lisent au bord des pages : les autres, et le sien peut-être, sont dans des pages qui ne le disent pas."""
    texte, sien = _cahier(lot3=_PLOMBERIE[1:], lot4=_VOIRIE[1:]), _piece(PAGE.join(_PLOMBERIE), nom="CCTP 3.pdf", lots=("3",))
    detectes = [*DETECTES, {"id": "lot5", "nom": "Lot 05 — Métallerie"}, {"id": "lot6", "nom": "Lot 06 — Ascenseur"}]
    grand, _sien = separer([_piece(texte), sien], lot_cible("lot3", LOTS["lot3"], detectes))
    assert grand.extracted_text == texte and grand.related_lots == ["all"]


def _a_titres(fin=(), **change):
    titres = TITRES | change
    sommaire = _page("SOMMAIRE", "\n".join(f"{titre} ........................ {n * 3}" for n, titre in enumerate(titres.values(), 2)).replace("LOT 3", "LOT 4"))
    corps = {"lot1": ("Attentes en façade.", "TRAVAUX COMMUNS A L’ENSEMBLE DU CHANTIER\nChaque entreprise trie ses déchets.", "Percements."),
             "lot2": ("Impression et deux couches.", "", ""), "lot3": ("Tubes en cuivre écroui.", "", ""), "lot4": ("Grave non traitée.",) * 3}
    parties = [_page(f"Page {n}", "PRESCRIPTIONS COMMUNES", _CORPS.replace(". ", ".\n")) for n in (1, 2, 3)]
    parties[-1] += f"\n{titres['lot1']}"
    for lot, textes in corps.items():
        parties += [_page(titres[lot] if lot != "lot1" and n == 0 else "Page", texte) for n, texte in enumerate(textes)]
    return PAGE.join([sommaire, *parties, *fin])


def test_un_cahier_qui_n_a_que_des_titres_se_partage_aussi():
    """Le CCTP d'une relance de deux lots, 1/01/2027 : 76 pages, « LOT 3 AGENCEMENT » en haut de la sienne. Il partait entier : sept appels à
    l'IA dont quatre pour rien, et les clauses de la plomberie lues pour des cloisons."""
    siennes, communes = _pour("lot4", _a_titres())
    assert (siennes.related_lots, communes.related_lots) == (["4"], ["0"])
    assert siennes.extracted_text.count("Grave non traitée") == 3 and communes.extracted_text.count("PRESCRIPTIONS COMMUNES") == 3
    _lot, _titre, ailleurs = siennes.extracted_text.partition("=== CE QUE LES CLAUSES DES AUTRES LOTS DISENT DU LOT 4, OU DE TOUS")
    assert "[Page 6, clauses du lot 1]" in ailleurs and "Chaque entreprise trie ses déchets" in ailleurs and "cuivre" not in ailleurs
    siennes, _communes = _pour("lot1", _a_titres())
    assert "Attentes en façade" in siennes.extracted_text and "Grave" not in siennes.extracted_text
    annexe = _pour("lot4", _a_titres(fin=[_page("ANNEXE 1 - ETUDE DE SOL", "Sondages.")]))
    assert "Sondages" in annexe[1].extracted_text and "Sondages" not in annexe[0].extracted_text


@pytest.mark.parametrize("texte", [
    _a_titres(lot2="PEINTURE"),                                               # un lot sans titre : ses clauses iraient au voisin
    _a_titres(lot2="LOT 3 - PEINTURE"), _a_titres(lot2="LOT 2 - PLOMBERIE"),  # un titre en double, un nom qui dément le numéro
    _a_titres(lot2="LOT 4 - VRD", lot4="LOT 2 - PEINTURE"),                   # dans le désordre
    _a_titres(lot4="Lot - TRAVAUX DIVERS"),                                   # un nom d'aucun lot
    _a_titres(fin=[_page("LOT 2 - PEINTURE", "Variante.")]),                  # en deux endroits
], ids=["sans-titre", "en-double", "dementi", "desordre", "inconnu", "deux-endroits"])
def test_des_titres_qui_ne_disent_pas_tous_les_lots_laissent_le_cahier_entier(texte):
    for lot in LOTS:
        assert len(_pour(lot, texte)) == 1


@pytest.mark.parametrize("texte", [
    _cahier().replace(_CORPS, "Selon les règles de l'art."),                                                                     # court
    _cahier(lot4=[_page(f"CCTP - LOT 01 - GROS ŒUVRE - Page {n} / 4") for n in (5, 6, 7)]),                                      # sans le lot 4
    _cahier(communes=[_page(f"CCTP LOT 4 VRD et espaces verts - {n}") for n in (1, 2, 3)]),                                      # en deux endroits
    PAGE.join(_page(f"C.C.T.P. – Lots 01 et 04 {n}", "LOT 4 : VRD" if n == 9 else "") for n in range(16)),                       # pour deux lots
    PAGE.join(_page(f"CCTP - LOT 4 - VRD - Page {n}") for n in range(16)),                                                       # pour un seul
    PAGE.join(_page(f"Page {n}", f"Voir le lot {n % 4 + 1} : réservations.") for n in range(16)),                                # des renvois
], ids=["court", "sans-lui", "deux-endroits", "deux-lots", "un-lot", "renvois"])
def test_au_moindre_doute_le_cahier_entier(texte):
    piece = _piece(texte)
    assert separer([piece], lot_cible("lot4", LOTS["lot4"], DETECTES)) == [piece]


def test_les_autres_pieces_restent_telles_quelles():
    ccap, du_lot, sans_texte = _piece(_cahier(), type_="ccap"), _piece(_cahier(), lots=["4"]), _piece(None)
    pieces = [ccap, du_lot, sans_texte]
    assert separer(pieces, lot_cible("lot4", LOTS["lot4"], DETECTES)) == pieces
    assert separer([_piece(_cahier())], None)[0].extracted_text == _cahier()                # tout le dossier


def test_l_analyse_d_un_lot_ne_lit_que_ses_pages_et_les_communes():
    pieces = [_piece(_cahier())]
    lot2, lot4 = (analysis._build_lot_spec(pieces, lot, LOTS) for lot in ("lot2", "lot4"))
    assert lot4["pass2_text"].startswith("=== CCTP — CCTP.pdf") and "Grave non traitée" in lot4["pass2_text"]
    assert "Impression" not in lot4["pass2_text"] + lot4["pass2_commun"] and "Impression" in lot2["pass2_text"]
    assert lot2["pass2_commun"] == lot4["pass2_commun"] and lot4["docs_sent"] == 1           # les pages communes : lues en cache d'un lot à l'autre
    entier = analysis._build_lot_spec(pieces, None, LOTS)
    assert entier["pass2_text"] is None and _cahier() in entier["pass2_commun"]


def test_un_cahier_de_tous_les_lots_n_est_plus_coupe_avant_le_dernier():
    long = _cahier(lot2=[_page(f"CCTP - LOT 02 - PEINTURE - Page {n} / 150") for n in range(150)])
    assert len(long) > 700_000
    spec = analysis._build_lot_spec([_piece(long)], None, LOTS)
    assert spec["truncated"] == [] and "Grave non traitée" in spec["pass2_commun"]


def test_la_redaction_lit_les_clauses_du_lot_puis_les_communes():
    lu = texte_du_dossier([_piece(_cahier())], lot="lot4", nom_du_lot=LOTS["lot4"], lots_detectes=DETECTES)
    assert 0 < lu.index("Grave non traitée") < lu.index("PRESCRIPTIONS COMMUNES") and "Impression" not in lu


def test_un_dtu_des_clauses_d_un_autre_lot_n_est_pas_autorise():
    def numeros(lot):
        return regle_dtu([_piece(_cahier())], lot, LOTS[lot], DETECTES, list(LOTS)).numeros()
    assert numeros("lot4") == {"64.1"}
    assert numeros("lot2") == {"59.1"}


def test_le_lot_de_chaque_page():
    assert lots_par_page(_cahier()) == [None] * 3 + ["1"] * 4 + ["2"] * 3 + ["3"] * 4 + ["4"] * 4
    assert lots_par_page(PAGE.join(_page("CAHIER DES CHARGES") for _ in range(3))) == [None] * 3


_LOTS_DE_LA_SALLE = [{"id": "lot1", "nom": "Lot 01 — Gros œuvre"}, {"id": "lot2", "nom": "Lot 02 — Électricité CFO CFA"}, {"id": "lot7", "nom": "Lot 07 — Ventilation"}]
_LONG = "Le prestataire fournit sa note de calcul avant toute commande.\n" * 20


@pytest.mark.parametrize("titre, suite", [
    ("4.7 LOT N°08 – VENTILATION", "5 LEXIQUE"),                       # le règlement n'a pas de lot 08 : le nom décide
    ("8.10. Lot 07 – Ventilation", "8.11. Lot 08 – Ascenseur"),
    ("LOT VENTILATION", "LOT ELECTRICITE"),
    ("Lot n°07 : Ventilation", "Lot n°02 : Électricité"),
])
def test_le_chapitre_d_un_lot_dans_une_notice(titre, suite):
    avant = f"Sommaire\n{titre} ......... 28\n4.6 LOT N°02 – ÉLECTRICITÉ\n{_LONG}"
    chapitre = f"{titre}\n4.7.1 DOCUMENTS À FOURNIR\n12 Fixations par plaque.\n{_LONG}"
    texte = f"{avant}{chapitre}{suite}\n{_LONG}"
    debut, fin = chapitre_du_lot(texte, lot_cible("lot7", "Lot 07 — Ventilation", _LOTS_DE_LA_SALLE))
    assert texte[debut:fin] == chapitre


@pytest.mark.parametrize("texte", [
    f"Lot Ventilation\n{_LONG}",                                       # une case de tableau
    f"lot 07 justifie la durée de réverbération\n{_LONG}",             # la suite d'une phrase
    f"LOT 01 GROS ŒUVRE\nLOT 07 VENTILATION\nLOT 02 ÉLECTRICITÉ\n{_LONG}",   # la liste des lots
    f"4.7 LOT 07 – VENTILATION\n......................... 28\n{_LONG}",        # le sommaire, son titre sur deux lignes
    f"4.7 LOT 07 – GROS ŒUVRE\n{_LONG}",                                # le nom dément le numéro
    _LONG,
])
def test_aucun_chapitre_au_moindre_doute(texte):
    assert chapitre_du_lot(texte, lot_cible("lot7", "Lot 07 — Ventilation", _LOTS_DE_LA_SALLE)) is None


def test_un_marche_sans_lot_n_a_pas_de_chapitre():
    assert chapitre_du_lot(f"LOT 01 GROS ŒUVRE\n{_LONG}", None) is None
