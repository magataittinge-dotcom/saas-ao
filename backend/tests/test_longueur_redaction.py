"""Les mots que la limite de pages laisse à chaque partie du mémoire (services/longueur_redaction.py). Sans IA, sans base ; plans inventés.
Le compte des pages : test_pages_memoire.py ; la consigne donnée à l'IA : test_memoire_appels.py ; la tâche : test_memoire_plan_suivi.py."""
import time
from types import SimpleNamespace

import pytest

from services import longueur_redaction as lr
from services.docx_exporter import CARTE
from services.memoire_criteres import parts_non_dites
from services.pages_memoire import pages_des_chapitres, pages_du_memoire
from services.structure_memoire import MODELE, plan_range
from services.visuels.methode import etapes_depuis_texte

METHODE = {"id": "c1", "titre": "Méthodologie d'exécution", "numero": "1", "demande": None}
MOYENS = {"id": "c2", "titre": "Moyens humains et matériels", "numero": "2", "demande": None}
PLANNING = {"id": "c3", "titre": "Planning", "numero": "3", "demande": None}


def _partie(section, chapitre=None, numero="", *criteres):
    partie, cle = section.split(".")
    rangee = {"partie": partie, "sous_cle": cle, "titre": cle.capitalize(), "criteres": [{"nom": nom, "poids": poids} for nom, poids in criteres]}
    return {**rangee, "chapitre": chapitre, "numero": numero} if chapitre else rangee


def _plan(methode=20, moyens=20, planning=20):
    """Trois chapitres de l'acheteur, six parties, les points de chaque chapitre."""
    return [
        _partie("partie_c.methodologie", METHODE, "", ("Méthodologie d'exécution", methode)), _partie("partie_b.securite", METHODE, "1.1"),
        _partie("partie_a.organigramme", MOYENS, "2.1", ("Moyens humains et matériels", moyens)), _partie("partie_c.effectifs", MOYENS, "2.2"),
        _partie("partie_c.ajout_1", MOYENS, "2.3"), _partie("partie_c.delai", PLANNING, "", ("Planning", planning)),
    ]


def _limite(pages, *sans):
    return {"pages": pages, "sans": list(sans), "avec": [], "precision": "", "conseil": False, "source": None}


def _longueur(pages, plan=None, *sans, compter=pages_du_memoire):
    return lr.longueur_a_tenir(_limite(pages, *sans), plan, compter)


def _ecrit(plan, longueur, part=1.0):
    """Le mémoire dont chaque partie aurait ``part`` fois le plus de mots qui lui est demandé."""
    return lr._contenu(plan, lambda section: lr._remplissage(longueur.mots[section][1] * part))


def _plus(longueur, section):
    return longueur.mots[section][1]


# ── Tenir dans la limite ──────────────────────────────────────────────────────

@pytest.mark.parametrize("plan, pages", [(None, 12), (None, 20), (None, 30), (_plan(), 6), (_plan(), 8), (_plan(), 12), (_plan(60, 10, 10), 12)])
def test_ecrit_au_plus_long_le_memoire_remplit_la_limite_sans_la_depasser(plan, pages):
    longueur = _longueur(pages, plan)
    assert pages_du_memoire(_ecrit(plan, longueur)).total == pages
    assert pages_du_memoire(_ecrit(plan, longueur, 1.2)).total > pages
    assert set(longueur.mots) == {"preambule"} | ({f"{p['partie']}.{p['sous_cle']}" for p in plan} if plan
                                                  else {f"{partie}.{cle}" for partie, sections in MODELE.items() for cle, _titre in sections})


def test_ce_que_l_acheteur_ne_compte_pas_laisse_de_la_place_au_texte():
    tout, sans_garde, sans_les_deux = (_longueur(8, _plan(), *sans) for sans in ((), ("garde",), ("garde", "sommaire")))
    assert tout.au_plus(tout.mots) + 300 < sans_garde.au_plus(tout.mots) < sans_les_deux.au_plus(tout.mots) - 300


