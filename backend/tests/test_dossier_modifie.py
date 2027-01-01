"""L'acheteur modifie son dossier après l'analyse : règlement corrigé, cahier des charges complété, pièce retirée.

La partie commune à tous les lots (règlement, CCAP, acte d'engagement) n'était lue qu'une fois par appel d'offres. Un règlement
remplacé n'était donc jamais relu : la nouvelle analyse, décomptée, gardait l'ancienne date de remise, les anciens critères et les
anciennes pièces demandées, sans un mot. Et chaque nouvelle analyse d'un lot effaçait les exigences que le client avait confirmées."""
import importlib.util
import re
import threading
from datetime import date
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.orm import sessionmaker

from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.organization import Organization
from models.project import Project, ProjectDocument, empreinte_du_texte
from models.quota_consumption import QuotaConsumption
from routers import analysis
from services import remise
from services.exigences import exigences_pour_memoire, rapprocher
from services.pieces_lues import depuis_l_analyse, ecarts
from tests.test_purge_ao_audit_9 import moteur  # noqa: F401 — une vraie base, clés étrangères contrôlées

SERVEUR = Path(__file__).resolve().parents[1]
AO, DEJA = "ao-modifie", "jouée par une analyse précédente"
REGLEMENT = """RÈGLEMENT DE LA CONSULTATION
Article 5 : Compléter le formulaire DC1.
Article 6 : Remettre l'offre avant la date limite de remise des offres, le 12/03/2027 à 12h00.
Article 7 : Remettre un planning d'exécution.
Critères de jugement des offres : prix 60 %, valeur technique 40 %."""
REGLEMENT_CORRIGE = """RÈGLEMENT DE LA CONSULTATION (modifié)
Article 5 : Compléter le formulaire DC1.
Article 6 : Remettre l'offre avant la date limite de remise des offres, le 19/03/2027 à 12h00.
Article 8 : Joindre l'attestation de visite du site.
Critères de jugement des offres : prix 50 %, valeur technique 50 %."""
CAHIER = "CCTP du lot {}. Prescriptions techniques du présent lot.\nArticle 2 : Poser les ouvrages du lot {} selon les règles de l'art."


class _IA:
    """L'analyse, sans IA : elle relève une exigence par « Article N : … » du texte qu'on lui donne, et ses mots changent d'une
    lecture à l'autre. `attente` la retient en route, `pannes` fait échouer ces passes."""
    attente, pannes, passes = threading.Event(), set(), []

    def _run_pass_chunked(self, texte, _systeme, passe, *_a, **_k):
        _IA.passes.append(passe)
        _IA.attente.wait(20)
        if passe in _IA.pannes:
            raise RuntimeError("panne simulée")
        verbe = "Il faut : " if DEJA in _IA.passes else ""
        exigences = [{"exigence": verbe + phrase, "source_excerpt": f"{article} : {phrase}", "priority": "obligatoire",
                      "category": "technique" if "ouvrages" in phrase else "candidature"}
                     for article, phrase in re.findall(r"^(Article \d+) : (.+)$", texte, re.M)]
        remise, prix = re.search(r"le (\d\d/\d\d/\d{4})", texte), re.search(r"prix (\d+) %", texte)
        return {"requirements": exigences, "infos_marche": {"date_limite_reponse": remise[1]} if remise else {},
                "criteres_jugement": [{"nom": "Prix", "poids": int(prix[1])}] if prix else []}


@pytest.fixture
def ia(monkeypatch):
    _IA.attente.set(), _IA.pannes.clear(), _IA.passes.clear()
    monkeypatch.setattr(analysis, "DCEAnalyzer", _IA)
    return _IA


def _piece(nom, texte, type_, lots=("all",), **plus):
    return ProjectDocument(project_id=AO, type=type_, file_name=nom, file_url=f"/uploads/{nom}", related_lots=list(lots),
                           extracted_text=texte, **plus)


@pytest.fixture
def ao(client, db_session, test_org, ia):
    """Deux lots, chacun son cahier des charges."""
    test_org.plan = "pro"
    db_session.add(Project(id=AO, organization_id=test_org.id, name="Groupe scolaire", lots_detectes=[
        {"id": "lot1", "nom": "Lot 1 : Gros œuvre"}, {"id": "lot2", "nom": "Lot 2 : Façades"}]))
    db_session.flush()
    db_session.add_all([_piece("RC.pdf", REGLEMENT, "rc"), _piece("CCTP lot 1.pdf", CAHIER.format(1, 1), "cctp", "1"),
                        _piece("CCTP lot 2.pdf", CAHIER.format(2, 2), "cctp", "2"), _piece("Plans.pdf", "Plan de masse", "plan", ["info"])])
    db_session.commit()
    return db_session


