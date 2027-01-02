"""
Tests C19 — traduction trésorerie du CCAP (déterministe, 0 € API).

Le service LIT le contrat et le traduit en clair (langage patron).
RÈGLE ABSOLUE : jamais de commentaire sur le prix de l'utilisateur, jamais
de conseil de chiffrage — uniquement les faits du CCAP.
Champ absent du DCE → ligne omise (pas de « non trouvé »).
"""
import pytest


CCAP_TEXT = """
CCAP — Commune de Gueux

Article 3.1 — Avance
Une avance de 5 % est accordée au titulaire lorsque le montant du marché
est supérieur à 50 000 € HT.

Article 3.4 — Délai de paiement
Le délai global de paiement est de 30 jours.

Article 3.5 — Retenue de garantie
Une retenue de garantie de 5 % est appliquée. Elle peut être remplacée
par une garantie à première demande.

Article 4.3 — Pénalités de retard
Pénalité de 500 € HT par jour calendaire de retard, plafonnée à 10 %
du montant du marché.

Article 3.6 — Révision des prix
Les prix sont révisables par application de la formule P = P0 (0,15 + 0,85 BT01/BT01o).
"""

INFOS_MARCHE = {
    "conditions_paiement": {"delai_jours": 30, "avance_pct": 5, "acomptes": "mensuels"},
    "retenue_garantie_pct": 5,
    "caution_remplacante": True,
    "penalites_retard": "500 € HT/jour",
}


class _Doc:
    def __init__(self, file_name, doc_type, text):
        self.file_name = file_name
        self.type = doc_type
        self.extracted_text = text


DOCS = [_Doc("CCAP_Gueux.pdf", "ccap", CCAP_TEXT)]


@pytest.fixture
def lignes():
    from services.tresorerie import build_tresorerie
    return build_tresorerie(INFOS_MARCHE, DOCS)


def _by_id(lignes, lid):
    matches = [l for l in lignes if l["id"] == lid]
    return matches[0] if matches else None


# ─── Valeurs correctes sur le CCAP Gueux ─────────────────────────────────────

def test_avance(lignes):
    ligne = _by_id(lignes, "avance")
    assert ligne is not None
    assert "5 %" in ligne["valeur"]
    assert ligne["source"] is not None
    assert ligne["source"]["document"] == "CCAP_Gueux.pdf"


def test_delai_paiement(lignes):
    ligne = _by_id(lignes, "delai_paiement")
    assert ligne is not None
    assert "30 jours" in ligne["valeur"]


def test_retenue_garantie_with_caution(lignes):
    ligne = _by_id(lignes, "retenue_garantie")
    assert ligne is not None
    assert "5 %" in ligne["valeur"]
    assert "caution" in ligne["explication"].lower() or "garantie" in ligne["explication"].lower()


BAREME = ("Variation des prix : révisables. Pénalités de retard P = V x R / 1000\n\n8.1 Pénalités\nPénalité pour retard. Le titulaire subit, par jour de retard, une "
          "pénalité calculée selon le barème suivant :\nMontant initial du marché / Montant de la pénalité par jour\n  • Jusqu'à 49 999,99 € = 150 €\n"
          "  • 50 000.00 € à 199 999.99 € = 300 €\n  • 200 000.00 € et plus = 1 000 €\nPour non-respect du tri, une pénalité de 90 euros par jour de retard.\n")


@pytest.mark.parametrize("dite", [None, "P = V x R / 1000", "90 € par jour"])
def test_le_bareme_des_penalites_l_emporte_et_la_formule_qui_le_contredit_se_dit(dite):
    ligne = _dite(BAREME, "penalites", **({"penalites_retard": dite} if dite else {}))
    assert ligne["valeur"] == "De 150 € à 1 000 € par jour, selon le montant du marché"
    assert ligne["explication"].endswith("Le dossier écrit aussi la formule P = V x R / 1000 : demandez à l'acheteur laquelle s'applique.")
    assert "Jusqu'à 49 999,99" in ligne["source"]["excerpt"]


