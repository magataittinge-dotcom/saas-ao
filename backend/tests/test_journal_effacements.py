"""Journal des effacements, hors de la base (audit de décembre, point 20) : ce qu'il écrit, ce qu'il n'écrit jamais."""
from __future__ import annotations

import json
import logging
import os
import stat
import threading
from datetime import datetime, timedelta, timezone

import pytest

from services import journal_effacements as je


def test_une_ligne_par_geste_sans_aucune_donnee_personnelle():
    assert je.inscrire(je.COMPTE_SUPPRIME, "org-1", quand=datetime(2026, 12, 20, 10, 0, 0))
    assert je.inscrire(je.OBJET_SUPPRIME, "org-1", type_objet="projet", objet="p-1")
    assert je.inscrire(je.COMPTE_DEMANDE, "org-2", echeance=datetime(2027, 1, 14, 8, 30), abonnements=["sub_1"])
    lignes, illisibles = je.lire()
    assert illisibles == 0
    assert lignes[0] == {"v": 1, "quand": "2026-12-20T10:00:00Z", "evenement": "compte.supprime",
                         "organisation": "org-1"}
    assert lignes[1]["type"] == "projet" and lignes[1]["objet"] == "p-1"
    assert lignes[2]["echeance"] == "2027-01-14T08:30:00Z" and lignes[2]["abonnements"] == ["sub_1"]
    # Liste fermée des champs : rien d'autre ne peut entrer dans le fichier
    assert {c for ligne in lignes for c in ligne} <= {"v", "quand", "evenement", "organisation", "type", "objet",
                                                      "echeance", "abonnements"}


def test_une_personne_retiree_de_l_equipe_a_sa_ligne():
    assert je.inscrire(je.OBJET_EFFACE, "org-1", type_objet="membre", objet="m-1", quand=datetime(2026, 12, 20, 10))
    assert je.lire() == ([{"v": 1, "quand": "2026-12-20T10:00:00Z", "evenement": "objet.efface",
                           "organisation": "org-1", "type": "membre", "objet": "m-1"}], 0)


def test_le_fichier_n_est_lisible_que_par_le_service():
    je.inscrire(je.COMPTE_SUPPRIME, "org-1")
    assert stat.S_IMODE(os.stat(je.chemin()).st_mode) == 0o600


def test_une_date_avec_fuseau_est_ramenee_en_utc():
    paris = timezone(timedelta(hours=1))
    je.inscrire(je.COMPTE_SUPPRIME, "org-1", quand=datetime(2026, 12, 20, 11, 0, 0, tzinfo=paris))
    assert je.lire()[0][0]["quand"] == "2026-12-20T10:00:00Z"
    assert je.lire_date("2026-12-20T10:00:00Z") == datetime(2026, 12, 20, 10, 0, 0)
    assert je.lire_date("hier") is None


@pytest.mark.parametrize("appel", [
    lambda: je.inscrire("compte.invente", "org-1"),
    lambda: je.inscrire(je.COMPTE_SUPPRIME, ""),
    lambda: je.inscrire(je.OBJET_SUPPRIME, "org-1", type_objet="facture", objet="f-1"),
    lambda: je.inscrire(je.OBJET_SUPPRIME, "org-1", type_objet="projet", objet=""),
    lambda: je.inscrire(je.OBJET_SUPPRIME, "org-1", type_objet="membre", objet="m-1"),
    lambda: je.inscrire(je.OBJET_EFFACE, "org-1", type_objet="projet", objet="p-1"),
], ids=["evenement inconnu", "sans organisation", "type inconnu", "sans objet", "une personne n'a pas de corbeille",
        "un AO ne s'efface pas sans corbeille"])
def test_un_geste_invalide_n_ecrit_rien_et_ne_leve_pas(appel, caplog):
    with caplog.at_level(logging.ERROR, logger="services.journal_effacements"):
        assert appel() is False
    assert je.lire() == ([], 0)
    assert "ALERTE journal des effacements" in caplog.text


def test_un_disque_qui_refuse_ne_leve_pas_et_alerte_sans_identifiant(monkeypatch, tmp_path, caplog):
    """Un journal qui ne s'écrit pas n'annule jamais un effacement : False, une ligne ERROR pour l'exploitant, et
    aucun identifiant dans cette ligne (elle part au suivi des erreurs)."""
    (tmp_path / "plein").write_text("un fichier là où il faudrait un dossier")
    monkeypatch.setenv("SYNORIX_JOURNAL_EFFACEMENTS", str(tmp_path / "plein" / "effacements.jsonl"))
    with caplog.at_level(logging.ERROR, logger="services.journal_effacements"):
        assert je.inscrire(je.COMPTE_SUPPRIME, "org-secrete") is False
    assert "ALERTE journal des effacements" in caplog.text and "compte.supprime" in caplog.text
    assert "org-secrete" not in caplog.text


