"""
Tests C18 — Synorix Score go/no-go (déterministe, 0 € API, 0 LLM).

Croisement factuel : données extraites du DCE × profil org (Mon entreprise
+ coffre-fort). Chaque composante = statut ok/warning/ko/non_evaluable +
explication + source. Profil incomplet → non_evaluable NEUTRE (exclue du
score, jamais pénalisante à tort) avec action « compléter mon profil ».
Jamais de commentaire prix.
"""
from datetime import date, timedelta

import pytest



class _Req:
    def __init__(self, text, source_document="RC.pdf", source_page=3):
        self.exigence_text = text
        self.source_document = source_document
        self.source_page = source_page


class _VaultDoc:
    def __init__(self, doc_type, status="valid", file_name=None):
        self.type = doc_type
        self.status = status
        self.id = f"doc-{doc_type}"
        self.file_name = file_name or f"{doc_type} 2112.pdf"


class _Cfg:
    def __init__(self, ca=None):
        self.chiffre_affaires = ca


def _cf(remise=None):
    return {
        "date_limite_remise": {"value": {"date": remise, "heure": None} if remise else None, "source": None},
        "penalites": {"value": None, "source": None},
    }


FUTURE_30 = (date.today() + timedelta(days=30)).isoformat()
FUTURE_5 = (date.today() + timedelta(days=5)).isoformat()

CA_REQ = _Req("Chiffre d'affaires annuel minimum exigé : 600 000 € HT sur les trois derniers exercices.")
QUALIBAT_REQ = _Req("Le candidat devra justifier de la qualification QUALIBAT 2112 ou équivalente.")


def _build(reqs=(), cfg=None, vault=(), criteres=None, cf=None, infos=None):
    from services.synorix_score import build_score
    return build_score(
        memoire_config=cfg,
        vault_docs=list(vault),
        compliance_items=list(reqs),
        criteres_jugement=criteres,
        critical_fields=cf or _cf(FUTURE_30),
        infos_marche=infos or {},
    )


def _comp(result, cid):
    return next(c for c in result["composantes"] if c["id"] == cid)


# ─── Composante CA ───────────────────────────────────────────────────────────

def test_ca_sufficient():
    result = _build(reqs=[CA_REQ], cfg=_Cfg([{"annee": "2025", "montant": "1 200 000"}]))
    comp = _comp(result, "ca")
    assert comp["statut"] == "ok"
    assert "600 000" in comp["explication"]
    assert comp["source"]["document"] == "RC.pdf"


def test_ca_insufficient():
    result = _build(reqs=[CA_REQ], cfg=_Cfg([{"annee": "2025", "montant": "300 000"}]))
    assert _comp(result, "ca")["statut"] == "ko"


def test_ca_not_required_by_rc():
    result = _build(reqs=[_Req("Fournir une attestation URSSAF.")], cfg=_Cfg())
    comp = _comp(result, "ca")
    assert comp["statut"] == "ok"
    assert "n'exige pas" in comp["explication"].lower()


def test_ca_required_but_profile_empty_is_neutral():
    """Profil sans CA → non évaluable, JAMAIS pénalisant, action proposée."""
    result = _build(reqs=[CA_REQ], cfg=_Cfg(None))
    comp = _comp(result, "ca")
    assert comp["statut"] == "non_evaluable"
    assert comp["action"] == "completer_profil"


def test_ca_rule_one_and_half_times_montant():
    """« CA ≥ 1,5 fois le montant » sans chiffre explicite → 1,5 × montant estimé."""
    req = _Req("Le chiffre d'affaires devra être au moins égal à 1,5 fois le montant du marché.")
    result = _build(
        reqs=[req], cfg=_Cfg([{"annee": "2025", "montant": "700 000"}]),
        infos={"montant_estime": "500 000 € HT"},
    )
    comp = _comp(result, "ca")
    assert comp["statut"] == "warning"  # 700k < 750k exigé mais ≥ 80 %


# ─── Composante qualifications ───────────────────────────────────────────────