def test_le_bareme_que_l_analyse_a_releve_reste_dans_ses_mots():
    dite = "150 €/jour (marché < 50 000 €), 300 € jusqu'à 200 000 €, 1 000 € au-delà"
    ligne = _dite(BAREME, "penalites", penalites_retard=dite)
    assert ligne["valeur"] == dite and "formule" not in ligne["explication"]


@pytest.mark.parametrize("avant, apres", [
    ("Jusqu'à 49 999,99 € = 150 €", ""),                                       # deux rangées ne font pas un barème
    ("= 150 €", "= 400 €"),                                                    # ni des montants qui montent puis descendent
    ("par jour", "par constat"),
])
def test_sans_bareme_certain_la_formule_se_dit_en_clair(avant, apres):
    texte = BAREME.replace(avant, apres).split("Pour non-respect")[0].replace("de retard, une pénalité", "de retard une pénalité")
    ligne = _dite(texte if avant != "par jour" else texte.replace("retard.", "chantier."), "penalites", penalites_retard="P = V x R / 1000")
    assert ligne["valeur"] == "1/1 000 du montant des travaux en retard, par jour"


def _dite(texte: str, id_: str, **infos) -> dict:
    from services.tresorerie import build_tresorerie
    return _by_id(build_tresorerie(infos, [_Doc("CCAP.pdf", "ccap", texte)]), id_)


@pytest.mark.parametrize("clause, dit, tu", [
    ("Une avance d'un montant égal à 25% du montant du lot est accordée dans les conditions des articles R. 2191-4 à R. 2191-19 du code pour les lots "
     "dont le montant est supérieur à 50 000 € HT et dont le délai d'exécution est supérieur à deux mois. Le titulaire qui souhaite le versement de "
     "l'avance doit constituer une garantie à première demande d'un montant égal à l'avance consentie.",
     ["50\u00a0000\u00a0€ HT et de deux mois", "garantie à première demande"], []),
    ("Une avance de 5 % ne peut être versée que si le montant est supérieur à 50 000 € HT et que le contrat dure plus de deux mois.",
     ["50\u00a0000\u00a0€ HT et de deux mois de travaux."], []),
    ("Une avance de 5 % est accordée lorsque le montant initial est supérieur à 50.000 € HT.", ["au-dessus de 50\u00a0000\u00a0€ HT."], ["deux mois", "garantie"]),
    ("Une avance de 5 % est versée. Le titulaire justifie d'une garantie à première demande à concurrence de 100,00 % du montant de l'avance.",
     ["garantie à première demande"], ["au-dessus"]),
    ("Une avance de 5 % est versée. Si le montant de l'avance d'une prestation est supérieur à 100 000€ TTC, il est appliqué dans les conditions des "
     "articles R2191-36 à R2191-44 une garantie à première demande ou une caution personnelle et solidaire. En tout état de cause, la garantie à "
     "première demande devra être communiquée avant versement de l'avance.",
     ["Au-dessus de 100\u00a0000\u00a0€ TTC d'avance, il faut d'abord une garantie à première demande ou une caution de votre banque."],
     ["Pour la recevoir", "Prévue au-dessus"]),
    ("Une avance de 5 % est versée. Lorsque l'avance excède 80 000 €, elle est garantie par une garantie à première demande.",
     ["Au-dessus de 80\u00a0000\u00a0€ d'avance, il faut d'abord une garantie à première demande de votre banque."], ["caution", "Prévue au-dessus"]),
    # Le seuil est celui du marché, pas de l'avance (Le Relecq-Kerhuon) : 14 000 € d'avance, et la banque à prévenir tout de même.
    ("Le montant de l'avance est fixé à 7 % du montant initial du marché. Si le montant du marché est supérieur à 200 000 € H.T., le versement de "
     "l'avance est conditionné par la constitution d'une garantie à première demande par le titulaire.",
     ["Pour un marché de plus de 200\u00a0000\u00a0€ HT, il faut d'abord une garantie à première demande de votre banque."], ["d'avance,", "Prévue au-dessus"]),
    ("Avance de 7 %. Je souhaite bénéficier de l'avance : oui / non si le montant du marché est supérieur à 200 000 € HT, le versement de l'avance est "
     "conditionné par une garantie à première demande.",
     ["Pour un marché de plus de 200\u00a0000\u00a0€ HT, il faut"], ["d'avance,", "Prévue au-dessus"]),
    ("Une avance de 5 % est versée au titulaire, demande de garantie possible (si supérieure à 15 000 € HT).", [], ["Prévue au-dessus de 15"]),
    # Martigné : le seuil d'une PME n'est pas celui des autres, et les 15 000 € sont ceux de la garantie, pas de l'avance
    ("Une avance de 10 % est versée si le montant du marché est supérieur à 50 000 € HT. Si vous êtes une petite ou moyenne entreprise, ce taux est "
     "porté à 20 % et s'applique dès que le montant ci-avant atteint 40 000 € HT. Demande de garantie possible (si supérieure à 15 000 € TTC). Pour toute "
     "avance inférieure à 15 000 € TTC, aucune caution bancaire n'est à fournir. Dans les autres cas, vous devez présenter une garantie à première demande.",
     ["Prévue au-dessus de 50\u00a0000\u00a0€ HT, dès 40\u00a0000\u00a0€ HT pour une PME.",
      "Au-dessus de 15\u00a0000\u00a0€ TTC d'avance, il faut d'abord une garantie à première demande de votre banque."], ["Prévue au-dessus de 15"]),
    ("Une avance de 5 % est versée. Si le montant du marché est supérieur à 200 000 € HT, une visite est obligatoire. La retenue de garantie est "
     "remplacée par une garantie à première demande.", [], ["garantie", "au-dessus", "Pour un marché"]),
    ("Une avance de 5 % est versée. 7.2 Garanties financières de l'avance\nLe titulaire doit justifier de la constitution d'une caution\npersonnelle et "
     "solidaire ou d'une garantie à première demande à concurrence de 100,00 % du montant de l'avance.",
     ["Pour la recevoir, il faut d'abord une garantie à première demande ou une caution de votre banque."], []),
    ("Une avance de 5 % est versée. Le titulaire justifie d'une garantie à première demande du montant de l'avance. La caution n'est pas acceptée.",
     ["une garantie à première demande de votre banque"], ["caution"]),
    ("Une avance de 5 % est versée, sans garantie à première demande.", [], ["garantie", "au-dessus"]),
    ("Une avance de 5 % est versée. La retenue de garantie est remplacée par une garantie à première demande.", [], ["garantie", "au-dessus"]),
])
def test_l_avance_dit_ses_conditions(clause, dit, tu):
    explication = _dite(clause, "avance")["explication"]
    assert all(d in explication for d in dit) and not any(t in explication for t in tu)