def test_une_ligne_abimee_est_comptee_et_ne_cache_pas_les_autres():
    je.inscrire(je.COMPTE_SUPPRIME, "org-1")
    with open(je.chemin(), "a", encoding="utf-8") as f:
        f.write("ceci n'est pas du JSON\n")
        f.write(json.dumps({"evenement": "compte.supprime", "organisation": "org-x"}) + "\n")      # sans date
        f.write(json.dumps({"v": 1, "quand": "2026-12-20T10:00:00Z", "evenement": "objet.supprime",
                            "organisation": "org-1", "type": "facture", "objet": "f"}) + "\n")      # type inconnu
        f.write("\n")
    je.inscrire(je.OBJET_RESTAURE, "org-1", type_objet="document", objet="d-1")
    lignes, illisibles = je.lire()
    assert [ligne["evenement"] for ligne in lignes] == ["compte.supprime", "objet.restaure"]
    assert illisibles == 3


def test_une_ecriture_coupee_par_une_panne_ne_fait_pas_perdre_la_ligne_suivante():
    """Sans saut de ligne à la fin du fichier, la ligne suivante se collerait à la ligne coupée : deux gestes perdus
    au lieu d'un. Le journal pose le saut de ligne avant d'écrire."""
    je.inscrire(je.COMPTE_SUPPRIME, "org-1")
    with open(je.chemin(), "a", encoding="utf-8") as f:
        f.write('{"v":1,"quand":"2026-12-20T10:00:00Z","evenement":"compte.sup')        # panne au milieu
    assert je.inscrire(je.COMPTE_SUPPRIME, "org-2")
    assert je.inscrire(je.COMPTE_SUPPRIME, "org-3")
    lignes, illisibles = je.lire()
    assert [ligne["organisation"] for ligne in lignes] == ["org-1", "org-2", "org-3"]
    assert illisibles == 1
    assert je.chemin().read_text().count("\n") == 4                # aucune ligne vide ajoutée ensuite


def test_journal_absent_rien_a_lire_rien_a_elaguer():
    assert je.lire() == ([], 0)
    assert je.elaguer() == 0
    assert not je.chemin().exists()


def test_elaguer_retire_les_lignes_plus_vieilles_que_les_sauvegardes():
    maintenant = datetime(2026, 12, 20, 12, 0, 0)
    je.inscrire(je.COMPTE_SUPPRIME, "vieux", quand=maintenant - timedelta(days=je.JOURS_DE_CONSERVATION + 1))
    je.inscrire(je.COMPTE_SUPPRIME, "limite", quand=maintenant - timedelta(days=je.JOURS_DE_CONSERVATION))
    je.inscrire(je.COMPTE_SUPPRIME, "recent", quand=maintenant - timedelta(days=3))
    with open(je.chemin(), "a", encoding="utf-8") as f:
        f.write("ligne abimee\n")
    assert je.elaguer(maintenant) == 1
    lignes, illisibles = je.lire()
    assert [ligne["organisation"] for ligne in lignes] == ["limite", "recent"]
    assert illisibles == 1                           # gardée : elle se verra au rejeu
    assert stat.S_IMODE(os.stat(je.chemin()).st_mode) == 0o600
    assert je.elaguer(maintenant) == 0               # rien de plus au second passage
    assert not je.chemin().with_name("effacements.jsonl.part").exists()


def test_la_conservation_couvre_les_sauvegardes_mensuelles():
    """`restic forget --keep-monthly 6` : la plus vieille sauvegarde a six mois au plus (184 jours)."""
    from pathlib import Path
    script = (Path(__file__).resolve().parents[2] / "deploy" / "sauvegarde" / "synorix-sauvegarde.sh").read_text()
    assert "--keep-monthly 6" in script
    assert je.JOURS_DE_CONSERVATION > 184


