"""La structure d'un mémoire rédigé : trois parties au plan habituel, les chapitres de l'acheteur quand son plan est suivi.
Le Word, le compte des passages, la relecture et les sous-critères servis la lisent au même endroit. Données inventées."""
import copy
import io
import json
from pathlib import Path

import pytest
from docx import Document

from services import plan_memoire as pm
from services import structure_memoire as sm
from services.docx_exporter import build_memoire_docx, build_memoire_docx_ex, compter_passages_a_completer
from services.memoire_criteres import rattacher
from services.relecture_memoire import relire_memoire, sections_du_memoire
from services.visuels.modele import Visuel

HUMAINS, METHODE, DELAIS = "att_0000000001", "att_0000000002", "att_0000000003"


def _p(cle, titre, chapitre, titre_du_chapitre, attendue=None):
    partie, sous = cle.split(".")
    return {"partie": partie, "sous_cle": sous, "titre": titre, "attendue": attendue,
            "chapitre": {"id": chapitre, "titre": titre_du_chapitre}}


def _parties():
    return [
        _p("partie_a.organigramme", "Équipe dédiée au chantier", HUMAINS, "Moyens humains et matériels", "att_00000000a1"),
        _p("partie_c.materiels", "Matériel mis à disposition", HUMAINS, "Moyens humains et matériels", "att_00000000a2"),
        _p("partie_c.methodologie", "Méthodologie d'exécution", METHODE, "Méthodologie d'exécution"),
        _p("partie_c.delai", "Délais", DELAIS, "Délais et qualité"),
        _p("partie_c.ajout_1", "Autocontrôles", DELAIS, "Délais et qualité"),
    ]


NUMEROS = {HUMAINS: "1", "att_00000000a1": "1.1", "att_00000000a2": "1.2", METHODE: "2", DELAIS: "4"}


def _contenu(**plus):
    return {
        "preambule": "Notre engagement pour ce chantier.",
        "partie_a": {"organigramme": "Un conducteur de travaux et [À COMPLÉTER : nombre] compagnons."},
        "partie_b": {},
        "partie_c": {"materiels": "Une mini-pelle et deux échafaudages.",
                     "methodologie": "Nous suivons trois phases.\n\n# Préparation\n\nVisite et piquetage.",
                     "delai": "Quatre mois.", "ajout_1": "Une fiche par ouvrage [À COMPLÉTER : modèle]."},
        "_plan": {"parties": sm.numeroter(_parties(), NUMEROS)}, **plus,
    }


def _titres_word(contenu, **options):
    """(niveau, texte) des titres du document, dans l'ordre, sans le titre du sommaire."""
    doc = Document(io.BytesIO(build_memoire_docx(contenu, "Chantier inventé", "Entreprise inventée", **options)))
    return [(int(p.style.name[-1]), p.text) for p in doc.paragraphs if p.style.name.startswith("Heading") and p.text != "Sommaire"]


def test_les_chapitres_sont_ceux_de_l_ecran():
    """Le même mémoire que frontend/tests/memoire-chapitres.test.tsx : la feuille, l'éditeur et le Word y lisent les mêmes chapitres."""
    lu = json.loads((Path(__file__).parent / "fixtures" / "memoire_par_chapitres.json").read_text(encoding="utf-8"))
    assert [[c.titre, [[f"{s.partie}.{s.cle}", s.intitule] for s in c.sections]]
            for c in sm.chapitres_du_memoire(lu["contenu"])] == lu["chapitres"]


# ── Le plan rangé avec le mémoire ─────────────────────────────────────────────

def _du_dossier(parties, **plus):
    """Le plan tel que la rédaction le reçoit (``plan_fiches.pour_generation``) : numéroté, avec ce que l'acheteur et l'entreprise en disent."""
    dites = [{**p, "ajout": p["sous_cle"].startswith("ajout_"), "criteres": [], "lignes": [f"Fiche de {p['sous_cle']}."], "voulu": "", "demandes": [],
              "chapitre": {**p["chapitre"], "demande": {"libelle": p["chapitre"]["titre"], "details": f"Mots du chapitre {p['chapitre']['id']}."}}}
             for p in parties]
    return sm.numeroter(dites, NUMEROS)