def test_une_avance_sans_taux_se_dit():
    ligne = _dite("Une avance est accordée lorsque le montant initial du marché est supérieur à 50.000 € HT.", "avance")
    assert ligne["valeur"] == "Prévue au contrat, sans taux écrit" and ligne["source"]["document"] == "CCAP.pdf"


@pytest.mark.parametrize("clause, valeur", [
    ("Une avance égale à cinq (5) % du montant initial du marché est versée. Le taux de l'avance est porté à trente (30) % lorsque le titulaire est une petite et "
     "moyenne entreprise. Le remboursement de l'avance s'impute quand le montant exécuté atteint 60 % du marché.", "5 % du montant du marché, 30 % pour une PME"),
    ("Le montant de l'avance est fixé à 5,00 % du montant initial. Ce taux est fixé à 10,00 % lorsque le titulaire est une petite et moyenne entreprise.",
     "5 % du montant du marché, 10 % pour une PME"),
    ("Une avance est versée selon l'article 10.1 du CCAG : taux de 20% pour les PME et taux de 5% hors PME.", "5 % du montant du marché, 20 % pour une PME"),
    ("Une avance est versée, au taux de 5 % hors PME et de 20 % pour les PME.", "5 % du montant du marché, 20 % pour une PME"),
    ("Le remboursement de l'avance s'impute quand le montant exécuté atteint 60 % du marché.", None),
    ("Une avance de 5 % est versée. Les règlements sont diminués d'une retenue de garantie de 5 %, ramenée à 3 % si le titulaire est une PME.",
     "5 % du montant du marché"),
    ("Une avance de 30 % est versée, y compris si le titulaire est une PME.", "30 % du montant du marché"),
])
def test_l_avance_dit_le_taux_du_marche_et_celui_d_une_pme(clause, valeur):
    ligne = _dite(clause, "avance")
    assert (ligne and ligne["valeur"]) == valeur