def test_qualification_held():
    result = _build(reqs=[QUALIBAT_REQ], vault=[_VaultDoc("qualibat", "valid")])
    assert _comp(result, "qualifications")["statut"] == "ok"


def test_qualification_missing():
    result = _build(reqs=[_Req("Le candidat devra justifier de la qualification QUALIBAT 2112.")], vault=[_VaultDoc("urssaf", "valid")])
    comp = _comp(result, "qualifications")
    assert comp["statut"] == "ko"
    assert "qualibat" in comp["explication"].lower()


def test_qualification_expired_is_warning():
    result = _build(reqs=[QUALIBAT_REQ], vault=[_VaultDoc("qualibat", "expired")])
    assert _comp(result, "qualifications")["statut"] == "warning"


SS3_REQ = _Req("Le personnel intervenant aura une habilitation amiante SS3.")
SS4_REQ = _Req("Le personnel intervenant aura une habilitation amiante SS4.")
LES_DEUX = _Req("Personnel habilité amiante sous-section 3 et 4.")


@pytest.mark.parametrize("demandes, fichier, statut, dit, tu", [
    ([SS3_REQ], "amiante_ss4.pdf", "ko", "Amiante SS3", "SS4"),                     # le retrait n'est pas l'intervention
    ([SS3_REQ], "Attestation_amiante_SS3.pdf", "ok", "Amiante SS3", "SS4"),
    ([SS4_REQ], "Attestation_amiante_SS3.pdf", "ko", "Amiante SS4", "SS3"),
    ([SS4_REQ], "amiante.pdf", "ok", "Amiante SS4", "SS3"),
    ([LES_DEUX], "amiante_ss3_ss4.pdf", "ok", "Amiante SS3, Amiante SS4", "pas encore"),
    ([_Req("Formation à la prévention du risque amiante exigée.")], "amiante.pdf", "ok", "Amiante SS4", "SS3"),
    ([_Req("Disposer de la compétence de dépollution plomb.")], "urssaf.pdf", "ko", "Dépollution plomb", "Amiante"),      # aucun certificat d'État : son nom le dit
    ([_Req("Justifier de son habilitation à intervenir en contexte plomb.")], "Attestation_formation_plomb.pdf", "ok", "Dépollution plomb", "Amiante"),
    ([_Req("Voir la sous-section 3.2 du CCTP.")], "amiante.pdf", "ok", "Aucune qualification", "SS3"),
])
def test_l_amiante_se_dit_par_sa_sous_section(demandes, fichier, statut, dit, tu):
    comp = _comp(_build(reqs=demandes, vault=[_VaultDoc("amiante_ss4", "valid", fichier)]), "qualifications")
    assert comp["statut"] == statut and dit in comp["explication"] and tu not in comp["explication"]


def test_une_ss3_a_renouveler_se_dit():
    comp = _comp(_build(reqs=[SS3_REQ], vault=[_VaultDoc("amiante_ss4", "expired", "amiante SS3.pdf")]), "qualifications")
    assert comp["statut"] == "warning" and "Amiante SS3" in comp["explication"]


def test_qualification_empty_vault_is_neutral():
    """Coffre-fort totalement vide → non évaluable (pas de faux négatif)."""
    result = _build(reqs=[QUALIBAT_REQ], vault=[])
    comp = _comp(result, "qualifications")
    assert comp["statut"] == "non_evaluable"
    assert comp["action"] == "completer_profil"


def test_no_qualification_required():
    for texte in ("Fournir un KBIS.", "Compteurs mesurant les tensions et la puissance efficaces."):
        assert _comp(_build(reqs=[_Req(texte)]), "qualifications")["explication"] == "Aucune qualification spécifique exigée dans le DCE.", texte


# ─── 1.7 : aucun critère de prix ─────────────────────────────────────────────

