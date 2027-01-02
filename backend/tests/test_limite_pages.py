"""La limite de pages du mémoire, lue dans les textes du dossier (``services/limite_pages.py``). Textes inventés, aux tournures courantes."""
import time

import pytest

from services import limite_pages, parties_annoncees
from services.exigences_memoire import est_contenu_technique, relier_exigences
from services.limite_pages import (
    MAX_EXTRAIT, avec_celle_du_tout, depassement, limite_de_pages, limite_par_chapitre, limite_retenue, pour_ces_chapitres, presentation, sans_fichiers,
)

GARDE, SOMMAIRE, ANNEXES = "garde", "sommaire", "annexes"


def _lue(texte, lot=None, **plus):
    return limite_de_pages([{"texte": texte, "source": {"type": "champ", "document": "RC.pdf", "page": None}, **plus}], lot)


def _pages(texte, lot=None, **plus):
    lue = _lue(texte, lot, **plus)
    return lue and lue["pages"]


# ── La limite du mémoire ──────────────────────────────────────────────────────

@pytest.mark.parametrize("texte,pages", [
    ("Le mémoire technique est limité à 20 pages.", 20),
    ("Le mémoire technique est limité à 300 pages.", 300),
    ("Le mémoire technique ne devra en aucun cas dépasser les 20 pages.", 20),
    ("Le mémoire technique n’excédera pas trente (30) pages.", 30),
    ("Le mémoire technique ne dépassera pas vingt et une pages.", 21),
    ("Le mémoire technique tiendra en quatre-vingt-dix pages au plus.", 90),
    ("Un mémoire technique de 15 pages maximum, qui précisera l'organisation du chantier.", 15),
    ("- Mémoire technique (maxi 12 pages R/V, police 11)", 12),
    ("Mémoire technique : entre 15 et 20 pages", 20),
    ("Le mémoire technique (voir § 4) comportera au maximum 25 pages (§ 7).", 25),
    ("Les candidats veilleront à limiter leur mémoire technique et ses schémas à 35 pages.", 35),
    ("Le volume du mémoire technique est inférieur ou égal à 25 pages.", 25),
    ("La limite de pages du mémoire technique est fixée à 25 pages.", 25),
    ("Le nombre maximal de pages du mémoire technique est de 25.", 25),
    ("Le nombre de pages du mémoire technique est fixé à 25.", 25),
    ("Le maximum prévu pour le mémoire technique est porté à 45 pages.", 45),
    ("Seules les 40 premières pages du mémoire technique seront analysées.", 40),
    ("Les pages du mémoire technique au-delà de la 30e ne seront pas lues.", 30),
    ("Mémoire technique : 10 feuilles recto verso au maximum", 20),
    ("Mémoire technique : 10 feuilles au maximum, soit 20 pages", 20),
    ("Mémoire technique : 20 pages maximum, soit 10 feuilles", 20),
    ("20 pages A4 maximum pour le mémoire technique, planning compris.", 20),
    ("Trame de mémoire à compléter, 14 pages maximum.", 14),
])
def test_la_limite_du_memoire(texte, pages):
    assert _pages(texte) == pages


@pytest.mark.parametrize("texte,pages", [
    ("Une note de présentation (2 pages maximum), un mémoire technique (20 pages maximum) et un planning.", 20),
    ("Un mémoire technique (20 pages maximum) et une notice de sécurité (3 pages maximum).", 20),
    ("Dans son mémoire technique, que le candidat limitera à 20 pages, il présentera ses moyens.", 20),
    ("Présentation du mémoire technique : 20 pages maximum", 20),
    ("Le mémoire technique est noté sur 60 points. Il comporte au maximum 25 pages.", 25),
    ("5.2 Mémoire technique\n\n25 pages maximum", 25),
    ("L'offre comprend un acte d'engagement, un planning et un mémoire technique\n\n25 pages maximum", 25),
    ("En plus des références, le mémoire technique ne doit pas dépasser 20 pages.", 20),
    ("Mémoire technique\nNombre de pages maximum : 16", 16),
    ("Le mémoire technique comprendra :\n- les moyens humains ;\n- la méthodologie.\nCe document est limité à 18 pages.", 18),
    ("Contenu de l'offre :\n- un acte d'engagement ;\n- un mémoire technique.\nCe document ne dépassera pas 18 pages.", 18),
    ("Le mémoire technique comprendra :\n- le planning ;\n- les fiches produits.\nCe document ne dépassera pas 18 pages.", 18),
    ("Le mémoire technique est-il limité ? Oui, à 20 pages maximum.", 20),
    ("Partie limitée à 2 pages dans le mémoire (annexes comprises).\n----\nLe mémoire technique doit être limité à 25 pages maximum.", 25),
    ("Ce chapitre est limité à 3 pages dans le mémoire technique.\nLe mémoire technique est limité à 30 pages.", 30),
    ("Limité à 30 pages (mémoire technique)", 30),
])
def test_de_quoi_parle_la_phrase(texte, pages):
    assert _pages(texte) == pages