def test_des_ecritures_simultanees_ne_perdent_ni_ne_melangent_aucune_ligne():
    def ecrire(n):
        for i in range(25):
            je.inscrire(je.OBJET_SUPPRIME, f"org-{n}", type_objet="projet", objet=f"p-{n}-{i}")
    fils = [threading.Thread(target=ecrire, args=(n,)) for n in range(8)]
    for f in fils:
        f.start()
    for f in fils:
        f.join()
    lignes, illisibles = je.lire()
    assert illisibles == 0 and len(lignes) == 200
    assert len({ligne["objet"] for ligne in lignes}) == 200


@pytest.mark.parametrize("geste", [
    lambda: je.inscrire(je.OBJET_SUPPRIME, "org-1", type_objet="projet", objet="p-2"),
    lambda: je.elaguer(datetime(2030, 1, 1)),
], ids=["inscrire", "elaguer"])
def test_un_seul_ecrivain_a_la_fois(geste):
    """Une ligne ajoutée pendant que l'élagage réécrit le fichier serait perdue : chaque écriture attend le verrou."""
    je.inscrire(je.OBJET_SUPPRIME, "org-1", type_objet="projet", objet="p-1", quand=datetime(2026, 12, 1))
    avant = je.chemin().read_bytes()
    with je._verrou(je.chemin()):
        fil = threading.Thread(target=geste)
        fil.start()
        fil.join(timeout=0.4)
        assert fil.is_alive(), "l'écriture n'a pas attendu le verrou"
        assert je.chemin().read_bytes() == avant
    fil.join(timeout=10)
    assert not fil.is_alive()
    assert je.chemin().read_bytes() != avant


def test_un_geste_sur_un_compte_part_a_l_exploitant_avec_la_ligne_telle_quelle(monkeypatch):
    from services import alertes_exploitant
    partis = []
    monkeypatch.setattr(alertes_exploitant, "envoyer", lambda sujet, corps: partis.append((sujet, corps)) or True)
    je.inscrire(je.OBJET_SUPPRIME, "org-1", type_objet="projet", objet="p-1")
    assert partis == []                              # la corbeille ne dérange personne
    je.inscrire(je.COMPTE_SUPPRIME, "org-1", quand=datetime(2026, 12, 20, 10, 0, 0))
    je.inscrire(je.COMPTE_DEMANDE, "org-2", echeance=datetime(2027, 1, 14))
    je.inscrire(je.COMPTE_DEMANDE_RETIREE, "org-2")
    assert len(partis) == 3
    sujet, corps = partis[0]
    assert "restauration" in sujet
    assert '{"v":1,"quand":"2026-12-20T10:00:00Z","evenement":"compte.supprime","organisation":"org-1"}' in corps
    assert "BACKUP_RECOVERY.md" in corps


def test_un_message_en_echec_ne_fait_pas_echouer_l_inscription(monkeypatch):
    from services import alertes_exploitant

    def casse(sujet, corps):
        raise RuntimeError("smtp en panne")
    monkeypatch.setattr(alertes_exploitant, "envoyer", casse)
    assert je.inscrire(je.COMPTE_SUPPRIME, "org-1") is True
    assert len(je.lire()[0]) == 1


def test_le_journal_n_est_jamais_servi_par_la_route_des_fichiers(client, test_org):
    """`uploads/_journal/…` n'est ni un dossier de projet ni celui d'une organisation : 403 pour tout le monde."""
    from fastapi import HTTPException
    from database import SessionLocal
    from routers import file_serve
    db = SessionLocal()
    try:
        with pytest.raises(HTTPException) as refus:
            file_serve._authorize_path("_journal/effacements.jsonl", test_org.id, db)
    finally:
        db.close()
    assert refus.value.status_code == 403


def test_sans_reglage_le_journal_vit_avec_les_pieces(monkeypatch):
    """Sur le serveur, le fichier est sous `uploads/` : la sauvegarde et la restauration le prennent avec les pièces."""
    from services.file_storage import UPLOADS_ROOT
    monkeypatch.delenv("SYNORIX_JOURNAL_EFFACEMENTS")
    assert je.chemin() == UPLOADS_ROOT / "_journal" / "effacements.jsonl"


# ── Compléter le journal après une restauration (`fusionner`) ─────────────────────────────────────────────────────

_MESSAGE = """De : Synorix <alertes@exemple.invalid>
Objet : Synorix : effacement à garder pour une restauration

Un compte vient d'être supprimé, ou sa suppression programmée ou annulée.

Rien à faire aujourd'hui. Gardez ce message : si le serveur est un jour restauré depuis une sauvegarde plus ancienne
que lui, ajoutez la ligne ci-dessous au journal des effacements avant de le rejouer (docs/BACKUP_RECOVERY.md, § 3.3).

%s
"""