def test_le_plan_se_range_sans_les_mots_de_l_acheteur_ni_les_fiches():
    """Il part au navigateur avec le mémoire, et se relit tel quel : titres, ordre et numéros."""
    range_ = sm.plan_range(_du_dossier(_parties()))
    assert range_["parties"][0] == {"partie": "partie_a", "sous_cle": "organigramme", "titre": "Équipe dédiée au chantier", "numero": "1.1",
                                    "chapitre": {"id": HUMAINS, "titre": "Moyens humains et matériels", "numero": "1"}}
    assert {k for p in range_["parties"] for k in p} == {"partie", "sous_cle", "titre", "numero", "chapitre"}
    ecrit = json.loads(json.dumps(range_))
    assert _titres_word(_contenu(_plan=ecrit)) == _titres_word(_contenu())
    # les sous-critères que chaque partie devait servir, par leur seul identifiant
    note = {"id": "crit_1", "nom": "Moyens humains", "poids": 10}
    assert [p.get("criteres") for p in sm.plan_range([{**p, "criteres": [note] if i else []} for i, p in enumerate(_du_dossier(_parties())[:3])])[
        "parties"]] == [None, ["crit_1"], ["crit_1"]]
    # au plan habituel : ni chapitre ni numéro
    assert sm.plan_range([{"partie": "partie_c", "sous_cle": "delai", "titre": "Délais", "ajout": False, "lignes": ["Quatre mois."]}]) == {
        "parties": [{"partie": "partie_c", "sous_cle": "delai", "titre": "Délais"}]}


def test_un_memoire_par_chapitres_se_refait_au_plan_qu_il_a_suivi():
    """L'entreprise a depuis renommé, déplacé et ajouté : la partie refaite garde sa place et son titre, avec la fiche d'aujourd'hui."""
    aujourd_hui = _parties()[::-1]
    aujourd_hui[-1]["titre"] = "Notre équipe"
    aujourd_hui[-1]["chapitre"] = {"id": "chap_9", "titre": "Autre chapitre"}
    aujourd_hui[0]["titre"] = "Suivi photographique"                            # ajout_1 est une autre partie aujourd'hui
    refait = sm.plan_redige(_contenu(), _du_dossier(aujourd_hui))
    assert sm.plan_range(refait) == sm.plan_range(_contenu()["_plan"]["parties"])
    par_cle = {p["sous_cle"]: p for p in refait}
    assert par_cle["organigramme"]["lignes"] == ["Fiche de organigramme."] and par_cle["organigramme"]["ajout"] is False
    assert par_cle["methodologie"]["chapitre"]["demande"]["details"] == f"Mots du chapitre {METHODE}."
    assert par_cle["organigramme"]["chapitre"]["demande"]["details"] == f"Mots du chapitre {HUMAINS}."      # une autre partie y est encore
    assert "lignes" not in par_cle["ajout_1"] and par_cle["ajout_1"]["ajout"] is True and par_cle["ajout_1"]["titre"] == "Autocontrôles"


def test_une_partie_ajoutee_qui_a_garde_son_titre_garde_sa_fiche():
    refait = sm.plan_redige(_contenu(), _du_dossier(_parties()))
    assert next(p for p in refait if p["sous_cle"] == "ajout_1")["lignes"] == ["Fiche de ajout_1."]


@pytest.mark.parametrize("plan", [None, []])
def test_un_memoire_par_chapitres_se_refait_meme_si_le_dossier_n_a_plus_de_plan(plan):
    refait = sm.plan_redige(_contenu(), plan)
    assert [(p["numero"], p["titre"]) for p in refait] == [
        ("1.1", "Équipe dédiée au chantier"), ("1.2", "Matériel mis à disposition"), ("", "Méthodologie d'exécution"), ("4.1", "Délais"),
        ("4.2", "Autocontrôles")]
    assert {p["chapitre"]["demande"] for p in refait} == {None}


def test_un_memoire_au_plan_habituel_se_refait_a_ses_titres_sans_les_chapitres_du_dossier():
    suivi = {"parties": [{"partie": "partie_a", "sous_cle": "organigramme", "titre": "Notre équipe"},
                         {"partie": "partie_b", "sous_cle": "dechets", "titre": "Tri des déchets"}]}
    refait = sm.plan_redige(_contenu(_plan=suivi), _du_dossier(_parties()))
    assert [(p["sous_cle"], p["titre"], p.get("lignes")) for p in refait] == [
        ("organigramme", "Notre équipe", ["Fiche de organigramme."]), ("dechets", "Tri des déchets", None)]
    assert not any("chapitre" in p or "numero" in p for p in refait)


