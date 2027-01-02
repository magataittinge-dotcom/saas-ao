"""Une note que le règlement demande à côté du mémoire et que le mémoire contient : son propre fichier, avec les parties qui en parlent.

Sur un vrai règlement (décembre 2026), « Une note environnementale » et « Les moyens humains et matériels » étaient deux pièces de l'offre,
après le mémoire technique. La liste les réclamait à l'entreprise, alors que quatre chapitres du mémoire disaient l'une et un chapitre l'autre."""
import io
from types import SimpleNamespace

import pytest
from docx import Document as Word

from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.memoire import MemoireTechnique
from models.project import Project
from services.checklist_typology import classer, plan_checklist
from services.marque_ia import VALEUR
from services.memoire_criteres import id_du_critere
from services.notes_remises import cles_de, du_memoire, remplace
from tests.test_pieces_ajoutees import _ajouter, _au_coffre, _deposer
from tests.test_pieces_par_lot import AO, _liste, _refaire, _trames, _zip, ao  # noqa: F401
from tests.test_planning_remis import _a_l_ecran, _controle, pdf  # noqa: F401


def _plan(*chapitres):
    """Un mémoire rangé dans ces chapitres : (titre, [(clé, titre)…]) ; une seule partie sans titre vient droit sous le sien."""
    parties = []
    for n, (titre, siennes) in enumerate(chapitres, 1):
        for rang, (cle, nom) in enumerate(siennes, 1):
            partie, _, sous_cle = cle.partition(".")
            parties.append({"partie": partie, "sous_cle": sous_cle, "titre": nom or titre, "numero": f"{n}.{rang}" if nom else "",
                            "chapitre": {"id": f"chap_{n}", "titre": titre, "numero": str(n)}})
    contenu = {"preambule": "Préambule.", "_plan": {"parties": parties}}
    for p in parties:
        contenu.setdefault(p["partie"], {})[p["sous_cle"]] = f"Texte de {p['sous_cle']}."
    return contenu


MUSEE = _plan(
    ("Méthodologie des travaux", [("partie_c.methodologie", "Méthodologie détaillée"), ("partie_b.demarrage", "Démarrage du chantier")]),
    ("Moyens humains et matériels affectés au chantier", [("partie_a.organigramme", "Organigramme"), ("partie_c.effectifs", "Effectifs"),
                                                          ("partie_c.materiels", "Matériels")]),
    ("Gestion, tri et valorisation des déchets", [("partie_b.dechets", None)]),
    ("Réduction des nuisances sonores", [("partie_b.environnement", None)]),
    ("Choix de matériaux respectueux de l'environnement", [("partie_a.fournisseurs", "Fournisseurs"), ("partie_c.mesures_environnementales", "Mesures")]),
    ("Organisation d'un chantier propre et limitation des transports", [("partie_c.ajout_1", None)]))


def test_un_memoire_environnemental_dit_aussi_la_vie_des_materiaux():
    """La composition des matériaux et la durée de vie des équipements y sont demandées ; la seule provenance reste au mémoire technique."""
    contenu = _plan(
        ("Moyens", [("partie_c.materiels", "Matériels"), ("partie_a.fournisseurs", "Composition et provenance des matériaux")]),
        ("Qualité", [("partie_c.ajout_1", "Durabilité des équipements"), ("partie_c.ajout_2", "Compréhension du projet"), ("partie_b.dechets", "Déchets")]))
    assert _ranges(contenu, "Mémoire environnemental") == [
        ("1", "Composition et provenance des matériaux", []), ("2", "Durabilité des équipements", []), ("3", "Déchets", [])]
    assert _ranges(contenu, "Note sur la gestion des déchets") == [("1", "Déchets", [])]
    contenu["_plan"]["parties"][1]["titre"] = "Provenance des matériaux"
    assert ("1", "Provenance des matériaux", []) not in _ranges(contenu, "Mémoire environnemental")