def _joindre():
    for fil in threading.enumerate():
        if fil.name.startswith("synorix-analysis-"):
            fil.join(timeout=30)


def _analyser(client, *lots) -> list[str]:
    """Les passes jouées."""
    _IA.passes[:] = [DEJA] * len(_IA.passes)
    reponse = client.post(f"/api/projects/{AO}/analyze", json={"lots": list(lots)})
    assert reponse.status_code == 200, reponse.text
    _joindre()
    return [p for p in _IA.passes if p != DEJA]


def _remplacer(db, nom, texte):
    """« Remplacer l'ancienne » : une autre pièce, du même nom et du même type."""
    ancienne = db.query(ProjectDocument).filter_by(project_id=AO, file_name=nom).one()
    db.add(_piece(nom, texte, ancienne.type, ancienne.related_lots))
    db.delete(ancienne)
    db.commit()


def _lire(client) -> dict:
    return client.get(f"/api/projects/{AO}").json()


def _changements(client) -> dict[str, dict[str, str]]:
    lu = _lire(client)["depuis_l_analyse"]
    assert lu["en_lecture"] is False
    return {lot: {p["nom"]: p["quoi"] for p in pieces} for lot, pieces in lu["lots"].items()}


def _exigences(client, lot="lot1") -> dict[str, dict]:
    """Par article du dossier : la formulation change d'une lecture à l'autre."""
    return {e["source_excerpt"][:9]: e for e in client.get(f"/api/projects/{AO}/compliance?lot={lot}").json()}


def _tout_confirmer(client):
    for groupe in ("candidature", "offre_technique", "execution"):
        assert client.post(f"/api/projects/{AO}/compliance/confirmer-groupe", json={"groupe": groupe}).status_code == 200


def _unites(db) -> int:
    return db.query(QuotaConsumption).count()


# ─── La partie commune se relit quand l'une de ses pièces a changé ───────────

def test_un_reglement_remplace_est_relu(client, ao):
    assert _analyser(client, "lot1") == ["passe1-admin", "passe2-lot1"]
    _remplacer(ao, "RC.pdf", REGLEMENT_CORRIGE)
    assert _analyser(client, "lot1") == ["passe1-admin", "passe2-lot1"]
    assert set(_exigences(client)) == {"Article 5", "Article 6", "Article 8", "Article 2"}, "l'article 7 n'est plus demandé"
    projet = _lire(client)
    assert (projet["echeance"]["date"], projet["criteres_jugement"]) == ("2027-03-19", [{"nom": "Prix", "poids": 50}])


def test_une_remise_ecrite_sans_son_annee_prend_celle_de_son_jour(client, ao, monkeypatch):
    """« Vendredi 12 mars à 12h00 », vu dans un vrai règlement : l'IA, qui ne sait pas quand elle lit, devine l'année."""
    monkeypatch.setattr(remise, "aujourdhui", lambda: date(2026, 12, 24))
    lire = _IA._run_pass_chunked
    monkeypatch.setattr(_IA, "_run_pass_chunked", lambda *a, **k: lire(*a, **k) | {"infos_marche": {"date_limite_reponse": "2025-03-12"}})
    _remplacer(ao, "RC.pdf", REGLEMENT.replace("le 12/03/2027 à 12h00", "vendredi 12 mars à 12h00"))
    _analyser(client, "lot1")
    projet = _lire(client)
    assert projet["echeance"] == {"date": "2027-03-12", "heure": "12h00"}
    assert projet["infos_marche"]["date_limite_reponse"] == "2027-03-12"


@pytest.mark.parametrize("geste", ["rien", "un cahier des charges remplacé", "un plan ajouté", "le règlement renommé"])
def test_elle_ressert_tant_qu_elle_n_a_pas_change(client, ao, geste):
    _analyser(client, "lot1")
    if geste == "un cahier des charges remplacé":
        _remplacer(ao, "CCTP lot 1.pdf", CAHIER.format(1, "1 modifié"))
    elif geste == "un plan ajouté":
        ao.add(_piece("Façade nord.pdf", "Plan de la façade nord", "plan", ["info"]))
    elif geste == "le règlement renommé":
        ao.query(ProjectDocument).filter_by(type="rc").one().file_name = "Règlement.pdf"
    ao.commit()
    assert _analyser(client, "lot1") == ["passe2-lot1"]