def test_un_memoire_ecrit_sans_plan_ne_prend_que_les_fiches_du_dossier():
    sans = {k: v for k, v in _contenu().items() if k != "_plan"}
    assert sm.plan_redige(sans, None) == []
    refait = sm.plan_redige(sans, _du_dossier(_parties()))
    assert [p["sous_cle"] for p in refait] == ["organigramme", "materiels", "methodologie", "delai"]       # une partie ajoutée n'y est pas
    assert not any("chapitre" in p or "numero" in p for p in refait) and all(p["lignes"] for p in refait)


def test_refaire_ne_touche_ni_au_memoire_ni_au_plan_recu():
    contenu, plan = _contenu(), _du_dossier(_parties())
    avant = copy.deepcopy((contenu, plan))
    for p in sm.plan_redige(contenu, plan):
        p["chapitre"]["titre"] = p["titre"] = "Changé"
    assert (contenu, plan) == avant


# ── Le Word ───────────────────────────────────────────────────────────────────

def test_le_word_suit_les_chapitres_les_numeros_et_les_titres_de_l_acheteur():
    assert _titres_word(_contenu()) == [
        (1, "Préambule"),
        (1, "1. Moyens humains et matériels"),
        (2, "1.1 Équipe dédiée au chantier"), (2, "1.2 Matériel mis à disposition"),
        (1, "2. Méthodologie d'exécution"),             # une seule partie, sous le même titre : pas de sous-titre qui le répète
        (3, "Préparation"),                             # un intertitre du texte : sans numéro, il ne prend pas le rang de « 1.1 » au sommaire
        (1, "4. Délais et qualité"),                    # son cadre passe de 2 à 4 : ses numéros restent
        (2, "4.1 Délais"), (2, "4.2 Autocontrôles"),
    ]


def test_sans_aucune_partie_numerotee_les_intertitres_font_le_sommaire():
    contenu = _contenu(_plan={"parties": sm.numeroter(_parties()[2:3], NUMEROS)})
    assert _titres_word(contenu) == [(1, "Préambule"), (1, "2. Méthodologie d'exécution"), (2, "Préparation")]


def test_l_introduction_d_un_chapitre_a_plusieurs_parties_garde_ses_intertitres_sous_elle():
    parties = _parties()[2:3] + [_p("partie_b.demarrage", "Installation", METHODE, "Méthodologie d'exécution")]
    contenu = _contenu(_plan={"parties": sm.numeroter(parties, NUMEROS)}, partie_b={"demarrage": "Base vie."})
    assert _titres_word(contenu) == [(1, "Préambule"), (1, "2. Méthodologie d'exécution"), (3, "Préparation"), (2, "2.1 Installation")]


def test_un_chapitre_sans_texte_ni_dessin_n_est_pas_imprime():
    contenu = _contenu(partie_a={}, partie_c={"methodologie": "Trois phases.", "delai": "  "})
    assert _titres_word(contenu) == [(1, "Préambule"), (1, "2. Méthodologie d'exécution")]
    tableau = {"entetes": ["Matériel"], "lignes": [["Mini-pelle"]], "largeurs_cm": [17.0], "couleur": "#1F2937"}
    dessin = Visuel(("partie_c", "materiels"), "", "Matériel", "Matériel du chantier", tableau=tableau)
    assert (2, "1.2 Matériel mis à disposition") in _titres_word(contenu, visuels=[dessin])


def test_le_word_au_plan_habituel_ne_change_pas():
    textes = {partie: {cle: f"Texte de {cle}." for cle, _ in sections} for partie, sections in sm.MODELE.items()}
    titres = _titres_word({"preambule": "Bonjour.", **textes})
    assert titres[:4] == [(1, "Préambule"), (1, "Partie A — Présentation générale"), (2, "1. Implantation géographique"), (2, "2. Historique")]
    assert [t for n, t in titres if n == 1][1:] == [
        "Partie A — Présentation générale", "Partie B — Présentation de la prestation", "Partie C — Méthodologie mise en œuvre"]
    assert (2, "11. Fournisseurs") in titres and titres[-1] == (2, "7. Délai de travaux") and len(titres) == 29


