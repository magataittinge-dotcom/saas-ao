"""Les appels au modèle (`services/ai/appels.py`), joués avec le vrai SDK contre un faux service : seules les réponses HTTP
sont inventées, telles qu'Anthropic les envoie (blocs, événements d'un flux, erreurs avant et pendant un flux, coupures)."""
import importlib
import importlib.util
import json
import re
from pathlib import Path

import anthropic
import httpx
import pytest

from config import modeles_ia
from models.depot_entreprise import CoutIA
from models.project import ProjectDocument
from services import additifs, garde_cout, jetons
from services.ai import appels, dce_analyzer, memoire_generator, memoire_importer, modeles
from services.ai.memoire_appels import PREAMBULE, Appel

BACKEND = Path(__file__).resolve().parents[1]
ROLE = "MODELE_ANALYSE_FIN"
RECENT, ANCIEN = modeles.versions("sonnet")[:2]
FAMILLES = sorted({fiche["famille"] for fiche in modeles_ia.MODELES.values()})
ENTREE = {"input_tokens": 1_000, "cache_read_input_tokens": 200, "cache_creation_input_tokens": 30}
USAGE = {**ENTREE, "output_tokens": 50}
REFLEXION = {"type": "thinking", "thinking": "", "signature": "c2lnbmF0dXJl"}
VRAI_CLIENT = anthropic.Anthropic


# ── Le faux service ──────────────────────────────────────────────────────────

def _evenement(e: dict) -> bytes:
    return f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode()


class _Corps(httpx.SyncByteStream):
    def __init__(self, morceaux):
        self._morceaux = morceaux

    def __iter__(self):
        for morceau in self._morceaux:
            if isinstance(morceau, Exception):
                raise morceau
            if callable(morceau):       # ce qui se passe entre deux morceaux
                morceau()
            else:
                yield morceau


def _debut() -> bytes:
    return _evenement({"type": "message_start", "message": {
        "id": "msg_1", "type": "message", "role": "assistant", "model": "essai", "content": [], "stop_reason": None,
        "stop_sequence": None, "usage": {**ENTREE, "output_tokens": 1}}})


def _bloc(rang: int, bloc: dict, *deltas: dict) -> bytes:
    return b"".join([
        _evenement({"type": "content_block_start", "index": rang, "content_block": bloc}),
        *(_evenement({"type": "content_block_delta", "index": rang, "delta": d}) for d in deltas),
        _evenement({"type": "content_block_stop", "index": rang})])


def _ecrit(texte: str) -> bytes:
    """La réflexion d'abord (signée, sans texte), puis la réponse en deux morceaux : ce qu'envoie un modèle récent."""
    milieu = len(texte) // 2
    return (_bloc(0, {**REFLEXION, "signature": ""}, {"type": "signature_delta", "signature": REFLEXION["signature"]})
            + _bloc(1, {"type": "text", "text": ""}, *({"type": "text_delta", "text": t} for t in (texte[:milieu], texte[milieu:]) if t)))


def _fin(arret: str) -> bytes:
    return (_evenement({"type": "message_delta", "delta": {"stop_reason": arret, "stop_sequence": None}, "usage": {"output_tokens": 50}})
            + _evenement({"type": "message_stop"}))


def dit(texte: str, arret: str = "end_turn"):
    """Une réponse entière, d'un bloc ou en flux selon ce que la demande veut."""
    def reponse(demande: dict) -> httpx.Response:
        if demande.get("stream"):
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=_Corps([_debut(), _ecrit(texte), _fin(arret)]))
        return httpx.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": demande["model"], "stop_reason": arret, "stop_sequence": None,
            "content": [REFLEXION, *([{"type": "text", "text": texte}] if texte else [])], "usage": USAGE})
    return reponse


def coupe(*suite):
    """Un flux qui commence, écrit neuf caractères, puis finit comme `suite` le dit."""
    return lambda demande: httpx.Response(200, headers={"content-type": "text/event-stream"},
                                          stream=_Corps([_debut(), _ecrit('{"debut":'), *suite]))


def erreur(statut: int, type_: str = "invalid_request_error"):
    return lambda demande: httpx.Response(statut, json={"type": "error", "error": {"type": type_, "message": "essai"}})