@pytest.mark.parametrize("texte", [
    "Le mémoire technique est noté sur 40 points ; ses pages sont numérotées.",
    "Le présent règlement comporte 17 pages au maximum. Un mémoire technique est demandé.",
    "Note de présentation de l'entreprise (2 pages maximum), jointe au mémoire technique.",
    "Le mémoire technique comprendra une note sur l'hygiène de 6 pages maximum.",
    "Le mémoire technique comprendra une note de présentation qui ne dépassera pas 6 pages.",
    "Mémoire technique : la note de présentation ne dépassera pas 6 pages.",
    "Dans le mémoire technique, la méthodologie ne devra pas dépasser 6 pages.",
    "Une note de présentation du mémoire technique (6 pages maximum).",
    "Le mémoire technique s'ouvre sur 5 pages maximum pour la présentation de l'entreprise.",
    "Le mémoire technique consacrera 6 pages maximum pour les moyens humains.",
    "Un mémoire environnemental, limité à 14 pages.",
    "Chaque partie du mémoire technique ne dépassera pas 5 pages.",
    "Mémoire technique, sous-critère 2 : 5 pages maximum.",
    "Le mémoire technique présentera trois chantiers, 5 pages maximum chacun.",
    "Le mémoire technique : 5 pages maximum par critère.",
    "Le mémoire technique comptera au moins 10 pages.",
    "Le mémoire technique comptera 10 à 15 pages au minimum.",
    "Le nombre maximal de pages du mémoire technique est le même pour les 8 lots.",
    "Le nombre de pages du mémoire technique vaut 10 dans une note maximale de 60.",
    "Le mémoire technique ne dépassera pas le format A4 et sera paraphé à la 10e page.",
    "Le mémoire technique peut dépasser 20 pages.",
    "Le mémoire technique est-il limité à 20 pages ?",
    "Le mémoire technique est limité à 1 page.",
    "Le mémoire technique est limité à 301 pages.",
    "Le mémoire technique est limité à 1,5 page.",
    "Mémoire technique.\nPlanning des travaux\nCe document est limité à 12 pages.",
    "Mémoire technique.\nLe présent document est limité à 12 pages.",
    "Mémoire technique.\nCe dossier compte environ 40 pages.",
    "Le mémoire technique présente l'entreprise.\nCe document est limité à 3 pages.",
    "Contenu de l'offre :\n- un mémoire technique ;\n- un planning.\nCe document ne dépassera pas 5 pages.",
    "Contenu de l'offre :\n- un mémoire technique ;\n- un planning.\nCe document ne dépassera pas 12 pages.",
    "L'offre comprend un mémoire technique.\n- Un planning détaillé\n20 pages maximum",
    "Mémoire technique.\nARTICLE 9 – SÉCURITÉ\nCe document ne dépassera pas 12 pages.",
    "Mémoire technique : 6 pages maximum pour les fiches de sécurité.",
    "Il ne dépassera pas 12 pages.",
])
def test_dans_le_doute_rien(texte):
    assert _lue(texte) is None


@pytest.mark.parametrize("texte,sans,avec", [
    ("Mémoire technique : 20 pages maximum (hors page de garde, sommaire et annexes)", [ANNEXES, GARDE, SOMMAIRE], []),
    ("Le mémoire technique, hors fiches techniques, est limité à 20 pages.", [ANNEXES], []),
    ("Le mémoire technique est limité à 20 pages, annexes comprises.", [], [ANNEXES]),
    ("Le mémoire technique est limité à 20 pages, y compris le sommaire et les annexes.", [], [ANNEXES, SOMMAIRE]),
    ("Le mémoire technique est limité à 20 pages, page de garde, sommaire et annexes compris.", [], [ANNEXES, GARDE, SOMMAIRE]),
    ("Le mémoire technique est limité à 20 pages, annexes non comprises.", [ANNEXES], []),
    ("Le mémoire technique est limité à 20 pages, annexes comprises, hormis les CV.", [], [ANNEXES]),
    ("Mémoire technique : 20 pages maximum + annexes", [ANNEXES], []),
    ("Le mémoire technique et ses annexes ne dépasseront pas 20 pages.", [], [ANNEXES]),
    ("Le mémoire technique est limité à 20 pages, hors page de garde et sommaire, annexes comprises.", [GARDE, SOMMAIRE], [ANNEXES]),
    ("Un mémoire technique (20 pages maximum) et ses annexes.", [], []),
    ("Le mémoire technique ne dépassera pas 20 pages. Les annexes et le sommaire ne sont pas comptés.", [ANNEXES, SOMMAIRE], []),
    ("Le mémoire technique ne dépassera pas 20 pages. Les annexes sont comptées.", [], [ANNEXES]),
    ("Le mémoire technique ne dépassera pas 20 pages. Les annexes sont remises à part.", [], []),
])
def test_ce_qui_compte_ou_non(texte, sans, avec):
    lue = _lue(texte)
    assert (lue["pages"], lue["sans"], lue["avec"]) == (20, sans, avec)