def _ranges(contenu, nom, criteres=None):
    """[(numéro, titre du chapitre, [(numéro, titre de la partie)…])…] de la note."""
    note, sortie = du_memoire(contenu, nom, criteres), {}
    for p in note["_plan"]["parties"] if note else ():
        c = p["chapitre"]
        sortie.setdefault((c["numero"], c["titre"]), []).append((p["numero"], p["titre"]))
    return [(*chapitre, [p for p in parties if p[0]]) for chapitre, parties in sortie.items()]


# ─── Ce qui est une note du mémoire ───────────────────────────────────────────

@pytest.mark.parametrize("nom", ["Note environnementale", "Mémoire environnemental", "Notice hygiène et sécurité", "Une note sur la gestion des déchets", "Démarche qualité",
                                 "Moyens humains et matériels affectés au chantier", "Les moyens matériels", "Organigramme du chantier",
                                 "Note d’organisation du chantier", "Organisation du chantier", "Méthodologie d’exécution",
                                 "SOSED", "Le SOGED", "Schéma d’organisation et de gestion des déchets",
                                 "Schéma Organisationnel de Gestion et d'Elimination des Déchets (SOGED)", "SOPAQ", "Le SOPRE", "SOGRED"])
def test_ce_que_le_memoire_contient(nom):
    assert cles_de(nom)


@pytest.mark.parametrize("nom", [
    None, "", "Mémoire technique", "Mémoire justificatif", "Note de calcul", "Notices techniques et notes de calcul spécifiques aux matériels équivalents proposés", "Note technique sur les matériels",
    "Notice d’entretien", "Notice de sécurité incendie", "Notice sur les matériaux biosourcés", "Note sur le délai", "Note de sujétions chiffrées",
    "Fiches techniques des matériaux", "Références de travaux", "Plan de prévention et de sécurité", "Extrait Kbis", "Certificat environnemental",
    "Attestation sur les moyens humains", "Liste du matériel", "Schéma d’organisation de la qualité", "Schéma électrique"])
def test_ce_qui_reste_a_joindre(nom):
    assert not cles_de(nom)


def _exigence(nom="note environnementale", **plus):
    return SimpleNamespace(**{"exigence_text": "Remettre la pièce", "category": "offre", "source_excerpt": "Une note", "lot": "_commun",
                              "piece": {"type": "autre", "nom": nom, "quand": plus.pop("quand", "depot"), "si": plus.pop("si", None)}} | plus)


def test_la_liste_la_range_avec_ce_que_synorix_ecrit():
    lue = classer(_exigence())
    assert (lue.group, lue.canonical_type, lue.label) == ("synorix", "extrait_memoire", "Note environnementale")
    assert classer(_exigence(si="au_choix")).group == "synorix"
    for autrement in ({"category": "candidature"}, {"quand": "attribution"}, {"si": "groupement"}, {"si": "autre"}, {"nom": "note de calcul"}):
        assert classer(_exigence(**autrement)).canonical_type == "autre"
    # deux notes restent deux lignes ; la même, demandée deux fois, une seule
    plan = plan_checklist([_exigence(), _exigence("moyens humains"), _exigence("Note environnementale")])
    assert [ligne.label for ligne in plan.lines] == ["Note environnementale", "Moyens humains"]


@pytest.mark.parametrize("nom, dit", [("SOSED", "Schéma d’organisation et de suivi de l’élimination des déchets (SOSED)"), ("le SOSED", "Schéma d’organisation et de suivi de l’élimination des déchets (SOSED)"),
                                      ("S.O.G.E.D.", "Schéma d’organisation et de gestion des déchets (SOGED)"), ("SOGED du lot 2", "SOGED du lot 2")])
def test_un_sigle_seul_dit_ce_qu_il_abrege(nom, dit):
    """Un vrai règlement (janvier 2027) ne demandait que « SOSED », entre le mémoire et les fiches techniques."""
    lue = classer(_exigence(nom))
    assert (lue.canonical_type, lue.label) == ("extrait_memoire", dit)
    assert cles_de(lue.label) == {"partie_b.dechets"}


