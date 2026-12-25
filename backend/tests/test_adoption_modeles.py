"""Une nouvelle version d'un modèle d'IA, du catalogue à la mise en service : ce que le lundi décide, ce que l'exploitant décide à
la main, ce qu'il lit. Le modèle, le catalogue et la page des prix sont inventés ; l'examen, la table des versions, le choix des
modèles et l'e-mail sont ceux du produit. Aucun appel réel."""
from datetime import datetime
from types import SimpleNamespace

import anthropic
import httpx
import pytest
from sqlalchemy.exc import OperationalError

from config import get_settings, modeles_ia
from models.version_ia import ADOPTEE, ECARTEE, VersionIA
from services.ai import adoption, modeles, tarifs_officiels, veille_modeles
from services.ai.tarifs_officiels import PrixInconnu
from tests.examen_fabrique import ModeleSimule
from tests.test_tarifs_officiels import NOMS, PAGE, _avec
from tests.test_veille_modeles_ia_5 import FausseMemoire, FauxClient, _m, _script, boite  # noqa: F401
from tests.test_versions_ia import NOUVEAU, _aucune_variable, _servent  # noqa: F401

SONNET, SONNET_AVANT, SONNET_ANCIEN = modeles.versions("sonnet")
HAIKU, HAIKU_AVANT = modeles.versions("haiku")
SUIVANTE, PETITE = "claude-sonnet-5-8", "claude-haiku-5-6"
EPREUVES_SONNET, EPREUVES_HAIKU = ["ccap", "lots", "memoire", "passage", "rc"], ["cctp", "certificat", "personnel", "profil"]
COMMANDE = "scripts/veille_modeles_ia.py"


def _nom(modele: str) -> str:
    _, famille, version = modele.split("-", 2)
    return f"Claude {famille.capitalize()} {version.replace('-', '.')}"


def _version(modele: str, sorti="2027-01-20", famille=None, **reste) -> dict:
    return _m(modele, _nom(modele), f"{sorti}T00:00:00Z", famille or modele.split("-")[1], **reste)


def _api(*nouvelles, sans=()) -> list[dict]:
    """Ce que l'API liste : les modèles du fichier, et les nouveaux."""
    actuels = [_m(modele, NOMS[modele], f"{fiche['sorti_le']}T00:00:00Z", fiche["famille"]) for modele, fiche in modeles_ia.MODELES.items()]
    return [*nouvelles, *(m for m in actuels if m["id"] not in sans)]


def _catalogue(*nouvelles, **reste) -> list:
    return [veille_modeles._fiche(m) for m in _api(*nouvelles, **reste)]


def _ligne(modele: str, entree=2, sortie=10, lecture=0.1, ecriture=2.5, condition="") -> str:
    return f"| {_nom(modele)}{condition} | ${entree} / MTok | ${ecriture} / MTok | $4 / MTok | ${lecture} / MTok | ${sortie} / MTok |\n"