@pytest.mark.parametrize("clause, valeur", [
    ("Chaque acompte fait l'objet d'une retenue de garantie de 5 %. Pour les marchés conclus avec une petite et moyenne entreprise, ce taux est de 3 %.",
     "5 % de chaque situation, 3 % pour une PME"),
    ("Retenue de garantie : elle correspond à 3% du marché pour les PME.", "3 % de chaque situation pour une PME"),
    ("Une retenue de garantie de cinq (5) % est appliquée. Une avance est versée, au taux de 30 % pour une PME.", "5 % de chaque situation"),
])
def test_la_retenue_dit_le_taux_du_marche_et_celui_d_une_pme(clause, valeur):
    assert _dite(clause, "retenue_garantie")["valeur"] == valeur


def test_le_taux_d_une_pme_lu_par_l_analyse_ne_prend_pas_la_place_du_taux_du_marche():
    clause = "Une retenue de garantie de 5 % est appliquée, de 3 % si le titulaire est une PME."
    assert _dite(clause, "retenue_garantie", retenue_garantie_pct=3)["valeur"] == "5 % de chaque situation, 3 % pour une PME"
    assert _dite(clause, "retenue_garantie", retenue_garantie_pct=5)["valeur"] == "5 % de chaque situation, 3 % pour une PME"


def test_la_retenue_de_garantie_dit_ce_que_le_contrat_accepte():
    seule = "Cette retenue de garantie ne peut être remplacée que par une garantie à première demande."
    for texte in (f"Une retenue de garantie de 5 % est appliquée. {seule}",
                  "Une retenue de garantie de 5 % est appliquée. Il ne sera pas accepté de caution personnelle et solidaire.",
                  "Une retenue de garantie de 5 % est appliquée. Il ne sera accepté aucune caution personnelle et solidaire.",
                  "Une retenue de garantie de 5 % est appliquée. Aucune caution personnelle et solidaire ne sera acceptée.",
                  "Une retenue de garantie de 5 % est appliquée. Elle pourra être remplacée par une garantie à première demande.\nLe Maître d’Ouvrage n’accepte pas "
                  "qu'une caution personnelle et solidaire remplace l'application de la\nretenue de garantie\n"):
        assert "n'accepte pas la caution" in _dite(texte, "retenue_garantie", caution_remplacante=True)["explication"]
    assert "code de la commande publique" in _dite("Une retenue de garantie de 5 % est appliquée.", "retenue_garantie")["explication"]
    for texte in ("Une retenue de garantie de 5 % est appliquée.",
                  "Une retenue de garantie de 5 % est appliquée. L'acheteur n'accepte pas la caution d'un établissement qu'il a récusé."):
        assert "caution bancaire" in _dite(texte, "retenue_garantie", caution_remplacante=True)["explication"]
    sans_taux = _dite(f"Le titulaire est débiteur de la retenue de garantie objet des articles R. 2191-32 à R. 2191-34. {seule}", "retenue_garantie")
    assert sans_taux["valeur"] == "Prévue au contrat, sans taux écrit" and sans_taux["source"]["document"] == "CCAP.pdf"


@pytest.mark.parametrize("clause", [
    "Il n’est pas procédé à la retenue de garantie prévue par les articles R.2391-21 à R.2391-24 du code\nde la commande publique.",
    "Il n'est pas appliqué de retenue de garantie.", "Il n'y a pas de retenue de\ngarantie.", "Aucune retenue de garantie ne sera prélevée.",
    "7.1 Retenue de garantie\nSans objet.", "Retenue de garantie : néant", "La retenue de garantie n'est pas exigée.",
])
def test_un_contrat_qui_renonce_a_la_retenue_le_dit(clause):
    dite = _dite(clause, "retenue_garantie", caution_remplacante=True)
    assert dite["valeur"] == "Aucune" and "remplaçable" not in dite["explication"]
    assert "garantie" in dite["source"]["excerpt"].lower()