@pytest.mark.parametrize("abimer", [
    lambda p: p.pop("chapitre"), lambda p: p.update(chapitre="Moyens"), lambda p: p["chapitre"].pop("numero"),
    lambda p: p["chapitre"].update(id=None), lambda p: p.update(numero=None),
])
def test_un_plan_range_a_moitie_se_lit_au_plan_habituel(abimer):
    """Jamais d'export en panne ni de partie perdue."""
    contenu = _contenu()
    abimer(contenu["_plan"]["parties"][1])
    titres = [t for _, t in _titres_word(contenu)]
    assert "Partie A — Présentation générale" in titres and "1. Matériel mis à disposition" in titres and "4. Autocontrôles" in titres


def test_un_contenu_abime_s_imprime_quand_meme():
    contenu = _contenu(partie_a="Un conducteur de travaux.")
    contenu["_plan"]["parties"] += [
        "texte", {"partie": "partie_z", "sous_cle": "delai", "titre": "Délais"}, {"partie": ["partie_a"], "sous_cle": "delai", "titre": "Délais"},
        {"partie": "partie_a", "sous_cle": None, "titre": "Histoire"}, {"partie": "partie_a", "sous_cle": "historique", "titre": None}]
    assert [t for _, t in _titres_word(contenu)][:3] == ["Préambule", "1. Moyens humains et matériels", "1.2 Matériel mis à disposition"]
    contenu["_plan"] = {"parties": []}                                          # un plan vide : rien que le préambule
    assert _titres_word(contenu) == [(1, "Préambule")]


# ── Le compte des passages, la relecture, les sous-critères ───────────────────

def test_les_passages_comptes_sont_ceux_du_word_et_disent_ou_ils_sont():
    contenu = _contenu()
    contenu["partie_c"]["methodologie"] += "\n\n[À COMPLÉTER : durée des phases]"
    export = build_memoire_docx_ex(contenu, "Chantier inventé", "Entreprise inventée")
    assert export.nombre == compter_passages_a_completer(contenu) == 3
    assert [(p.section, p.libelle) for p in export.a_completer] == [
        ("1.1 Équipe dédiée au chantier", "nombre"), ("2. Méthodologie d'exécution", "durée des phases"), ("4.2 Autocontrôles", "modèle")]


def test_la_relecture_nomme_les_sections_comme_le_word():
    assert [(s.ancre, s.titre) for s in sections_du_memoire(_contenu())] == [
        ("preambule", "Préambule"),
        ("sec-organigramme", "1.1 Équipe dédiée au chantier"), ("sec-materiels", "1.2 Matériel mis à disposition"),
        ("sec-methodologie", "2. Méthodologie d'exécution"), ("sec-delai", "4.1 Délais"), ("sec-ajout_1", "4.2 Autocontrôles")]


@pytest.mark.parametrize("piece, ancre, section", [
    ("planning", "sec-delai", "4.1 Délais"),                                  # pas encore rédigée : elle garde le nom de ce mémoire
    ("organigramme_doc", "sec-organigramme", "1.1 Équipe dédiée au chantier"),
    ("effectifs", "sec-organigramme", "1.1 Équipe dédiée au chantier"),
    ("attestation_travaux", "preambule", "Préambule")])
def test_une_piece_a_citer_mene_a_une_section_que_ce_memoire_a(piece, ancre, section):
    contenu = _contenu(partie_a={"organigramme": "Un conducteur de travaux."}, partie_c={"materiels": "Une mini-pelle."})
    [ligne] = [x for x in relire_memoire(contenu, pieces=[{"type": piece}]).lignes if x["type"] == "piece"]
    assert (ligne["ancre"], ligne["section"]) == (ancre, section)


def test_sans_plan_une_piece_a_citer_mene_a_sa_section_habituelle():
    [ligne] = relire_memoire({"preambule": "Bonjour."}, pieces=[{"type": "planning"}]).lignes
    assert (ligne["ancre"], ligne["section"]) == ("sec-respect_planning", "Partie B · 4. Respect du planning")


def _servies(contenu, sous_critere):
    criteres = [{"nom": "Valeur", "poids": 60, "sous_criteres": [{"nom": sous_critere, "poids": 60}]}]
    return rattacher(contenu, criteres)["sous_criteres"][0]["sections"]