def test_sans_piece_commune_l_analyse_n_en_garde_rien(client, ao):
    _analyser(client, "lot1")
    ao.query(ProjectDocument).filter_by(type="rc").delete()
    ao.commit()
    _analyser(client, "lot1")
    assert set(_exigences(client)) == {"Article 2"}
    assert (_lire(client)["criteres_jugement"], _lire(client)["echeance"]) == (None, None)


def test_un_contrat_ne_se_lit_que_pour_ses_lots(client, ao):
    """« Contrat Lot 2.doc » et « Contrat tous lots sauf 2.doc » valent CCAP : celui d'un lot que l'entreprise ne suit pas ne se lit pas ; suivi, il
    n'impose rien aux autres."""
    contrat = "Contrat valant CCAP.\nArticle {}2 : Prévenir la mairie avant {} semaines de travaux."
    ao.add_all([_piece("Contrat tous lots sauf 2.doc", contrat.format(1, 6), "ccap", "1"), _piece("Contrat Lot 2.doc", contrat.format(2, 8), "ccap", "2")])
    ao.commit()

    def dits(lot):
        return {e["source_document"] for e in client.get(f"/api/projects/{AO}/compliance?lot={lot}").json() if "Prévenir" in e["exigence_text"]}

    _analyser(client, "lot1")
    assert dits("lot1") == {"Contrat tous lots sauf 2.doc"}
    assert not ao.query(ComplianceItem).filter(ComplianceItem.source_document == "Contrat Lot 2.doc").count()
    assert _changements(client) == {}, "le contrat du lot 2 ne manque pas à l'analyse du lot 1"
    _analyser(client, "lot2")
    ao.expire_all()
    assert (dits("lot1"), dits("lot2")) == ({"Contrat tous lots sauf 2.doc"}, {"Contrat Lot 2.doc"}) and _changements(client) == {}


def test_une_exigence_commune_ne_se_source_pas_dans_le_contrat_d_un_autre_lot(client, ao):
    """Les deux contrats écrivent le même article : l'IA n'a reçu que celui du lot ouvert, c'est lui que « Voir dans le dossier » ouvre."""
    contrat = "Contrat valant CCAP.\nArticle 12 : Prévenir la mairie avant six semaines de travaux."
    ao.add_all([_piece("Contrat Lot 2.doc", contrat, "ccap", "2"), _piece("Contrat tous lots sauf 2.doc", contrat, "ccap", "1")])
    ao.commit()
    _analyser(client, "lot1")
    assert [e.source_document for e in ao.query(ComplianceItem).filter(ComplianceItem.exigence_text.contains("Prévenir"))] == ["Contrat tous lots sauf 2.doc"]


def test_le_devis_et_le_lancement_comptent_ce_qui_sera_relu(client, ao, monkeypatch):
    comptes, estimer = [], analysis.borne_analyse.estimer
    monkeypatch.setattr(analysis.borne_analyse, "estimer", lambda *a, **k: comptes.append(estimer(*a, **k)) or comptes[-1])

    def appels() -> list[int]:
        comptes.clear()
        client.post(f"/api/projects/{AO}/analyze/estimation", json={"lots": ["lot1"]})
        _analyser(client, "lot1")
        return [estimation.appels_reels for estimation in comptes]
    assert appels() == [2, 2]
    assert appels() == [1, 1]
    _remplacer(ao, "RC.pdf", REGLEMENT_CORRIGE)
    assert appels() == [2, 2]


def test_une_partie_commune_dont_rien_n_a_ete_releve_se_relit(client, ao):
    _remplacer(ao, "RC.pdf", "Règlement illisible par endroits.")
    for _ in range(2):
        assert client.post(f"/api/projects/{AO}/analyze/estimation", json={"lots": ["lot1"]}).json()["appels"] == 2
        assert _analyser(client, "lot1") == ["passe1-admin", "passe2-lot1"]


