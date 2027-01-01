"""Une option que l'acheteur a laissée vide à côté d'une option cochée n'est pas dans son marché (services/options_cochees.py). Textes inventés."""
from types import SimpleNamespace

import pytest

from services import visite
from services.critical_fields import _strip_accents, textes_normalises
from services.listes_texte import Texte
from services.options_cochees import _MAX, consigne, retenues

VISITE = ("4) Visite des lieux\n☒ Il n'est pas prévu de visite\nou\n☐ Il est prévu des visites\nL'offre est remise en parfaite connaissance des "
          "lieux.\nEn conséquence, la visite des installations est obligatoire.\nToute offre non accompagnée de l'attestation de visite sera "
          "déclarée non conforme.\n5) Renseignements\nLes questions se posent sur la plateforme.\n")


def _lues(texte: str) -> list[str]:
    return [" ".join(ligne.split()) for ligne in retenues(texte).split("\n") if ligne.strip()]


def test_l_option_vide_part_avec_ses_paragraphes_jusqu_au_titre_suivant():
    assert _lues(VISITE) == ["4) Visite des lieux", "☒ Il n'est pas prévu de visite", "ou", "5) Renseignements", "Les questions se posent sur la plateforme."]
    assert len(retenues(VISITE)) == len(VISITE) and retenues(VISITE).count("\n") == VISITE.count("\n")


def test_l_option_cochee_garde_les_siens():
    texte = VISITE.replace("☒", "#").replace("☐", "☒").replace("#", "☐")
    assert "obligatoire" in retenues(texte) and "pas prévu" not in retenues(texte)


def test_rien_n_est_coche_rien_ne_part():
    """Un formulaire que l'entreprise remplira : ses options restent."""
    texte = VISITE.replace("☒", "☐")
    assert retenues(texte) is texte
    assert retenues("☒ Oui\n") == "☒ Oui\n" and retenues("") == ""


def test_la_coche_ecrite_en_lettre():
    texte = "1.2.2 OPC\n☐ Sans objet pour cette opération\nX Le maître d'ouvrage a attribué la mission à :\nBureau Exemple\n1.3 Lots\n"
    assert _lues(texte) == ["1.2.2 OPC", "X Le maître d'ouvrage a attribué la mission à :", "Bureau Exemple", "1.3 Lots"]
    assert retenues("☐ Panneaux\nx 2 unités par porte\n") == "☐ Panneaux\nx 2 unités par porte\n"


def test_deux_cases_sur_une_ligne():
    assert _lues("Catégorie :\n☐ Construction neuve ☒ Réhabilitation\nL'objet du marché\n") == ["Catégorie :", "☒ Réhabilitation", "L'objet du marché"]
    assert _lues("Urgence : ☒ immédiate ☐ urgente ☐ routine\nObjet : réponse\n") == ["Urgence : ☒ immédiate", "Objet : réponse"]


def test_la_case_qui_ferme_la_ligne_porte_sur_ce_qui_la_precede():
    assert _lues("Clause sociale : oui ☒ non ☐\nL'entreprise réserve des heures.\n") == ["Clause sociale : oui ☒", "L'entreprise réserve des heures."]


def test_apres_une_liste_a_cocher_le_texte_reprend_pour_tous():
    texte = ("Intervenants :\n☒ Maîtrise d'œuvre :\n☐ Assistance :\n☐ Bureau d'études structure :\nCes missions sont réalisées par les intervenants "
             "nommés plus loin.\n")
    assert _lues(texte) == ["Intervenants :", "☒ Maîtrise d'œuvre :", "Ces missions sont réalisées par les intervenants nommés plus loin."]


def test_un_titre_separe_deux_groupes():
    """« Sans objet » d'un article ne répond pas à la case de l'article suivant."""
    texte = "3.1 Avance\n☒ Sans objet\n3.2 Acompte\n☐ Mensuel\n☐ À l'avancement\n"
    assert _lues(texte)[2:] == ["3.2 Acompte", "☐ Mensuel", "☐ À l'avancement"]


@pytest.mark.parametrize("titre", ["ARTICLE 7 – DÉLAIS", "B – Engagement du titulaire", "b) : Tranches", "3.5.4 Mise à jour"])
def test_les_titres_qui_arretent_une_option(titre):
    assert titre in retenues(f"☒ Sans objet\n☐ Les prix sont actualisés.\nLa formule est la suivante.\n{titre}\nSuite\n")


def test_une_option_sans_fin_visible_ne_perd_que_sa_premiere_phrase():
    suite = "Le titulaire tient son chantier propre.\n" * (_MAX // 30)
    lu = retenues(f"☒ Sans objet\n☐ Les prix sont actualisés.\n{suite}")
    assert "actualisés" not in lu and lu.endswith(suite)


def test_deux_cases_loin_l_une_de_l_autre_ne_se_repondent_pas():
    texte = "☒ Sans objet\n" + "Le titulaire tient son chantier propre.\n" * (_MAX // 30) + "☐ Une visite est prévue.\n"
    assert "☐ Une visite est prévue." in retenues(texte)


def test_les_places_restent_celles_du_texte_sans_accents():
    """« … » devient trois points quand les accents partent : il reste dans l'option vidée, et la source d'un fait lu plus loin tombe juste."""
    texte = "☒ Sans objet\n☐ Première formule… puis « ½ » et l’œuvre.\n2. Pénalités : 150 € par jour\n"
    assert len(_strip_accents(retenues(texte).lower())) == len(_strip_accents(texte.lower()))
    assert "premiere" not in Texte(texte).plie and "Première" in Texte(texte).brut and len(Texte(texte).plie) == len(texte)


def _piece(type_: str, texte: str) -> SimpleNamespace:
    return SimpleNamespace(type=type_, file_name=f"{type_}.pdf", extracted_text=texte, uploaded_at=None, id=type_)


def test_la_visite_que_l_acheteur_n_a_pas_retenue_n_est_pas_obligatoire():
    lu = visite.du_dossier([_piece("rc", VISITE)])
    assert lu.lue.statut == "aucune" and "Il n'est pas prévu de visite" in lu.source["excerpt"]
    assert visite.du_dossier([_piece("rc", VISITE.replace("☒ ", "").replace("☐ ", ""))]).lue.statut == "obligatoire"


def test_la_penalite_que_l_acheteur_n_a_pas_retenue_ne_se_lit_pas():
    texte = ("4.3 Pénalités de retard\n☒ Le retard est puni d'une pénalité de 200 € par jour calendaire de retard.\n"
             "☐ Les pénalités de retard sont de 950 € par jour calendaire de retard.\n4.4 Autres\n")
    (_, brut, plie), = textes_normalises([_piece("ccap", texte)], ("ccap",))
    assert brut == texte and "200" in plie and "950" not in plie


def test_l_ia_apprend_ce_que_dit_une_case_et_seulement_s_il_y_en_a():
    from services.ai import dce_analyzer, memoire_dossier
    assert "l'option que l'acheteur a retenue" in consigne(VISITE) and consigne("☐ Oui ☐ Non") == "" == consigne("Lot 1")
    assert dce_analyzer._contenu_utilisateur(VISITE)[0]["text"].startswith(consigne(VISITE))
    assert dce_analyzer._contenu_utilisateur("Lot 1")[0]["text"].startswith("Voici les documents")
    assert memoire_dossier.consigne is consigne