def page(statut: int):
    """Ce que rend un intermédiaire du réseau, à la place du service : une page, pas une erreur d'Anthropic."""
    return lambda demande: httpx.Response(statut, html="<h1>essai</h1>")


class Service:
    """Rend les réponses prévues dans l'ordre, ou celle que `selon` choisit, et garde les demandes reçues."""

    def __init__(self):
        self.reponses, self.demandes, self.attentes, self.clients, self.selon = [], [], [], [], None

    def __call__(self, requete: httpx.Request) -> httpx.Response:
        demande = json.loads(requete.content)
        self.demandes.append(demande)
        return (self.selon(demande) if self.selon else self.reponses.pop(0))(demande)

    @property
    def modeles(self) -> list[str]:
        return [d["model"] for d in self.demandes]


@pytest.fixture
def service(monkeypatch):
    faux = Service()

    def client(**reglages):
        faux.clients.append(reglages)
        return VRAI_CLIENT(**{"api_key": "essai", "max_retries": 0, **reglages}, http_client=httpx.Client(transport=httpx.MockTransport(faux)))
    monkeypatch.setattr(anthropic, "Anthropic", client)
    monkeypatch.setattr(appels.time, "sleep", faux.attentes.append)
    monkeypatch.setenv(ROLE, RECENT)
    return faux


def _flux(service, *reponses, **options) -> appels.Reponse:
    service.reponses = list(reponses)
    return appels.en_flux(anthropic.Anthropic(), ROLE, systeme="Consigne.", message="Pièce inventée.", sortie=900, etape="essai", **options)


def _bref(service, *reponses, **options) -> appels.Reponse:
    service.reponses = list(reponses)
    return appels.repondre(ROLE, "Consigne.", "Pièce inventée.", 900, "essai", **options)


LES_DEUX = pytest.mark.parametrize("appeler", [_flux, _bref])


# ── Ce qui part, ce qui revient ──────────────────────────────────────────────

@LES_DEUX
def test_la_reponse_est_le_texte_ecrit_apres_la_reflexion(service, appeler, capsys):
    with jetons.collecter() as payes:
        recu = appeler(service, dit('{"a": 1}'))
    assert (recu.texte, recu.modele, recu.arret, recu.usage) == ('{"a": 1}', RECENT, "end_turn", {**USAGE, "modele": RECENT})
    demande = service.demandes[0]
    assert (demande["model"], demande["system"]) == (RECENT, "Consigne.")
    assert demande["messages"] == [{"role": "user", "content": "Pièce inventée."}]
    # la réflexion se dose, et compte dans `max_tokens` : sa place s'ajoute à celle du texte, sauf plafond d'un appel d'un bloc
    assert demande["output_config"] == {"effort": "medium"} and demande["max_tokens"] == (24_900 if appeler is _flux else 21_000)
    assert not {"temperature", "thinking"} & set(demande)
    assert payes == [(RECENT, USAGE)]
    assert f"jetons etape=essai modele={RECENT} entree=1000 cache_lecture=200 cache_ecriture=30 sortie=50" in capsys.readouterr().out