def _ligne(evenement, organisation, quand, **plus):
    return json.dumps({"v": 1, "quand": quand, "evenement": evenement, "organisation": organisation, **plus},
                      separators=(",", ":"))


def test_fusionner_prend_les_lignes_des_messages_colles_et_rien_d_autre(tmp_path):
    je.inscrire(je.COMPTE_SUPPRIME, "org-1", quand=datetime(2026, 12, 1, 8, 0, 0))               # déjà au journal
    connue = _ligne("compte.supprime", "org-1", "2026-12-01T08:00:00Z")
    demande = _ligne("compte.demande", "org-2", "2026-12-10T09:30:00Z", echeance="2027-01-09T09:30:00Z",
                     abonnements=["sub_1"])
    retrait = _ligne("compte.demande_retiree", "org-3", "2026-12-11T14:00:00Z")
    source = tmp_path / "messages.txt"
    source.write_text(_MESSAGE % connue + _MESSAGE % demande + "> Le 11/12, Synorix a écrit :\n> " + retrait + "  \n"
                      + _MESSAGE % demande, encoding="utf-8")                                    # un message en double
    assert je.fusionner(source) == (2, 2, 0)          # 2 ajoutées ; la connue et le doublon ; aucune abîmée
    lignes, illisibles = je.lire()
    assert illisibles == 0
    assert [(l["evenement"], l["organisation"]) for l in lignes] == [
        ("compte.supprime", "org-1"), ("compte.demande", "org-2"), ("compte.demande_retiree", "org-3")]
    assert lignes[1]["echeance"] == "2027-01-09T09:30:00Z" and lignes[1]["abonnements"] == ["sub_1"]
    assert je.fusionner(source) == (0, 4, 0)          # second passage : rien de plus
    assert len(je.lire()[0]) == 3


def test_fusionner_compte_a_part_une_ligne_coupee_par_la_messagerie(tmp_path):
    entiere = _ligne("compte.supprime", "org-1", "2026-12-01T08:00:00Z")
    coupee = _ligne("compte.supprime", "org-2", "2026-12-02T08:00:00Z")
    source = tmp_path / "messages.txt"
    source.write_text(entiere + "\n" + coupee[:60] + "\n" + coupee[60:] + "\nBonne journée\n", encoding="utf-8")
    assert je.fusionner(source) == (1, 0, 1)          # la ligne coupée n'entre pas, et elle se voit
    assert [l["organisation"] for l in je.lire()[0]] == ["org-1"]


def test_fusionner_ne_laisse_entrer_que_les_champs_du_journal(tmp_path):
    source = tmp_path / "ajout.jsonl"
    source.write_text(_ligne("compte.supprime", "org-1", "2026-12-01T08:00:00Z", nom="Jean Dupont",
                             courriel="jean@exemple.invalid") + "\n", encoding="utf-8")
    assert je.fusionner(source) == (1, 0, 0)
    assert je.lire()[0] == [{"v": 1, "quand": "2026-12-01T08:00:00Z", "evenement": "compte.supprime",
                             "organisation": "org-1"}]
    assert "Dupont" not in je.chemin().read_text() and "exemple.invalid" not in je.chemin().read_text()


def test_fusionner_un_journal_plus_recent_garde_les_droits_du_fichier(tmp_path):
    je.inscrire(je.OBJET_SUPPRIME, "org-1", type_objet="projet", objet="p-1", quand=datetime(2026, 12, 1))
    recent = tmp_path / "effacements-avant-restauration.jsonl"
    recent.write_text(je.chemin().read_text()
                      + _ligne("objet.restaure", "org-1", "2026-12-05T10:00:00Z", type="projet", objet="p-1") + "\n"
                      + _ligne("objet.efface", "org-1", "2026-12-06T10:00:00Z", type="membre", objet="m-1") + "\n")
    assert je.fusionner(recent) == (2, 1, 0)
    assert [l["evenement"] for l in je.lire()[0]] == ["objet.supprime", "objet.restaure", "objet.efface"]
    assert stat.S_IMODE(os.stat(je.chemin()).st_mode) == 0o600


def test_fusionner_un_fichier_absent_leve_sans_toucher_au_journal(tmp_path):
    je.inscrire(je.COMPTE_SUPPRIME, "org-1")
    avant = je.chemin().read_bytes()
    with pytest.raises(OSError):
        je.fusionner(tmp_path / "absent.txt")
    assert je.chemin().read_bytes() == avant