def _demande_de_trop(nombre=529) -> anthropic.APIStatusError:
    reponse = httpx.Response(nombre, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    return anthropic.APIStatusError("surcharge", response=reponse, body={"error": {"type": "overloaded_error"}})


@pytest.fixture
def ia(monkeypatch, db_session):
    from services.ai import appels
    monkeypatch.setattr(appels.time, "sleep", lambda s: None)
    return ModeleSimule(monkeypatch)


@pytest.fixture
def prix(monkeypatch):
    """La page des prix : `page`, un texte ou une panne ; `lectures`, combien de fois elle a été lue."""
    etat = {"page": _avec(_ligne(NOUVEAU)), "lectures": 0}

    def lire():
        etat["lectures"] += 1
        if isinstance(etat["page"], Exception):
            raise etat["page"]
        return etat["page"]
    monkeypatch.setattr(tarifs_officiels, "lire_la_page", lire)
    return etat


def _rate(ia, modele=NOUVEAU):
    """Cette version oublie la visite obligatoire, à chaque passage."""
    from tests.examen_fabrique import lecture
    faible = lecture("rc", sans="visite")
    faible["infos_marche"] = {**faible["infos_marche"], "visite_site": None}
    ia.reponses[modele] = {"rc": faible}


# ── Le lundi ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_une_version_aussi_bonne_et_pas_plus_chere_sert_toute_sa_famille(ia, prix):
    avant = _servent()
    assert adoption.decider(_catalogue(_version(NOUVEAU))) == []
    assert _servent() == {role: NOUVEAU if modele == SONNET else modele for role, modele in avant.items()}
    assert modeles.parametres("MODELE_REDACTION", secours=True)["model"] == SONNET, "celle qu'elle remplace prend le relais"
    assert ia.joues(NOUVEAU) == ia.joues(SONNET) == EPREUVES_SONNET and ia.joues(HAIKU) == []
    decision, = adoption.decisions()
    assert (decision.id, decision.famille, decision.etat) == (NOUVEAU, "sonnet", ADOPTEE)
    assert decision.fiche == {"famille": "sonnet", "sorti_le": "2027-01-20", "entree": 2.0, "sortie": 10.0, "facteur_lecture_cache": 0.05,
                              "facteur_ecriture_cache": 1.25, "palier": None, "temperature_acceptee": False, "reflexion": "effort"}
    assert decision.examen["issue"] == "reussi" and [n["modele"] for n in decision.examen["notes"]] == [NOUVEAU, SONNET]
    lignes = decision.motif.splitlines()
    assert lignes[:2] == [f"{NOUVEAU} (sortie le 20/01/2027) remplace {SONNET}.", "Prix : les mêmes."]
    assert lignes[2].startswith("Examen réussi, pour 0,") and lignes[2].endswith(" $ :")
    assert lignes[3] == f"- la lecture du règlement et du CCAP : 48 points sur 48 (48 pour {SONNET})"
    assert lignes[-1] == f"Revenir à {SONNET} : {COMMANDE} --ecarter {NOUVEAU}."
    # Le lundi suivant : rien à décider, rien à payer.
    payes = len(ia.appels)
    assert adoption.decider(_catalogue(_version(NOUVEAU))) == [] and len(ia.appels) == payes and len(adoption.decisions()) == 1


def test_une_version_ratee_ne_sert_pas_et_ne_repasse_pas_l_examen(ia, prix):
    _rate(ia)
    avant = _servent()
    assert adoption.decider(_catalogue(_version(NOUVEAU))) == [] and _servent() == avant
    decision, = adoption.decisions()
    assert decision.etat == ECARTEE and decision.examen["issue"] == "echoue"
    lignes = decision.motif.splitlines()
    assert lignes[0].startswith(f"{NOUVEAU} (sortie le 20/01/2027) ne remplace pas {SONNET} : l'examen est raté (0,")
    assert "- la lecture du règlement et du CCAP : elle perd la visite obligatoire" in lignes
    assert lignes[-1] == f"Elle ne le repassera pas d'elle-même. L'adopter quand même : {COMMANDE} --adopter {NOUVEAU}."
    payes = len(ia.appels)
    assert adoption.decider(_catalogue(_version(NOUVEAU))) == [] and len(ia.appels) == payes
    assert adoption.adopter(NOUVEAU, _catalogue(_version(NOUVEAU))[0]) == f"{NOUVEAU} est adoptée à la main."
    assert modeles.modele_pour("MODELE_REDACTION") == NOUVEAU


def test_un_examen_sans_conclusion_l_ecarte_aussi_et_le_dit(ia, prix):
    ia.reponses[SONNET] = {"rc": "Je ne peux pas répondre.", "ccap": "Je ne peux pas répondre."}
    assert adoption.decider(_catalogue(_version(NOUVEAU))) == []
    decision, = adoption.decisions()
    assert decision.etat == ECARTEE and "l'examen ne permet pas de conclure" in decision.motif.splitlines()[0]


@pytest.mark.parametrize("ligne,hausse", [
    (_ligne(NOUVEAU, entree=3, ecriture=3.75), "l'entrée 3,00 $ au lieu de 2,00 $, l'écriture du cache 3,75 $ au lieu de 2,50 $"),
    (_ligne(NOUVEAU, entree=1, sortie=11), "la sortie 11,00 $ au lieu de 10,00 $"),
    (_ligne(NOUVEAU, lecture=0.2), "la lecture du cache 0,20 $ au lieu de 0,10 $"),
    (_ligne(NOUVEAU, condition=" (for prompts up to 200,000 tokens)") + _ligne(NOUVEAU, sortie=20, condition=" (for prompts over 200,000 tokens)"),
     "la sortie au-delà de 200 000 jetons 20,00 $ au lieu de 10,00 $")])
def test_une_version_plus_chere_par_un_seul_de_ses_prix_attend_une_decision(ia, prix, ligne, hausse):
    prix["page"] = _avec(ligne)
    attente, = adoption.decider(_catalogue(_version(NOUVEAU)))
    assert attente.texte == (
        f"{NOUVEAU} (sortie le 20/01/2027) attend une décision : elle coûte plus cher que {SONNET} ({hausse}, par million de jetons). "
        f"L'examiner sans rien changer : {COMMANDE} --examiner {NOUVEAU}. L'adopter : {COMMANDE} --adopter {NOUVEAU}.")
    assert ia.appels == [] and adoption.decisions() == []
    assert adoption.decider(_catalogue(_version(NOUVEAU)))[0].cle == attente.cle, "la même chose d'une semaine à l'autre"
    prix["page"] = _avec(_ligne(NOUVEAU, entree=5, sortie=25))
    assert adoption.decider(_catalogue(_version(NOUVEAU)))[0].cle != attente.cle, "un autre prix se redit"


def test_moins_chere_elle_dit_ce_qu_elle_fait_gagner(ia, prix):
    prix["page"] = _avec(_ligne(NOUVEAU, entree=1.5, sortie=8, lecture=0.075, ecriture=1.875))
    assert adoption.decider(_catalogue(_version(NOUVEAU))) == []
    assert adoption.decisions()[0].motif.splitlines()[1] == (
        "Prix : l'entrée 1,50 $ au lieu de 2,00 $, la sortie 8,00 $ au lieu de 10,00 $, la lecture du cache 0,075 $ au lieu de 0,10 $, "
        "l'écriture du cache 1,875 $ au lieu de 2,50 $.")


def test_les_deux_tranches_de_longueur_de_haiku_se_comparent(ia, prix):
    tranches = [" (for prompts up to 100,000 tokens)", " (for prompts over 100,000 tokens)"]
    basse = _ligne(PETITE, 0.1, 0.5, 0.01, 0.125, tranches[0])
    prix["page"] = _avec(basse, _ligne(PETITE, 0.6, 2.5, 0.05, 0.625, tranches[1]))
    attente, = adoption.decider(_catalogue(_version(PETITE)))
    assert "(l'entrée au-delà de 100 000 jetons 0,60 $ au lieu de 0,50 $, par million de jetons)" in attente.texte
    prix["page"] = _avec(basse, _ligne(PETITE, 0.5, 2.5, 0.05, 0.625, tranches[1]))
    assert adoption.decider(_catalogue(_version(PETITE))) == []
    assert _servent()["MODELE_ANALYSE_RAPIDE"] == _servent()["MODELE_PETIT"] == PETITE and ia.joues(PETITE) == EPREUVES_HAIKU
    assert _servent()["MODELE_REDACTION"] == SONNET and ia.joues(SONNET) == []


@pytest.mark.parametrize("page,raison", [
    (PAGE, f"{_nom(NOUVEAU)} n'y figure pas encore"), (PrixInconnu("la page des tarifs est injoignable (ConnectError)"), "injoignable")])
def test_un_prix_introuvable_attend_le_lundi_suivant(ia, prix, page, raison):
    prix["page"] = page
    attente, = adoption.decider(_catalogue(_version(NOUVEAU)))
    assert raison in attente.texte and attente.texte.endswith("Nouvel essai lundi.") and attente.cle == f"{NOUVEAU}|prix inconnu"
    assert ia.appels == [] and adoption.decisions() == [] and prix["lectures"] == 1, "la page n'est lue qu'une fois, même en panne"
    prix["page"] = _avec(_ligne(NOUVEAU))
    assert adoption.decider(_catalogue(_version(NOUVEAU))) == [] and modeles.versions("sonnet")[0] == NOUVEAU


@pytest.mark.parametrize("qui,cout", [(NOUVEAU, "0,05 $"), (SONNET, "0,11 $")])
def test_une_api_en_panne_ne_decide_de_rien_et_ce_qui_est_paye_est_dit(ia, prix, qui, cout):
    ia.reponses[qui] = {"memoire": _demande_de_trop()}
    attente, = adoption.decider(_catalogue(_version(NOUVEAU)))
    assert f"son examen s'est arrêté ({qui} : l'API est surchargée), après {cout} de dépense." in attente.texte
    assert attente.texte.endswith(f"Nouvel essai lundi. Y renoncer : {COMMANDE} --ecarter {NOUVEAU}.")
    assert adoption.decisions() == [] and modeles.versions("sonnet")[0] == SONNET
    ia.reponses.clear()
    assert adoption.decider(_catalogue(_version(NOUVEAU))) == [] and modeles.versions("sonnet")[0] == NOUVEAU


def test_un_seul_examen_par_famille_la_plus_recente_d_abord(ia, prix):
    prix["page"] = _avec(_ligne(NOUVEAU), _ligne(SUIVANTE))
    catalogue = _catalogue(_version(NOUVEAU), _version(SUIVANTE, "2027-03-02"))
    _rate(ia, SUIVANTE)
    assert adoption.decider(catalogue) == [] and ia.joues(NOUVEAU) == []
    assert adoption.decider(catalogue) == [] and modeles.versions("sonnet")[0] == NOUVEAU, "la précédente a sa chance le lundi d'après"
    assert {d.id: d.etat for d in adoption.decisions()} == {SUIVANTE: ECARTEE, NOUVEAU: ADOPTEE}


def test_une_version_trop_chere_laisse_passer_la_precedente(ia, prix):
    prix["page"] = _avec(_ligne(NOUVEAU), _ligne(SUIVANTE, sortie=15))
    attente, = adoption.decider(_catalogue(_version(NOUVEAU), _version(SUIVANTE, "2027-03-02")))
    assert attente.modele == SUIVANTE and modeles.versions("sonnet")[0] == NOUVEAU


def test_les_deux_familles_le_meme_lundi(ia, prix):
    tranches = [" (for prompts up to 100,000 tokens)", " (for prompts over 100,000 tokens)"]
    prix["page"] = _avec(_ligne(NOUVEAU), _ligne(PETITE, 0.1, 0.5, 0.01, 0.125, tranches[0]), _ligne(PETITE, 0.5, 2.5, 0.05, 0.625, tranches[1]))
    assert adoption.decider(_catalogue(_version(NOUVEAU), _version(PETITE))) == []
    assert set(_servent().values()) == {NOUVEAU, PETITE} and len(adoption.decisions()) == 2


@pytest.mark.parametrize("version", [
    _version(NOUVEAU, "2026-12-20"), _version(NOUVEAU, etat="deprecated"), _version(NOUVEAU, etat="retired"), _version(NOUVEAU, "1970-01-01"),
    _version("claude-opus-5-7"), _version("claude-opus-5-7", famille=""), _version("claude-fable-6")])
def test_ce_qui_n_est_pas_une_version_plus_recente_de_la_famille_n_est_pas_regarde(ia, prix, version):
    prix["page"] = _avec(_ligne(version["id"], 1, 5))
    assert adoption.decider(_catalogue(version)) == [] and ia.appels == [] and adoption.decisions() == []


def test_une_famille_epinglee_n_est_pas_examinee_un_role_epingle_garde_son_modele(ia, prix, monkeypatch):
    for role in modeles.roles_de("sonnet"):
        monkeypatch.setenv(role, SONNET_AVANT)
    assert adoption.decider(_catalogue(_version(NOUVEAU))) == [] and ia.appels == []
    monkeypatch.delenv("MODELE_REDACTION"), monkeypatch.delenv("MODELE_LECTURE_COURTE")
    assert adoption.decider(_catalogue(_version(NOUVEAU))) == []
    assert _servent()["MODELE_REDACTION"] == NOUVEAU and _servent()["MODELE_ANALYSE_FIN"] == SONNET_AVANT
    assert "Épinglé par une variable d'environnement, inchangé : MODELE_ANALYSE_FIN." in adoption.decisions()[0].motif.splitlines()


def test_un_role_force_sur_un_modele_sans_tarif_n_arrete_pas_la_decision(ia, prix, monkeypatch):
    monkeypatch.setenv("MODELE_PETIT", "claude-inconnu")
    assert adoption.decider(_catalogue(_version(NOUVEAU))) == [] and modeles.versions("sonnet")[0] == NOUVEAU


def test_celle_en_service_retiree_la_nouvelle_se_compare_a_celle_qui_a_pris_le_relais(ia, prix):
    assert adoption.decider(_catalogue(_version(NOUVEAU), sans={SONNET})) == []
    assert ia.joues(SONNET) == [] and ia.joues(SONNET_AVANT) == EPREUVES_SONNET
    assert adoption.decisions()[0].motif.startswith(f"{NOUVEAU} (sortie le 20/01/2027) remplace {SONNET_AVANT}.")


def test_aucune_version_de_la_famille_au_catalogue_rien_a_quoi_comparer(ia, prix):
    assert adoption.decider(_catalogue(_version(NOUVEAU), sans={SONNET, SONNET_AVANT, SONNET_ANCIEN})) == [] and ia.appels == []


def test_un_modele_en_service_qui_change_de_prix_est_dit(ia, prix):
    prix["page"] = PAGE.replace("$0.10 / MTok<sup>2</sup> | $10 / MTok |", "$0.10 / MTok<sup>2</sup> | $12 / MTok |", 1)
    attente, = adoption.decider(_catalogue())
    assert attente.modele == SONNET and attente.texte == (
        f"Le prix de {SONNET} a changé : la sortie 12,00 $ au lieu de 10,00 $, par million de jetons. Les coûts et les plafonds d'IA comptent "
        "encore l'ancien : corriger sa fiche dans config/modeles_ia.py.")
    # Adoptée ici, sa fiche se remet au prix du jour par la commande.
    prix["page"] = _avec(_ligne(NOUVEAU))
    adoption.decider(_catalogue(_version(NOUVEAU)))
    prix["page"] = _avec(_ligne(NOUVEAU, sortie=8))
    attente, = adoption.decider(_catalogue(_version(NOUVEAU)))
    assert attente.texte.endswith(f"comptent encore l'ancien : la remettre au prix du jour avec {COMMANDE} --adopter {NOUVEAU}.")
    adoption.adopter(NOUVEAU, _catalogue(_version(NOUVEAU))[0])
    assert modeles.tarif(NOUVEAU).sortie == 8 and adoption.decider(_catalogue(_version(NOUVEAU))) == []


def test_un_prix_illisible_pour_un_modele_en_service_ne_se_dit_qu_au_journal(ia, prix, caplog):
    prix["page"] = PrixInconnu("la page des tarifs a répondu 503")
    assert adoption.decider(_catalogue()) == [] and prix["lectures"] == 1
    assert "la page des tarifs a répondu 503" in caplog.text


def test_une_base_en_panne_se_voit_avant_tout_appel_payant(ia, prix, monkeypatch):
    def panne():
        raise OperationalError("select", {}, Exception("connexion refusée"))
    monkeypatch.setattr(adoption, "SessionLocal", panne)
    with pytest.raises(OperationalError):
        adoption.decider(_catalogue(_version(NOUVEAU)))
    assert ia.appels == []


# ── À la main ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_ecarter_puis_reprendre_la_version_du_fichier(db_session):
    assert adoption.ecarter(SONNET) == f"{SONNET} est écartée à la main." and modeles.modele_pour("MODELE_REDACTION") == SONNET_AVANT
    assert adoption.adopter(SONNET) == f"{SONNET} est adoptée à la main." and modeles.modele_pour("MODELE_REDACTION") == SONNET
    ligne, = db_session.query(VersionIA).all()
    assert (ligne.etat, ligne.fiche, ligne.famille) == (ADOPTEE, None, "sonnet")


def test_adopter_une_plus_ancienne_dit_laquelle_sert_toujours(db_session):
    assert adoption.adopter(SONNET_AVANT) == (
        f"{SONNET_AVANT} est adoptée à la main. {SONNET}, plus récente, sert toujours : l'écarter pour revenir à {SONNET_AVANT}.")


def test_ecarter_garde_la_fiche_et_l_examen(ia, prix):
    adoption.decider(_catalogue(_version(NOUVEAU)))
    adoption.ecarter(NOUVEAU)
    decision, = adoption.decisions()
    assert decision.etat == ECARTEE and decision.examen["issue"] == "reussi" and modeles.tarif(NOUVEAU).sortie == 10
    assert modeles.modele_pour("MODELE_REDACTION") == SONNET
    assert adoption.decider(_catalogue(_version(NOUVEAU))) == [], "écartée à la main, elle n'est plus examinée"


@pytest.mark.parametrize("version", [
    None, _version(NOUVEAU, etat="retired"), _version(NOUVEAU, "1970-01-01"), _version(NOUVEAU, famille="opus"), _version(NOUVEAU, famille="fable")])
def test_ce_qui_ne_peut_pas_servir_ne_s_adopte_pas(prix, db_session, version):
    with pytest.raises(adoption.Refusee, match="ne peut pas servir"):
        adoption.adopter(NOUVEAU, version and veille_modeles._fiche(version))
    assert adoption.decisions() == []


def test_sans_prix_sur_la_page_officielle_rien_ne_s_adopte(prix, db_session):
    prix["page"] = PAGE
    with pytest.raises(PrixInconnu):
        adoption.adopter(NOUVEAU, _catalogue(_version(NOUVEAU))[0])
    assert adoption.decisions() == []


def test_la_derniere_version_d_une_famille_ne_s_ecarte_pas(db_session):
    adoption.ecarter(HAIKU_AVANT)
    with pytest.raises(adoption.Refusee, match=f"{HAIKU} est la seule version de la famille haiku"):
        adoption.ecarter(HAIKU)
    with pytest.raises(adoption.Refusee, match="ni une version de Synorix"):
        adoption.ecarter("claude-opus-5-6", "opus")
    assert [d.id for d in adoption.decisions()] == [HAIKU_AVANT] and modeles.modele_pour("MODELE_PETIT") == HAIKU


# ── L'e-mail du lundi ─────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def lundi(ia, prix, boite, monkeypatch):  # noqa: F811
    """Le passage du lundi, l'adoption allumée : `lundi(*nouveaux modèles)` rend son bilan ; `lundi.boite`, les e-mails partis."""
    monkeypatch.setattr(get_settings(), "MODELES_ADOPTION_AUTO", True)

    def passer(*nouvelles):
        return veille_modeles.passage_hebdomadaire(FauxClient(_api(*nouvelles)), memoire=passer.memoire)
    passer.memoire, passer.boite, passer.ia = FausseMemoire(), boite, ia
    return passer


def test_l_adoption_se_lit_dans_l_e_mail_avec_le_constat_a_jour(lundi):
    bilan = lundi(_version(NOUVEAU))
    assert bilan == {"decisions": [f"{NOUVEAU} adoptee"], "en_attente": [], "candidats": 0, "nouveaux": [], "a_traiter": [], "email": True}
    (_, sujet, corps), = lundi.boite
    assert sujet == f"Synorix, modèles d'IA : {NOUVEAU} adoptée"
    assert corps.startswith("Décidé le ") and f"{NOUVEAU} (sortie le 20/01/2027) remplace {SONNET}." in corps.splitlines()[0]
    assert f"- MODELE_REDACTION : {NOUVEAU} (Claude Sonnet 5.7, sorti le 20/01/2027), actif" in corps, "le constat montre celle qui sert"
    assert "Aucun modèle plus récent" in corps and "!" not in sujet + corps
    payes = len(lundi.ia.appels)
    assert lundi(_version(NOUVEAU))["email"] is False and len(lundi.boite) == 1 and len(lundi.ia.appels) == payes


def test_un_e_mail_non_parti_se_redit_sans_repayer_l_examen(lundi, monkeypatch):
    monkeypatch.setattr(get_settings(), "SMTP_HOST", "", raising=False)
    assert lundi(_version(NOUVEAU))["email"] is False and lundi.boite == []
    monkeypatch.setattr(get_settings(), "SMTP_HOST", "smtp.exemple.test", raising=False)
    payes = len(lundi.ia.appels)
    assert lundi(_version(NOUVEAU))["decisions"] == [f"{NOUVEAU} adoptee"] and len(lundi.ia.appels) == payes
    assert lundi.boite[0][1] == f"Synorix, modèles d'IA : {NOUVEAU} adoptée"


def test_une_decision_prise_a_la_main_est_dite_au_passage_suivant(lundi):
    adoption.ecarter(SONNET)
    assert lundi()["decisions"] == [f"{SONNET} ecartee"]
    assert f"{SONNET} est écartée à la main." in lundi.boite[0][2]
    adoption.adopter(SONNET)
    assert lundi()["decisions"] == [f"{SONNET} adoptee"], "la décision inverse est une autre décision"
    assert lundi()["email"] is False


def test_une_version_ecartee_n_est_pas_dite_aussi_comme_un_nouveau_modele(lundi):
    _rate(lundi.ia)
    bilan = lundi(_version(NOUVEAU), _version("claude-opus-5-7"))
    assert bilan["decisions"] == [f"{NOUVEAU} ecartee"] and bilan["nouveaux"] == ["claude-opus-5-7"] and bilan["candidats"] == 2
    assert lundi.boite[0][1] == f"Synorix, modèles d'IA : {NOUVEAU} écartée, 1 nouveau modèle"
    assert "Jamais signalés jusqu'ici : claude-opus-5-7.\n" in lundi.boite[0][2]
    assert lundi(_version(NOUVEAU), _version("claude-opus-5-7"))["email"] is False


def test_un_examen_interrompu_est_redit_chaque_lundi_il_coute_a_chaque_fois(lundi, monkeypatch):
    lundi.ia.reponses[NOUVEAU] = {"memoire": _demande_de_trop()}
    for jour in (1, 8):
        monkeypatch.setattr(adoption, "datetime", SimpleNamespace(utcnow=lambda jour=jour: datetime(2027, 2, jour, 6)))
        assert lundi(_version(NOUVEAU))["email"] is True
    assert len(lundi.boite) == 2 and adoption.decisions() == []


def test_ce_qui_attend_est_dit_une_fois(lundi, prix):
    prix["page"] = PAGE
    bilan = lundi(_version(NOUVEAU))
    assert bilan["decisions"] == bilan["nouveaux"] == [] and len(bilan["en_attente"]) == 1 and bilan["email"] is True
    assert lundi.boite[0][1] == "Synorix, modèles d'IA : 1 point en attente"
    assert lundi.boite[0][2].startswith(f"{NOUVEAU} (sortie le 20/01/2027) attend : son prix ne se lit pas")
    bilan = lundi(_version(NOUVEAU))
    assert bilan["email"] is False and len(bilan["en_attente"]) == 1, "au bilan chaque semaine, dans la boîte une fois"
    prix["page"] = _avec(_ligne(NOUVEAU))
    assert lundi(_version(NOUVEAU))["decisions"] == [f"{NOUVEAU} adoptee"]


def test_l_adoption_eteinte_la_veille_signale_seulement(lundi, monkeypatch):
    monkeypatch.setattr(get_settings(), "MODELES_ADOPTION_AUTO", False)
    bilan = lundi(_version(NOUVEAU))
    assert bilan["nouveaux"] == [NOUVEAU] and bilan["decisions"] == bilan["en_attente"] == [] and lundi.ia.appels == []


def test_une_erreur_imprevue_dans_la_decision_n_arrete_pas_la_veille(lundi, monkeypatch, caplog):
    monkeypatch.setattr(adoption, "decider", lambda catalogue: 1 / 0)
    bilan = lundi(_version("claude-opus-5-7"))
    assert bilan["nouveaux"] == ["claude-opus-5-7"] and "erreur imprévue" in bilan["en_attente"][0] and bilan["email"] is True
    assert "ZeroDivisionError" in caplog.text and lundi(_version("claude-opus-5-7"))["email"] is False


def test_la_table_illisible_la_veille_parle_quand_meme(lundi, monkeypatch):
    def panne():
        raise OperationalError("select", {}, Exception("connexion refusée"))
    monkeypatch.setattr(adoption, "SessionLocal", panne)
    bilan = lundi(_version("claude-opus-5-7"))
    assert bilan["decisions"] == [] and bilan["nouveaux"] == ["claude-opus-5-7"] and bilan["email"] is True and lundi.ia.appels == []


# ── Les commandes ─────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def commande(ia, prix, monkeypatch, capsys):
    """`commande("--examiner", …, reponse="OUI")` rend (code de sortie, ce qui est affiché) ; `commande.api` : ce que l'API liste."""
    def lancer(*options, reponse="OUI"):
        client = lancer.client = FauxClient(lancer.api)
        monkeypatch.setattr(veille_modeles, "_client", lambda: client)
        code = _script().main(list(options), demander=lambda question: print(question) or reponse)
        sorties = capsys.readouterr()
        return code, sorties.out + sorties.err
    lancer.api, lancer.ia = _api(_version(NOUVEAU)), ia
    return lancer


def test_sans_option_le_constat_et_les_decisions_sans_rien_changer(commande, monkeypatch):
    code, texte = commande()
    assert code == 0 and "Modèles configurés" in texte and "Décisions" not in texte and texte.endswith("Cette commande n'a rien changé.\n")
    adoption.ecarter(SONNET)
    monkeypatch.setattr(modeles, "_dernier_etat", modeles._EnService())        # la commande est un autre processus que l'API
    code, texte = commande()
    assert "Décisions, la dernière d'abord\n- " in texte and f" : {SONNET} est écartée à la main.\n" in texte
    assert f"- MODELE_REDACTION : {SONNET_AVANT} (" in texte
    assert commande.ia.appels == [] and len(adoption.decisions()) == 1


def test_examiner_compare_affiche_et_ne_change_rien(commande):
    code, texte = commande("--examiner", NOUVEAU)
    assert code == 0 and "Taper OUI" in texte and "Réussi : aussi bien au moins que la version en service." in texte
    assert f"- la rédaction du mémoire : 10 points sur 10 (10 pour {SONNET})" in texte and "Coût : 0,1" in texte
    assert f"L'adopter : {COMMANDE} --adopter {NOUVEAU}." in texte
    assert commande.ia.joues(NOUVEAU) == commande.ia.joues(SONNET) == EPREUVES_SONNET
    assert adoption.decisions() == [] and _servent()["MODELE_REDACTION"] == SONNET


def test_examiner_une_version_moins_bonne_rend_1_et_dit_pourquoi(commande):
    _rate(commande.ia)
    code, texte = commande("--examiner", NOUVEAU, "--oui")
    assert code == 1 and "Taper OUI" not in texte and "Raté :\n- la lecture du règlement et du CCAP : elle perd " in texte
    assert "elle perd la visite obligatoire\n" in texte and "Rien n'a été changé." in texte
    assert adoption.decisions() == []


@pytest.mark.parametrize("reponse", ["", "non", "oui"])
def test_sans_confirmation_aucun_appel_payant(commande, reponse):
    code, texte = commande("--examiner", NOUVEAU, reponse=reponse)
    assert code == 0 and texte.endswith("Rien n'a été lancé.\n") and commande.ia.appels == []


def test_examiner_la_version_en_service_la_note_seule(commande):
    code, texte = commande("--examiner", HAIKU, "--oui")
    assert code == 0 and commande.ia.joues(HAIKU) == EPREUVES_HAIKU and "les repasse à côté" not in texte
    assert "- la lecture du CCTP : 86 points sur 86\n" in texte and len(commande.ia.appels) == len(EPREUVES_HAIKU)


def test_examiner_un_modele_d_une_autre_famille_sur_les_etapes_d_une_famille(commande, prix):
    opus = "claude-opus-5-7"
    commande.api, prix["page"] = _api(_version(opus)), _avec(_ligne(opus, 4, 20, 0.2, 5))
    code, texte = commande("--examiner", opus)
    assert code == 2 and "préciser --famille sonnet ou haiku" in texte and commande.ia.appels == []
    code, texte = commande("--examiner", opus, "--famille", "sonnet")
    assert code == 1 and commande.ia.joues(opus) == EPREUVES_SONNET and "les mêmes demandes coûtent 2,0 fois plus cher" in texte


@pytest.mark.parametrize("options,dit", [
    (["--examiner", "claude-sonnet-9"], "claude-sonnet-9 est inconnu de l'API."), (["--adopter", "claude-sonnet-9"], "claude-sonnet-9 est inconnu de l'API."),
    (["--ecarter", "claude-sonnet-9"], "claude-sonnet-9 est inconnu de l'API."), (["--examiner", SUIVANTE], "rien n'a été fait"),
    (["--adopter", SUIVANTE], "Claude Sonnet 5.8 n'y figure pas encore"), (["--adopter", "claude-opus-5-7"], "ne peut pas servir"),
    (["--ecarter", "claude-opus-5-7"], "ni une version de Synorix")])
def test_un_geste_impossible_rend_2_et_dit_pourquoi(commande, options, dit):
    commande.api = _api(_version(SUIVANTE), _version("claude-opus-5-7"))
    code, texte = commande(*options)
    assert code == 2 and dit in texte and "Traceback" not in texte and commande.ia.appels == [] and adoption.decisions() == []


def test_un_examen_arrete_rend_2_et_dit_ce_qu_il_a_coute(commande):
    commande.ia.reponses[NOUVEAU] = {"memoire": _demande_de_trop()}
    code, texte = commande("--examiner", NOUVEAU)
    assert code == 2 and f"L'examen s'est arrêté : {NOUVEAU} : l'API est surchargée. Dépensé : 0,05 $." in texte


def test_adopter_puis_revenir_en_arriere(commande, monkeypatch):
    monkeypatch.setenv("MODELE_LECTURE_COURTE", SONNET_AVANT)
    code, texte = commande("--adopter", NOUVEAU)
    assert code == 0 and commande.ia.appels == [] and texte.splitlines() == [
        f"{NOUVEAU} est adoptée à la main.", "Servent maintenant, partout en une minute :", f"- MODELE_ANALYSE_FIN : {NOUVEAU}",
        f"- MODELE_ANALYSE_RAPIDE : {HAIKU}", f"- MODELE_LECTURE_COURTE : {SONNET_AVANT}, épinglé par MODELE_LECTURE_COURTE",
        f"- MODELE_REDACTION : {NOUVEAU}", f"- MODELE_PETIT : {HAIKU}"]
    code, texte = commande("--ecarter", NOUVEAU)
    assert code == 0 and f"- MODELE_REDACTION : {SONNET}" in texte.splitlines()
    assert commande.client.appels == [], "un retour arrière ne dépend pas de l'API"


def test_le_cout_d_un_journal_compte_au_prix_de_la_version_adoptee(prix, db_session, monkeypatch, tmp_path, capsys):
    from scripts import couts_journal
    prix["page"] = _avec(_ligne(NOUVEAU, sortie=9))
    adoption.adopter(NOUVEAU, _catalogue(_version(NOUVEAU))[0])
    monkeypatch.setattr(modeles, "_dernier_etat", modeles._EnService())        # la commande est un autre processus
    monkeypatch.setattr(modeles, "_a_relire_apres", 0.0)
    journal = tmp_path / "api.log"
    journal.write_text(f"jetons etape=essai modele={NOUVEAU} entree=0 cache_lecture=0 cache_ecriture=0 sortie=1000000\n")
    assert couts_journal.main([str(journal)]) == 0 and "TOTAL : 9.000 $" in capsys.readouterr().out


def test_une_version_du_fichier_se_reprend_sans_reseau(commande, prix):
    adoption.ecarter(SONNET)
    code, texte = commande("--adopter", SONNET)
    assert code == 0 and commande.client.appels == [] and prix["lectures"] == 0 and _servent()["MODELE_REDACTION"] == SONNET


def test_ecarter_une_version_jamais_vue_evite_son_examen(commande):
    code, _ = commande("--ecarter", NOUVEAU)
    assert code == 0 and adoption.decider(_catalogue(_version(NOUVEAU))) == [] and commande.ia.appels == []
    assert _servent()["MODELE_REDACTION"] == SONNET


def test_la_base_en_panne_rend_2_sans_trace(commande, monkeypatch):
    def panne():
        raise OperationalError("insert", {}, Exception("mot de passe refusé"))
    monkeypatch.setattr(adoption, "SessionLocal", panne)
    code, texte = commande("--ecarter", SONNET)
    assert code == 2 and "La base n'a pas répondu" in texte and "mot de passe" not in texte and "Traceback" not in texte