@pytest.mark.parametrize("texte,conseil", [
    ("Le mémoire technique est limité à 20 pages.", False),
    ("Il est recommandé de limiter le mémoire technique à 20 pages.", True),
    ("Mémoire technique : 20 pages maximum (à titre indicatif)", True),
    ("Le mémoire technique comptera environ 20 pages.", True),
    ("Le mémoire technique comptera une vingtaine de pages.", True),
])
def test_une_longueur_conseillee_se_dit(texte, conseil):
    assert (_lue(texte)["pages"], _lue(texte)["conseil"]) == (20, conseil)


@pytest.mark.parametrize("texte,precision", [
    ("Mémoire technique : 20 pages maximum (hors page de garde, sommaire et annexes)", "hors page de garde, sommaire et annexes"),
    ("Mémoire technique : 20 pages maximum, hors sommaire et page de garde", "hors page de garde et sommaire"),
    ("Le mémoire technique est limité à 20 pages, annexes comprises.", "annexes comprises"),
    ("Le mémoire technique est limité à 20 pages, hors page de garde, annexes comprises.", "hors page de garde, annexes comprises"),
    ("Le mémoire technique est limité à 20 pages.", ""),
])
def test_ce_que_l_acheteur_compte_se_dit_en_quelques_mots(texte, precision):
    lue = _lue(texte)
    assert lue["precision"] == precision
    assert depassement(21, lue) == "21 pages pour 20 au plus" + (f", {precision}" if precision else "")


def test_un_memoire_dans_sa_limite_ne_dit_rien():
    lue = _lue("Le mémoire technique est limité à 20 pages.")
    assert [depassement(20, lue), depassement(3, lue), depassement(99, None)] == [None] * 3
    assert depassement(21, _lue("Le mémoire technique comptera environ 20 pages.")) == "21 pages pour 20 conseillées"


def test_un_dossier_qui_ne_dit_jamais_memoire():
    """La « note méthodologique » d'un dossier sans « mémoire » est le mémoire ; à côté d'un mémoire, c'est une autre pièce."""
    assert _pages("La note méthodologique est limitée à 12 pages.") == 12
    assert _pages("Un mémoire technique est demandé. La note méthodologique est limitée à 12 pages.") is None
    assert limite_de_pages([{"texte": "La note méthodologique est limitée à 12 pages."}, {"texte": "Mémoire technique : cadre joint."}]) is None
    # ce que l'entreprise ne remet pas avec son offre n'en fait pas une seconde pièce
    for ailleurs in ("Tout mémoire en réclamation est adressé dans les deux mois.", "Un mémoire de réclamation motivé.", "Remise en état : pour mémoire.",
                     "Fournir un mémoire environnemental."):
        assert limite_de_pages([{"texte": "La note méthodologique est limitée à 12 pages."}, {"texte": ailleurs}])["pages"] == 12, ailleurs


# ── Le cadre de mémoire ───────────────────────────────────────────────────────

@pytest.mark.parametrize("texte,pages", [
    ("CADRE DE MÉMOIRE TECHNIQUE\nLe présent document ne devra pas dépasser 20 pages.", 20),
    ("15 pages maximum\n1. Moyens humains", 15),
    ("1. Moyens humains\n2. Méthodologie\nNombre de pages maximum : 20", 20),
    ("CADRE DE RÉPONSE\n1. Moyens humains\n5 pages maximum\n2. Méthodologie (5 pages maximum)", None),
    ("CADRE DE RÉPONSE\n1. Moyens humains\nNombre de pages maximum : 5", None),
    ("CADRE DE RÉPONSE\n1. Méthodologie\nNombre de pages maximum : 5", None),
    ("- Planning\nNombre de pages maximum : 5", None),
])
def test_dans_le_cadre_ce_document_est_le_memoire(texte, pages):
    assert _pages(texte, cadre=True) == pages


# ── Un marché à plusieurs lots ────────────────────────────────────────────────

PAR_LOT = "Mémoire technique : 15 pages maximum pour le lot 1, 25 pages maximum pour le lot 2 et 10 pages maximum pour les autres lots."
SOUS_CHAQUE_LOT = ("LOT 1 : GROS ŒUVRE\nMémoire technique\nNombre de pages maximum : 15\n"
                   "LOT 2 : PEINTURE\nMémoire technique\nNombre de pages maximum : 8")