def test_un_flux_dit_ou_il_en_est_trois_fois_par_seconde_au_plus(service, monkeypatch):
    heure, signes = [0.0], []
    monkeypatch.setattr(appels.time, "monotonic", lambda: heure[0])
    ecrit = []
    for instant in (0.2, 0.4, 0.6, 0.8):
        ecrit += [lambda t=instant: heure.__setitem__(0, t),
                  _evenement({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "mots"}})]
    ouvert = _evenement({"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}})
    recu = _flux(service, lambda demande: httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=_Corps(
        [_debut(), ouvert, *ecrit, _fin("end_turn")])), au_fil=signes.append)
    assert (recu.texte, recu.duree_s, signes) == ("mots" * 4, 0.8, [8, 16])


def test_un_appel_plus_simple_que_son_role_demande_moins_de_reflexion(service):
    _bref(service, dit("", "refusal"), dit("oui"), effort="low")
    assert [(d["output_config"], d["max_tokens"]) for d in service.demandes[:1]] == [({"effort": "low"}, 16_900)]
    assert "output_config" not in service.demandes[1], "la version d'avant ne se dose pas"


def test_une_tache_courte_ne_fait_pas_attendre_sans_fin(service):
    _bref(service, dit("oui"), delai_s=7.0)
    assert (service.clients[0]["timeout"], service.clients[0]["max_retries"]) == (7.0, 1)
    service.reponses = [dit("oui")]
    appels.repondre(ROLE, "Consigne.", "Question.", 40_000, "essai")
    assert service.demandes[-1]["max_tokens"] == appels.SORTIE_MAX_SANS_FLUX < 21_333, "au-delà, les SDK récents refusent sans flux"


def test_preparer_les_questions_laisse_au_modele_le_temps_de_croiser_les_pieces(service):
    from services import points_eclaircir
    service.reponses = [dit('{"points": []}')]
    assert points_eclaircir.interroger("Pièce inventée.") == []
    assert service.clients[0]["timeout"] == points_eclaircir.DELAI_S > appels.DELAI_COURT_S


# ── Une réponse qui ne sert pas : le modèle de secours ───────────────────────

@LES_DEUX
@pytest.mark.parametrize("inutile,erreur_attendue", [
    (dit("Je ne peux pas", "refusal"), appels.Refus), (dit("", "max_tokens"), appels.ReponseVide), (dit("  \n "), appels.ReponseVide)])
def test_une_reponse_qui_ne_sert_pas_est_demandee_au_secours_une_seule_fois(service, appeler, inutile, erreur_attendue):
    with jetons.collecter() as payes:
        recu = appeler(service, inutile, dit("utile"))
    assert (recu.texte, recu.modele, service.modeles) == ("utile", ANCIEN, [RECENT, ANCIEN])
    assert recu.usage == {**{cle: 2 * n for cle, n in USAGE.items()}, "modele": ANCIEN}, "la réponse rejetée est payée aussi"
    assert [m for m, _ in payes] == [RECENT, ANCIEN] and service.attentes == []
    with pytest.raises(erreur_attendue):
        appeler(service, inutile, inutile)
    assert service.modeles == [RECENT, ANCIEN] * 2


def test_un_flux_illisible_pour_l_appelant_est_demande_au_secours(service):
    assert _flux(service, dit("pas du JSON"), dit('{"a": 1}'), lisible=lambda t: bool(appels.objet_json(t))).modele == ANCIEN
    with pytest.raises(appels.ReponseIllisible):
        _flux(service, dit("pas"), dit("non plus"), lisible=lambda t: False)
    assert len(service.demandes) == 4


@LES_DEUX
@pytest.mark.parametrize("statut,type_", [(400, "invalid_request_error"), (403, "permission_error"), (404, "not_found_error")])
def test_un_modele_retire_ou_qui_refuse_la_demande_laisse_la_place(service, appeler, statut, type_):
    assert appeler(service, erreur(statut, type_), dit("utile")).modele == ANCIEN
    assert service.attentes == [] and service.demandes[1]["max_tokens"] == 900
    with pytest.raises(anthropic.APIStatusError) as levee:
        appeler(service, erreur(statut, type_), erreur(statut, type_))
    assert levee.value.status_code == statut and len(service.demandes) == 4


@LES_DEUX
def test_un_modele_seul_n_a_pas_de_secours(service, appeler, monkeypatch):
    monkeypatch.setattr(modeles_ia, "MODELES", {RECENT: modeles_ia.MODELES[RECENT]})
    with pytest.raises(appels.Refus):
        appeler(service, dit("", "refusal"))
    assert service.modeles == [RECENT]


# ── Coupures, débit, surcharge ───────────────────────────────────────────────

@pytest.mark.parametrize("fin", [
    (httpx.ReadError("Connection reset"),), (httpx.RemoteProtocolError("peer closed connection"),), (httpx.ReadTimeout("lecture"),), ()])
def test_un_flux_coupe_repart_avec_le_meme_modele(service, monkeypatch, fin):
    monkeypatch.setattr(appels.time, "monotonic", lambda: 100.0)              # une machine lente compterait un jeton de réflexion
    with jetons.collecter() as payes:
        recu = _flux(service, coupe(*fin), dit("entier"))
    assert (recu.texte, service.modeles, service.attentes) == ("entier", [RECENT] * 2, [3])
    assert payes[0] == (RECENT, {**ENTREE, "output_tokens": 3}), "neuf caractères reçus : trois jetons, comptés prudemment"
    assert recu.usage == {**USAGE, "modele": RECENT}


@pytest.mark.parametrize("avant,ecrit,jetons_comptes", [
    (20, [], 3_000),                                                          # coupé pendant la réflexion : 150 jetons par seconde
    (1_000, [], 24_000),                                                      # jamais plus que la place qui lui est donnée
    (10, _ecrit('{"debut":').rpartition(b"event: content_block_delta"), 1_503)])    # le texte commencé, seul ce qui est reçu s'ajoute
def test_une_reflexion_coupee_se_compte_au_temps_passe(service, monkeypatch, avant, ecrit, jetons_comptes):
    heure = [100.0]
    monkeypatch.setattr(appels.time, "monotonic", lambda: heure[0])

    def passer(secondes):
        return lambda: heure.__setitem__(0, heure[0] + secondes)
    coupee = [_debut(), passer(avant), *ecrit[:1], passer(300 if ecrit else 0), *ecrit[1:], httpx.ReadError("reset")]
    with jetons.collecter() as payes:
        _flux(service, lambda demande: httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=_Corps(coupee)), dit("entier"))
    assert payes[0] == (RECENT, {**ENTREE, "output_tokens": jetons_comptes})