def test_aucun_critere_de_prix():
    """La fiche de décision ne juge jamais le poids du prix (règle produit)."""
    criteres = [{"nom": "Prix", "poids": 80}, {"nom": "Valeur technique", "poids": 20}]
    result = _build(criteres=criteres, cf=_cf(FUTURE_30))
    assert "ponderation" not in {c["id"] for c in result["composantes"]}
    for comp in result["composantes"]:
        assert "prix" not in (comp["explication"] or "").lower()


# ─── Composante délai restant ────────────────────────────────────────────────

def test_delai_comfortable():
    assert _comp(_build(cf=_cf(FUTURE_30)), "delai")["statut"] == "ok"


def test_delai_short_is_ko():
    assert _comp(_build(cf=_cf(FUTURE_5)), "delai")["statut"] == "ko"


def test_delai_unknown_neutral():
    assert _comp(_build(cf=_cf(None)), "delai")["statut"] == "non_evaluable"


# ─── Composante pénalités ────────────────────────────────────────────────────

def test_heavy_penalties_flagged():
    cf = _cf(FUTURE_30)
    cf["penalites"] = {"value": {"retard": "2 000 € HT/jour", "plafond": None}, "source": None}
    comp = _comp(_build(cf=cf), "penalites")
    assert comp["statut"] == "warning"


def test_capped_moderate_penalties_ok():
    cf = _cf(FUTURE_30)
    cf["penalites"] = {"value": {"retard": "200 € HT/jour", "plafond": "10 % du montant"}, "source": None}
    assert _comp(_build(cf=cf), "penalites")["statut"] == "ok"


# ─── Agrégation + verdict ────────────────────────────────────────────────────

def test_all_green_is_go():
    result = _build(
        reqs=[CA_REQ, QUALIBAT_REQ],
        cfg=_Cfg([{"annee": "2025", "montant": "1 200 000"}]),
        vault=[_VaultDoc("qualibat", "valid")],
        criteres=[{"nom": "Prix", "poids": 40}, {"nom": "Technique", "poids": 60}],
        cf=_cf(FUTURE_30),
    )
    assert result["score"] == 100
    assert result["verdict"] == "go"


def test_non_evaluable_components_excluded_from_score():
    """Un profil vide ne doit pas dégrader le score : composantes exclues."""
    result = _build(
        reqs=[CA_REQ, QUALIBAT_REQ], cfg=_Cfg(None), vault=[],
        criteres=[{"nom": "Prix", "poids": 40}, {"nom": "Technique", "poids": 60}],
        cf=_cf(FUTURE_30),
    )
    # ca + qualifications non évaluables, pénalités sans montant relevé ; delai ok
    assert result["score"] == 100
    assert result["verdict"] == "go"
    assert sum(1 for c in result["composantes"] if c["statut"] == "non_evaluable") == 3


def test_mixed_gives_vigilance_or_nogo():
    result = _build(
        reqs=[CA_REQ, QUALIBAT_REQ],
        cfg=_Cfg([{"annee": "2025", "montant": "300 000"}]),   # ko
        vault=[_VaultDoc("qualibat", "expired")],               # warning
        criteres=[{"nom": "Prix", "poids": 80}, {"nom": "Technique", "poids": 20}],  # ko
        cf=_cf(FUTURE_30),                                      # delai ok
    )
    assert result["verdict"] in ("vigilance", "no_go")
    assert result["score"] < 70


def test_never_comments_price():
    result = _build(
        reqs=[CA_REQ], cfg=_Cfg([{"annee": "2025", "montant": "1 200 000"}]),
        criteres=[{"nom": "Prix", "poids": 80}, {"nom": "Technique", "poids": 20}],
    )
    forbidden = ["votre prix", "chiffrage", "marge", "baissez", "augmentez"]
    for comp in result["composantes"]:
        text = (comp["explication"] or "").lower()
        for word in forbidden:
            assert word not in text


# ─── Endpoint ────────────────────────────────────────────────────────────────