@pytest.mark.parametrize("nom, dit, parties", [
    ("Schéma Organisationnel du Plan d'Assurance Qualité (SOPAQ)", "Schéma Organisationnel du Plan d'Assurance Qualité (SOPAQ)", {"partie_b.qualite_ouvrages"}),
    ("SOPAQ", "Schéma organisationnel du plan d’assurance qualité (SOPAQ)", {"partie_b.qualite_ouvrages"}),
    ("SOPRE", "Schéma organisationnel du plan de respect de l’environnement (SOPRE)", {"partie_c.mesures_environnementales", "partie_b.environnement", "partie_b.dechets"})])
def test_le_schema_du_plan_qualite_et_celui_de_l_environnement_sortent_du_memoire(nom, dit, parties):
    """Un département les demande avec l'offre, à côté du mémoire, sans en donner de modèle."""
    lue = classer(_exigence(nom))
    assert (lue.group, lue.canonical_type, lue.label) == ("synorix", "extrait_memoire", dit)
    assert cles_de(lue.label) == parties


def test_la_piece_ajoutee_qui_la_remplace():
    assert remplace("Note_environnement_2027", "Note environnementale") and remplace("Moyens humains", "Moyens humains et matériels")
    assert not remplace("Note de calcul", "Note environnementale") and not remplace(None, "Note environnementale")


# ─── Ce qu'elle reprend du mémoire ────────────────────────────────────────────

def test_les_chapitres_qui_en_parlent_renumerotes():
    assert _ranges(MUSEE, "Note environnementale") == [
        ("1", "Gestion, tri et valorisation des déchets", []), ("2", "Réduction des nuisances sonores", []),
        ("3", "Choix de matériaux respectueux de l'environnement", [("3.1", "Fournisseurs"), ("3.2", "Mesures")]),
        ("4", "Organisation d'un chantier propre et limitation des transports", [])]
    assert du_memoire(MUSEE, "Note environnementale")["partie_b"] == {"dechets": "Texte de dechets.", "environnement": "Texte de environnement."}
    assert _ranges(MUSEE, "Note sur la gestion des déchets") == [("1", "Gestion, tri et valorisation des déchets", [])]


def test_le_plan_des_dechets_ne_reprend_que_ce_qui_en_parle():
    """« Organisation » n'y est pas celle du chantier. Quand l'acheteur réunit les déchets et le reste de l'environnement dans un seul
    chapitre de son cadre, c'est ce chapitre qui les dit."""
    schema = "Schéma d’organisation et de suivi de l’élimination des déchets (SOSED)"
    assert _ranges(MUSEE, schema) == [("1", "Gestion, tri et valorisation des déchets", [])]
    reunis = _plan(("Démarrage du chantier", [("partie_b.demarrage", None)]),
                   ("Gestion des déchets, réduction des gaz à effet de serre et des pollutions", [("partie_c.ajout_1", None)]))
    assert _ranges(reunis, schema) == [("1", "Gestion des déchets, réduction des gaz à effet de serre et des pollutions", [])]
    # dans un cadre découpé comme la grille, sa rubrique à elle, et non « Provenance des matériaux recyclables » du même chapitre
    cadre = _plan(("Valeur environnementale", [("partie_c.ajout_1", "Provenance des matériaux recyclables"),
                                               ("partie_c.mesures_environnementales", "Note sur la gestion des déchets et la réduction des émissions")]))
    assert _ranges(cadre, schema) == [("1", "Note sur la gestion des déchets et la réduction des émissions", [])]
    assert du_memoire(_plan(("Démarrage du chantier", [("partie_b.demarrage", None)])), schema) is None


def _notes_par(critere, *sous):
    """Le mémoire d'un règlement qui détaille ce critère : un chapitre par sous-critère, qui porte son identifiant, et leur critère."""
    contenu = _plan(*((nom, [(cle, None)]) for nom, cle in sous))
    for p, (nom, _cle) in zip(contenu["_plan"]["parties"], sous):
        p["criteres"] = [id_du_critere(critere, nom)]
    return contenu, [{"nom": "Prix", "poids": 60, "sous_criteres": []}, {"nom": critere, "poids": 40, "sous_criteres": [{"nom": n, "poids": None} for n, _ in sous]}]