def test_les_exigences_restent_dans_l_ordre_du_dossier(client, ao):
    """Le mémoire les reçoit dans l'ordre de leur création : celles de la partie commune, relue plus tard, passaient après."""
    _analyser(client, "lot1")
    _remplacer(ao, "RC.pdf", REGLEMENT_CORRIGE)
    _analyser(client, "lot1")
    ao.expire_all()
    articles = [e.source_excerpt[:9] for e in exigences_pour_memoire(ao, ao.get(Project, AO))]
    assert articles == ["Article 5", "Article 6", "Article 8", "Article 2"]


# ─── Ce que le client a confirmé le reste ────────────────────────────────────

def test_une_exigence_confirmee_le_reste_apres_une_nouvelle_analyse(client, ao):
    _analyser(client, "lot1")
    _tout_confirmer(client)
    avant = _exigences(client)
    _remplacer(ao, "RC.pdf", REGLEMENT_CORRIGE)
    _analyser(client, "lot1")
    apres = _exigences(client)
    assert apres["Article 5"]["exigence_text"] == "Il faut : Compléter le formulaire DC1.", "l'IA l'a dite autrement"
    assert {article: e["status"] for article, e in apres.items()} == {
        "Article 5": "couvert", "Article 2": "couvert", "Article 6": "non_couvert", "Article 8": "non_couvert"}
    assert all(apres[a]["id"] == avant[a]["id"] for a in ("Article 5", "Article 2"))


def test_une_exigence_gardee_se_retrouve_dans_la_nouvelle_piece(client, ao):
    """Sa place dans le dossier désignait la pièce remplacée."""
    _analyser(client, "lot1")
    ao.query(ComplianceItem).update({"ancre": {"piece": "remplacée"}})
    ao.commit()
    _remplacer(ao, "RC.pdf", REGLEMENT_CORRIGE)
    _analyser(client, "lot1")
    ao.expire_all()
    assert not [e.exigence_text for e in ao.query(ComplianceItem) if e.ancre == {"piece": "remplacée"}]


def _ex(texte, extrait=None):
    return {"exigence": texte, "source_excerpt": extrait}


@pytest.mark.parametrize("relevee,rangee,meme", [
    (_ex("Fournir le DC1"), _ex("Fournir le DC1"), True),
    (_ex("Fournir le « DC1 »."), _ex("FOURNIR LE DC1"), True),
    (_ex("Joindre un planning", "5.2 Planning détaillé"), _ex("Remettre le planning", "5.2 Planning détaillé"), True),
    (_ex("Remettre l'offre avant le 19 mars"), _ex("Remettre l'offre avant le 12 mars"), False),
    (_ex("Respecter le délai", "Délai : 8 mois"), _ex("Respecter le délai", "Délai : 10 mois"), False),
    (_ex("Pénalité de 500 € par jour", "voir le CCAP"), _ex("Pénalité de 200 € par jour", "voir le CCAP"), False),
    (_ex("Joindre un planning", ""), _ex("Remettre le planning", None), False),
    (_ex(None), _ex(""), False),
    # une espace insécable n'est pas un nombre : la ligne confirmée était à reconfirmer
    (_ex("Délai de validité\u00a0: 120 jours"), _ex("Délai de validité : 120 jours"), True),
    (_ex("Tenir l'offre 120 jours", "Validité\u202f: 120 jours"), _ex("Tenir l'offre 120 jours", "Validité : 120 jours"), True),
    (_ex("Délai de validité\u00a0: 90 jours"), _ex("Délai de validité : 120 jours"), False),
    (_ex("Fournir une caution de 10\u202f000 €", "art. 4"), _ex("Prévoir une caution de 10000 €", "art. 4"), True),
    (_ex("Fournir une caution de 10 500 €", "art. 4"), _ex("Fournir une caution de 10 000 €", "art. 4"), False),
])
def test_deux_exigences_n_en_font_qu_une(relevee, rangee, meme):
    ligne = ComplianceItem(exigence_text=rangee["exigence"], source_excerpt=rangee["source_excerpt"])
    assert rapprocher([relevee], [ligne]) == [ligne if meme else None]


def test_un_passage_qui_porte_deux_exigences_n_en_designe_aucune():
    rangees = [ComplianceItem(exigence_text=t, source_excerpt="DC1 et DC2") for t in ("Fournir le formulaire DC1", "Fournir le formulaire DC2")]
    assert rapprocher([_ex("Remettre le DC2", "DC1 et DC2"), _ex("Remettre le DC1", "DC1 et DC2")], rangees) == [None, None]
    assert rapprocher([_ex("Fournir le formulaire DC2", "DC1 et DC2"), _ex("Remettre le DC1", "DC1 et DC2")], rangees) == [
        rangees[1], rangees[0]], "la seconde est la seule qui reste de ce passage"