def test_les_dessins_et_la_carte_prennent_leur_place():
    plan = [*_plan(), _partie("partie_a.implantation", MOYENS, "2.4")]
    sans = _longueur(8, plan)
    avec = _longueur(8, plan, compter=lambda contenu: pages_du_memoire(contenu, carte=True))
    assert avec.au_plus(avec.mots) + 100 < sans.au_plus(sans.mots)


@pytest.mark.parametrize("limite, plan", [(None, None), (None, _plan())])
def test_sans_limite_rien_n_est_compte(limite, plan):
    assert lr.longueur_a_tenir(limite, plan, lambda _contenu: pytest.fail("rien à compter")) is None


@pytest.mark.parametrize("plan, pages", [(None, 100), (_plan(), 30)])
def test_une_limite_que_l_ia_ne_risque_pas_de_depasser_ne_change_rien(plan, pages):
    assert _longueur(pages, plan) is None


def test_une_limite_large_n_allonge_pas_le_memoire():
    """Chaque partie garde à peu près la taille qu'elle a dans un mémoire ordinaire, quelle que soit la place qui reste."""
    large, plus_large = _longueur(40), _longueur(60)
    assert large == lr.Longueur(_limite(40), plus_large.mots)
    assert large.au_plus(large.mots) <= 1.2 * sum(lr._D_ORDINAIRE.values()) and _plus(large, "preambule") == 200
    assert pages_du_memoire(_ecrit(None, large)).total < 40


@pytest.mark.parametrize("plan", [None, _plan()])
def test_une_limite_intenable_laisse_a_chaque_partie_de_quoi_dire_quelque_chose(plan):
    """L'écran du plan prévient, et celui du mémoire dira de combien il dépasse."""
    longueur = _longueur(2, plan)
    assert set(n for section, (_moins, n) in longueur.mots.items() if section != "preambule") == {40} and longueur.mots["preambule"] == (20, 30)


def test_au_moins_et_au_plus_a_la_dizaine():
    longueur = _longueur(20, _plan())
    assert all(moins < plus <= 1.25 * moins + 10 and moins % 10 == plus % 10 == 0 for moins, plus in longueur.mots.values())
    assert longueur.mots["preambule"] == (180, 200)
    assert longueur.au_plus(["preambule", "partie_c.delai"]) == 200 + _plus(longueur, "partie_c.delai")


# ── Une limite par fichier de l'acheteur ─────────────────────────────────────

def _par_fichier(*pages):
    """Méthodologie et moyens dans le premier fichier, planning dans le second."""
    fichiers = [{**_limite(n), "nom": f"Annexe {k}", "chapitres": chapitres}
                for k, (n, chapitres) in enumerate(zip(pages, (["c1", "c2"], ["c3"])), 1)]
    return {**_limite(sum(n or 0 for n in pages)), "fichiers": fichiers}


def _compter_un_fichier(contenu, chapitres=None):
    ids = {p["chapitre"]["id"] for p in contenu["_plan"]["parties"]}
    assert chapitres and ids <= set(chapitres), "chaque fichier se compte avec ses seuls chapitres"
    return pages_du_memoire(contenu)


def test_chaque_fichier_se_remplit_jusqu_a_sa_limite():
    longueur = lr.longueur_a_tenir(_par_fichier(8, 4), _plan(), _compter_un_fichier)
    seuls = [lr.longueur_a_tenir(_limite(8), _plan()[:5], pages_du_memoire).mots, lr._mots_a_tenir(_limite(4), _plan()[5:], pages_du_memoire, ouvre=False)]
    assert longueur.mots == seuls[0] | seuls[1] and list(longueur.mots)[0] == "preambule" and longueur.limite["pages"] == 12


def test_un_fichier_sans_limite_garde_une_longueur_ordinaire():
    longueur = lr.longueur_a_tenir(_par_fichier(6, None), _plan(), _compter_un_fichier)
    assert _plus(longueur, "partie_c.delai") > 450 and _plus(longueur, "partie_c.effectifs") < 200
    assert lr.longueur_a_tenir(_par_fichier(None, 3), _plan(), _compter_un_fichier).mots.keys() == longueur.mots.keys()
    assert lr.longueur_a_tenir(_par_fichier(60, None), _plan(), _compter_un_fichier) is None


