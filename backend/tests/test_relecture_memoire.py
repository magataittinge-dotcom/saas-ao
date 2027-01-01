"""« Relire mon mémoire » (phase F) : contrôle déterministe, sans IA. Chaînes inventées (jamais de texte de DCE)."""

import pytest

from models.checklist_item import ChecklistItem
from models.memoire import MemoireTechnique
from models.memoire_config import MemoireConfig
from models.organization import Organization
from models.project import Project, ProjectDocument
from services.relecture_memoire import (
    A_CITER, A_COMPLETER, A_COUVRIR, A_RESSERRER, A_VERIFIER, HORS_LISTE, MESSAGE_RAS,
    mots_significatifs, relire_memoire, sections_du_memoire,
)

CRITERES = [
    {"nom": "Valeur technique", "poids": 60, "sous_criteres": [
        {"nom": "Moyens humains et matériels affectés au chantier", "poids": 30},
        {"nom": "Méthodologie d'exécution", "poids": 20},
        {"nom": "Gestion des déchets", "poids": 10},
    ]},
    {"nom": "Prix", "poids": 40},      # sans sous-critère : rien à contrôler
]


def memoire(**sections):
    contenu = {"preambule": "Présentation de l'offre.", "partie_a": {}, "partie_b": {}, "partie_c": {}}
    for cle, texte in sections.items():
        partie = "partie_a" if cle in ("implantation", "organigramme", "references", "historique") else (
            "partie_b" if cle in ("respect_planning", "dechets", "securite") else "partie_c")
        contenu[partie][cle] = texte
    return contenu


def types(r):
    return [(l["type"], l["libelle"]) for l in r.lignes]


# ── normalisation ─────────────────────────────────────────────────────────────

def test_mots_significatifs_accents_casse_pluriels_mots_vides():
    assert mots_significatifs("Les Moyens HUMAINS, et matériels !") == ["moyen", "humain", "materiel"]
    assert mots_significatifs("Gestion des déchets") == mots_significatifs("gestion du déchet")


# ── 1. sous-critères ──────────────────────────────────────────────────────────

def test_sous_criteres_nommes_aucune_ligne():
    c = memoire(
        implantation="Nos moyens humains et matériels affectés au chantier sont décrits ici.",
        methodologie="La méthodologie d'exécution suit trois phases.",
        dechets="Notre gestion des déchets repose sur le tri.",
    )
    assert relire_memoire(c, criteres=CRITERES).lignes == []


def test_sous_critere_a_couvrir_avec_section_et_source():
    c = memoire(methodologie="La méthodologie d'exécution suit trois phases.",
                dechets="Les bennes sont changées chaque semaine.")
    source = {"type": "champ", "document": "RC.pdf", "page": 7, "excerpt": "Critères"}
    criteres = [*CRITERES, {"nom": "Environnement", "sous_criteres": [{"nom": "Bennes, compostage, réemploi, tri à la source"}]}]
    r = relire_memoire(c, criteres=criteres, source_criteres=source)
    assert types(r) == [("sous_critere", A_COUVRIR)] * 2          # « Gestion des déchets » : c'est le titre de la section
    humains = r.lignes[0]
    assert humains["texte"] == "Moyens humains et matériels affectés au chantier"
    assert humains["detail"] == "Valeur technique"
    assert humains["source"] == source and humains["ancre"]
    assert r.lignes[1]["texte"].startswith("Bennes")
    assert r.lignes[1]["ancre"] == "sec-dechets"          # la section la plus proche
    assert r.lignes[1]["section"].startswith("Partie B")


def test_sous_critere_des_mots_disperses_sont_a_verifier():
    criteres = [{"nom": "X", "sous_criteres": [{"nom": "Moyens humains et matériels"}]}]
    r = relire_memoire(memoire(dechets="Moyens humains.\n### Bennes\nMoyens matériels."), criteres=criteres)
    assert types(r) == [("sous_critere", A_VERIFIER)] and r.lignes[0]["ancre"] == "sec-dechets"
    assert relire_memoire(memoire(dechets="Moyens humains.\nMoyens matériels."), criteres=criteres).lignes == []