@pytest.mark.parametrize("clause", [
    "Pour les prestations d'entretien, il n'y a pas de retenue de garantie.", "Il n'est pas appliqué de retenue de garantie si le marché est inférieur à 50 000 €.",
    "Aucune retenue de garantie n'est prélevée pour les lots 3 et 4.", "Le comptable ne libère pas la retenue de garantie.",
])
def test_une_dispense_selon_le_cas_ne_vaut_pas_pour_tout_le_marche(clause):
    assert _dite(clause, "retenue_garantie", caution_remplacante=True) is None


def test_une_retenue_ecrite_ailleurs_l_emporte_sur_la_dispense():
    assert _dite("Aucune retenue de garantie sur l'étude. Une retenue de garantie de 5 % est appliquée.", "retenue_garantie")["valeur"] == "5 % de chaque situation"


def test_penalites(lignes):
    ligne = _by_id(lignes, "penalites")
    assert ligne is not None
    assert "500" in ligne["valeur"]
    assert "10 %" in ligne["valeur"] or "10%" in ligne["valeur"]


@pytest.mark.parametrize("retard, attendu", [
    ("500 € HT/jour", "500 € HT/jour, plafonnées à 10 % du montant"),
    ("1/3000 du montant HT par jour, dès le premier euro, plafond 10 % du HT", None), ("500 € par jour, sans excéder 10 % du marché", None)])
def test_le_plafond_des_penalites_se_dit_une_fois(retard, attendu):
    """L'analyse l'écrit parfois avec la pénalité : « plafond 10 % du HT, plafonnées à 10 % du montant »."""
    from services.tresorerie import build_tresorerie
    assert _by_id(build_tresorerie({**INFOS_MARCHE, "penalites_retard": retard}, DOCS), "penalites")["valeur"] == (attendu or retard)


_MAJOREE = ("En cas de dépassement du délai d'exécution, le titulaire encourt une pénalité de {}, par jour calendaire de retard.\n{}\n"
            "Aucun montant plafond de pénalité pour retard n'est prévu au contrat. Les pénalités ne sont pas plafonnées.")
_MAJORATION = "Au-delà d’un délai de 14 jours, une pénalité majorée s’applique La pénalité majorée\nest de {} €."


@pytest.mark.parametrize("montant, suite, dite, attendu", [
    ("100,00€", _MAJORATION.format("150,00"), "100 € par jour de retard", "100 € par jour de retard, puis 150 € au-delà de 14 jours, sans plafond"),
    ("500 €", "Au delà du 10ème jour de retard, la pénalité est portée à 1 000 €.", None, "500 € par jour, puis 1 000 € au-delà de 10 jours, sans plafond"),
    ("100 €", _MAJORATION.format("150"), "100 €/jour, 150 € au-delà de 14 jours", "100 €/jour, 150 € au-delà de 14 jours, sans plafond"),      # dit une fois
    ("200 €", _MAJORATION.format("150"), None, "200 € par jour, sans plafond"),                                                         # pas plus cher
    ("100 €", "Une absence en réunion coûte 200 € par absence. " + _MAJORATION.format("500"), None, "100 € par jour, sans plafond"),      # de l'absence
    ("1/1 000 du montant du marché", _MAJORATION.format("150"), None, "1/1 000 du montant du marché par jour, sans plafond"),
])
def test_la_penalite_qui_augmente_quand_le_retard_dure(montant, suite, dite, attendu):
    infos = {"penalites_retard": dite} if dite else {}
    assert _dite(_MAJOREE.format(montant, suite), "penalites", **infos)["valeur"] == attendu


def test_revision_prix_detected_with_formula(lignes):
    ligne = _by_id(lignes, "revision_prix")
    assert ligne is not None
    assert "révisable" in ligne["valeur"].lower()
    assert "BT01" in (ligne["formule"] or "")


def test_prix_fermes_detected():
    from services.tresorerie import build_tresorerie

    docs = [_Doc("CCAP.pdf", "ccap", "Article 3.6 — Les prix sont fermes et non révisables.")]
    lignes = build_tresorerie({}, docs)
    ligne = _by_id(lignes, "revision_prix")
    assert ligne is not None
    assert "ferme" in ligne["valeur"].lower()


# ─── Champs absents → lignes omises ──────────────────────────────────────────