def test_un_chapitre_retire_du_plan_ne_laisse_pas_de_fichier_vide():
    longueur = lr.longueur_a_tenir(_par_fichier(4, 4), _plan()[5:], _compter_un_fichier)
    assert set(longueur.mots) == {"preambule", "partie_c.delai"}


def test_une_partie_refaite_ne_prend_que_la_place_de_son_fichier():
    plan, limite = _plan(), _par_fichier(8, 4)
    longueur = lr.longueur_a_tenir(limite, plan, _compter_un_fichier)
    vus = []

    def compter(contenu, chapitres=None):
        vus.append(chapitres)
        return pages_du_memoire({**contenu, "_plan": plan_range([p for p in plan if p["chapitre"]["id"] in chapitres])})

    refait = lr.pour_refaire(longueur, _ecrit(plan, longueur, 0.7), *CLE.split("."), compter)
    assert _plus(refait, CLE) == int(_plus(longueur, CLE) * 4 / 3) // 10 * 10 and set(map(tuple, vus)) == {("c1", "c2")}
    ouvert = lr.longueur_a_tenir(_par_fichier(8, None), plan, _compter_un_fichier)
    assert lr.pour_refaire(ouvert, _ecrit(plan, ouvert), "partie_c", "delai", None) is ouvert


# ── Une limite pour certains chapitres ───────────────────────────────────────

def _des_chapitres(**pages):
    fichiers = [{**_limite(n), "nom": i, "chapitres": [i]} for i, n in pages.items()]
    return {**_limite(sum(pages.values())), "fichiers": fichiers, "chapitres": [{"id": i, "nom": i, "pages": n} for i, n in pages.items()]}


def _compter_un_chapitre(contenu, chapitres=None):
    assert len({p["chapitre"]["id"] for p in contenu["_plan"]["parties"]}) == 3, "un chapitre se compte entre ceux qui l'entourent"
    return pages_des_chapitres(contenu, chapitres)


def test_un_chapitre_limite_se_remplit_et_les_autres_gardent_leur_place():
    plan = _plan()
    longueur = lr.longueur_a_tenir(_des_chapitres(c1=3, c3=1), plan, _compter_un_chapitre)
    memoire = _ecrit(plan, longueur)
    assert [pages_des_chapitres(memoire, [i]).total for i in ("c1", "c3")] == [3, 1]
    assert [pages_des_chapitres(_ecrit(plan, longueur, 1.2), [i]).total for i in ("c1", "c3")] == [4, 2]
    libre = lr.longueur_a_tenir(_des_chapitres(c1=1), plan, _compter_un_chapitre)
    assert min(_plus(longueur, "partie_c.effectifs"), _plus(libre, "partie_c.effectifs")) >= 240 and _plus(longueur, "preambule") > 30
    assert set(longueur.mots) == {"preambule", *(f"{p['partie']}.{p['sous_cle']}" for p in plan)}


def test_le_preambule_tient_sur_les_pages_du_premier_chapitre_quand_il_est_limite():
    longueur = lr.longueur_a_tenir(_des_chapitres(c1=2, c2=2, c3=1), _plan(), _compter_un_chapitre)
    assert _plus(longueur, "preambule") <= 40
    ailleurs = lr.longueur_a_tenir(_des_chapitres(c2=2), _plan(), _compter_un_chapitre)
    assert _plus(ailleurs, "preambule") > 100


def test_des_chapitres_au_large_ou_absents_du_plan_ne_changent_rien():
    assert lr.longueur_a_tenir(_des_chapitres(c1=60), _plan(), _compter_un_chapitre) is None
    assert lr.longueur_a_tenir(_des_chapitres(c9=2), _plan(), _compter_un_chapitre) is None


