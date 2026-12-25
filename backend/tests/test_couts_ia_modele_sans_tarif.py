"""Restes de sécurité (CORRECTIFS-SECURITE § 8) — un modèle absent de la table des tarifs n'est plus compté à 0 €.

Avant : `calculer` rendait (0, 0) pour un modèle sans tarif (par exemple `MEMOIRE_MODELE` réglé sur un modèle neuf) ;
la dépense échappait au budget d'IA du jour (`services.budget_ia`, qui somme `couts_ia`). Désormais il est compté au
tarif le plus cher de la table, avec une alerte dans le journal (le nom du modèle seulement, aucune donnée client).
"""
import logging

from config import modeles_ia
from services import couts_ia


def _plus_cher():
    """Le tarif le plus élevé de la table du fichier unique, paliers compris."""
    fiches = []
    for fiche in modeles_ia.MODELES.values():
        fiches.append(fiche)
        if fiche.get("palier"):
            fiches.append(fiche["palier"])
    f = max(fiches, key=lambda f: (f["sortie"], f["entree"]))
    return f["entree"], f["sortie"], f["facteur_lecture_cache"], f["facteur_ecriture_cache"]


def test_modele_sans_tarif_compte_au_tarif_le_plus_cher(caplog):
    usage = {"input_tokens": 100_000, "output_tokens": 10_000}
    with caplog.at_level(logging.ERROR, logger="services.couts_ia"):
        usd, eur = couts_ia.calculer("claude-modele-neuf-9", usage)
    entree, sortie, _, _ = _plus_cher()
    attendu = round((100_000 * entree + 10_000 * sortie) / 1_000_000, 6)
    assert usd == attendu and usd > 0
    assert eur > 0
    assert any(r.levelno == logging.ERROR for r in caplog.records)
    for modele in modeles_ia.MODELES:
        assert usd >= couts_ia.calculer(modele, usage)[0]
    assert any("claude-modele-neuf-9" in r.getMessage() for r in caplog.records)


def test_modele_connu_garde_son_tarif():
    for modele, fiche in modeles_ia.MODELES.items():
        assert couts_ia.calculer(modele, {"input_tokens": 100_000})[0] == round(fiche["entree"] / 10, 6)


def test_l_estimation_d_un_modele_sans_tarif_n_est_jamais_nulle():
    assert couts_ia.estimer("claude-modele-neuf-9", 1000, 1000)[0] > 0
    assert couts_ia.estimer_ecriture_cache("claude-modele-neuf-9", 1000, 1000)[0] > 0