@pytest.mark.parametrize("texte,lot,pages", [
    (PAR_LOT, "lot1", 15), (PAR_LOT, "lot2", 25), (PAR_LOT, "lot5", 10), (PAR_LOT, None, 10),
    (SOUS_CHAQUE_LOT, "lot1", 15), (SOUS_CHAQUE_LOT, "lot2", 8), (SOUS_CHAQUE_LOT, "lot3", None),
    ("Pour les lots 1 et 3, le mémoire technique est limité à 15 pages ; pour le lot 2, à 30 pages.", "lot3", 15),
    ("Pour les lots 1 et 3, le mémoire technique est limité à 15 pages ; pour le lot 2, à 30 pages.", "lot2", 30),
    ("Le mémoire technique est limité à 15 pages pour le lot 1 et 25 pages pour le lot 2.", "lot2", 25),
    ("Pour chaque lot, le mémoire technique est limité à 15 pages.", "lot4", 15),
    ("Pour tous les lots à l'exception du lot 3, le mémoire technique est limité à 15 pages.", "lot4", 15),
    ("Un mémoire technique par lot, 15 pages maximum par lot.", "lot4", 15),
])
def test_la_limite_du_lot_ouvert(texte, lot, pages):
    assert _pages(texte, lot) == pages


# ── Laquelle, et d'où elle vient ──────────────────────────────────────────────

def test_le_premier_texte_qui_en_donne_une_l_emporte_et_se_cite():
    lue = limite_de_pages([
        {"texte": "Le mémoire technique est attendu.", "source": {"document": "Additif.pdf"}},
        {"texte": "Article 5\nLe mémoire technique est limité\nà 20 pages. Il sera signé.", "source": {"document": "RC.pdf", "page": None}},
        {"texte": "Le mémoire technique est limité à 12 pages.", "source": {"document": "CCTP.pdf"}},
    ])
    assert lue["pages"] == 20
    assert lue["source"] == {"document": "RC.pdf", "page": None, "extrait": "Le mémoire technique est limité à 20 pages."}


# ── Une limite par fichier à remplir ──────────────────────────────────────────

CADRE_2, CADRE_3, RC = "Annexe 2.docx", "Annexe 3.odt", "RC.pdf"
FICHIERS = [(CADRE_2, ["c1", "c2"]), (CADRE_3, ["c3"])]


def _texte(document, texte, **plus):
    return {"texte": texte, "source": {"type": "champ", "document": document, "page": None}, "cadre": document != RC, **plus}


def test_chaque_cadre_a_remplir_garde_sa_limite():
    textes = [_texte(CADRE_2, "Ce mémoire technique est limité à 2 pages, hors annexes."), _texte(CADRE_3, "Ce document est limité à 12 pages."),
              _texte(RC, "Le mémoire technique est limité à 40 pages.")]
    limite = limite_de_pages(textes, None, FICHIERS)
    assert limite["pages"] == 14 and limite["precision"] == "2 dans «\u00a0Annexe 2\u00a0», hors annexes, et 12 dans «\u00a0Annexe 3\u00a0»"
    assert limite["source"]["document"] == CADRE_2 and [(f["nom"], f["chapitres"], f["pages"], f["sans"]) for f in limite["fichiers"]] == [
        ("Annexe 2", ["c1", "c2"], 2, [ANNEXES]), ("Annexe 3", ["c3"], 12, [])]
    assert depassement(3, limite["fichiers"][0]) == "3 pages pour 2 au plus dans «\u00a0Annexe 2\u00a0», hors annexes"
    assert "fichiers" not in limite_de_pages(textes) and "fichiers" not in limite_de_pages(textes, None, FICHIERS[:1])


def test_un_cadre_qui_ne_dit_rien_n_en_a_pas():
    limite = limite_de_pages([_texte(CADRE_3, "1. Déchets"), _texte(CADRE_2, "Le mémoire technique est limité à 5 pages.")], None, FICHIERS)
    assert limite["pages"] == 5 and limite["precision"] == "5 dans «\u00a0Annexe 2\u00a0»" and [f["pages"] for f in limite["fichiers"]] == [5, None]
    assert depassement(90, limite["fichiers"][1]) is None


@pytest.mark.parametrize("reglement, sans, source", [
    ("Le mémoire technique est limité à 2 pages (hors page de garde et sommaire).", ["garde", "sommaire"], RC),
    ("Le mémoire technique est limité à 4 pages (hors page de garde et sommaire).", [], CADRE_2)], ids=["la-meme", "une-autre"])
def test_la_limite_du_cadre_se_lit_comme_le_reglement_la_precise(reglement, sans, source):
    """« 2 pages » au cadre, « 2 pages (hors page de garde) » au règlement : sans la règle, l'entreprise perdait sa page de garde pour rien."""
    limite = limite_de_pages([_texte(CADRE_2, "Ce mémoire technique ne devra pas dépasser 2 pages recto."), _texte(RC, reglement)])
    assert (limite["pages"], limite["sans"], limite["source"]["document"]) == (2, sans, source)