def test_absent_fields_are_omitted():
    from services.tresorerie import build_tresorerie

    lignes = build_tresorerie({}, [_Doc("CCAP.pdf", "ccap", "Article 1 : objet des travaux.")])
    ids = {l["id"] for l in lignes}
    assert "avance" not in ids
    assert "delai_paiement" not in ids
    assert "retenue_garantie" not in ids
    assert "penalites" not in ids
    # révision : rien détecté → omise aussi (pas de supposition)
    assert "revision_prix" not in ids


# ─── Jamais de conseil de prix ───────────────────────────────────────────────

def test_never_gives_pricing_advice(lignes):
    """On traduit le contrat — on ne conseille JAMAIS le chiffrage."""
    forbidden = ["conseil", "devriez", "nous recommandons", "chiffrage", "votre prix", "marge"]
    for ligne in lignes:
        text = " ".join(str(v) for v in ligne.values() if isinstance(v, str)).lower()
        for word in forbidden:
            assert word not in text, f"conseil de prix interdit dans {ligne['id']}: {word!r}"


# ─── Endpoint ────────────────────────────────────────────────────────────────

def test_endpoint_tresorerie(client, db_session, test_org):
    from models.project import Project, ProjectDocument

    p = Project(
        id="proj-c19", organization_id=test_org.id, name="Gueux",
        selected_lot="lot1", infos_marche=INFOS_MARCHE,
    )
    db_session.add(p)
    db_session.add(ProjectDocument(
        project_id="proj-c19", type="ccap", file_url="/uploads/projects/proj-c19/ccap.pdf",
        file_name="CCAP_Gueux.pdf", extracted_text=CCAP_TEXT,
    ))
    db_session.commit()

    resp = client.get("/api/projects/proj-c19/tresorerie")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["lot"] == "lot1"
    ids = {l["id"] for l in body["lignes"]}
    assert {"avance", "delai_paiement", "retenue_garantie", "penalites", "revision_prix"} <= ids


PEINTURE = """Le délai de paiement suit les règles du code de la commande publique. Les sommes dues seront payées dans un délai de 50 jours à compter de la réception de la demande.
Article 9 - Prix
Si un marché subséquent est conclu à prix ferme, son prix est actualisable. L’actualisation intervient une seule fois si plus de trois mois s’écoulent.
Formule - Cn = BTn / BT0
9.3 Révision des prix
Les prix du bordereau sont révisables à chaque date anniversaire, par application de la formule suivante : P = P0 × [0,20 + 0,80 × (In / I0)].
La hausse résultant de la révision est limitée à 3 % par rapport au prix en vigueur."""


def test_la_formule_de_la_revision_n_est_pas_celle_de_l_actualisation():
    ligne = _dite(PEINTURE, "revision_prix")
    assert ligne["formule"] == "P = P0 × [0,20 + 0,80 × (In / I0)]"
    assert ligne["explication"].endswith("Le contrat limite la hausse à 3 %.")
    assert _dite("Le prix est actualisable. Formule de l’actualisation : Cn = C0 x (BTn / BT0).", "revision_prix")["formule"] == "Cn = C0 x (BTn / BT0)"


@pytest.mark.parametrize("suite", [
    ", où P est le prix révisé, P0 le prix initial, I0 la valeur de l’index du mois zéro et In la valeur de l’index du mois d’exécution.",
    " dans laquelle In est le dernier index connu.", " avec In = TP01 du mois.", ".", ""])
def test_la_formule_s_arrete_avant_sa_legende(suite):
    prix = f"Les prix sont révisables.\nLa révision est calculée par la formule : P = P0 × [0,15 + 0,85 × (In / I0)]{suite}\n"
    assert _dite(prix, "revision_prix")["formule"] == "P = P0 × [0,15 + 0,85 × (In / I0)]"


def test_la_formule_des_penalites_n_est_pas_celle_du_prix():
    prix, penalites = "Les prix sont fermes et actualisables.\n", "Les pénalités suivantes seront appliquées par journée de retard :\nP = V * R / 3000\n"
    assert _dite(prix + penalites, "revision_prix").get("formule") is None
    actualisation = "L’actualisation se fera à l’aide de la formule suivante :\nP1 = P0 [BT 53 1 /BT 53 0]\nP1 = prix actualisé\n"
    for contrat in (prix + actualisation + penalites, penalites + prix + actualisation):
        assert _dite(contrat, "revision_prix")["formule"] == "P1 = P0 [BT 53 1 /BT 53 0]"