def test_la_limite_de_tout_le_memoire_tient_avec_celles_des_chapitres():
    plan = _plan()
    chapitres, deux = _des_chapitres(c1=3), {**_des_chapitres(c1=3), "en_tout": _limite(7)}
    compter = lambda contenu, chapitres=None: pages_du_memoire(contenu) if chapitres is None else pages_des_chapitres(contenu, chapitres)     # noqa: E731
    seuls, ensemble = (lr.longueur_a_tenir(limite, plan, compter) for limite in (chapitres, deux))
    assert pages_du_memoire(_ecrit(plan, seuls)).total > 7 >= pages_du_memoire(_ecrit(plan, ensemble)).total
    assert pages_des_chapitres(_ecrit(plan, ensemble), ["c1"]).total <= 3 and ensemble.limite is deux
    # large pour les chapitres, serrée pour le tout : elle compte seule
    assert lr.longueur_a_tenir({**_des_chapitres(c1=60), "en_tout": _limite(7)}, plan, compter).mots == lr.longueur_a_tenir(_limite(7), plan, compter).mots
    refaite = lr.pour_refaire(ensemble, _ecrit(plan, ensemble), "partie_b", "securite", compter)
    assert _plus(refaite, "partie_b.securite") <= 1.34 * _plus(ensemble, "partie_b.securite")


def test_une_partie_refaite_tient_dans_son_chapitre():
    plan, limite = _plan(), _des_chapitres(c1=3)
    longueur = lr.longueur_a_tenir(limite, plan, _compter_un_chapitre)
    refait = lr.pour_refaire(longueur, _ecrit(plan, longueur), "partie_b", "securite", _compter_un_chapitre)
    assert abs(_plus(refait, "partie_b.securite") - _plus(longueur, "partie_b.securite")) <= 40
    assert lr.pour_refaire(longueur, _ecrit(plan, longueur), "partie_c", "delai", None) is longueur       # ce chapitre n'a pas de limite


def test_dans_un_cadre_les_dessins_n_ont_que_la_place_que_ses_lignes_laissent():
    assert set(PLACES) - set(lr.dessins_de_trop(_limite(6), PLACES, 9.5)) == set(PLACES)
    assert set(PLACES) - set(lr.dessins_de_trop(_limite(6), PLACES, 0.2)) == {"organigramme", "gantt"}


def test_au_plus_court_chaque_partie_ecrite_a_encore_de_quoi_dire():
    court = lr.au_plus_court({"preambule": "Notre engagement.", "partie_a": {"roles_missions": "Un long texte.", "vehicules": ""}, "partie_c": None, "_plan": 1})
    assert court["preambule"] == "" and court["_plan"] == 1 and list(court["partie_a"]) == ["roles_missions"]
    assert 36 <= len(court["partie_a"]["roles_missions"].split()) <= 70 and court["partie_b"] == court["partie_c"] == {}


# ── Partager entre les parties ────────────────────────────────────────────────

def test_les_points_du_reglement_donnent_de_la_place():
    egaux, methode, moyens = (_longueur(12, plan) for plan in (_plan(), _plan(60, 10, 10), _plan(10, 60, 10)))
    du_chapitre = ["partie_a.organigramme", "partie_c.effectifs", "partie_c.ajout_1"]
    assert _plus(moyens, "partie_c.methodologie") < _plus(egaux, "partie_c.methodologie") < _plus(methode, "partie_c.methodologie")
    assert methode.au_plus(du_chapitre) < egaux.au_plus(du_chapitre) < moyens.au_plus(du_chapitre)
    # les points d'un chapitre profitent à toutes ses parties, pas seulement à celle qui porte le critère
    assert all(_plus(methode, cle) < _plus(egaux, cle) < _plus(moyens, cle) for cle in du_chapitre)


def test_sans_ponderation_chaque_critere_compte_autant():
    assert _longueur(12, _plan(None, None, None)).mots == _longueur(12, _plan(25, 25, 25)).mots
    # un seul poids manque : les autres ne s'y comparent pas
    assert _longueur(12, _plan(60, None, 10)).mots == _longueur(12, _plan()).mots