@pytest.mark.parametrize("nom", [
    "Adéquation et qualité des moyens humains et matériels", "Pertinence de la méthodologie d'exécution", "La cohérence, la clarté du planning",
    "Qualité"])
def test_le_mot_qui_dit_comment_on_juge_n_est_pas_un_sujet(nom):
    """« Adéquation » n'est écrit nulle part dans un mémoire : il pesait plus que « moyens humains »."""
    c = memoire(implantation="Nos moyens humains et matériels sont dédiés au chantier.", methodologie="La méthodologie suit trois phases.",
                dechets="Le planning tient en dix semaines.\nLe planning est suivi.\nNotre démarche qualité est écrite.\nLa qualité se contrôle.")
    assert relire_memoire(c, criteres=[{"nom": "Valeur technique", "sous_criteres": [{"nom": nom}]}]).lignes == []
    sans = memoire(dechets="Les bennes sont changées chaque semaine.", methodologie=None)
    assert types(relire_memoire(sans, criteres=[{"nom": "V", "sous_criteres": [{"nom": nom}]}])) == [("sous_critere", A_COUVRIR)]


def test_les_points_d_un_sous_critere_se_cherchent_un_par_un():
    """Aucun passage ne dit à la fois la reconnaissance, les contraintes, la méthode et le planning : il restait « À vérifier », traité ou non."""
    nom = "Organisation du programme de travaux (reconnaissance du chantier, identification des contraintes, méthodologie, planning prévisionnel…)"
    criteres = [{"nom": "Valeur technique", "sous_criteres": [{"nom": nom}]}]
    contenu = {"partie_b": {"demarrage": "### Reconnaissance du chantier\n\nLe conducteur de travaux parcourt la zone avec le maître d'œuvre.\n\n"
                                         "### Identification des contraintes\n\nLes réseaux existants croisent la voie.\n\n"
                                         "### Méthodologie\n\nLes collecteurs se posent d'aval en amont."},
               "partie_c": {"delai": "### Planning prévisionnel\n\nLes travaux durent cinq mois."}}
    assert relire_memoire(contenu, criteres=criteres).lignes == []
    sans = {**contenu, "partie_c": {}}
    (ligne,) = relire_memoire(sans, criteres=criteres).lignes
    assert (ligne["libelle"], ligne["texte"], ligne["detail"]) == (A_COUVRIR, "Planning prévisionnel", "Organisation du programme de travaux")


def test_criteres_sans_sous_criteres_ou_vides():
    assert relire_memoire(memoire(), criteres=None).lignes == []
    assert relire_memoire(memoire(), criteres=[{"nom": "Prix"}]).lignes == []
    assert relire_memoire(memoire(), criteres=[{"nom": "A", "sous_criteres": [{"nom": "et de la"}]}]).lignes == []


# ── 2. pièces de l'offre technique ────────────────────────────────────────────

def test_pieces_techniques_citees_ou_a_citer():
    pieces = [
        {"type": "planning", "source": {"type": "exigence", "id": "e1"}},
        {"type": "organigramme_doc", "source": None},
        {"type": "kbis", "source": None},           # administrative : jamais à citer
    ]
    r = relire_memoire(memoire(organigramme="L'organigramme de l'entreprise est le suivant."), pieces=pieces)
    assert types(r) == [("piece", A_CITER)]
    assert r.lignes[0]["texte"] == "Planning prévisionnel"
    assert r.lignes[0]["ancre"] == "sec-respect_planning"
    assert r.lignes[0]["source"] == {"type": "exigence", "id": "e1"}


# ── 3. À compléter ────────────────────────────────────────────────────────────

def test_a_completer_compte_comme_l_export():
    from services.docx_exporter import compter_passages_a_completer

    c = memoire(historique="Fondée en [À COMPLÉTER : année de création]. Gérant : [À COMPLÉTER : nom].",
                securite="RAS [A COMPLETER]")
    c["preambule"] = "Texte sans trou."
    r = relire_memoire(c)
    assert [(l["texte"], l["ancre"], l["nombre"]) for l in r.lignes] == [
        ("Année de création", "sec-historique", 1), ("Nom", "sec-historique", 1), ("1 passage", "sec-securite", 1)]
    assert all(l["libelle"] == A_COMPLETER for l in r.lignes)
    assert sum(l["nombre"] for l in r.lignes) == compter_passages_a_completer(c)