def test_deux_exigences_au_meme_texte_restent_deux_lignes():
    rangees = [ComplianceItem(exigence_text="Fournir un planning") for _ in range(2)]
    assert rapprocher([_ex("Fournir un planning")] * 3, rangees) == [*rangees, None]


# ─── Les autres lots, les échecs ─────────────────────────────────────────────

def test_les_lots_deja_analyses_suivent_meme_si_le_lot_lance_echoue(client, ao):
    _analyser(client, "lot1", "lot2")
    client.post(f"/api/projects/{AO}/lots/select", json={"lot_id": "lot2"})
    _remplacer(ao, "RC.pdf", REGLEMENT_CORRIGE)
    _IA.pannes.add("passe2-lot1")
    _analyser(client, "lot1")
    ao.expire_all()
    remise = ao.get(Project, AO).critical_fields["lot2"]["date_limite_remise"]["value"]
    assert remise["date"] == "2027-03-19"
    demandees = {i.document_type_required for i in ao.query(ChecklistItem).filter(ChecklistItem.lot.is_(None))}
    assert "attestation_visite_template" in demandees, demandees


def test_un_lot_en_echec_reste_a_relire(client, ao):
    _analyser(client, "lot1", "lot2")
    for n in (1, 2):
        _remplacer(ao, f"CCTP lot {n}.pdf", CAHIER.format(n, "modifié"))
    _IA.pannes.add("passe2-lot2")
    _analyser(client, "lot1", "lot2")
    assert _changements(client) == {"lot2": {"CCTP lot 2.pdf": "version"}}


def test_un_echec_des_lots_ne_perd_ni_les_criteres_ni_la_date(client, ao):
    """La partie commune lue, chaque lot en panne : la relance réutilisait ses exigences, sans critères ni date de remise."""
    _IA.pannes.add("passe2-lot1")
    _analyser(client, "lot1")
    assert _unites(ao) == 0
    _IA.pannes.clear()
    assert _analyser(client, "lot1") == ["passe2-lot1"]
    projet = _lire(client)
    assert (projet["echeance"]["date"], projet["criteres_jugement"]) == ("2027-03-12", [{"nom": "Prix", "poids": 60}])


def test_une_relecture_en_panne_ne_change_rien(client, ao):
    _analyser(client, "lot1")
    _tout_confirmer(client)
    avant = _exigences(client), _lire(client)["echeance"]
    _remplacer(ao, "RC.pdf", REGLEMENT_CORRIGE)
    _IA.pannes.add("passe1-admin")
    _analyser(client, "lot1")
    assert (_exigences(client), _lire(client)["echeance"]) == avant
    assert _changements(client) == {"lot1": {"RC.pdf": "version"}}, "toujours à relire"
    assert _unites(ao) == 1


def test_ce_qui_s_ecrit_pendant_l_analyse_d_un_autre_lot_reste(client, ao):
    """Des questions à l'acheteur, prêtes pendant ce temps : la fin de l'analyse remettait les faits lus à son départ."""
    _analyser(client, "lot1")
    _IA.attente.clear()
    client.post(f"/api/projects/{AO}/analyze", json={"lots": ["lot2"]})
    projet = ao.get(Project, AO)
    projet.infos_marche = {**projet.infos_marche, "points_a_eclaircir": [{"question": "Quel accès au chantier ?"}]}
    ao.commit()
    _IA.attente.set(), _joindre()
    ao.expire_all()
    assert ao.get(Project, AO).infos_marche["points_a_eclaircir"]


def test_l_unite_est_rendue_quand_la_base_refuse_une_ecriture(client, ao, monkeypatch):
    def refuser(db, *_a, **_k):
        db.add(ComplianceItem(project_id=AO, exigence_text=None))
        db.commit()
    monkeypatch.setattr(analysis, "_persist_scope", refuser)
    _analyser(client, "lot1")
    assert (_lire(client)["processing_status"], _unites(ao)) == ("error", 0)


# ─── L'écran sait ce qui a changé ────────────────────────────────────────────

RC, CCTP1, CCTP2 = "RC.pdf", "CCTP lot 1.pdf", "CCTP lot 2.pdf"