def test_un_additif_ou_le_reglement_limite_le_tout():
    for document, *suite in ((RC, _texte(CADRE_2, "Le mémoire technique est limité à 2 pages.")), (RC, _texte(CADRE_3, "1. Déchets"))):
        limite = limite_de_pages([_texte(document, "Le mémoire technique est limité à 40 pages."), *suite], None, FICHIERS)
        assert limite["pages"] == 40 and "fichiers" not in limite


def test_la_longueur_que_l_entreprise_choisit_vaut_pour_le_tout():
    limite = limite_de_pages([_texte(CADRE_2, "Le mémoire technique est limité à 2 pages, hors annexes.")], None, FICHIERS)
    choisie = limite_retenue(limite, {"pages": 6, "dossier": 2})
    assert choisie == {"pages": 6, "sans": [], "avec": [], "precision": "", "conseil": False, "source": None}
    assert sans_fichiers(limite) == {cle: valeur for cle, valeur in limite.items() if cle != "fichiers"} and sans_fichiers(None) is None


@pytest.mark.parametrize("phrase, pages", [
    ("Ce plan d’actions environnementales (PAE) sera rédigé par l’entreprise (2 pages maximum) et annexé à son dossier.", 2),
    ("Le présent plan d'actions environnementales ne dépassera pas 8 pages.", 8),
    ("Un plan d'actions environnementales de 2 pages maximum est attendu.", None),              # un autre, peut-être
    ("Ce planning d'exécution ne dépassera pas 2 pages.", None),
    ("Ce plan d'actions environnementales : 2 pages maximum par thème.", None),
    ("Ce plan de prévention des risques est limité à 3 pages.", None),
])
def test_un_cadre_se_nomme_par_son_titre(phrase, pages):
    texte = f"Ville inventée\nPlan d’actions environnementales\nMarché de travaux\n{phrase}\n1. Déchets"
    assert _pages(texte, cadre=True) == pages and _pages(texte) is None


@pytest.mark.parametrize("titre, pages", [("CADRE DE MEMOIRE ENVIRONNEMENTAL", 3), ("TRAME CADRE DE MÉMOIRE ENVIRONNEMENTAL", 3), ("Mémoire environnemental", 3),
                                          ("CADRE DE MEMOIRE TECHNIQUE", None)])
def test_le_cadre_du_memoire_environnemental_dit_sa_propre_limite(titre, pages):
    """Brest : vingt pages dans un cadre, trois dans l'autre ; la seconde n'était pas lue."""
    texte = f"Extension du groupe scolaire\n{titre}\nLe mémoire environnemental ne devra pas dépasser 3 pages.\nNom de la société\n- les déchets"
    assert _pages(texte, cadre=True) == pages and _pages(texte) is None


def test_dite_deux_fois_la_limite_garde_ce_qui_ne_compte_pas():
    lue = _lue("Le mémoire technique ne devra pas dépasser 20 pages.\n\nLe mémoire technique est remis renseigné : il ne devra pas dépasser 20 pages A4 hors annexes.")
    assert (lue["pages"], lue["precision"]) == (20, "hors annexes")


def test_le_passage_deja_cite_par_l_analyse_est_garde():
    """Le texte d'une exigence est de l'IA : la source garde les mots de la pièce."""
    lue = limite_de_pages([{"texte": "Le mémoire technique est limité à 20 pages.", "source": {"id": "e1", "extrait": "Mémoire : 20 p. maxi"}}])
    assert lue["source"] == {"id": "e1", "extrait": "Mémoire : 20 p. maxi"}
    assert limite_de_pages([{"texte": "Le mémoire technique est limité à 20 pages."}])["source"] is None


def test_l_extrait_reste_court():
    lue = _lue("Le mémoire technique, " + "clair et " * 30 + "concis, est limité à 20 pages, " + "sans autre précision " * 30)
    assert lue["pages"] == 20 and MAX_EXTRAIT - 20 < len(lue["source"]["extrait"]) <= MAX_EXTRAIT
    assert "concis, est limité à 20 pages, sans autre précision" in lue["source"]["extrait"]


def test_l_extrait_d_un_long_tableau_de_pieces_montre_le_nombre_de_pages():
    tableau = "\n".join(["L'offre est composée des documents suivants", *(f"Pièce {n}      Descriptif de la pièce {n}" for n in range(1, 15)),
                         "Note méthodologique      Note méthodologique 3 pages maximum", "Autre annexe      Descriptif de l'annexe"])
    lue = _lue(tableau)
    extrait = lue["source"]["extrait"]
    assert lue["pages"] == 3 and extrait.endswith("Note méthodologique Note méthodologique 3 pages maximum") and len(extrait) <= MAX_EXTRAIT