def test_un_critere_dont_les_sous_criteres_n_ont_pas_de_poids_ne_prend_que_le_sien():
    """« Méthodologie 30, matériaux 10, environnement 5 % : chantier propre, déchets » : à égalité faute de poids aux deux derniers,
    l'environnement prenait un quart du mémoire."""
    sous = [("Méthodologie d'intervention", 30), ("Qualité des matériaux", 10)]
    environnement = {"nom": "Démarche environnementale", "poids": 5,
                     "sous_criteres": [{"nom": "Chantier propre", "poids": None}, {"nom": "Gestion des déchets", "poids": None}]}
    criteres = [{"nom": "Prix", "poids": 55, "sous_criteres": []},
                {"nom": "Valeur technique", "poids": 40, "sous_criteres": [{"nom": n, "poids": p} for n, p in sous]}, environnement]
    parts = parts_non_dites(criteres)
    assert parts == {("Démarche environnementale", "Chantier propre"): 2.5, ("Démarche environnementale", "Gestion des déchets"): 2.5}
    plan = [_partie("partie_c.methodologie", None, "", sous[0]), _partie("partie_a.fournisseurs", None, "", sous[1]),
            _partie("partie_c.mesures_environnementales", None, "", *((nom, None) for _critere, nom in parts))]
    sans = _plus(_longueur(4, plan), "partie_c.mesures_environnementales")
    for c in plan[2]["criteres"]:
        c["part"] = parts["Démarche environnementale", c["nom"]]
    assert 2 * _plus(_longueur(4, plan), "partie_c.mesures_environnementales") <= sans
    # le chapitre qui porte le nom du critère a tous ses points, même si un autre parle aussi de déchets
    demarche = {"id": "c9", "titre": "Démarche environnementale", "numero": "3", "demande": None}
    plan = [_partie("partie_c.methodologie", {**METHODE, "titre": "Méthodologie et déchets"}, "", sous[0], ("Gestion des déchets", None)),
            _partie("partie_c.mesures_environnementales", demarche, "", *((nom, None) for _critere, nom in parts))]
    for c in (c for p in plan for c in p["criteres"] if c["poids"] is None):
        c.update(critere="Démarche environnementale", part=2.5)
    assert lr._points(plan, {"partie_c.methodologie": 1800, "partie_c.mesures_environnementales": 350}) == {
        "partie_c.methodologie": 30, "partie_c.mesures_environnementales": 5}
    # le règlement ne dit rien du critère non plus, ou les autres prennent déjà tout son poids : rien à partager
    assert parts_non_dites([{**environnement, "poids": None}]) == parts_non_dites(None) == {}
    assert parts_non_dites([{**environnement, "sous_criteres": [{"nom": "Déchets", "poids": 5}, {"nom": "Bruit", "poids": None}]}]) == {}


def _d_ordinaire(plan):
    tailles = lr._Tailles(plan)
    return tailles.pour(tailles.en_tout)


def test_pertinence_n_est_pas_un_sujet():
    """« Pertinence de la méthodologie (20) » et « Pertinence du délai (10) » : sans la règle, chaque chapitre prenait des points de l'autre, et le
    délai, aux trois parties, l'emportait."""
    methode, delais = {"id": "c1", "titre": "Pertinence de la méthodologie"}, {"id": "c2", "titre": "Pertinence du délai d'exécution"}
    plan = [_partie("partie_c.methodologie", methode, "", ("Pertinence de la méthodologie", 20)),
            _partie("partie_c.delai", delais, "2.1", ("Pertinence du délai d'exécution", 10)), _partie("partie_b.respect_planning", delais, "2.2")]
    points = lr._points(plan, {lr.cle_entiere(p): 100 for p in plan})
    assert points == {"partie_c.methodologie": 20, "partie_c.delai": 5, "partie_b.respect_planning": 5}


@pytest.mark.parametrize("tiennent", [410, 3_000])
def test_la_recherche_ne_perd_pas_deux_cents_mots(tiennent):
    assert 0 <= tiennent - lr._le_plus(0, 10_500, lambda mots: mots <= tiennent) <= max(10, tiennent / 50)


def test_quelques_phrases_ne_prennent_pas_la_place_d_un_tableau():
    """Six parties de 60 mots : comptées comme des listes et des tableaux, elles laissaient une demi-page blanche sur deux."""
    assert [len(lr._remplissage(mots).split()) for mots in (40, 100, 200)] == [36, 151, 287]