DE_L_ENVIRONNEMENT = (("Déchets et traçabilité", "partie_b.dechets"), ("Nuisances", "partie_b.environnement"),
                      ("Sobriété du chantier", "partie_c.ajout_1"), ("Contrôles de qualité", "partie_b.qualite_ouvrages"))


def test_ce_que_le_reglement_note_avec_elle_meme_quand_le_titre_ne_le_dit_pas():
    """« Performance environnementale : déchets, nuisances, sobriété » : la sobriété en est, la qualité des ouvrages reste au mémoire."""
    contenu, criteres = _notes_par("Performance environnementale des travaux", *DE_L_ENVIRONNEMENT)
    assert _ranges(contenu, "Mémoire environnemental", criteres) == [
        ("1", "Déchets et traçabilité", []), ("2", "Nuisances", []), ("3", "Sobriété du chantier", [])]
    contenu["_plan"]["parties"][2]["chapitre"]["titre"] = contenu["_plan"]["parties"][2]["titre"] = "Nos gestes au quotidien"      # renommé par le client
    assert ("3", "Nos gestes au quotidien", []) in _ranges(contenu, "Mémoire environnemental", criteres)
    contenu["_plan"]["parties"][2]["criteres"].append("att_autre")                          # écrite aussi pour un autre critère
    assert len(_ranges(contenu, "Mémoire environnemental", criteres)) == 2


@pytest.mark.parametrize("critere", ["Valeur technique et environnementale", "Performance sociale et environnementale", "Organisation du chantier"])
def test_un_critere_qui_note_autre_chose_n_y_ajoute_rien(critere):
    contenu, criteres = _notes_par(critere, *DE_L_ENVIRONNEMENT)
    assert [c[1] for c in _ranges(contenu, "Mémoire environnemental", criteres)] == ["Déchets et traçabilité", "Nuisances"]


@pytest.mark.parametrize("titre", ["Consommations et transports", "Limitation des consommations et des transports", "Maîtrise des consommations"])
def test_les_consommations_et_les_transports_en_sont_aussi(titre):
    contenu = _plan((titre, [("partie_c.ajout_1", None)]), ("Transport et levage des charpentes", [("partie_c.ajout_2", None)]))
    assert _ranges(contenu, "Note environnementale") == [("1", titre, [])]
    assert not _ranges(contenu, "Moyens humains")


def test_un_seul_chapitre_ses_parties_font_les_chapitres():
    assert _ranges(MUSEE, "Moyens humains et matériels affectés au chantier") == [("1", "Organigramme", []), ("2", "Effectifs", []), ("3", "Matériels", [])]


def test_d_un_chapitre_qui_parle_d_autre_chose_que_ses_parties():
    contenu = _plan(("Organisation, sécurité et environnement", [("partie_b.demarrage", "Démarrage"), ("partie_b.securite", "Sécurité"),
                                                                 ("partie_b.dechets", "Déchets"), ("partie_c.ajout_1", "Protection de l'environnement"),
                                                                 ("partie_c.ajout_2", "Accès au site")]))
    assert _ranges(contenu, "Note environnementale") == [("1", "Déchets", []), ("2", "Protection de l'environnement", [])]


def test_au_plan_habituel_aussi():
    contenu = {"partie_a": {"organigramme": "Texte."}, "partie_b": {"dechets": "Bennes.", "securite": "Casques."}, "partie_c": {"mesures_environnementales": "Bruit."}}
    assert _ranges(contenu, "Note environnementale") == [("1", "Traitement des déchets", []), ("2", "Mesures environnementales", [])]


@pytest.mark.parametrize("contenu", [None, {}, {"partie_b": {"dechets": ""}}, {"partie_b": {"dechets": "[SECTION À RÉGÉNÉRER : le service a échoué]"}},
                                     {"partie_b": {"securite": "Casques."}}])
def test_un_memoire_qui_n_en_dit_rien(contenu):
    assert du_memoire(contenu, "Note environnementale") is None