@pytest.mark.parametrize("clause, limite", [
    ("La révision ne pourra excéder 2,5 % par an.", "2,5"), ("L’augmentation issue de la révision est plafonnée à 4 %.", "4"),
    ("La hausse des prix est limitée à 3 % des quantités.", None), ("La révision ne pourra être refusée.", None)])
def test_la_hausse_que_le_contrat_limite(clause, limite):
    dite = _dite(f"Les prix sont révisables. {clause}", "revision_prix")["explication"]
    assert ("Le contrat limite la hausse à" in dite) is bool(limite) and (not limite or f"à {limite} %." in dite)


def test_la_hausse_limitee_ne_se_dit_que_d_un_prix_revisable():
    assert "limite la hausse" not in _dite("Les prix sont actualisables. L’augmentation issue de la révision est plafonnée à 4 %.", "revision_prix")["explication"]


def test_le_delai_de_paiement_ecrit_dans_la_phrase_d_apres():
    ligne = _dite(PEINTURE, "delai_paiement")
    assert ligne["valeur"] == "50 jours" and "seront payées" in ligne["source"]["excerpt"]


@pytest.mark.parametrize("clause, sur_accord", [
    ("Le titulaire peut la remplacer par une garantie à première demande. La substitution par caution personnelle et solidaire est soumise à l’accord du maître d’ouvrage.", True),
    ("Elle peut être remplacée par une garantie à première demande ou, si les deux parties en sont d’accord, par une caution personnelle et solidaire.", True),
    ("Elle peut être remplacée par une garantie à première demande ou, sous réserve de l’accord de l’acheteur, par une caution.", True),
    ("Elle peut être remplacée par une caution personnelle et solidaire.", False)])
def test_la_caution_que_l_acheteur_doit_accepter(clause, sur_accord):
    dite = _dite(f"Une retenue de garantie de 5 % est appliquée. {clause}", "retenue_garantie")["explication"]
    assert dite.endswith("ou par une caution si l'acheteur l'accepte.") is sur_accord
    assert ("remplaçable par une caution bancaire" in dite) is not sur_accord


def test_l_avance_d_un_accord_cadre_se_calcule_sur_son_minimum():
    """« lorsque le montant minimum de l'accord-cadre est supérieur à 50 000 € » : avec un minimum de 1 000 €, aucune avance à attendre."""
    from services.tresorerie import build_tresorerie
    clause = ("L'accord-cadre à bons de commande est conclu pour une durée de 4 ans. Une avance est accordée en une seule fois au titulaire, lorsque le montant "
              "minimum de l'accord-cadre\nest supérieur à 50.000 € HT, sauf indication contraire dans l'acte d'engagement. Le montant de l'avance est fixé à 5,00 % du montant "
              "minimum si la durée est inférieure ou égale à douze mois ; si cette durée est supérieure à douze mois, l'avance est égale à 5,00 % d'une somme égale à "
              "douze fois le montant minimum divisé par cette durée exprimée en mois.")
    acte = _Doc("AE.docx", "acte_engagement_template", "Pour le lot n°01 - Nord\nPériode\tMinimum HT\tMaximum HT\n1\t1 000,00 €\t70 000,00 €\n")
    ligne = _by_id(build_tresorerie({}, [_Doc("CCAP.pdf", "ccap", clause), acte], "lot1"), "avance")
    assert ligne["valeur"] == "5 % du montant minimum de l'accord-cadre"
    assert ("Prévue si ce montant minimum dépasse 50\u00a0000\u00a0€ HT. Ici, il est de 1 000 € HT. Au-delà de douze mois de contrat, elle se calcule sur "
            "douze mois seulement.") in ligne["explication"]
    sans_acte = _dite(clause, "avance")["explication"]
    assert "Prévue si ce montant minimum dépasse" in sans_acte and "Ici," not in sans_acte
    ordinaire = _dite("Une avance de 5 % est accordée lorsque le montant initial du marché est supérieur à 50 000 € HT. Une retenue est prévue si la durée "
                      "dépasse douze mois.", "avance")
    assert ordinaire["valeur"] == "5 % du montant du marché" and "douze mois" not in ordinaire["explication"]