def test_en_deux_pages_les_points_decident_presque_seuls():
    """Un planning noté 20 sur 40 n'y a pas la moitié des mots de la méthodologie parce qu'il en prend quatre fois moins dans vingt pages."""
    plan = _plan(15, 5, 20)
    large, court = _longueur(16, plan), _longueur(4, plan)
    assert _plus(large, "partie_c.methodologie") > 2 * _plus(large, "partie_c.delai")
    assert _plus(court, "partie_c.delai") >= 1.5 * _plus(court, "partie_c.methodologie") and _plus(court, "partie_c.effectifs") == 40


@pytest.mark.parametrize("plan", [_plan(15, 5, 20), _plan(1, 1, 98), _plan(None, None, None)])
def test_plus_de_place_ne_retire_de_mots_a_aucune_partie(plan):
    tailles = lr._Tailles(plan)
    suivis = [lr._partager(total, tailles) for total in range(0, 3 * tailles.en_tout, 50)]
    assert all(plus[cle] >= moins[cle] - 10 for moins, plus in zip(suivis, suivis[1:]) for cle in moins)


def test_une_partie_tres_bien_notee_ne_se_delaie_pas():
    tailles = _d_ordinaire(_plan(1, 1, 98))
    assert tailles["partie_c.delai"] == 1.5 * lr._D_ORDINAIRE["partie_c.delai"]
    assert all(lr._D_ORDINAIRE.get(cle, 500) / 2 <= taille for cle, taille in tailles.items())


def test_sans_critere_les_tailles_d_un_memoire_ordinaire():
    plan = [_partie("partie_b.dechets"), _partie("partie_c.ajout_3")]
    assert _d_ordinaire(plan) == {"partie_b.dechets": 300, "partie_c.ajout_3": 500}
    assert lr._Tailles(plan).pour(80) == pytest.approx({"partie_b.dechets": 300, "partie_c.ajout_3": 500})


def test_au_plan_habituel_les_points_vont_aux_parties_qui_servent_le_critere():
    """Y compris quand la méthodologie, qui touche à tout, sert le même : elle n'y prend pas plus qu'une partie ordinaire."""
    dechets = ("Gestion des déchets", 30)
    tailles = _d_ordinaire([_partie("partie_b.dechets", None, "", dechets), _partie("partie_c.methodologie", None, "", dechets),
                            _partie("partie_a.historique")])
    assert tailles["partie_b.dechets"] == 1.5 * 300 and tailles["partie_c.methodologie"] < 1800 and tailles["partie_a.historique"] == 60


def test_un_critere_que_sert_un_autre_chapitre_que_celui_de_son_nom():
    """Ses points vont au chapitre qui en porte le nom ; à défaut, à celui dont une partie le sert."""
    plan = _plan()
    plan[4]["criteres"] = [{"nom": "Planning", "poids": 40}]
    points = lr._points(plan, {f"{p['partie']}.{p['sous_cle']}": 100 for p in plan})
    assert points["partie_c.delai"] == 60 and points["partie_c.ajout_1"] == pytest.approx(20 / 3)
    plan[4]["criteres"] = [{"nom": "Gestion des déchets", "poids": 40}]
    points = lr._points(plan, {f"{p['partie']}.{p['sous_cle']}": 100 for p in plan})
    assert points["partie_c.delai"] == 20 and points["partie_c.ajout_1"] == pytest.approx(20)
    # un plan tiré des critères : le chapitre qui répond à celui-là, pas un autre où son nom revient
    plan[4]["criteres"] = [{"id": "c2", "nom": "Planning des équipes", "poids": 40}]
    points = lr._points(plan, {f"{p['partie']}.{p['sous_cle']}": 100 for p in plan})
    assert points["partie_c.delai"] == 20 and points["partie_c.ajout_1"] == pytest.approx(20)