def test_un_renvoi_dit_le_titre_et_ou_il_mene():
    contenu = _plan(*[(c["titre"], [(f"{p['partie']}.{p['sous_cle']}", p["titre"] if p["numero"] else None)])
                      for p in MUSEE["_plan"]["parties"] for c in [p["chapitre"]] if p["sous_cle"] in ("methodologie", "dechets", "environnement")])
    contenu["partie_b"]["dechets"] = "Les bennes sont posées au démarrage (voir 1.1), loin des riverains (chapitre 3)."
    assert du_memoire(contenu, "Note environnementale")["partie_b"]["dechets"] == (
        "Les bennes sont posées au démarrage (voir « Méthodologie détaillée » du mémoire technique), loin des riverains "
        "(chapitre « Réduction des nuisances sonores »).")


# ─── Le dossier à remettre ────────────────────────────────────────────────────

def _demander(db, org, *noms, contenu=MUSEE, variables=None, **piece):
    for i, nom in enumerate(noms):
        db.add(ComplianceItem(id=f"note{i}", project_id=AO, exigence_text=f"Remettre : {nom}", category="offre", priority="obligatoire", status="non_couvert",
                              lot="_commun", source_document="RC.pdf", source_page=10, source_excerpt=f"5.0a {nom}",
                              piece={"type": "autre", "nom": nom, "quand": "depot", **piece}))
    if contenu:
        db.add(MemoireTechnique(id="m1", project_id=AO, lot="lot1", content_json=contenu, variables=variables or {}))
    db.commit()
    _refaire(db, org)


def _ecrits(pdf):  # noqa: F811
    return {w.core_properties.category: w for w in (Word(io.BytesIO(octets)) for octets in pdf)}


def test_chaque_note_part_dans_son_fichier(client, ao, test_org, pdf):  # noqa: F811
    _demander(ao, test_org, "note environnementale", "les moyens humains et matériels")
    lignes = [l for l in _liste(client) if l["document_type_required"] == "extrait_memoire"]
    assert {(l["details"], l["document_group"]) for l in lignes} == {("Note environnementale", "synorix"), ("Les moyens humains et matériels", "synorix")}
    noms, avertis = _zip(client)
    assert noms == _a_l_ecran(client) and _controle(client) == [] and not any("mémoire n’en parle" in a for a in avertis)
    assert sum("Note_environnementale.pdf" in n or "Les_moyens_humains_et_materiels.pdf" in n for n in noms if n.startswith("02_Offre/")) == 2
    note = _ecrits(pdf)["Note environnementale"]
    textes = [p.text for p in note.paragraphs if p.text]
    assert textes[0].startswith("Note environnementale") and "Mémoire technique" not in textes[0]
    assert "1. Gestion, tri et valorisation des déchets" in textes and "Texte de dechets." in textes and "Texte de methodologie." not in textes
    assert any(VALEUR.encode() in p.blob for p in note.part.package.iter_parts() if "custom" in str(p.partname))       # la marque IA


def test_ce_que_le_reglement_note_avec_elle_part_dans_son_fichier(client, ao, test_org, pdf):  # noqa: F811
    contenu, criteres = _notes_par("Performance environnementale", ("Sobriété du chantier", "partie_c.ajout_1"), ("Sécurité du chantier", "partie_b.securite"))
    ao.get(Project, AO).criteres_jugement = criteres
    _demander(ao, test_org, "mémoire environnemental", contenu=contenu)             # rien d'autre n'en parle : sans les critères, la liste le réclamerait
    assert any("Memoire_environnemental" in n for n in _zip(client)[0])
    textes = [p.text for p in _ecrits(pdf)["Mémoire environnemental"].paragraphs]
    assert "1. Sobriété du chantier" in textes and "Texte de ajout_1." in textes and "Texte de securite." not in textes