@pytest.mark.parametrize("geste,attendu", [
    (lambda db: None, {}),
    (lambda db: _remplacer(db, RC, REGLEMENT_CORRIGE), {"lot1": {RC: "version"}, "lot2": {RC: "version"}}),
    (lambda db: _remplacer(db, CCTP2, CAHIER.format(2, 3)), {"lot2": {CCTP2: "version"}}),
    (lambda db: db.add(_piece("CCTP commun.pdf", "Prescriptions communes", "cctp")), {
        "lot1": {"CCTP commun.pdf": "ajout"}, "lot2": {"CCTP commun.pdf": "ajout"}}),
    (lambda db: db.query(ProjectDocument).filter_by(file_name=CCTP1).delete(), {"lot1": {CCTP1: "retrait"}}),
    (lambda db: db.query(ProjectDocument).filter_by(file_name=RC).update({"type": "ccap"}), {"lot1": {RC: "type"}, "lot2": {RC: "type"}}),
    (lambda db: db.query(ProjectDocument).filter_by(file_name=RC).update({"file_name": "Règlement.pdf"}), {}),
    (lambda db: db.add(_piece("AE lot 2.pdf", "Acte d'engagement du lot 2", "acte_engagement_template", "2")), {"lot2": {"AE lot 2.pdf": "ajout"}}),
    # Ce que l'analyse ne lit pas : un tableau de prix quand le CCTP décrit les ouvrages, un autre tableur, un plan, une pièce illisible,
    # un formulaire que l'entreprise a rempli.
    (lambda db: db.add(_piece("DPGF lot 1.xlsx", "Ouvrages", "dpgf_template", "1")), {}),
    (lambda db: db.add(_piece("DPGF lot 1.pdf", "Ouvrages", "dpgf_template", "1")), {}),
    (lambda db: db.add(_piece("Phasage.xlsx", "Semaine 1", "cctp")), {}),
    (lambda db: db.add(_piece("Coupe.pdf", "Coupe A", "plan", ["info"])), {}),
    (lambda db: db.add(_piece("CCAP.pdf", "", "ccap")), {}),
    (lambda db: db.add(_piece("AE rempli.pdf", "Prix : 12 000 €", "acte_engagement_template", is_user_completed=True)), {}),
    (lambda db: db.query(ProjectDocument).delete(), {}),
])
def test_ce_qui_a_change_depuis_l_analyse_de_chaque_lot(client, ao, geste, attendu):
    _analyser(client, "lot1", "lot2")
    geste(ao)
    ao.commit()
    assert _changements(client) == attendu


def test_un_tableau_de_prix_lu_faute_de_cctp(client, ao):
    """Sans CCTP, il dit seul les ouvrages du lot : corrigé, il est à relire. Le CCTP arrive : lui seul est annoncé, le tableau n'a pas
    disparu."""
    ao.query(ProjectDocument).filter_by(file_name=CCTP1).delete()
    ao.add(_piece("DPGF lot 1.xlsx", "Ouvrages", "dpgf_template", "1"))
    ao.commit()
    _analyser(client, "lot1")
    assert _changements(client) == {}
    _remplacer(ao, "DPGF lot 1.xlsx", "Ouvrages corrigés")
    ao.commit()
    assert _changements(client) == {"lot1": {"DPGF lot 1.xlsx": "version"}}
    ao.add(_piece(CCTP1, CAHIER.format(1, 1), "cctp", "1"))
    ao.commit()
    assert _changements(client) == {"lot1": {CCTP1: "ajout"}}


def test_un_lot_reanalyse_remet_aussi_les_autres_a_jour_de_la_partie_commune(client, ao):
    _analyser(client, "lot1", "lot2")
    _remplacer(ao, RC, REGLEMENT_CORRIGE)
    _remplacer(ao, CCTP2, CAHIER.format(2, 3))
    assert _changements(client) == {"lot1": {RC: "version"}, "lot2": {RC: "version", CCTP2: "version"}}
    _analyser(client, "lot1")
    assert _changements(client) == {"lot2": {CCTP2: "version"}}


def test_une_piece_remplacee_pendant_l_analyse_reste_a_lire(client, ao):
    _IA.attente.clear()
    client.post(f"/api/projects/{AO}/analyze", json={"lots": ["lot1"]})
    _remplacer(ao, RC, REGLEMENT_CORRIGE)
    _IA.attente.set(), _joindre()
    assert _changements(client) == {"lot1": {RC: "version"}}


VOLUMINEUX = "[document volumineux - CCTP.pdf]"