def test_a_completer_raison_sociale_de_la_page_de_garde():
    r = relire_memoire(memoire(), raison_sociale_vide=True)
    assert types(r) == [("a_completer", A_COMPLETER)]
    assert r.lignes[0]["nombre"] == 1 and r.lignes[0]["lien"].startswith("/company")


# ── 4. DTU ────────────────────────────────────────────────────────────────────

def test_dtu_hors_liste():
    c = memoire(methodologie="Mise en œuvre selon le NF DTU 52.2 et le NF DTU 20.1.")
    r = relire_memoire(c, dtu_autorises={"20.1"})
    assert types(r) == [("dtu", HORS_LISTE)]
    assert r.lignes[0]["texte"] == "DTU 52.2"
    assert relire_memoire(c, dtu_autorises={"20.1", "52.2"}).lignes == []


# ── 5. longueur ───────────────────────────────────────────────────────────────

def test_un_memoire_trop_long_pour_le_dossier():
    r = relire_memoire(memoire(), depassement="12 pages pour 6 au plus", source_limite={"type": "exigence", "id": "e9"})
    assert types(r) == [("longueur", A_RESSERRER)] and r.lignes[0]["texte"] == "12 pages pour 6 au plus"
    assert r.lignes[0]["source"] == {"type": "exigence", "id": "e9"}
    assert relire_memoire(memoire(), source_limite={"type": "exigence", "id": "e9"}).lignes == []


# ── Tout va bien / vocabulaire ────────────────────────────────────────────────

def test_tout_va_bien_une_phrase_sobre_et_jamais_de_mot_negatif():
    d = relire_memoire(memoire()).en_dict()
    assert d["nombre"] == 0 and d["message"] == MESSAGE_RAS
    texte = (MESSAGE_RAS + A_COUVRIR + A_CITER + A_COMPLETER + HORS_LISTE + A_RESSERRER).lower()
    for mot in ("manquant", "incomplet", "absent", "!"):
        assert mot not in texte
    assert sections_du_memoire({"preambule": " ", "partie_a": {"historique": ""}}) == []


# ── Route : ownership, cross-org, aucun appel au modèle ───────────────────────

def _projet(db, org_id, pid, criteres=None, memoire_json=None):
    db.add(Project(id=pid, organization_id=org_id, name="Projet inventé", criteres_jugement=criteres))
    if memoire_json is not None:
        db.add(MemoireTechnique(project_id=pid, content_json=memoire_json))
    db.commit()


def test_route_relecture_sans_aucun_appel_au_modele(client, db_session, test_org, monkeypatch):
    import anthropic

    def interdit(*a, **k):
        raise AssertionError("la relecture ne doit jamais appeler le modèle")
    # tout client Anthropic qu'on tenterait de construire fait échouer le test
    monkeypatch.setattr(anthropic, "Anthropic", interdit)
    monkeypatch.setattr(anthropic, "AsyncAnthropic", interdit)

    _projet(db_session, test_org.id, "p-rel", CRITERES, memoire(
        methodologie="Voir le NF DTU 52.2. [À COMPLÉTER : nom du chef de chantier]"))
    db_session.add(ChecklistItem(project_id="p-rel", document_type_required="planning", document_group="synorix",
                                 source_document="RC.pdf", source_page=4, source_in_rc="Planning détaillé"))
    db_session.commit()
    r = client.get("/api/projects/p-rel/memoire/relecture")
    assert r.status_code == 200, r.text
    d = r.json()
    par_type = {}
    for l in d["lignes"]:
        par_type[l["type"]] = par_type.get(l["type"], 0) + 1
    assert par_type == {"sous_critere": 2, "piece": 1, "a_completer": 1, "dtu": 1}
    piece = next(l for l in d["lignes"] if l["type"] == "piece")
    assert piece["source"] == {"type": "champ", "document": "RC.pdf", "page": 4, "excerpt": "Planning détaillé"}
    # la raison sociale de l'organisation de test est renseignée : seul le passage du texte est compté
    assert sum(l["nombre"] for l in d["lignes"] if l["type"] == "a_completer") == 1
    assert d["message"] is None