@pytest.mark.parametrize("texte,pages", [
    ("Le mémoire technique est limité à 30 pages. Rappel : mémoire technique, 20 pages maximum.", 20),            # la plus petite
    ("Mémoire technique : 15 pages maximum conseillées. Le mémoire technique ne dépassera pas 30 pages.", 30),      # la règle avant le conseil
    ("Mémoire technique.\nIl ne dépassera pas 12 pages. Le mémoire technique est limité à 30 pages.", 30),          # celle qui le nomme
])
def test_entre_deux_longueurs(texte, pages):
    assert _pages(texte) == pages


@pytest.mark.parametrize("motif", ["20 pages max ", "ce document 20 pages. ", "\n- 20 pages maximum", "hors annexes, ", "limité à ", "1" * 9 + " ", "\n",
                                   "mémoire technique de la ", "pour le lot 1 et "])
def test_un_texte_piege_ne_ralentit_pas(motif):
    texte = "Mémoire technique " + motif * (200_000 // len(motif)) + " 20 pages maximum"
    depart = time.perf_counter()
    _lue(texte, "lot1")
    assert time.perf_counter() - depart < 5


# ── La longueur de chaque chapitre ────────────────────────────────────────────

@pytest.mark.parametrize("titre, pages", [
    ("Moyens humains et matériels affectés aux travaux : 2 pages maximum", 2),
    ("Démarche environnementale\u00a0: 1 page maximum", 1),
    ("Méthodologie (5 pages maximum, hors annexes)", 5),
    ("Méthodologie (5 pages)", 5),
    ("Méthodologie 5 pages maximum", 5),
    ("Note de sécurité – une page maxi", 1),
    ("Planning, une page A3 maximum", 1),
    ("Sécurité (limitée à deux pages recto)", 2),
    ("Sécurité (2 pages maximum) (10 points)", 2),
    ("Sécurité (10 points) - 2 pages max.", 2),
    ("Sécurité : 2 pages maximum. Le candidat décrit ses dispositions.", 2),
    ("Phasage des travaux (circulation, accès aux commerces) 20 pages max.", 20),
    ("Moyens affectés au chantier (effectifs > 1 page max. / matériels > 3 pages max.)", 4),
    ("Moyens affectés au chantier [équipe : une page maximum ; matériel : 2 pages maximum]", 3),
    ("Moyens affectés au chantier (effectifs / matériels > 3 pages max.)", None),        # une part sans limite : aucune somme
    ("Moyens humains (CV d’une page maximum)", None),         # la longueur du CV, pas celle du chapitre
    ("Moyens humains (CV : 2 pages maximum)", None),
    ("Sécurité : 3 pages minimum", None),
    ("Sécurité : voir page 3", None),
    ("Sécurité ........ page 3", None),
    ("Organisation, références et 3 pages d'exemples", None),
])
def test_la_longueur_ecrite_au_bout_d_un_titre_est_celle_du_chapitre(titre, pages):
    lue = _chapitres(titre, "Références")
    assert (lue and [(f["pages"], f["nom"]) for f in lue["fichiers"]]) == (pages and [(pages, parties_annoncees.libelle(titre))])


@pytest.mark.parametrize("dessous, pages", [
    ("2 pages maximum", 2), ("(Maximum 2 pages)", 2), ("Nombre de pages maximum : 2", 2), ("Réponse limitée à deux pages.", 2),
    ("Ce chapitre ne dépassera pas 3 pages.", 3), ("Décrire l'équipe.\n2 pages au plus", 2),
    ("Partie limitée à 2 pages.", 2), ("Cette partie, au format A4, ne dépassera pas 2 pages.", 2),
    ("Le planning ne dépassera pas 1 page.", None), ("Le candidat décrit en 2 pages maximum son organisation", None),
    ("Équipe\n2 pages maximum\nMatériel\n1 page maximum", None),       # deux longueurs : celle du chapitre n'est pas dite
])
def test_une_ligne_sous_le_titre_peut_la_dire(dessous, pages):
    partie = {"id": "a", "libelle": "Moyens", "details": dessous, "sous": [], "source": {"type": "cadre", "extrait": "1. Moyens"}}
    lue = limite_par_chapitre([partie])
    assert (lue and lue["pages"]) == pages
    if lue:
        assert lue["source"]["extrait"] in dessous                          # le passage montré est celui qui la dit
        assert limite_par_chapitre([{**partie, "sous": [{}]}]) is None      # une rubrique du chapitre, peut-être


@pytest.mark.parametrize("case, pages", [
    ("Note de motivation pour un bâtiment passif (1 A4 maximum) : compétences et moyens", 1), ("Note de motivation (2 pages maximum) : compétences", 2),
    ("Moyens humains (CV d'une page maximum) : organigramme", None), ("Note de motivation (format A4) : compétences", None),
    ("Décrire l'équipe, avec une note (1 page maximum) : compétences", None),
])
def test_la_note_qui_est_toute_la_reponse_d_une_case_donne_sa_longueur(case, pages):
    partie = {"id": "a", "libelle": "Passif", "details": case, "sous": [], "case": True, "source": {"type": "cadre", "extrait": "3.1. PASSIF"}}
    lue = limite_par_chapitre([partie])
    assert (lue and lue["pages"]) == pages and (not lue or lue["source"]["extrait"] == case.split(" : ")[0])
    assert limite_par_chapitre([{**partie, "case": False}]) is None         # hors d'un tableau, la note n'est qu'une des choses demandées


def test_un_a4_est_une_page():
    assert limite_pages._de_l_ensemble("Cette partie, au format A4, ne dépassera pas 2 pages.")["pages"] == 2          # « A4 » sans nombre : le format
    for dit, pages in (("un mémoire technique de 20 A4 maximum", 20), ("un mémoire technique de 20 pages A4 maximum", 20), ("un mémoire technique au format A4", None)):
        lue = limite_de_pages([{"texte": f"Le candidat remettra {dit}.", "source": {"type": "champ", "document": "RC.pdf"}}])
        assert (lue and lue["pages"]) == pages, dit


def test_les_mots_de_l_analyse_ne_fixent_pas_la_longueur_d_un_chapitre():
    partie = {"id": "a", "libelle": "Moyens", "details": "", "source": {"type": "exigence", "extrait": "Moyens : 2 pages maximum"}}
    assert limite_par_chapitre([partie]) is None and limite_par_chapitre([]) is None


def test_les_chapitres_limites_se_disent_un_par_un():
    lue = _chapitres("Moyens humains : 2 pages maximum", "Références", "Sécurité : 1 page conseillée", "Méthodologie : 3 pages maximum, hors annexes")
    assert [(c["nom"], c["pages"]) for c in lue["chapitres"]] == [("Moyens humains", 2), ("Sécurité", 1), ("Méthodologie", 3)]
    assert lue["pages"] == 6 and lue["conseil"] is False and lue["source"]["extrait"] == "1. Moyens humains : 2 pages maximum"
    assert [depassement(n, f) for n, f in zip((2, 2, 4), lue["fichiers"])] == [
        None, "2 pages pour 1 conseillée dans «\u00a0Sécurité\u00a0»", "4 pages pour 3 au plus dans «\u00a0Méthodologie\u00a0», hors annexes"]
    assert presentation(lue) == (True, True) and sans_fichiers(lue) is lue            # six pages en tout, mais le mémoire en a d'autres
    gardes = pour_ces_chapitres(lue, [lue["chapitres"][1]["id"], "un autre"])
    assert gardes["pages"] == 1 and len(gardes["fichiers"]) == 1 and gardes["conseil"]
    assert pour_ces_chapitres(lue, ()) is None and pour_ces_chapitres(None, ()) is None
    entiere = _lue("Le mémoire technique est limité à 20 pages.")
    assert pour_ces_chapitres(entiere, ()) is entiere


CADRE_EN_DOCUMENTS = ("CADRE DE MEMOIRE TECHNIQUE\n\n1 – Méthodologie de réalisation\nLe document (10 pages A4 max) présentera la méthodologie : préparation, exécution… (20 points maximum)\n"
                      "- Analyse des contraintes\n- Autocontrôle\n\n2 – Moyens humains et matériels\nLe document synthétique (8 pages A4 max) présentera les moyens. (20 points maximum)\n"
                      "- Encadrement\n- Délais\n\n3 – Environnement\nLe document (5 pages A4 max) présentera les mesures envisagées.\n- Déchets\n- Bruit\n\n4 – Matériaux\n- Fiches techniques\n")


def test_le_document_de_chaque_chapitre_n_est_pas_le_memoire():
    """Salle de sports, janvier 2027 : « Le document (5 pages A4 max) », sous le troisième titre du cadre, limitait à 5 pages un mémoire que le
    règlement admet à 25 ; et les deux autres ne se disaient pas."""
    cadre = {"texte": CADRE_EN_DOCUMENTS, "source": {"type": "cadre", "document": "Cadre.docx"}, "cadre": True}
    reglement = {"texte": "Le candidat produira un mémoire technique de 25 pages maximum (hors fiches techniques).", "source": {"type": "champ", "document": "RC.pdf"}}
    assert limite_de_pages([cadre]) is None
    du_tout = limite_de_pages([cadre, reglement])
    assert (du_tout["pages"], du_tout["precision"], du_tout["source"]["document"]) == (25, "hors annexes", "RC.pdf")
    chapitres = limite_par_chapitre(parties_annoncees.listes_du_memoire([cadre])[0]["parties"])
    assert [c["pages"] for c in chapitres["chapitres"]] == [10, 8, 5] and chapitres["source"]["extrait"].startswith("Le document (10 pages A4 max)")
    les_deux = avec_celle_du_tout(chapitres, du_tout)
    assert (les_deux["pages"], les_deux["en_tout"], len(les_deux["fichiers"])) == (25, du_tout, 3)
    assert avec_celle_du_tout(None, du_tout) is du_tout and avec_celle_du_tout(chapitres, None) is chapitres and avec_celle_du_tout(None, None) is None
    # un plan sans ces chapitres garde celle du tout ; l'entreprise qui choisit la sienne la choisit pour le tout
    assert pour_ces_chapitres(les_deux, ()) == du_tout
    assert pour_ces_chapitres(les_deux, [chapitres["chapitres"][2]["id"]])["en_tout"] == du_tout
    choisie = limite_retenue(les_deux, {"pages": 18, "dossier": 25})
    assert (choisie["pages"], choisie["precision"], choisie["source"], choisie.get("chapitres")) == (18, "hors annexes", None, None)


def test_un_seul_document_sous_un_titre_reste_le_memoire():
    seul = {"texte": "CADRE DE MEMOIRE TECHNIQUE\n\n1 – Présentation\nLe document (20 pages max) présentera l'entreprise et le chantier.\n- Moyens\n- Méthodes\n",
            "source": {"type": "cadre", "document": "Cadre.docx"}, "cadre": True}
    assert limite_de_pages([seul])["pages"] == 20
    assert all(limite_par_chapitre(l["parties"]) is None for l in parties_annoncees.listes_du_memoire([seul]))


def test_celle_d_un_chapitre_mal_lue_pour_le_tout_s_efface():
    """« Cadre de mémoire technique », puis « Moyens (3 pages maximum) » : trois pages ne sont pas le mémoire quand ses chapitres en ont onze."""
    chapitres = {**_chapitres("Moyens : 3 pages maximum", "Méthodologie : 4 pages maximum"), "source": {"document": "Cadre.docx"}}
    assert avec_celle_du_tout(chapitres, {"pages": 3, "source": {"document": "Cadre.docx"}}) is chapitres
    assert avec_celle_du_tout(chapitres, {"pages": 5, "source": {"document": "RC.pdf"}})["en_tout"]["pages"] == 5     # une autre pièce : les deux valent


def _chapitres(*titres):
    """La limite que donne un cadre qui porte ces titres, numérotés s'ils ne le sont pas."""
    texte = "\n".join(f"{n}. {t}\n\n" for n, t in enumerate(titres, 1))
    listes = parties_annoncees.listes_du_memoire([{"texte": texte, "source": {"type": "cadre"}, "cadre": True}])
    return limite_par_chapitre(listes[0]["parties"])


@pytest.mark.parametrize("titre", ["Titre : 2 pages maximum" + " , " * 3_000 + "x", "Titre " + "(2 pages (" * 400, "- : " * 3_000 + "2 pages maximum"])
def test_un_titre_piege_ne_ralentit_pas(titre):
    depart = time.perf_counter()
    limite_par_chapitre([{"id": "a", "libelle": "Titre", "details": titre, "source": {"extrait": titre}}])
    assert time.perf_counter() - depart < 1


# ── Les exigences reliées au mémoire ──────────────────────────────────────────

@pytest.mark.parametrize("texte,contenu", [
    ("Le mémoire technique ne devra pas dépasser 20 pages, hors annexes et sommaire.", False),
    ("Le mémoire technique comprendra 20 pages maximum, annexes comprises.", False),
    ("Mémoire technique : 20 pages maximum, hors annexes, sommaire et page de garde.", False),
    ("La notice de sécurité ne devra pas dépasser 3 pages.", False),
    ("Le candidat décrira en 2 pages maximum le tri des déchets de chantier.", True),
    ("Mémoire technique de 20 pages maximum : tri des déchets, protection des riverains, encadrement.", True),
    ("Le mémoire décrira le tri des déchets de chantier.", True),
])
def test_une_regle_de_longueur_n_est_pas_un_contenu(texte, contenu):
    assert est_contenu_technique({"texte": texte, "categorie": "offre", "source": {"document": "RC.pdf"}}) is contenu


def test_la_longueur_ne_compte_pas_dans_ce_que_le_memoire_doit_traiter():
    exigence = {"id": "e", "texte": "Le candidat décrira en 2 pages maximum le tri des déchets.", "categorie": "offre", "source": {"document": "RC.pdf"}}
    memoire = {"partie_b": {"dechets": "Le tri des déchets se fait sur place."}}
    assert [ligne["statut"] for ligne in relier_exigences(memoire, [exigence])] == ["abordee"]