@pytest.mark.parametrize("texte,type_,avertissement,en_lecture", [
    (None, "cctp", None, True), (VOLUMINEUX, "cctp", None, True), (None, "plan", None, False), ("", "cctp", "Document scanné", False),
    (VOLUMINEUX, "cctp", "Document scanné", False)])
def test_une_piece_pas_encore_lue_fait_attendre(client, ao, texte, type_, avertissement, en_lecture):
    _analyser(client, "lot1")
    ao.add(_piece("CCTP.pdf", texte, type_, extraction_warning=avertissement))
    ao.commit()
    assert _lire(client)["depuis_l_analyse"] == {"en_lecture": en_lecture, "lots": {}}


@pytest.mark.parametrize("projet", [{"status": "soumis"}, {"status": "sans_suite"}, {"lectures": None}])
def test_rien_pour_un_appel_d_offres_clos_ou_analyse_avant_ce_suivi(client, ao, projet):
    _analyser(client, "lot1")
    _remplacer(ao, RC, REGLEMENT_CORRIGE)
    ao.query(Project).update(projet)
    ao.commit()
    assert _lire(client)["depuis_l_analyse"] == {"en_lecture": False, "lots": {}}


def test_analyse_avant_ce_suivi_la_partie_commune_se_relit(client, ao):
    _analyser(client, "lot1")
    ao.query(Project).update({"lectures": None})
    ao.commit()
    assert _analyser(client, "lot1") == ["passe1-admin", "passe2-lot1"]


def test_chaque_route_qui_rend_un_appel_d_offres_le_dit(client, ao):
    """L'écran garde la réponse d'un geste à la place de la précédente : sans ce champ, le message s'en allait."""
    _analyser(client, "lot1", "lot2")
    _remplacer(ao, RC, REGLEMENT_CORRIGE)
    attendu = _lire(client)["depuis_l_analyse"]
    assert set(attendu["lots"]) == {"lot1", "lot2"}
    gestes = [("patch", "", {"name": "École"}), ("patch", "/lots/lot1/rename", {"user_label": "Maçonnerie"}),
              ("post", "/lots/select", {"lot_id": "lot2"}), ("post", "/complete-step/3", {})]
    for verbe, chemin, corps in gestes:
        assert getattr(client, verbe)(f"/api/projects/{AO}{chemin}", json=corps).json()["depuis_l_analyse"] == attendu, chemin
    client.delete(f"/api/projects/{AO}")
    assert client.post(f"/api/projects/{AO}/restore").json()["depuis_l_analyse"] == attendu
    assert [p["depuis_l_analyse"] for p in client.get("/api/projects").json()] == [None]


@pytest.mark.parametrize("lues,presentes,attendu", [
    ([("rc", "a", "RC.pdf")], [("rc", "a", "RC.pdf")], []),
    ([("rc", "a", "RC.pdf")], [("rc", "b", "RC modifié.pdf")], [("RC modifié.pdf", "ajout"), ("RC.pdf", "retrait")]),
    ([("rc", "a", "RC.pdf")], [("ccap", "a", "CCAP.pdf")], [("CCAP.pdf", "type")]),
    ([("rc", "a", "RC.pdf"), ("rc", "a", "Copie.pdf")], [("rc", "a", "RC.pdf")], []),
    ([("cctp", "a", "CCTP.pdf"), ("rc", "b", "RC.pdf")], [("cctp", "c", "CCTP.pdf"), ("rc", "d", "RC.pdf")], [
        ("CCTP.pdf", "version"), ("RC.pdf", "version")]),
])
def test_ecarts(lues, presentes, attendu):
    assert [(e["nom"], e["quoi"]) for e in ecarts(lues, presentes)] == attendu


# ─── En base ─────────────────────────────────────────────────────────────────

@pytest.fixture
def db(moteur):  # noqa: F811
    with sessionmaker(bind=moteur, autoflush=False)() as session:
        yield session


