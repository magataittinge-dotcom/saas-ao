"""Étape 3, banc d'essai — le comparateur (`scripts/banc_comparer.py`) : aucun appel, deux analyses et des pièces.

Cas inventés pour chaque contrôle du seuil du 13/12, puis les sorties réelles de Gueux rangées dans
`docs/comparaison-AB/` (CCAP + CCTP du lot 02, analyses de juin) pour vérifier le comparateur sur un vrai DCE."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "banc_comparer.py"
_spec = importlib.util.spec_from_file_location("banc_comparer", _SCRIPT)
bc = importlib.util.module_from_spec(_spec)
sys.modules["banc_comparer"] = bc   # @dataclass lit le module dans sys.modules
_spec.loader.exec_module(bc)

GUEUX = Path(__file__).resolve().parent.parent.parent / "docs" / "comparaison-AB"

CCAP = ("Article 4. Le titulaire fournit l'attestation d'assurance décennale en cours de validité. "
        "Article 9. La pénalité de retard est fixée à 300 € HT par jour calendaire. "
        "Article 12. Les travaux d'étanchéité respectent le DTU 43.1 pour les toitures-terrasses.")


def _ex(texte, citation, categorie="technique", piece="CCAP", page=1):
    return {"exigence": texte, "source_document": piece, "source_page": page, "source_excerpt": citation,
            "category": categorie, "priority": "obligatoire"}


ASSURANCE = _ex("Fournir l'attestation d'assurance décennale en cours de validité",
                "fournit l'attestation d'assurance décennale en cours de validité", "candidature")
PENALITE = _ex("Respecter la pénalité de retard de 300 € HT par jour calendaire",
               "La pénalité de retard est fixée à 300 € HT par jour calendaire", "planning")
DTU = _ex("Réaliser l'étanchéité des toitures-terrasses selon le DTU 43.1",
          "Les travaux d'étanchéité respectent le DTU 43.1 pour les toitures-terrasses")
CRITERES = [{"nom": "Prix", "poids": 40, "sous_criteres": []},
            {"nom": "Valeur technique", "poids": 60, "sous_criteres": [{"nom": "Méthodologie", "poids": 30}]}]
FAITS = {"objet": "Restructuration de l'école", "date_limite_reponse": "2026-03-12", "retenue_garantie_pct": 5}


def _analyse(exigences, criteres=CRITERES, faits=FAITS, **meta):
    return {"requirements": exigences, "criteres_jugement": criteres, "infos_marche": faits,
            "_meta": {"model": "modele-x", "elapsed_seconds": 10.0, **meta}}


REF = _analyse([ASSURANCE, PENALITE, DTU])


def _comparer(candidat, pieces={"CCAP": CCAP}, **kw):
    return bc.comparer(REF, candidat, pieces, **kw)


# ── Acceptation et chaque motif de refus ───────────────────────────────────────────────────────────────────────

def test_essai_identique_accepte():
    res = _comparer(_analyse([ASSURANCE, PENALITE, DTU]))
    assert res["accepte"] and all(res["controles"].values())
    assert res["nombres"]["appariees"] == 3 and res["manquantes"] == []


def test_meme_sens_autres_mots_reste_apparie():
    reformule = {**DTU, "exigence": "Les toitures-terrasses : étanchéité conforme au DTU 43.1"}
    res = _comparer(_analyse([ASSURANCE, PENALITE, reformule]))
    assert res["accepte"], res["controles"]


def test_exigence_critique_manquante_refuse():
    res = _comparer(_analyse([PENALITE, DTU]))
    assert not res["accepte"] and not res["controles"]["exigences_critiques_100"]
    assert [m["exigence"] for m in res["manquantes"]] == [ASSURANCE["exigence"]]
    assert res["manquantes"][0]["critique"] and res["manquantes"][0]["piece"] == "CCAP"


def test_autre_exigence_manquante_sous_le_taux_refuse():
    res = _comparer(_analyse([ASSURANCE, PENALITE]))
    assert not res["controles"]["autres_exigences_97"] and res["controles"]["exigences_critiques_100"]
    assert res["nombres"]["taux_autres"] == 0.0


def test_citation_inventee_refuse_et_est_listee():
    inventee = {**DTU, "source_excerpt": "Les travaux d'étanchéité respectent le DTU 43.5 pour les balcons"}
    res = _comparer(_analyse([ASSURANCE, PENALITE, inventee]))
    assert not res["accepte"] and not res["controles"]["citations_introuvables_pas_plus_que_reference"]
    assert res["citations"]["plafond_introuvables"] == 0
    assert [e["exigence"] for e in res["citations"]["inventees"]] == [DTU["exigence"]]
    assert bc.comparer(REF, _analyse([ASSURANCE, PENALITE, inventee]), {"CCAP": CCAP},
                       citations_introuvables_max=1)["accepte"]


def test_citation_en_fragments_et_sans_accents_ni_ponctuation():
    flux = {"CCAP": bc._flux(CCAP)}
    assert bc.citation_retrouvee("fournit l'attestation […] en cours de validité", flux, "CCAP")
    assert bc.citation_retrouvee("fournit l'attestation […] pour les balcons et loggias", flux, "CCAP") is False
    assert bc.citation_retrouvee("Le titulaire FOURNIT l attestation d’assurance decennale ... "
                                 "est fixée à 300 € HT par jour", flux, "CCAP")
    assert bc.citation_retrouvee("ok", flux) is None                                      # trop court pour prouver


def test_sans_pieces_le_critere_citations_n_est_pas_evalue_et_refuse():
    res = _comparer(_analyse([ASSURANCE, PENALITE, DTU]), pieces={})
    assert not res["citations"]["evaluees"] and not res["accepte"]


def test_critere_de_jugement_different_refuse():
    autres = [{"nom": "Prix", "poids": 50, "sous_criteres": []}, {"nom": "Valeur technique", "poids": 50}]
    res = _comparer(_analyse([ASSURANCE, PENALITE, DTU], criteres=autres))
    assert not res["controles"]["criteres_identiques"]


def test_criteres_identiques_malgre_ordre_casse_et_accents():
    meme = [{"nom": "valeur TECHNIQUE", "poids": 60, "sous_criteres": [{"nom": "methodologie", "poids": 30}]},
            {"nom": "Prix", "poids": 40}]
    assert bc.criteres_identiques(CRITERES, meme)


def test_fait_du_marche_different_refuse_et_est_liste():
    res = _comparer(_analyse([ASSURANCE, PENALITE, DTU], faits={**FAITS, "date_limite_reponse": "2026-03-13"}))
    assert not res["controles"]["faits_du_marche_identiques"]
    assert res["faits_differents"] == [{"champ": "date_limite_reponse", "reference": "2026-03-12",
                                        "essai": "2026-03-13"}]


def test_sortie_tronquee_refuse():
    candidat = _analyse([ASSURANCE, PENALITE, DTU])
    candidat["partial_analysis"] = True
    assert not _comparer(candidat)["controles"]["sortie_complete"]


def test_appariement_un_a_un():
    """Deux fois la même exigence dans l'essai : une seule compte, l'autre est « en plus »."""
    res = _comparer(_analyse([ASSURANCE, ASSURANCE, PENALITE, DTU]))
    assert res["nombres"]["appariees"] == 3 and len(res["en_plus"]) == 1


def test_decompte_par_piece_et_categorie():
    assert bc.decompte([ASSURANCE, PENALITE, DTU, {**DTU, "source_document": "CCTP"}]) == {
        "CCAP": {"candidature": 1, "planning": 1, "technique": 1}, "CCTP": {"technique": 1}}


def test_cout_lu_dans_le_journal(tmp_path):
    from services.jetons import ligne_jetons
    from services.ai import modeles
    journal = tmp_path / "essai.log"
    journal.write_text(ligne_jetons("passe_2", modeles.modele_pour("MODELE_ANALYSE_FIN"),
                                    {"output_tokens": 1_000_000}) + "\n", encoding="utf-8")
    res = _comparer(_analyse([ASSURANCE, PENALITE, DTU]), journal_candidat=str(journal))
    assert res["cout_usd"]["essai"] > 0 and res["cout_usd"]["reference"] is None


def test_ligne_de_commande_codes_de_sortie(tmp_path, capsys):
    ref, ess, piece = tmp_path / "ref.json", tmp_path / "ess.json", tmp_path / "ccap.txt"
    ref.write_text(json.dumps(REF), encoding="utf-8")
    piece.write_text(CCAP, encoding="utf-8")
    ess.write_text(json.dumps(_analyse([ASSURANCE, PENALITE, DTU])), encoding="utf-8")
    assert bc.main([str(ref), str(ess), "--piece", f"CCAP={piece}"]) == 0
    assert "Verdict : ACCEPTÉ" in capsys.readouterr().out
    ess.write_text(json.dumps(_analyse([PENALITE, DTU])), encoding="utf-8")
    assert bc.main([str(ref), str(ess), "--piece", f"CCAP={piece}", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["accepte"] is False
    assert bc.main([str(ref), str(tmp_path / "absent.json")]) == 2


# ── Sur les sorties réelles de Gueux (juin 2026) ───────────────────────────────────────────────────────────────

def _gueux(nom):
    return bc.lire_analyse(GUEUX / nom)


@pytest.fixture(scope="module")
def pieces_gueux():
    return {"CCAP": (GUEUX / "_input_CCAP.txt").read_text(encoding="utf-8"),
            "CCTP": (GUEUX / "_input_CCTP_lot02_etancheite.txt").read_text(encoding="utf-8")}


def test_gueux_une_analyse_face_a_elle_meme(pieces_gueux):
    ref = _gueux("analyse-PREVAGUE3.json")
    res = bc.comparer(ref, ref, pieces_gueux)
    assert res["nombres"]["appariees"] == 98 and res["manquantes"] == []
    # La référence elle-même a 2 citations reformulées par le modèle (formule de révision, renvoi au PGC).
    assert res["citations"]["retrouvees"] == 96 and len(res["citations"]["inventees"]) == 2
    # Règle du 19/12 : pas plus que la référence -> accepté ; zéro strict demandé -> refusé.
    assert res["accepte"] and res["citations"]["plafond_introuvables"] == 2
    strict = bc.comparer(ref, ref, pieces_gueux, citations_introuvables_max=0)
    assert not strict["accepte"] and not strict["controles"]["citations_introuvables_au_plus_0"]


def test_gueux_l_ancienne_analyse_est_refusee(pieces_gueux):
    """L'analyse de juin à 77 exigences face à celle à 98 : des exigences critiques manquent."""
    res = bc.comparer(_gueux("analyse-PREVAGUE3.json"), _gueux("A-analyse-output.BASELINE.json"), pieces_gueux)
    assert not res["accepte"]
    assert not res["controles"]["exigences_critiques_100"] and not res["controles"]["autres_exigences_97"]
    assert len(res["manquantes"]) >= 21                 # au moins l'écart de nombre (98 - 77)
    assert all(m["piece"] and m["page"] for m in res["manquantes"])