def test_un_titre_renomme_et_celui_du_chapitre_comptent_dans_les_sous_criteres():
    contenu = _contenu(partie_c={"materiels": "Vannes et compteurs du réseau.", "delai": "Le phasage par secteurs, un planning par secteur."})
    assert _servies(contenu, "Compteurs") == []                                 # un seul mot, écrit une seule fois
    contenu["_plan"]["parties"][1]["titre"] = "Pose des compteurs"
    assert _servies(contenu, "Compteurs") == ["partie_c.materiels"]
    # le titre du chapitre vaut pour sa première partie seulement
    contenu["_plan"]["parties"][3]["chapitre"]["titre"] = contenu["_plan"]["parties"][4]["chapitre"]["titre"] = "Secteurs et qualité"
    contenu["partie_c"]["ajout_1"] = "Une fiche par secteur."
    assert _servies(contenu, "Secteurs") == ["partie_c.delai"]


def test_les_sous_criteres_suivent_l_ordre_du_document():
    contenu = _contenu(partie_c={"methodologie": "Le délai et la méthode.", "delai": "Le délai et la méthode du planning."},
                       partie_a={"organigramme": "Le délai et la méthode de l'équipe."})
    parties = contenu["_plan"]["parties"]
    contenu["_plan"]["parties"] = parties[3:] + parties[2:3] + parties[:2]
    contenu["_plan"]["parties"][2] = {**parties[2], "titre": "Tenue du délai"}
    assert _servies(contenu, "Délai") == ["partie_c.delai", "partie_c.methodologie"]


def test_les_themes_du_modele_restent_ceux_d_une_partie_renommee():
    from services.memoire_criteres import _THEMES, _racines, _themes_du_memoire
    parties = [{"partie": partie, "sous_cle": cle, "titre": titre} for partie, sections in sm.MODELE.items() for cle, titre in sections]
    assert _themes_du_memoire({"_plan": {"parties": parties}}) == _THEMES        # un plan aux titres du modèle se lit comme sans plan
    [dechets] = [p for p in parties if p["sous_cle"] == "dechets"]
    dechets["titre"] = "Chantier propre"
    themes = _themes_du_memoire({"_plan": {"parties": parties}})
    assert themes.pop("partie_b.dechets") == _THEMES["partie_b.dechets"] | _racines("propre")
    assert themes == {cle: theme for cle, theme in _THEMES.items() if cle != "partie_b.dechets"}


# ── Les numéros ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("reperes, attendu", [
    (["1", "2", "3"], ["1", "2", "3"]),
    (["2", "4", "5"], ["2", "4", "5"]),                       # les siens, même avec des trous
    (["", "", ""], ["1", "2", "3"]),                          # une liste à puces
    (["1", "", "2", "3"], ["1", "2", "3", "4"]),              # un chapitre ajouté au milieu décale la suite
    (["1", "", "3"], ["1", "2", "3"]),                        # il prend une place laissée libre
    (["1", "2", ""], ["1", "2", "3"]),
    (["3", "1", "2"], ["1", "2", "3"]),                       # l'ordre a changé : tout est renuméroté
    (["1", "1", "2"], ["1", "2", "3"]),
    (["2", "2"], ["2", "3"]),
    (["I", "II", "", "V"], ["I", "II", "III", "V"]),
    (["i", "ii"], ["i", "ii"]),
    (["A", "B", ""], ["A", "B", "C"]),
    (["a", "c"], ["a", "c"]),
    (["C", "D"], ["C", "D"]),                                 # des lettres, pas cent et cinq cents
    (["I"], ["I"]),
    (["II", "I"], ["I", "II"]),
    (["1", "B"], ["1", "2"]),                                 # une écriture qui change en route : des chiffres
    (["B", "1"], ["1", "2"]),
    (["100"], ["1"]),
    ([], []),
])
def test_suite_de_numeros(reperes, attendu):
    assert sm._suite(reperes) == attendu


def test_au_dela_de_z_des_chiffres():
    assert sm._suite(["Z", ""]) == ["Z", "27"]


def _lus(parties, numeros):
    return [(p["chapitre"]["numero"], p["numero"]) for p in sm.numeroter(parties, numeros)]


