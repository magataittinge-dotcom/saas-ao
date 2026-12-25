"""Une longue pièce part à l'IA par tranches qui se recouvrent : ce que disent les lignes communes était relevé deux fois, en d'autres mots.

Vu sur un vrai CCAP : la période de préparation, les piquetages et les contrôles de laboratoire, demandés deux fois chacun."""
import time

import pytest

from services.ai import dce_analyzer
from services.ai.redites import sans_redites

RECOUVREMENT = """Les vérifications confiées à un laboratoire ou organisme de contrôle sont faites à la diligence et à la charge du titulaire.
Le titulaire remet les attestations d'assurance décennale et de responsabilité civile. Il est fixé une période de préparation de 1 ½ mois qui
débute avec le délai d'exécution. Les murs sont en briques de 20 cm, R = 0,80, de type Terralis ou équivalent. """ + "Remplissage neutre. " * 20 + """
L'installation de chantier est due par le titulaire."""


def _e(exigence, extrait):
    return {"exigence": exigence, "source_excerpt": extrait}


LABO = _e("Prendre à sa charge les vérifications réalisées par un laboratoire ou un organisme de contrôle", "laboratoire ou organisme de contrôle sont faites")
LABO_2 = _e("Prendre à sa charge les vérifications effectuées par un laboratoire ou organisme de contrôle", "sont faites à la diligence")
PERIODE = _e("Respecter une période de préparation d'un mois et demi à compter du début du délai", "il est fixé une période de préparation de")
PERIODE_2 = _e("Prévoir une période de préparation de 1,5 mois débutant avec le délai", "1 ½ mois qui\ndébute avec le délai d'exécution")
DECENNALE = _e("Fournir l'attestation d'assurance décennale", "attestations d'assurance décennale et de responsabilité civile")
CIVILE = _e("Fournir l'attestation d'assurance de responsabilité civile", "attestations d'assurance décennale et de responsabilité civile")
MUR = _e("Monter les murs en briques de 20 cm (R = 0,80) de type Terralis ou équivalent", "de type Terralis ou équivalent")
MUR_2 = _e("Employer des briques de type Terralis ou équivalent", "de type Terralis ou équivalent")
MUR_30 = _e("Monter les murs en briques de 30 cm de type Terralis ou équivalent", "de type Terralis ou équivalent")
CHANTIER = _e("Installer le chantier à la charge du titulaire", "L'installation de chantier est due par le titulaire")
CHARGE = _e("Laisser les vérifications du chantier à la charge du titulaire", "à la charge du titulaire")
AILLEURS = _e("Prendre à sa charge les vérifications réalisées par un laboratoire", "un passage lu plus haut dans la pièce")


@pytest.mark.parametrize("avant,apres,gardees_avant,gardees_apres", [
    ([LABO], [LABO_2], [LABO], []),
    ([PERIODE], [PERIODE_2], [], [PERIODE_2]),                              # la seconde écrit la durée
    ([MUR], [MUR_2], [MUR], []), ([MUR], [MUR_30], [MUR], [MUR_30]),        # un autre nombre fait une autre exigence
    ([DECENNALE, CIVILE], [CIVILE, DECENNALE], [DECENNALE, CIVILE], []),
    ([DECENNALE], [CIVILE, DECENNALE], [DECENNALE], [CIVILE]),              # la même phrase en demande deux
    ([LABO], [DECENNALE], [LABO], [DECENNALE]),                             # d'autres mots, au même endroit
    ([CHANTIER], [CHARGE], [CHANTIER], [CHARGE]),                           # des mots voisins, à deux endroits
    ([AILLEURS], [LABO_2], [AILLEURS], [LABO_2]), ([LABO, "?"], [None, LABO_2], [LABO, "?"], [None]), ([LABO], [], [LABO], [])])
def test_une_exigence_dite_deux_fois_n_en_fait_qu_une(avant, apres, gardees_avant, gardees_apres):
    assert sans_redites(avant, apres, RECOUVREMENT) == (gardees_avant, gardees_apres)


def test_celle_qui_dit_la_piece_a_remettre_reste():
    """L'IA a vu la pièce dans une tranche et pas dans l'autre : la liste des pièces ne la perd pas. Deux pièces restent deux exigences."""
    def lue(exigence, piece):
        return {**exigence, "piece": {"type": piece}}
    vue, pas_vue = lue(PERIODE, "autre"), lue(PERIODE_2, "aucune")          # la seconde écrit la durée, sans la pièce
    assert sans_redites([vue], [pas_vue], RECOUVREMENT) == ([vue], []) and sans_redites([pas_vue], [vue], RECOUVREMENT) == ([], [vue])
    urssaf, fiscale = lue(LABO, "urssaf"), lue(LABO_2, "fiscal")
    assert sans_redites([urssaf], [fiscale], RECOUVREMENT) == ([urssaf], [fiscale])


def test_une_exigence_sans_extrait_reste():
    assert sans_redites([_e(LABO["exigence"], None)], [_e(LABO["exigence"], "")], RECOUVREMENT) == ([_e(LABO["exigence"], None)], [_e(LABO["exigence"], "")])
    assert sans_redites([LABO], [LABO_2], "") == ([LABO], [LABO_2]), "deux pièces ne se recouvrent pas"


def _lire(monkeypatch, texte, reponses) -> tuple[list, list]:
    """Les exigences de la passe, et les textes envoyés ; `reponses` : ce que chaque appel relève, dans l'ordre des tranches."""
    recus = {}

    def appel(self, contenu, _systeme, etiquette, *_a, **_k):
        recus[etiquette] = contenu
        return {"requirements": reponses[int(etiquette.split("tranche")[1].split("/")[0]) - 1]}
    monkeypatch.setattr(dce_analyzer.DCEAnalyzer, "_sync_call", appel)
    lu = dce_analyzer.DCEAnalyzer()._run_pass_chunked(texte, "système", "passe1-admin")
    return lu["requirements"], [recus[e] for e in sorted(recus)]


def _piece(nom, au_milieu):
    """Une pièce lue en deux tranches, `au_milieu` dans leurs lignes communes."""
    debut = "Texte courant. " * 2_560
    return f"=== CCAP — {nom} ===\n{debut}\n\n{au_milieu}\n\n" + "Suite du texte. " * 1_200


def test_la_passe_ne_rend_pas_les_redites(monkeypatch):
    exigences, textes = _lire(monkeypatch, _piece("CCAP.pdf", RECOUVREMENT), [[LABO, DECENNALE, CIVILE], [LABO_2, CIVILE, CHANTIER]])
    assert len(textes) == 2 and all("période de préparation" in t for t in textes), "les deux tranches lisent ces lignes"
    assert exigences == [LABO, DECENNALE, CIVILE, CHANTIER]


def test_deux_pieces_qui_disent_la_meme_chose_gardent_chacune_la_leur(monkeypatch):
    """Le règlement et le CCAP : deux sources, deux exigences."""
    texte = "\n\n".join(f"=== {t} — {t}.pdf ===\n{RECOUVREMENT}" for t in ("RC", "CCAP"))
    assert _lire(monkeypatch, texte, [[LABO], [LABO_2]])[0] == [LABO, LABO_2]


def test_un_long_recouvrement_se_compare_vite():
    beaucoup = [_e(f"Prendre à sa charge la vérification numéro {n} du laboratoire", "laboratoire ou organisme de contrôle") for n in range(300)]
    debut = time.perf_counter()
    assert len(sans_redites(beaucoup, beaucoup, RECOUVREMENT)[1]) == 0
    assert time.perf_counter() - debut < 5