def test_route_relecture_rend_les_engagements_que_rien_ne_donne(client, db_session, test_org):
    """Le dossier, « Mon entreprise » et « Rédiger » donnent chacun une promesse ; la quatrième ne se lit que chez une autre entreprise."""
    db_session.add(Organization(id="org-autre-eng", name="Autre"))
    db_session.commit()
    db_session.add(MemoireConfig(organization_id="org-autre-eng", gestion_securite="La clôture est contrôlée tous les matins."))
    db_session.commit()
    _projet(db_session, test_org.id, "p-eng", None, memoire(
        securite="La voie est balayée chaque soir.\n\nLa clôture est contrôlée chaque matin.\n\n"
                 "Passage sous 48 heures pendant le parfait achèvement.\n\nLes accès des élèves sont fermés chaque jour.\n\n"
                 "Nous tenons un délai de 18 semaines, après la période de préparation."))
    redige = db_session.query(MemoireTechnique).filter_by(project_id="p-eng").one()
    redige.variables = {"particularites": "Accès des élèves fermés tous les jours", "delai": "18 semaines"}
    db_session.add(ProjectDocument(project_id="p-eng", type="cctp", file_name="CCTP.pdf", file_url="cctp.pdf",
                                   extracted_text="La voie publique est balayée tous les soirs."))
    db_session.add(MemoireConfig(organization_id=test_org.id, sav_garantie="Passage sous 48 h pendant le parfait achèvement."))
    db_session.commit()
    engagements = client.get("/api/projects/p-eng/memoire/relecture").json()["engagements"]
    assert [(e["texte"], e["ancre"]) for e in engagements] == [("La clôture est contrôlée chaque matin.", "sec-securite")]


def test_route_relecture_404_sans_memoire(client, db_session, test_org):
    _projet(db_session, test_org.id, "p-sans")
    assert client.get("/api/projects/p-sans/memoire/relecture").status_code == 404


def test_route_relecture_cross_org(client, db_session, test_org):
    db_session.add(Organization(id="org-autre-rel", name="Autre"))
    db_session.commit()
    _projet(db_session, "org-autre-rel", "p-autre-rel", None, memoire())
    assert client.get("/api/projects/p-autre-rel/memoire/relecture").status_code == 404


def test_les_ancres_du_serveur_sont_les_cles_de_l_ecran_du_memoire():
    """Chaque `sec-<clé>` rendue par le service existe dans lib/memoireSections.ts (la liste de l'écran)."""
    import re
    from pathlib import Path
    from services.relecture_memoire import noms_des_sections

    ts = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "memoireSections.ts").read_text(encoding="utf-8")
    cles_ecran = set(re.findall(r"cle: '([a-z_]+)'", ts))
    cles_serveur = {a.removeprefix("sec-") for a in noms_des_sections({}) if a.startswith("sec-")}
    assert cles_serveur == cles_ecran


def test_route_relecture_source_des_criteres_d_un_lot_jamais_range(client, db_session, test_org):
    """RESTES-3 — depuis D-05, les champs critiques d'un lot jamais rangé sont calculés à la lecture : la relecture
    passe par la même lecture que l'écran et garde la source des critères (RC). Texte inventé."""
    from models.project import ProjectDocument
    _projet(db_session, test_org.id, "p-rel-nr", CRITERES, memoire(
        methodologie="La méthodologie d'exécution suit trois phases.", dechets="Les déchets sont triés."))
    db_session.add(ProjectDocument(project_id="p-rel-nr", type="rc", file_url="x", file_name="RC-invente.pdf",
                                   extracted_text="Article 6 : jugement des offres selon les critères ci-dessous."))
    db_session.commit()
    assert db_session.get(Project, "p-rel-nr").critical_fields is None
    d = client.get("/api/projects/p-rel-nr/memoire/relecture").json()
    sous = [l for l in d["lignes"] if l["type"] == "sous_critere"]
    assert sous and all(l["source"] and l["source"]["document"] == "RC-invente.pdf" for l in sous), sous
    db_session.expire_all()
    assert db_session.get(Project, "p-rel-nr").critical_fields is None