def test_les_numeros_suivent_l_acheteur_et_ce_que_l_entreprise_a_change():
    parties = _parties()
    assert _lus(parties, NUMEROS) == [("1", "1.1"), ("1", "1.2"), ("2", ""), ("4", "4.1"), ("4", "4.2")]
    # une sous-rubrique retirée laisse sa place vide ; ajoutée, elle prend la suite
    assert _lus(parties[1:2] + [_p("partie_c.ajout_2", "Astreinte", HUMAINS, "Moyens humains et matériels")], NUMEROS) == [("1", "1.2"), ("1", "1.3")]
    # passée dans un autre chapitre, elle prend la suite de celui-ci
    deplacee = {**parties[1], "chapitre": parties[3]["chapitre"]}
    assert _lus([parties[0], deplacee, parties[3]], NUMEROS) == [("1", "1.1"), ("4", "4.1"), ("4", "4.2")]
    # et une rubrique qui était un chapitre à elle seule (le 2) prend celle du chapitre que l'entreprise a ajouté
    atouts = _p("partie_c.methodologie", "Nos méthodes", "chap_1", "Nos atouts", METHODE)
    assert _lus([atouts], NUMEROS) == [("1", "1.1")]


def test_les_numeros_gardent_l_ecriture_de_l_acheteur():
    romains = {HUMAINS: "I", "att_00000000a1": "I.A", "att_00000000a2": "I.B", METHODE: "II", DELAIS: "III"}
    assert _lus(_parties(), romains) == [("I", "I.A"), ("I", "I.B"), ("II", ""), ("III", "III.1"), ("III", "III.2")]
    # rubriques d'un article du règlement (« 5.1 », « 5.2 ») : le mémoire a ses propres chapitres, de 1 à n
    article = {HUMAINS: "5.1", "att_00000000a1": "5.1.1", "att_00000000a2": "5.1.2", METHODE: "5.2", DELAIS: "5.3"}
    assert _lus(_parties(), article) == [("1", "1.1"), ("1", "1.2"), ("2", ""), ("3", "3.1"), ("3", "3.2")]


def test_sans_numero_chez_l_acheteur_ils_sont_comptes():
    assert _lus(_parties(), {}) == [("1", "1.1"), ("1", "1.2"), ("2", ""), ("3", "3.1"), ("3", "3.2")]


@pytest.mark.parametrize("cas", json.loads((Path(__file__).parent / "fixtures" / "numeros_du_plan.json").read_text(encoding="utf-8"))["cas"],
                         ids=lambda c: c["nom"])
def test_les_numeros_sont_ceux_que_montre_l_ecran_du_plan(cas):
    """Les mêmes exemples que frontend/tests/plan-chapitres.test.tsx : le plan qu'on valide a les numéros du mémoire."""
    gardees = [p for p in cas["parties"] if not p["retiree"]]
    lus = sm.numeroter(gardees, cas["numeros"])
    assert [p["numero"] for p in lus] == [p["numero"] for p in gardees]
    assert {p["chapitre"]["id"]: p["chapitre"]["numero"] for p in lus} == cas["chapitres"]


def test_numeroter_ne_touche_pas_au_plan_recu():
    parties = _parties()
    avant = copy.deepcopy(parties)
    sm.numeroter(parties, NUMEROS)
    assert parties == avant


def test_seule_la_premiere_partie_ouvre_le_chapitre_sans_numero():
    parties = [_p("partie_c.delai", "Délais", METHODE, "Méthodologie d'exécution"), _parties()[2]]
    assert _lus(parties, NUMEROS) == [("2", "2.1"), ("2", "2.2")]


# ── Le modèle ─────────────────────────────────────────────────────────────────

def test_le_plan_les_themes_et_le_generateur_ont_les_memes_sections_que_le_modele():
    from services.ai.memoire_appels import appels_du_memoire
    from services.memoire_criteres import _THEMES
    cles = {partie: [cle for cle, _ in sections] for partie, sections in sm.MODELE.items()}
    assert {a.segment: [s.split(".")[1] for s in a.sections] for a in appels_du_memoire(None)[1:]} == cles
    assert set(_THEMES) == {f"{partie}.{cle}" for partie, siennes in cles.items() for cle in siennes}
    assert [(p["cle"], p["titre"]) for p in pm.parties_de_base()] == [
        (f"{partie}.{cle}", titre) for partie, sections in sm.MODELE.items() for cle, titre in sections]