def test_les_dessins_de_ses_parties_seulement(client, ao, test_org, pdf):  # noqa: F811
    contenu = _plan(("Méthodologie", [("partie_c.methodologie", None)]), ("Planning", [("partie_c.delai", None)]), ("Déchets", [("partie_b.dechets", None)]))
    phases = [{"nom": "Dépose", "debut_semaine": 1, "duree_semaines": 2}, {"nom": "Pose", "debut_semaine": 3, "duree_semaines": 4}]
    _demander(ao, test_org, "note environnementale", contenu=contenu, variables={"gantt_phases": phases})
    _zip(client)
    ecrits = _ecrits(pdf)
    assert len(ecrits["Mémoire technique"].inline_shapes) == 1 and len(ecrits["Note environnementale"].inline_shapes) == 0


def test_la_note_du_client_prend_sa_place(client, ao, test_org, pdf):  # noqa: F811
    _demander(ao, test_org, "note environnementale")
    ligne = _ajouter(client, "Notre note environnement")
    assert any("Note_environnementale" in n for n in _zip(client)[0])            # la ligne attend encore son fichier
    _deposer(client, ligne, "note_verte.pdf")
    noms, avertis = _zip(client)
    assert not any("Note_environnementale" in n for n in noms) and noms == _a_l_ecran(client) and not any("Note env" in a for a in avertis)


def test_celle_qu_il_avait_jointe_reste_la_sienne(client, ao, test_org, pdf, tmp_path):  # noqa: F811
    """Rangée d'abord avec la candidature, la ligne attendait un fichier du coffre-fort ; une nouvelle lecture la met dans l'offre."""
    _au_coffre(ao, test_org, tmp_path)
    _demander(ao, test_org, "note environnementale", "les moyens humains")
    for ligne in ao.query(ChecklistItem).filter_by(document_type_required="extrait_memoire", details="Note environnementale"):
        ligne.document_type_required, ligne.document_group, ligne.status, ligne.linked_document_id = "autre", "fournir", "present", "d-q"
    ao.commit()
    _refaire(ao, test_org)
    lignes = {l["details"]: (l["document_type_required"], l["linked_document_id"], l["status"]) for l in _liste(client)}
    assert lignes["Note environnementale"] == ("autre", "d-q", "present") and lignes["Les moyens humains"][0] == "extrait_memoire"
    genres = {p["genre"]: p["nom"] for p in client.get(f"/api/projects/{AO}/export/detail").json()["pieces_zip"]}
    assert "environnementale" in genres["coffre"] and "environnementale" not in genres["note"]


def test_un_memoire_qui_n_en_parle_pas_le_dit(client, ao, test_org, pdf):  # noqa: F811
    _demander(ao, test_org, "note environnementale", contenu={"partie_c": {"methodologie": "Nous posons."}})
    noms, avertis = _zip(client)
    assert not any("Note_env" in n for n in noms)
    assert "Note environnementale : votre mémoire n’en parle pas, ajoutez votre fichier à l’étape Pièces" in avertis
    [ligne] = _controle(client)
    assert ligne["fichier"] == "Note environnementale" and ligne["source"] == {"type": "exigence", "id": "note0", "document": "RC.pdf", "page": 10}


@pytest.mark.parametrize("cas", [{"contenu": None}, {"contenu": {"partie_c": {"methodologie": "Nous posons."}}, "si": "au_choix"}])
def test_rien_n_est_reclame_a_tort(client, ao, test_org, pdf, cas):  # noqa: F811
    _demander(ao, test_org, "note environnementale", **cas)
    noms, avertis = _zip(client)
    assert not any("Note_env" in n for n in noms) and not any("Note env" in a for a in avertis) and _controle(client) == []


def test_le_formulaire_de_l_acheteur_se_remplit(client, ao, test_org):  # noqa: F811
    """Il joint sa propre notice à compléter : c'est elle qu'il attend."""
    _trames(ao, ("Notice hygiène et sécurité à compléter.docx", "autre", ["all"]))
    _demander(ao, test_org, "notice hygiène et sécurité")
    [ligne] = [l for l in _liste(client) if l["details"] == "Notice hygiène et sécurité"]
    assert (ligne["document_group"], ligne["document_type_required"]) == ("completer", "autre") and ligne["template_project_doc_id"]