def test_les_questions_d_un_cadre_que_le_meme_critere_note_ont_la_meme_place():
    """Cinq chapitres sur huit disent « déchets » : les trois autres recevaient le tiers des mots."""
    titres = ("Quantités de déchets", "Mélange des déchets", "Filières de recyclage")
    note = ("Performance environnementale – gestion des déchets", 20)
    plan = _plan() + [_partie(f"partie_b.ajout_{n}", {"id": f"d{n}", "titre": titre}, "", note) for n, titre in enumerate(titres, 2)]
    plan[1]["criteres"] = [{"nom": note[0], "poids": note[1]}]                   # la sécurité le sert aussi, dans un chapitre qui parle d'autre chose
    ordinaire = {f"{p['partie']}.{p['sous_cle']}": 100 for p in plan}
    points = lr._points(plan, ordinaire)
    assert [points[f"partie_b.ajout_{n}"] for n in (2, 3, 4)] == pytest.approx([20 / 3] * 3) and points["partie_b.securite"] == 10
    plan[-1]["criteres"] = []                                                    # celui qui ne le sert pas n'en reçoit rien
    assert "partie_b.ajout_4" not in lr._points(plan, ordinaire)
    plan[-1]["criteres"] = [{"nom": "Planning", "poids": 20}]                    # un seul chapitre en porte le nom : il garde tout
    points = lr._points(plan, ordinaire)
    assert points["partie_c.delai"] == 20 and "partie_b.ajout_4" not in points


# ── Les dessins ───────────────────────────────────────────────────────────────

PLACES = {"organigramme": 0.3, "schéma de méthodologie": 0.5, "gantt": 0.2, "moyens humains": 0.45, "moyens matériels": 0.5,
          CARTE: 0.4}


@pytest.mark.parametrize("pages, sans, gardes", [
    (12, (), {*PLACES}),                                                                        # 2,35 pages de dessins pour 10 de corps
    (8, (), {*PLACES} - {CARTE, "moyens matériels"}),
    (7, ("garde",), {*PLACES} - {CARTE, "moyens matériels"}),                                   # le même corps de six pages
    (7, (), {"organigramme", "gantt", "moyens humains"}),
    (6, (), {*PLACES} - {CARTE, "moyens matériels"}),                                           # sans page de garde ni sommaire : six pages de corps
    (6, ("garde", "sommaire"), {*PLACES} - {CARTE, "moyens matériels"}),
    (2, (), {"organigramme", "gantt"}),                                                         # l'acheteur les attend : jamais retirés
])
def test_un_memoire_tres_court_laisse_de_cote_les_dessins_les_moins_utiles(pages, sans, gardes):
    assert set(PLACES) - set(lr.dessins_de_trop(_limite(pages, *sans), PLACES)) == gardes


def test_les_dessins_laisses_de_cote_se_nomment():
    assert lr.dessins_de_trop(_limite(8), PLACES) == {CARTE: "la carte", "moyens matériels": "le dessin des matériels"}
    # celui que le mémoire n'a pas ne se dit pas retiré
    assert lr.dessins_de_trop(_limite(4), {"organigramme": 0.3, "moyens humains": 0.9}) == {"moyens humains": "le dessin des effectifs"}
    # en quelques pages, la liste des matériels redit le texte, même quand elle tient
    assert set(lr.dessins_de_trop(_limite(6), {"moyens matériels": 0.1})) == {"moyens matériels"} and not lr.dessins_de_trop(_limite(7), {"moyens matériels": 0.1})
    assert lr.dessins_de_trop(None, PLACES) == lr.dessins_de_trop(_limite(8), {}) == {}


def test_le_planning_remis_dans_son_propre_fichier_laisse_sa_place_au_texte():
    dit = {"gantt": "le planning, remis dans son propre fichier"}
    assert lr.dessins_de_trop(_limite(3), {"gantt": 0.2}, planning_a_part=True) == dit and not lr.dessins_de_trop(_limite(3), {"gantt": 0.2})
    # au large, il reste aussi dans le mémoire ; à l'étroit, il part après les autres
    assert not lr.dessins_de_trop(_limite(12), PLACES, planning_a_part=True)
    assert list(lr.dessins_de_trop(_limite(8), {**PLACES, "gantt": 1}, planning_a_part=True)) == [
        CARTE, "moyens matériels", "schéma de méthodologie", "moyens humains"]
    assert list(lr.dessins_de_trop(_limite(8), {CARTE: 0.4, "gantt": 2}, planning_a_part=True)) == [CARTE, "gantt"]