PAR_PRIX = ("Les prix sont révisés par application des formules suivantes :\nLots Formules Prix concernés\n"
            "01 Cn = 15.0% + 85.0% (BT42 (n) / BT42 (o)) A1-01-07\nA1-01-08\n01 Cn = 15.0% + 85.0% (EV4 (n) / EV4 (o)) B1-01-01\n"
            "01 Cn = 15.0% + 85.0% (EV3 (n) / EV3 (o)) Tous les autres prix\n02 Cn = 15.0% + 85.0% (BT42 (n) / BT42 (o)) A1-01-07\n"
            "02 Cn = 15.0% + 85.0% (TP08 (n) / TP08 (o)) Tous les autres prix\n")


def test_des_index_selon_le_prix_la_formule_est_celle_de_tous_les_autres():
    """La première rangée, celle de quelques prix de serrurerie, passait pour la formule du marché."""
    from services.tresorerie import build_tresorerie
    def du_lot(lot, texte=PAR_PRIX):
        return _by_id(build_tresorerie({}, [_Doc("CCAP.pdf", "ccap", texte)], lot), "revision_prix")
    un, deux = du_lot("lot1"), du_lot("lot2")
    assert un["formule"] == "Cn = 15.0% + 85.0% (EV3 (n) / EV3 (o))" and deux["formule"] == "Cn = 15.0% + 85.0% (TP08 (n) / TP08 (o))"
    assert "Certains prix suivent d’autres index (BT42, EV4) : la clause dit lesquels. La formule ci-dessous vaut pour tous les autres." in un["explication"]
    assert "Certains prix suivent un autre index (BT42) :" in deux["explication"]
    sans_lot = du_lot("", "Les prix sont révisés.\nCn = 15.0% + 85.0% (TP01 (n) / TP01 (o)) 1.1.2\nCn = 15.0% + 85.0% (TP08 (n) / TP08 (o)) Tous les autres prix\n")
    assert sans_lot["formule"] == "Cn = 15.0% + 85.0% (TP08 (n) / TP08 (o))" and "(TP01)" in sans_lot["explication"]
    # sans « tous les autres prix », la première, sans les numéros de la colonne suivante
    seule = du_lot("", "Les prix sont révisés.\nCn = 15.0% + 85.0% (TP01 (n) / TP01 (o)) A1-01-07, A1-01-08\n")
    assert seule["formule"] == "Cn = 15.0% + 85.0% (TP01 (n) / TP01 (o))" and "Certains prix" not in seule["explication"]


def test_une_formule_et_une_liste_d_index_qui_se_contredisent():
    """« BT01 » dans la formule, « BT03 » dans la liste : l'entreprise doit le savoir avant de s'engager."""
    clause = ("Les prix du contrat sont révisables par application d'une formule de variation.\nLa formule utilisée est P = Po x [0,15 + 0,85 x ({0}(m) / {0}(o))].\n"
              "La liste des index utilisés est la suivante :\nCode index Libellé de l'index\nBT03 BT03 - Maçonnerie et canalisations en béton (sauf ossature, \n"
              "carrelage et plâtrerie) - Base 2010\nLe mois zéro est celui de la remise des offres.\n")
    dit = "La liste des index du contrat donne BT03, que la formule n'emploie pas : demandez à l'acheteur lequel s'applique."
    assert dit in _dite(clause.format("BT01"), "revision_prix")["explication"]
    assert "liste des index" not in _dite(clause.format("BT03"), "revision_prix")["explication"]
    deux = clause.format("BT01") + "La liste des index utilisés est la suivante :\nCode index Libellé de l'index\nBT50 Peinture\n"
    assert "liste des index" not in _dite(deux, "revision_prix")["explication"]                      # deux listes : laquelle ?
    assert "liste des index" not in _dite(clause.format("BT01").replace("La liste des index utilisés", "Les index utilisés"), "revision_prix")["explication"]