def test_endpoint_synorix_score(client, db_session, test_org):
    from models.project import Project
    from models.compliance_item import ComplianceItem

    p = Project(
        id="proj-c18", organization_id=test_org.id, name="Gueux", selected_lot="lot1",
        criteres_jugement=[{"nom": "Prix", "poids": 40}, {"nom": "Technique", "poids": 60}],
        critical_fields={"lot1": _cf(FUTURE_30)},
    )
    db_session.add(p)
    db_session.add(ComplianceItem(
        project_id="proj-c18", exigence_text=CA_REQ.exigence_text,
        source_document="RC.pdf", source_page=3, category="candidature",
    ))
    db_session.commit()

    resp = client.get("/api/projects/proj-c18/synorix-score")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["verdict"] in ("go", "vigilance", "no_go")
    assert {c["id"] for c in body["composantes"]} == {
        "ca", "qualifications", "delai", "penalites",
    }


def _certificat(nom, texte="Fournir le certificat de qualification ou un équivalent."):
    demande = _Req(texte)
    demande.piece = {"type": "qualification", "nom": nom, "quand": "depot", "si": None}
    return demande


PAYSAGES = [_certificat("Certificat Aménagements paysagers - confirmé ou équivalent"), _certificat("Certificat « Entretien d'aménagements paysagers confirmé », ou un équivalent")]


def test_un_certificat_sans_marque_est_nomme_par_son_intitule():
    """Le règlement demandait deux certificats de paysagiste et un Qualibat : l'écran ne parlait que du Qualibat."""
    dit = _comp(_build(reqs=[*PAYSAGES, QUALIBAT_REQ], vault=[_VaultDoc("qualibat", "valid")]), "qualifications")
    assert "Aménagements paysagers - confirmé, Entretien d'aménagements paysagers confirmé. Pas encore dans votre coffre-fort." in dit["explication"]
    ferme = _comp(_build(reqs=[_certificat("Certification Soudage sur site","Le candidat produit sa certification.")], vault=[_VaultDoc("urssaf")]), "qualifications")
    assert ferme["statut"] == "ko" and ferme["explication"] == "Qualification exigée, pas encore dans votre coffre-fort : Soudage sur site."


def test_le_certificat_d_entretien_n_est_pas_celui_de_creation():
    entretien, creation = (_VaultDoc("autre", file_name=f"{nom} confirmé 2027.pdf") for nom in ("Entretien d'aménagements paysagers", "Aménagements paysagers"))
    def dit(*coffre):
        return _comp(_build(reqs=PAYSAGES, vault=coffre), "qualifications")["explication"]
    assert dit(entretien).startswith("Qualification demandée, ou un équivalent") and ": Aménagements paysagers - confirmé." in dit(entretien)
    assert "Entretien d'aménagements paysagers confirmé" in dit(creation) and "Aménagements paysagers - confirmé" not in dit(creation)
    assert dit(creation, entretien).startswith("Toutes les qualifications demandées sont dans votre coffre-fort")


@pytest.mark.parametrize("nom", ["Certificats de qualification professionnelle", "Certificats et qualifications demandés à l'article 9", "Qualifications du sous-traitant",
                                 "Certification ou qualification professionnelle en lien avec le marché", "Certificats de qualification professionnelle ou équivalent"])
def test_un_certificat_sans_intitule_ne_nomme_rien(nom):
    dit = _comp(_build(reqs=[_certificat(nom)], vault=[_VaultDoc("urssaf")]), "qualifications")
    assert dit["explication"] == "Le dossier demande vos certificats de qualification, sans en nommer un en particulier."


@pytest.mark.parametrize("texte", ["Solins en plomb doux, conformes à la certification du fabricant.", "Éliminer les déchets de plomb dans une filière habilitée.",
                                   "Attestation de compétence du soudeur ; plomb fourni par l'entreprise.",
                                   "Qualification du couvreur pour les ouvrages en plomb doux."])
def test_le_plomb_d_un_ouvrage_ne_demande_aucune_competence(texte):
    assert "plomb" not in _comp(_build(reqs=[_Req(texte)], vault=[_VaultDoc("urssaf")]), "qualifications")["explication"].lower()