def test_l_esquisse_porte_les_dessins_du_memoire_a_ecrire():
    contenu = lr.esquisse(_plan())
    assert contenu["_plan"] == plan_range(_plan()) and contenu["partie_c"]["methodologie"].count("### ") == 6
    assert all(contenu[p["partie"]][p["sous_cle"]] for p in _plan())
    # les étapes de sa méthodologie se dessinent : sans elles, la place du schéma ne serait pas gardée, et le mémoire déborderait
    assert len(etapes_depuis_texte(contenu["partie_c"]["methodologie"])) == 6
    assert "_plan" not in lr.esquisse(None) and set(lr.esquisse(None)["partie_b"]) == set(dict(MODELE["partie_b"]))


# ── Refaire une partie ────────────────────────────────────────────────────────

CLE = "partie_c.ajout_1"


def _refaire(memoire, longueur):
    return lr.pour_refaire(longueur, memoire, *CLE.split("."), pages_du_memoire)


def test_une_partie_refaite_prend_la_place_que_les_autres_lui_laissent():
    """À un tiers près de la sienne : ni une page de plus parce que les autres sont courtes, ni trois lignes parce qu'elles débordent."""
    plan = _plan()
    longueur = _longueur(12, plan)
    sienne = _plus(longueur, CLE)
    refaits = [_refaire(_ecrit(plan, longueur, part), longueur) for part in (0.7, 1.0, 1.02, 1.3)]
    mots = [_plus(refait, CLE) for refait in refaits]
    assert mots == sorted(mots, reverse=True) and mots[0] == int(sienne * 4 / 3) // 10 * 10 and mots[-1] == int(sienne * 2 / 3) // 10 * 10
    assert all({**refait.mots, CLE: None} == {**longueur.mots, CLE: None} for refait in refaits)


def test_la_partie_refaite_ne_fait_pas_deborder_le_memoire():
    plan = _plan()
    longueur = _longueur(12, plan)
    memoire = _ecrit(plan, longueur, 0.95)
    refait = _refaire(memoire, longueur)
    memoire["partie_c"]["ajout_1"] = lr._remplissage(_plus(refait, CLE))
    assert pages_du_memoire(memoire).total == 12 and _plus(refait, CLE) > _plus(longueur, CLE)


def test_une_partie_vide_ou_une_page_jamais_ecrite_se_refait_aussi():
    plan = _plan()
    longueur = _longueur(12, plan)
    for memoire in ({"_plan": plan_range(plan)}, {"_plan": plan_range(plan), "partie_c": None}):
        assert _plus(_refaire(memoire, longueur), CLE) == int(_plus(longueur, CLE) * 4 / 3) // 10 * 10


# ── La vitesse ────────────────────────────────────────────────────────────────

def test_soixante_parties_se_calculent_vite():
    plan = [_partie(f"partie_c.ajout_{n}", MOYENS, f"2.{n}", (f"Critère {n}", n)) for n in range(1, 61)]
    debut = time.perf_counter()
    longueur = _longueur(60, plan)
    assert _refaire(_ecrit(plan, longueur), longueur) and time.perf_counter() - debut < 5


def test_la_longueur_ne_garde_que_la_limite_et_les_mots():
    """Passée au fil qui rédige, base fermée : rien d'autre ne s'y accroche."""
    longueur = lr.longueur_a_tenir(_limite(12), _plan(), lambda contenu: SimpleNamespace(comptees=pages_du_memoire(contenu).comptees))
    assert vars(longueur).keys() == {"limite", "mots", "notes"} and longueur.notes == ()


@pytest.mark.parametrize("place", [333, 640, 1_990, 7_777])
def test_la_place_se_trouve_a_deux_centiemes_pres(place):
    trouvee = lr._le_plus(0, 2.5 * place, lambda mots: mots <= place)
    assert 0 <= place - trouvee <= max(10, 0.022 * place)