def test_une_exigence_partie_laisse_sa_ligne_de_la_liste(db):
    """La liste des pièces désigne l'exigence d'où vient chaque ligne : la base refuserait de l'effacer."""
    db.add_all([Organization(id="o", name="O"), Project(id=AO, organization_id="o", name="AO")])
    db.flush()
    analysis._persist_scope(db, AO, [_ex("Fournir un DC1"), _ex("Fournir un DC2")], "_commun")
    dc1, dc2 = db.query(ComplianceItem).order_by(ComplianceItem.created_at).all()
    db.add_all(ChecklistItem(id=e.id, project_id=AO, document_type_required="autre", status="manquant",
                             source_exigence_id=e.id) for e in (dc1, dc2))
    db.commit()
    analysis._persist_scope(db, AO, [_ex("Fournir un DC3"), _ex("Fournir un DC1")], "_commun")
    db.expire_all()
    assert [e.exigence_text for e in db.query(ComplianceItem).order_by(ComplianceItem.created_at)] == ["Fournir un DC3", "Fournir un DC1"]
    assert db.get(ChecklistItem, dc1.id).source_exigence_id == dc1.id
    if db.get_bind().dialect.name == "postgresql":
        assert {i.source_exigence_id for i in db.query(ChecklistItem)} == {dc1.id, None}


def test_ce_qui_a_change_se_lit_sans_relire_un_texte(db):
    db.add_all([Organization(id="o", name="O"), Project(id=AO, organization_id="o", name="AO", status="en_cours",
                                                        lectures={"_commun": [], "_all": [["cctp", "x", "CCTP.pdf"]]})])
    db.flush()
    db.add(_piece("CCTP.pdf", "Prescriptions", "cctp"))
    db.commit()
    projet, requetes = db.get(Project, AO), []
    sa.event.listen(db.get_bind(), "before_cursor_execute", lambda *a: requetes.append(a[2]))
    assert depuis_l_analyse(db, projet) == (False, {"all": [{"nom": "CCTP.pdf", "quoi": "version"}]})
    assert len(requetes) == 2, requetes                 # la photo de l'analyse, les pièces
    assert not re.search(r"(?<!AS )\bextracted_text\b(?! IS | END AS )", requetes[1]), "sauf celui d'un additif en tableur (CASE … END)"


def test_la_migration_0047_donne_leur_empreinte_aux_pieces_deja_lues(moteur):  # noqa: F811
    spec = importlib.util.spec_from_file_location("m0047", SERVEUR / "alembic/versions/0047_pieces_lues_par_l_analyse.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    def jouer(fonction):
        with moteur.begin() as c, Operations.context(MigrationContext.configure(c)):
            fonction()

    def colonnes():
        return {(t, c["name"]) for t in ("projects", "project_documents") for c in sa.inspect(moteur).get_columns(t)}
    ajoutees = {("projects", "lectures"), ("project_documents", "empreinte_texte")}
    jouer(m.downgrade), jouer(m.downgrade)                      # idempotent
    assert not colonnes() & ajoutees
    textes = {"lue": "Règlement — « prix » 60 %", "vide": "", "a-lire": None, "provisoire": "[document volumineux - Plans.pdf]"}
    with moteur.begin() as c:
        c.execute(sa.text("INSERT INTO organizations (id, name, plan, billing_provider, billing_country, siret_verified, trial_granted) "
                          "VALUES ('o', 'O', 'free', 'stripe', 'FR', false, true)"))
        c.execute(sa.text("INSERT INTO projects (id, organization_id, name, status) VALUES ('p', 'o', 'AO', 'en_cours')"))
        for id_, texte in textes.items():
            c.execute(sa.text("INSERT INTO project_documents (id, project_id, type, file_url, file_name, extracted_text, is_user_completed) "
                              "VALUES (:i, 'p', 'rc', 'x', 'x', :t, false)"), {"i": id_, "t": texte})
    jouer(m.upgrade), jouer(m.upgrade)
    assert colonnes() >= ajoutees
    with moteur.connect() as c:
        lues = dict(c.execute(sa.text("SELECT id, empreinte_texte FROM project_documents")).all())
    assert lues == {id_: empreinte_du_texte(texte) for id_, texte in textes.items()}, "la même que le modèle"
    assert lues["lue"] and {lues[i] for i in ("vide", "a-lire", "provisoire")} == {None}


def test_une_piece_a_relire_perd_son_empreinte(client, ao):
    from routers.projects import _remettre_a_lire
    piece = ao.query(ProjectDocument).filter_by(type="rc").one()
    assert piece.empreinte_texte == empreinte_du_texte(REGLEMENT)
    piece.extraction_warning = "La lecture n'a pas abouti"
    ao.commit()
    _remettre_a_lire(ao, [piece.id])
    ao.expire_all()
    assert (piece.extracted_text, piece.empreinte_texte) == (None, None)