def test_un_modele_sans_reflexion_n_en_paie_aucune(service, monkeypatch):
    monkeypatch.setenv(ROLE, "claude-sonnet-4-6")
    heure = [100.0]
    monkeypatch.setattr(appels.time, "monotonic", lambda: heure[0])
    coupee = [_debut(), lambda: heure.__setitem__(0, 400.0), httpx.ReadError("reset")]
    with jetons.collecter() as payes:
        _flux(service, lambda demande: httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=_Corps(coupee)), dit("entier"))
    assert payes[0][1]["output_tokens"] <= 1


def test_trois_coupures_et_l_erreur_remonte(service):
    with pytest.raises(httpx.ReadError):
        _flux(service, *[coupe(httpx.ReadError("reset"))] * 3)
    assert service.modeles == [RECENT] * 3 and service.attentes == [3, 3]


@pytest.mark.parametrize("panne", [
    erreur(529, "overloaded_error"), page(500), page(502),
    coupe(_evenement({"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}))])
def test_une_surcharge_qui_dure_passe_au_secours_au_dernier_essai(service, panne):
    assert _flux(service, panne, panne, dit("utile")).modele == ANCIEN
    assert service.modeles == [RECENT, RECENT, ANCIEN] and service.attentes == [5, 5]
    assert _flux(service, panne, dit("utile")).modele == RECENT, "une surcharge d'un instant ne change pas de modèle"


def test_une_surcharge_sans_secours_reessaie_le_meme(service, monkeypatch):
    monkeypatch.setattr(modeles_ia, "MODELES", {RECENT: modeles_ia.MODELES[RECENT]})
    assert _flux(service, *[erreur(529, "overloaded_error")] * 2, dit("utile")).modele == RECENT


def test_une_tache_courte_sous_surcharge_passe_au_secours(service):
    # Le SDK a déjà réessayé une fois le même modèle.
    assert _bref(service, *[erreur(529, "overloaded_error")] * 2, dit("utile")).modele == ANCIEN
    assert service.modeles == [RECENT, RECENT, ANCIEN]


@pytest.mark.parametrize("limite", [
    erreur(429, "rate_limit_error"), page(429), coupe(_evenement({"type": "error", "error": {"type": "rate_limit_error", "message": "Slow"}}))])
def test_une_limite_de_debit_attend_que_la_minute_passe(service, limite):
    assert _flux(service, limite, limite, dit("utile")).modele == RECENT
    assert service.attentes == [20, 45]
    with pytest.raises(anthropic.APIStatusError) as levee:
        _flux(service, limite, limite, limite)
    assert appels.nature(levee.value) == appels.DEBIT and service.modeles == [RECENT] * 6


@LES_DEUX
def test_une_cle_refusee_ne_se_reessaie_pas(service, appeler):
    with pytest.raises(anthropic.AuthenticationError):
        appeler(service, erreur(401, "authentication_error"))
    assert len(service.demandes) == 1 and service.attentes == []


def test_la_garde_de_cout_arrete_avant_l_essai_suivant(service):
    gardes = iter((None, garde_cout.CoutMaxDepasse(9.0, 8.0)))

    def avant_essai():
        arret = next(gardes)
        if arret:
            raise arret
    with pytest.raises(garde_cout.CoutMaxDepasse):
        _flux(service, coupe(httpx.ReadError("reset")), dit("jamais demandé"), avant_essai=avant_essai)
    assert len(service.demandes) == 1


def test_ce_que_veut_dire_une_erreur_inconnue():
    requete = httpx.Request("POST", "https://api.anthropic.com/v1/messages")

    def au_milieu(corps):
        return anthropic.APIStatusError("essai", response=httpx.Response(200, request=requete), body=corps)
    assert [appels.nature(e) for e in (ValueError("x"), au_milieu(None), au_milieu({"error": "texte"}), au_milieu({"error": {"type": "x"}}))] == [
        appels.AUTRE] * 4
    assert appels.nature(au_milieu({"error": {"type": "timeout_error"}})) == appels.SURCHARGE


# ── Le modèle de secours ─────────────────────────────────────────────────────

def test_le_secours_est_le_precedent_de_la_famille_ou_le_plus_recent(monkeypatch):
    for versions in map(modeles.versions, FAMILLES):
        for rang, modele in enumerate(versions):
            monkeypatch.setenv(ROLE, modele)
            attendu = versions[rang + 1] if rang + 1 < len(versions) else versions[0]
            assert modeles.parametres(ROLE, secours=True)["model"] == attendu and modeles.a_un_secours(ROLE)
    monkeypatch.setattr(modeles_ia, "MODELES", {modele: modeles_ia.MODELES[modele]})
    assert not modeles.a_un_secours(ROLE) and modeles.parametres(ROLE, secours=True)["model"] == modele


def test_chaque_modele_de_messages_est_dans_une_famille_et_une_seule():
    ranges = [m for famille in FAMILLES for m in modeles.versions(famille)]
    assert sorted(ranges) == sorted(modeles_ia.MODELES)
    assert all(fiche["famille"] in modele for modele, fiche in modeles_ia.MODELES.items())


def test_aucun_autre_fichier_ne_parle_au_modele():
    portes = re.compile(r"\w\.messages\.(?:create|stream|parse|batches|with_)")
    fichiers = {str(f.relative_to(BACKEND)) for dossier in ("routers", "services", "tasks", "scripts", "models", "schemas")
                for f in (BACKEND / dossier).rglob("*.py") if portes.search(f.read_text(encoding="utf-8"))}
    assert fichiers == {"services/ai/appels.py", "services/ai/api_preflight.py"}


# ── Le mémoire, l'import, les coûts inscrits ─────────────────────────────────

def rediger(appel):
    return memoire_generator.MemoireGenerator()._appeler(
        memoire_generator._PromptMemoire("Compétences.", "Entreprise.", "DCE.", None), appel)


@pytest.mark.parametrize("sections,inutile,utile,lu", [
    (("partie_c.delai", "partie_c.gpa"), "Je ne sais pas.", '{"delai": "Huit semaines."}', {"partie_c.delai": "Huit semaines."}),
    (("partie_c.delai",), '{"planning": "Huit semaines."}', '{"partie_c": {"delai": "Huit semaines."}}', {"partie_c.delai": "Huit semaines."}),
    (("partie_c.delai",), '{"delai": " "}', '{"delai": "Huit semaines."}', {"partie_c.delai": "Huit semaines."}),
    (("partie_c.delai",), '{"delai": ["Huit", "semaines"]}', '{"partie_c.delai": "Huit semaines."}', {"partie_c.delai": "Huit semaines."}),
    ((PREAMBULE,), '{"introduction": "Bonjour."}', '{"preambule": "Bonjour."}', {"preambule": "Bonjour."}),
    ((PREAMBULE,), '```json\n{"introduction": "Bonjour."}\n```', '{"preambule": "Bonjour."}', {"preambule": "Bonjour."})])
def test_une_partie_du_memoire_qui_n_est_pas_celle_demandee_est_redemandee(service, monkeypatch, sections, inutile, utile, lu):
    monkeypatch.setenv(modeles.ROLE_REDACTION, RECENT)
    service.reponses = [dit(inutile), dit(utile)]
    ecrit, meta = rediger(Appel("essai", sections, "Écris."))
    assert (ecrit, meta["model"], len(service.demandes)) == (lu, ANCIEN, 2)


def test_un_preambule_ecrit_en_clair_est_redemande(service, monkeypatch):
    """La fiche commune que les autres parties suivent se perdrait avec lui."""
    monkeypatch.setenv(modeles.ROLE_REDACTION, RECENT)
    service.reponses = [dit("Notre entreprise répond."), dit('{"fiche_commune": "S1.", "preambule": "Notre entreprise répond."}')]
    lu, meta = rediger(Appel(PREAMBULE, (PREAMBULE,), "Écris.", fiche=True))
    assert (lu, meta["model"], len(service.demandes)) == ({"fiche_commune": "S1.", "preambule": "Notre entreprise répond."}, ANCIEN, 2)


def test_un_ancien_memoire_lu_en_vain_est_redemande(service):
    service.reponses = [dit("Aucune idée."), dit('{"presentation": "Entreprise inventée."}')]
    assert memoire_importer.MemoireImporter()._sync_call("Ancien mémoire.") == {"presentation": "Entreprise inventée."}


def test_le_cout_porte_le_nom_du_modele_qui_a_repondu(client, db_session, test_org, service):
    from tests.test_points_eclaircir import PID, _projet
    _projet(db_session, test_org.id)
    for route, corps, reponse in (("/api/memoire-config/structure-text", {"text": "On a 3 camions benne. " * 20}, '{"materiel": "3 camions benne"}'),
                                  (f"/api/projects/{PID}/points-a-eclaircir", None, '{"points": []}')):
        service.reponses = [dit("", "refusal"), dit(reponse)]
        assert client.post(route, json=corps).status_code == 200
    premier, secours, fin, secours_fin = service.modeles
    assert premier != secours == modeles.parametres("MODELE_PETIT", secours=True)["model"]
    assert {(c.usage, c.modele, c.jetons_sortie) for c in db_session.query(CoutIA)} == {
        ("structure_texte", secours, 100), ("points_a_eclaircir", fin, 50), ("points_a_eclaircir", secours_fin, 50)}
    assert appels.modele_de({"modele": secours}, "MODELE_PETIT") == secours and appels.modele_de({}, "MODELE_PETIT") == premier


# ── L'objet JSON d'une réponse ───────────────────────────────────────────────

@pytest.mark.parametrize("texte,attendu", [
    ('Voici : {"a": 1} Bonne lecture {x', {"a": 1}), ('```json\n{"a": [1, 2]}\n```', {"a": [1, 2]}),
    ('{"a": [{"b": 1}, {"b": 2', {"a": [{"b": 1}, {"b": 2}]}), ("{'a': 1,}", {"a": 1}), ("rien à lire", {}), ("", {}),
    ('{"a": 1 "b": 2}\nNote : {important}', {"a": 1, "b": 2}), ("{x} [", {})])
def test_l_objet_json_d_une_reponse_meme_abimee(texte, attendu):
    assert appels.objet_json(texte) == attendu


# ── La vérification de la clé avant un lancement ─────────────────────────────

@pytest.fixture
def pre_vol(service):
    """Une copie neuve du module : le conftest remplace son appel par rien dans l'original."""
    original = importlib.import_module("services.ai.api_preflight")
    spec = importlib.util.spec_from_file_location("api_preflight_copie_appels", original.__file__)
    copie = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(copie)
    return copie


def test_un_modele_retire_n_est_pas_une_panne_du_service(service, pre_vol):
    service.reponses = [erreur(404, "not_found_error"), dit("p")]
    pre_vol.ensure_ai_service_available()
    petits = modeles.versions("haiku")
    assert set(service.modeles) == set(petits) and [d["max_tokens"] for d in service.demandes] == [1, 1]


@pytest.mark.parametrize("statut,type_,appels_attendus", [(401, "authentication_error", 1), (404, "not_found_error", 2)])
def test_une_cle_refusee_ou_deux_modeles_retires_arretent_le_lancement(service, pre_vol, statut, type_, appels_attendus):
    service.reponses = [erreur(statut, type_)] * 2
    with pytest.raises(pre_vol.AIServiceUnavailable):
        pre_vol.ensure_ai_service_available()
    assert len(service.demandes) == appels_attendus


# ── Une pièce que l'IA n'a pas lue jusqu'au bout ─────────────────────────────

LU = json.dumps({"requirements": [{"categorie": "administrative", "exigence": "Fournir le DC1."}]})


def _passe(service, texte: str, *reponses) -> dict:
    service.reponses = list(reponses)
    return dce_analyzer.DCEAnalyzer()._run_pass_chunked(texte, "Consigne.", "essai")


@pytest.mark.parametrize("illisible,demandes", [
    ([dit("Je préfère ne pas répondre.")] * 2, 3), ([dit("", "refusal")] * 2, 3), ([dit(LU, "max_tokens")], 2)])
def test_l_analyse_garde_le_reste_et_nomme_la_piece(service, illisible, demandes):
    lu = _passe(service, "=== RC — RC — lot 2.pdf ===\nTexte.\n=== CCAP — CCAP.pdf ===\nTexte.", *illisible, dit(LU))
    assert [r["exigence"] for r in lu["requirements"]] == ["Fournir le DC1."]
    assert (lu["a_verifier"], lu["partial_analysis"], len(service.demandes)) == (["RC — lot 2.pdf"], True, demandes)


def test_une_analyse_entiere_ne_nomme_aucune_piece(service):
    for texte in ("=== RC — RC.pdf ===\nTexte.", "=== RC — RC.pdf ===\nTexte.\n=== CCAP — CCAP.pdf ===\nTexte."):
        lu = _passe(service, texte, dit(LU), dit(LU))
        assert lu["a_verifier"] == [] and not lu.get("partial_analysis")


@pytest.mark.parametrize("coupee,phrase", [
    ("cctp lot 02.pdf", " À relire vous-même, une partie n'a pas pu être analysée : cctp lot 02.pdf."),
    ("généralités.pdf", " À relire vous-même, une partie n'a pas pu être analysée : généralités.pdf."),
    ("rc.pdf", " À relire vous-même, une partie n'a pas pu être analysée : rc.pdf."), (None, "")])
def test_le_client_sait_quelle_piece_relire(client, db_session, test_org, service, coupee, phrase):
    from models.notification import Notification
    from models.organization import Organization
    from tests.test_couts_ia_c03_client_simule import _attendre, _projet
    db_session.get(Organization, test_org.id).plan = "pro"
    _projet(db_session, test_org.id, "p-relire")
    db_session.add(ProjectDocument(project_id="p-relire", type="cctp", file_url="x", file_name="généralités.pdf",
                                   extracted_text="CCTP inventé, commun à tous les lots. " * 40, related_lots=["00"]))
    db_session.commit()
    service.selon = lambda demande: dit(LU, "max_tokens" if coupee and f"— {coupee} ===" in str(demande["messages"]) else "end_turn")
    assert client.post("/api/projects/p-relire/analyze", json={"lots": ["lot1", "lot2"]}).status_code in (200, 202)
    _attendre()
    corps = db_session.query(Notification).filter(Notification.type == "analysis_ready").one().corps
    assert corps.partition("La checklist de candidature est prête.")[2] == phrase
    # Le règlement part avec les noms de tous les fichiers du dossier : ce qui s'y trouve ne se demande pas à l'acheteur.
    reglement, = [str(d["messages"]) for d in service.demandes if "— rc.pdf ===" in str(d["messages"])]
    assert reglement.index("FICHIERS DU DOSSIER") < reglement.index("- généralités.pdf") < reglement.index("=== RC — rc.pdf")


@pytest.mark.parametrize("texte,nom", [
    ("=== CCTP — CCTP.pdf ===\nTexte.", "CCTP.pdf"), ("Texte sans en-tête.", "une pièce du dossier"),
    ("=== Ouvrages du lot — DPGF de l'acheteur ===\nBéton", "DPGF de l'acheteur"), ("=== OUVRAGES ===\nBéton", "Ouvrages")])
def test_le_nom_de_la_piece_vient_de_son_en_tete(texte, nom):
    assert dce_analyzer._piece_de(texte) == nom


def test_le_nom_d_un_additif_sans_les_consignes_de_son_en_tete():
    additif = ProjectDocument(type="additif", file_name="Additif n°1 — plans.pdf")
    assert dce_analyzer._piece_de(additifs.entete(additif, [additif]) + "Texte.") == "Additif n°1 — plans.pdf"
