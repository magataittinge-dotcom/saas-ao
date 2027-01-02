"""Ce que l'acheteur demande de trouver dans le mémoire technique, lu SANS IA.

Deux lectures, le même résultat (``listes_du_memoire``) :

- **la liste annoncée** par un règlement, un cahier des charges ou un additif : « le mémoire technique comprendra : … ».
  On part du mot « mémoire technique » (ou « note méthodologique »…), on lit la phrase qui l'entoure, et l'on ne retient la
  liste qui suit que si cette phrase dit bien que c'est le CONTENU du mémoire : un critère de notation, un barème, la liste
  des pièces de l'offre, une règle de mise en page ne sont pas des parties du mémoire ;
- **le cadre de mémoire** joint au dossier : ses rubriques, dans l'ordre de l'acheteur.

Rien n'est inventé : sans liste, rien. Un prix, une pièce de l'offre, une signature ne deviennent jamais une partie du
mémoire (frontière chiffrage). Module pur : ni base, ni fichier, ni modèle.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from itertools import accumulate, islice, takewhile
from typing import NamedTuple

from services.listes_texte import (
    CLASSE_PUCES, INTITULE_MAX, MAX_TITRE, PUCES, TIRETS, Ligne, Repere, Rubrique, Texte,
    a_remplir, abrege, annonce_la_reponse, debut_de_phrase, en_capitales, est_une_consigne, fond, intitule_de_groupe, ligne_de_sommaire, lire_liste, pied_de_page,
    invite_a_ecrire, places_a_remplir, reperes, sans_etiquette, suit, titre_d_article, titre_et_consigne,
)
from services.memoire_criteres import DES_PAGES, _THEMES, _racines, _racines_precises
from services.pieces_demandees import dessin

MAX_LIBELLE = 160                # « Enjeux spécifiques au chantier identifiés et mesures prévues pour … » : les mots de l'acheteur entiers
MAX_PARTIES_LUES = 25
MAX_DETAILS = 2500           # ce que l'acheteur écrit sous une rubrique, transmis à la rédaction
MAX_EXTRAIT = 700            # de quoi retrouver et surligner la rubrique dans la pièce
_MAX_OBJETS = 200            # occurrences de « mémoire technique » examinées dans un même texte
_MAX_LISTES = 10             # listes gardées dans un même texte
_MAX_LIGNES = 160            # lignes lues après une annonce
_MAX_LIGNES_CADRE = 1500


# ── Libellés ──────────────────────────────────────────────────────────────────

_NOTE = re.compile(r"[\s(\[:;,/–—-]*(?:notee?s?\s+)?(?:(?:sur|/)\s*)?\d{1,3}(?:[.,]\d{1,2})?\s*(?:%|pts?\b\.?|points?\b)"
                   r"(?:\s*(?:au\s+)?maxi?(?:mum)?\.?)?\s*[)\]]?[\s.;,]*$|[\s(\[]*(?:sur|/)\s*\d{1,3}\s*[)\]]?[\s.;,]*$"
                   # « (2 pages maximum) », « : 5 pages au plus »
                   r"|[\s(\[:;,/–—-]*(?:(?:maxi(?:mum)?|max\.?|limitée?s?\s+à|en|sur)\s+)?(?:\d{1,3}|une|deux|trois|quatre|cinq|six|dix)\s*(?:pages?|p\.)"
                   r"(?:\s*(?:A\s?[34]|recto(?:[\s/-]*verso)?))*(?:\s*(?:au\s+)?(?:maxi(?:mum)?|max|plus)\b\.?)?(?:,?\s*hors\s[^()]{1,30})?"
                   r"\s*[)\]]?[\s.;,]*$", re.I)
# « Sous-critère n° 2 (15 points) : Les moyens humains », « Performance environnementale (5 points) : gestion des déchets »
_BAREME = r"\(\s*(?:not[ée]e?\s+)?(?:sur\s+)?\d{1,3}(?:[.,]\d{1,2})?\s*(?:%|pts?\b\.?|points?\b)(?:\s*(?:au\s+)?maxi?(?:mum)?\.?)?\s*\)"
_BAREME_EN_TETE = re.compile(rf"^\s*{_BAREME}\s*[:–—-]?\s*(?=\w)", re.I)
_BAREME_AU_MILIEU = re.compile(rf"\s*{_BAREME}(?=\s*[:–—-])", re.I)
_COUPE_DE_PHRASE = re.compile(r"\.\s+(?=[A-ZÀ-Ý0-9])")
_VAGUE = re.compile(r"[\s,;(]*(?:\betc\b[\s.…]*|…|\.\.\.)[)\s]*$", re.I)
_LIEN_DE_LISTE = re.compile(r"^(?:\(?(?:[A-Za-z]|\d{1,2})\)\s+)?(?:(?:et|ou|puis|enfin|ainsi que)\b,?\s+)?(?:(?:[Ll]e cas échéant|[ÉéEe]ventuellement)\s*,?\s+)?")
_SIGLES = frozenset("BIM BSD BTP CV DICT DOE DTU EDF EPI GPA HQE ISO OPR PAC PAE PAQ PGC PPSPS PRE QSE RSE SAV SOGED SOPAQ SOPRE "
                    "SPS TCE VRD VMC".split())
# Un titre en capitales perd souvent ses accents : ceux des mots du métier sont rendus.
_JUSTES = (
    "méthodologie méthode méthodes sécurité qualité déchets déchet exécution délai délais matériel matériels matérielle "
    "matérielles matériaux référence références hygiène santé équipe équipes présentation opératoire opératoires contrôle "
    "contrôles autocontrôle autocontrôles démarche développement période phasage prévisionnel planification prévention "
    "réalisation réception réserves propreté préparation compréhension spécifique spécifiques général générale généraux "
    "intégration mémoire procédés procédé protégé réemploi réseaux traçabilité société sociétés œuvre désamiantage détaillé "
    "détaillée énergie énergies étanchéité étude études évacuation expérience expériences compétence compétences affectés "
    "affectées dédié dédiés dédiée dédiées proposé proposés proposée proposées réservé réservés réservée réservées levée réponse réponses "
    "apporté apportés apportée apportées réalisé réalisés réalisée réalisées employé employés employée employées utilisé utilisés "
    "utilisée utilisées démarrage déroulement démolition dépose échafaudage échafaudages électricité électrique électriques "
    "élément éléments état bâtiment bâtiments tâche tâches maîtrise maître précaution précautions préalable préalables "
    "précision précisions spécificité spécificités difficulté difficultés responsabilité responsabilités capacité capacités "
    "proximité réactivité disponibilité conformité continuité activité activités nécessaire nécessaires modalité modalités "
    "arrêté arrêtés arrêtée arrêtées élimination matière matières équipement équipements réaliser "
    "préservation caractéristique caractéristiques végétal végétaux végétation entité numérique numériques écologique écologiques économie économies efficacité intérêt à après").split()
_ACCENTS = {fond(m): m for m in _JUSTES}
# Ceux qui, sans accent, sont un autre mot : « les véhicules que l'entreprise utilise ».
_AMBIGUS = frozenset("a affectes apporte apportes employe employes propose proposes reserve reserves utilise utilises".split())
_MOT = re.compile(r"[^\W\d_]+")


def _accentue(titre: str) -> str:
    """« Moyens humains et materiels affectes au chantier », « garantir la sante et la securité » : un titre saisi en capitales, puis repassé en
    minuscules. Un seul mot du métier sans son accent le dit, et tous reprennent le leur."""
    def rendu(m: re.Match) -> str:
        mot = m[0].lower() if re.fullmatch(r"[a-zà-ÿ]{4,}[A-ZÀ-Ý][a-zà-ÿ]+", m[0]) else m[0]         # « environnementAle »
        juste = _ACCENTS.get(fond(mot)) if sans_accent and mot.lower() not in _JUSTES else None
        return mot if juste is None else juste[0].upper() + juste[1:] if mot[0].isupper() else juste
    mots = [mot.lower() for mot in _MOT.findall(titre)]
    sans_accent = any(mot not in _AMBIGUS and mot not in _JUSTES and fond(mot) in _ACCENTS for mot in mots)
    return re.sub(r"\b(des|les) réservés\b", r"\1 réserves", _MOT.sub(rendu, titre), flags=re.I)


def _sans_fin(motif: re.Pattern[str], texte: str) -> str:
    """Retire ``motif`` au bout du texte ; seule la fin est regardée, une ligne de cent mille tirets ne coûte rien."""
    return texte[:-60] + motif.sub("", texte[-60:])


_OUVERTE = re.compile(r"(?<=\w)\s*[(\[][^()\[\]]*$")                # « Moyens (effectifs : 1 page / matériels », sa longueur ôtée


def sans_ses_points(titre: str) -> str:
    """« (5 points) : Sécurité du chantier » : « Sécurité du chantier »."""
    return _BAREME_EN_TETE.sub("", titre, count=1)


def libelle(brut: str) -> str:
    """Le titre d'une partie : sans numéro, sans barème ni longueur (« (10 points) », « (2 pages maximum) »), en minuscules, coupé entre
    deux mots."""
    t = _BAREME_AU_MILIEU.sub("", sans_ses_points(" ".join(brut[:MAX_TITRE].split())))
    t = _COUPE_DE_PHRASE.split(t, maxsplit=1)[0]               # le dernier s'arrête à la fin de sa phrase
    t = _sans_fin(_VAGUE, _sans_fin(_NOTE, t)).strip(f" {PUCES}{TIRETS};,.:")
    t = _OUVERTE.sub("", _LIEN_DE_LISTE.sub("", _sans_fin(_NOTE, t)))
    if not t:
        return ""
    if en_capitales(t):
        t = re.sub(r"[^\W\d_]+", lambda m: m[0] if m[0] in _SIGLES else _ACCENTS.get(fond(m[0]), m[0].lower()), t)
    t = _accentue(t)
    t = t[0].upper() + t[1:]
    if len(t) > MAX_LIBELLE:
        t = t[: MAX_LIBELLE - 1].rsplit(" ", 1)[0].rstrip(" ,;:-–") + "…"
    return t


# ── De quoi parle un élément ──────────────────────────────────────────────────

_METIER = frozenset().union(*_THEMES.values()) | _racines(
    "organisation comprehension contrainte difficulte analyse phasage occupe notice fiche methode coordination variante plan "
    "tache rendement innovation insertion social confort acces logistique moyens intervention reconnaissance fourniture provenance "
    "astreinte maintenance entretien commande continuite proprete pilotage expertise demolition reemploi carbone")
_HORS_MEMOIRE = re.compile(
    r"\W{0,3}(?:l'|la |le |les |un |une |des |du |son |sa |ses |votre |vos )?\W{0,3}(?:"
    # une pièce de l'offre ou du marché
    r"acte d'engagement|a\.? ?e\.?$|c?\.?d\.?p\.?g\.?f\b|b\.?p\.?u\b|d\.?q\.?e\b|bordereaux? (?:des? )?prix|detail (?:quantitatif|estimatif)|"
    r"devis|c\.?c\.?[atp]\.?p?\b|c\.?c\.?a\.?g\b|cahier des? clauses|reglement d|r\.?i\.?b\b|releve d'identite|k ?bis|dc ?\d\b|"
    r"d\.?u\.?m\.?e\b|(?:attestation|certificat|declaration)s? (?:d'assurance|fiscale|sociale|sur l'honneur|de vigilance)|"
    r"memoire (?:technique|justificatif)|(?:presente? )?(?:cadre|trame) d[eu] (?:memoire|reponse|c?dpgf|bordereau|bpu|dqe)|offre (?:de prix|financiere)|lettre de candidature|"
    # un prix : le mémoire n'en parle pas
    r"prix\b|cout\b|montant\b|tarif|decomposition (?:du|des) prix|sous[- ]detail|(?:analyse de l')?incidence financiere|"
    # la mise en page, la remise
    rf"\d+ pages?\b|{DES_PAGES}|police\b|arial\b|times\b|format\b|interligne|pdf\b|word\b|excel\b|recto|"
    # la suite du règlement
    r"jugement|negociation|voies (?:et delais )?de recours|conditions? (?:d'envoi|de remise|de participation)|"
    r"renseignements complementaires|delai de validite|"
    # « apportant toutes les précisions nécessaires, pour traduire son savoir-faire » : comment le remplir, pas de quoi parler
    r"(?:toute?s? )?(?:les )?(?:precisions|informations|indications|elements|explications|justifications?|renseignements) (?:necessaires?|utiles?)\b(?! (?:sur|relati|concernant))|"
    # l'identité et la signature
    r"signature|date\b|cachet|fait a\b|nom commercial|raison sociale|denomination|siret|"
    r"adresse(?! de l'(?:agence|atelier|antenne|depot))|objet (?:du|de la|de l')|intitule (?:du|de l)|lots? (?:n|concerne|vise)|"
    r"entreprise ?:?$|je soussigne|"
    r"\d{1,2} (?:janvier|fevrier|mars|avril|mai|juin|juillet|aout|septembre|octobre|novembre|decembre)|"
    # de même, sauf quand la suite parle du métier : « Modalités de remise », mais « Modalités d'intervention en site occupé »
    r"(?P<sauf>attribution|recours|(?:sous[- ])?criteres?|modalites|nom (?:du|de l|et)|coordonnees|identification (?:du|de l)|"
    r"identite (?:du|des?|d)|pouvoir|candidat)\b)")
# Une consigne, pas un champ à remplir : « Le candidat décrira les dispositions retenues. »
_CONSIGNE = re.compile(r"\W*(?:chaque |les? |la |l')?(?:candidat|entreprise|entrepreneur|soumissionnaire|concurrent|memoire technique)s? (?!technique)\w{2,}")


def _hors_memoire(titre: str) -> bool:
    titre = titre[:MAX_LIBELLE]
    m = _HORS_MEMOIRE.match(fond(titre))
    return bool(m) and not (m["sauf"] and _du_metier(titre[m.end():]))


def _du_metier(titre: str) -> bool:
    titre = titre[:MAX_LIBELLE]
    return bool((_racines(titre) if len(titre) < 40 else _racines_precises(titre)) & _METIER)


# ── La phrase qui annonce ─────────────────────────────────────────────────────
# Toutes ces expressions se lisent sur un texte sans accents ni capitales, aux espaces simples.

_SORTE = r"(?:technique|justificati(?:f|ve)|methodologique|explicati(?:f|ve)|descripti(?:f|ve)|environnementale?|technico[- ]\w+)s?"
_OBJET = re.compile(
    rf"(?:(?:memoire|note|notice)s?\s+{_SORTE}(?:\s*(?:,|et|ou|/)\s*{_SORTE})?|offre\s+technique|"
    r"memoire(?!s|\s+(?:en|des?|du|d'|sur)\s+(?:reclam|defen|repl|repon|trava|depens|frais|fin|synth)))\b")
_CHOSES = (r"(?:elements?|points?|themes?|thematiques?|rubriques?|chapitres?|informations?|items?|(?:sous[- ])?parties|sujets?|aspects?|"
           r"renseignements?|documents?|justificati(?:fs?|ons?)|paragraphes?|volets?|sections?|indications?|precisions?|dispositions?|"
           r"pieces?|questions?|donnees)")
_PLAN = r"(?:plan|sommaire|trame|structure|canevas|cadre|ordre|modele|schema|decoupage|table des matieres|contenu)"
_ER = (r"(?:comport|precis|detaill|present|indiqu|expos|explicit|expliqu|abord|integr|developp|trait|mentionn|justifi|renseign|illustr|"
       r"montr|demontr|apport|list|enumer|evoqu|argument|propos|analys)")
_CONJUGUE = (
    rf"{_ER}(?:era|eront|ant)|(?:comport|precis|indiqu|expos|expliqu|abord|integr|trait|mentionn|justifi|renseign)e(?:nt)?|"
    r"presente(?:nt)?(?=\s+(?:l|un|des|notamment|au|son|sa|ses|:)|\s*$)|compren(?:d|nent|dra|dront|ant)|contien(?:t|nent|dra|dront)|"
    r"contenant|decri(?:t|vent|ra|ront|vant)|inclu(?:t|ent|ra|ront|ant)|repren(?:d|nent|dra|dront|ant)|repond(?:ra|ront|ant)?|"
    r"fourni(?:t|ra|ront|ssant)|joind(?:ra|ront)|joignant|f(?:era|aisant) (?:apparaitre|figurer|etat)|figure(?:nt|ra|ront)|"
    r"apparait(?:ra|ront)?|port(?:e|era|ant) sur")
_FORME = r"(?:structure|organise|compose|constitue|decompose|articule|redige|etabli)"
_INFINITIF = (rf"(?:{_ER}er|comprendre|contenir|decrire|inclure|reprendre|repondre|fournir|joindre|faire (?:apparaitre|figurer|etat)|"
              r"figurer|apparaitre|mettre en evidence)")
_PASSE = (r"(?:precise|detaille|developpe|fourni|joint|indique|presente|decrit|aborde|traite|expose|explicite|justifie|mentionne|"
          r"renseigne|annexe)e?s?")
# Un verbe qui dit un contenu : « comprendra », « précisant », « devra obligatoirement comporter », « seront joints ».
_CONTENU = re.compile(
    rf"\b(?:{_CONJUGUE}|{_FORME}|(?:devra|devront|doit|doivent|pourra|pourront|faudra|convient|demande|prie|invite|tenue?|a|pour|de|"
    rf"permettr\w+|permettant)\s+(?:[\w']+\s+){{0,5}}?{_INFINITIF}|"
    rf"(?:sera|seront|devra|devront|doit|doivent|etre|y)\s+(?:[\w']+\s+){{0,3}}?{_PASSE})\b")
_SUIVANT = re.compile(
    rf"\b(?:{_CHOSES}|{_PLAN})\s+(?:[\w']+\s+){{0,4}}?(?:suivante?s?|ci[- ]?(?:apres|dessous)|enonces?|listes?)\b|\bcomme\s+suit\b|"
    rf"\bde\s+la\s+(?:facon|maniere)\s+suivante|\b(?:contenu|plan|sommaire)\s+(?:\w+\s+)?est\s+le\s+suivant")
_LIEN = re.compile(r"\b(?:avec|selon|suivant|sur|autour|respect\w*|suiv(?:ra|re|ant)|conform\w*|traitant|base|dont|accompagne|complete|"
                   r"en \w+ (?:parties|points|chapitres))\b")
_AMORCE = re.compile(r"\b(?:avec|notamment|entre autres?|en autres?|a savoir|dont|incluant|soit|en particulier|au minimum|au moins)\W*$")
_DANS = re.compile(r"\b(?:dans|au titre d[eu]|au sein d[eu]|a travers|via|par le biais d[eu])\s*(?:le|la|l'|son|sa|leur|un|une|ce|cette|ledit)?$")
_CONTENU_DU = re.compile(rf"\b(?:{_CHOSES}|{_PLAN}|composition)\s+(?:[\w']+\s+){{0,6}}?"
                         r"(?:du|de(?: la)?|de l'|d'un|dans (?:le|son)|au|pour(?: (?:le|un|son))?)(?: \w+)?$")
_SEUL = re.compile(r"\W*(?:article\s+\d+\W*)?(?:(?:le|la|un|une|du|de|presentation|composition|constitution|volet|sous-dossier|piece)\s*)*$")
# Le mémoire n'est que cité : « conformément à son mémoire technique, l'entreprise fournira : ». Sauf « … qui devra présenter : ».
_CITE = re.compile(r"\b(?:conformement a|en conformite avec|selon|suivant|en complement d[eu]|en sus d[eu]|outre|en plus d[eu]|hormis|hors|sauf|"
                   r"apres (?:[\w']+ )?(?:d[eu]|le)|au vu d[eu]|au regard d[eu]|sur (?:la )?base d[eu]|a partir d[eu]|en application d[eu])\s*"
                   r"(?:le|la|l'|son|sa|leur|un|une|ce|du)?$")
_RELATIVE = re.compile(r"\W*(?:qui|(?:dans )?le(?:quel|squels)|(?:dans )?laquelle|ou|devant|\w+ant)\b")
_AUTRE_SUJET = re.compile(
    r"(?:^|[,.]|\bet\b)\s*(?:les?\s+(?:offres?|dossiers?|plis?|pieces|candidatures?|marches?|prix|bordereau|titulaire|cctp|ccap|travaux|"
    r"prestations|ouvrages|lots?)|l'offre|l'acte|la\s+(?:candidature|proposition financiere|dpgf|decomposition))\b")
_NEGATION = re.compile(r"\bne\s+(?:[\w']+\s+){1,3}?(?:pas|aucune?|jamais)\b|\ben aucun cas\b")
# Ce n'est pas le contenu du mémoire : la façon de le noter, de le rejeter, de le présenter, de le remettre.
_JUGEMENT = re.compile(
    r"\b(?:(?:sera|seront|est|sont|etre|fera l'objet)\s+(?:[\w']+\s+){0,3}?(?:note|juge|evalue|apprecie|analyse|classe|pondere|rejete|"
    r"elimine|ecarte|calcule|attribue|remis|nomme|signe)e?s?|notation|note|noter|ponderation|bareme|apprecier|juger|evaluer)\b")
_HORS_SUJET = re.compile(
    r"\b(?:(?:sous[- ])?criteres?|bareme|notation|ponderation|formats?|regles?|adresses?|dates?|delais? suivant|modalites|conditions?|"
    r"prix|montants?|logiciels?|extensions?|fichiers?|lots? suivant)\b|\b(?:hors|hormis|sauf)$")
# Un document du chantier, pas de l'offre : « L'entrepreneur soumet au visa du maître d'œuvre, avant le démarrage des travaux, des notes
# méthodologiques décrivant : », « Établissement des plans d'exécution, fiches techniques, notes méthodologiques ». Sauf si la phrase
# parle du candidat ou de son offre.
_AU_CHANTIER = re.compile(
    r"\bvisas?\b|\b(?:plans|etudes) d'execution\b|\bavant (?:[\w']+ ){0,2}?mise en (?:oe|œ)uvre\b|"
    r"\b(?:avant|des|pendant|durant|lors|cours|en|apres)\s+(?:[\w']+\s+){0,2}?"
    r"(?:demarrage|commencement|debut|periode de preparation|phase (?:de )?(?:preparation|d'execution|execution)|notification)\b|"
    r"\b(?:a|avant|lors de|apres|des) la (?:reception|livraison|fin)\s+(?:des?|du|de l')\s*(?:travaux|ouvrages?|chantier|batiments?)\b")
_DE_L_OFFRE = re.compile(r"\b(?:candidat|soumissionnaire|concurrent|offre)s?\b")
_EN_PLUS = re.compile(r"\b(?:egalement|aussi|en outre|par ailleurs|en complement|en sus|outre)\b")
_REPRISE = re.compile(
    r"\s*\(|\W*(?:(?:(?:dans|a|sur)\s+)?(?:ce|cette|ledit|ladite|le present|la presente)\s+(?:document|memoire|note|notice|dossier|piece)\b|"
    r"il\b|elle\b|celui[- ]ci|celle[- ]ci|ce dernier|cette derniere|on y\b|y\b|en particulier|notamment)")
_CANDIDAT = re.compile(rf"\W*(?:(?:chaque|le|la|les|l')\s*(?:candidat|entreprise|soumissionnaire|entrepreneur|concurrent|societe)s?\b|"
                       rf"(?:les|ces)\s+{_CHOSES}\b|(?:cadre|trame|modele)\b)")
_OUVRE_UNE_LISTE = re.compile(r":[^\S\n]*\n")
_SIGNE = re.compile(r"[:;(]|[.!?](?=\s|$)|\n")


def _du_chantier(avant: str, apres: str) -> bool:
    """La phrase parle d'un document du chantier. Lue jusqu'au verbe qui dit le contenu : « … décrivant les moyens en phase d'exécution »
    est bien le mémoire de l'offre."""
    verbe = _CONTENU.search(apres)
    phrase = f"{avant} {apres[:verbe.start()] if verbe else apres}"
    return bool(_AU_CHANTIER.search(phrase)) and not _DE_L_OFFRE.search(phrase)


def _sous_une_liste_du_chantier(t: Texte, phrase: int) -> bool:
    """« L'entrepreneur présentera au maître d'œuvre, un mois avant la mise en œuvre des produits : », puis, à sa troisième puce, « les
    graves traitées (mémoire justificatif comportant : formulation, origine…) » : le dossier d'agrément d'un produit, pas le mémoire de l'offre."""
    deux_points = None
    for m in _OUVRE_UNE_LISTE.finditer(t.brut, max(0, phrase - 900), phrase):
        deux_points = m.start()
    return deux_points is not None and _du_chantier(" ".join(t.plie[debut_de_phrase(t, deux_points):deux_points].split()), "")


def _dit_le_contenu(avant: str, apres: str) -> bool | None:
    """La phrase « avant [mémoire technique] apres : » annonce-t-elle le contenu du mémoire ? True : oui ; False : peut-être, la
    liste doit alors parler du métier ; None : non."""
    verbes = list(_CONTENU.finditer(apres))
    verbe = verbes[-1].start() if verbes else 0
    if (_du_chantier(avant, apres) or _AUTRE_SUJET.search(apres) or _JUGEMENT.search(apres, verbe) or _HORS_SUJET.search(apres, verbe)
            or _NEGATION.search(apres, max(0, verbe - 4)) or _CITE.search(avant) and not _RELATIVE.match(apres)):
        return None
    avant_note = bool(_JUGEMENT.search(avant) or _HORS_SUJET.search(avant))
    if verbes:                                                 # « critère … au vu du mémoire technique, décomposé comme suit : »
        return None if avant_note and re.fullmatch(_FORME, verbes[-1].group(0)) else True
    if _DANS.search(avant):
        return True if not avant_note and (_CONTENU.search(avant) or _SUIVANT.search(apres)) else None
    if _SUIVANT.search(apres):
        return True if _LIEN.search(apres) else None
    if _AMORCE.search(apres) or len(apres) <= 60 and (_CONTENU_DU.search(avant) or _SEUL.match(avant)):
        return False
    return None


# « À ce document seront joints des documents explicatifs, notamment : », « il devra être joint : » ; mais « il sera joint à l'offre et décrira : ».
_JOINT = r"\bjoi(?:nts?|ntes?|ndr\w+|gn\w+)\b"
_JOINTES = re.compile(_JOINT + r"(?!\s+(?:a|au|aux|dans)\b)")
_AU_MEMOIRE = re.compile(r"\b(?:auquel|a laquelle|y)\b")
_AU = re.compile(r"\b(?:au|a (?:ce|son|leur|votre))(?: present)?$")


def _a_joindre(avant: str, dite: str, autre_phrase: bool) -> bool:
    """La phrase demande des documents en plus du mémoire. Dans celle qui le nomme, c'est d'abord lui que l'on joint, sauf « au mémoire
    technique seront joints : ». ``avant`` : ce qu'elle dit avant de le nommer."""
    if not autre_phrase and _AU.search(avant):
        return bool(re.search(_JOINT, f"{avant} {dite}"))
    verbes = list(_CONTENU.finditer(dite))
    return bool(verbes and _JOINTES.search(dite, verbes[-1].start()) and (autre_phrase or _AU_MEMOIRE.search(dite)))


class _Annonce(NamedTuple):
    phrase: int                       # où commence la phrase qui annonce
    liste: int                        # où commence la liste
    sure: bool                        # False : la liste doit en plus parler du métier
    parent: tuple[Repere, ...] = ()   # le repère de la ligne qui annonce
    fin: int | None = None            # la liste est dans la phrase et s'arrête là
    jointes: bool = False             # « à ce document seront joints : » des documents de plus, pas les parties du mémoire
    partielle: bool = False           # « présentant l'organisation et les moyens », « devront notamment préciser : » : ne dit pas tout


_MAX_EN_SUSPENS = 130
# « Le titulaire indiquera les zones de dépôt des déblais dans son mémoire technique », puis « ■ Ordres de service : » : la phrase a dit ce qu'elle
# demande, et les puces d'après sont les articles suivants du contrat.
_DEMANDE_DITE = re.compile(r"\b(?:indiqu|precis|decri|detaill|present|expos|justifi|mentionn|fourni|determin|don)\w* (?:les? |la |l'|des? |du |une? |ses |son |sa |leurs? )"
                           r"(?!.*\b(?:suivante?s?|ci[- ]dessous|ci[- ]apres)\b)\S.* dans (?:son|sa|le|la|leur|un|une|l')$")
# « Mémoire technique contenant les éléments fixés à l'article 4 » : la liste est là-bas, et ce qui suit est la rangée d'après du tableau.
_LISTE_AILLEURS = re.compile(r"\W*(?:tous )?(?:les|des) (?:elements|informations|points|rubriques|renseignements|precisions|chapitres|items) (?:\w+ ){0,2}?"
                             r"(?:fixe|prevu|demande|mentionne|liste|defini|decrit|enumere|indique|cite|vise|exige|requi|detaille|precise)\w* "
                             r"(?:a l'(?:article|annexe)|aux articles|au paragraphe|au point)\b")
_NOTAMMENT = re.compile(r"\b(?:notamment|entre autres?|en particulier)\b")


def _annonce_dessous(t: Texte, ligne: Ligne) -> _Annonce | None:
    """« ▪ Un mémoire technique présentant … », puis « o Les entreprises devront notamment préciser : » et sa liste."""
    debut = ligne.debut + ligne.brut.find(ligne.reste)
    fin = t.brut.find(":", debut, debut + 250)
    dite = " ".join(t.plie[debut:fin].split()) if fin > 0 else ""
    suivante = next((x for x in t.lignes(fin + 1, 3) if x.brut), None) if _CANDIDAT.match(dite) or _REPRISE.match(dite) else None
    if suivante and suivante.reperes and "\n" in t.brut[fin:suivante.debut + 1] and _dit_le_contenu("", dite):
        return _Annonce(debut, fin + 1, True, tuple(ligne.reperes), partielle=bool(_NOTAMMENT.search(dite)))
    return None


def _annonces_de(t: Texte, a: int, b: int) -> Iterator[_Annonce]:
    """Les endroits où peut commencer la liste annoncée par le « mémoire technique » écrit de ``a`` à ``b`` : après le
    deux-points de sa phrase, dans une parenthèse, dans la phrase même (« doit comporter les moyens humains, le planning… »),
    ou de même dans l'une des trois suivantes si elle le reprend (« Ce document comprendra : »)."""
    phrase = debut_de_phrase(t, a)
    ligne = t.brut[phrase:a].partition("\n")[0].rstrip()
    trouves, reste = reperes(ligne)
    parent = tuple(trouves)
    note = parent and "critere" in parent[0].genre                            # « Critère n° 2 – Mémoire technique (40 points) : » dit comment il est noté
    avant = " ".join(t.plie[phrase + len(ligne) - len(reste) if parent and not note else phrase:a].split())
    titre = bool(_SEUL.match(avant))
    if parent and _sous_une_liste_du_chantier(t, phrase):
        return
    debut, phrases, essais, i, limite = b, 0, 0, b, min(len(t.brut), b + 900)

    def dite_jusqu_a(fin: int) -> str:
        return " ".join(t.plie[debut:fin].split()).rstrip(" :")

    def verdict(fin: int) -> bool | None:
        dite = dite_jusqu_a(fin)
        if phrases == 0:
            return _dit_le_contenu(avant, dite)
        return True if not _EN_PLUS.search(dite) and _dit_le_contenu("", dite) else None

    while i < limite and essais < 8:
        m = _SIGNE.search(t.brut, i, limite)
        fin, signe = (m.start(), m.group(0)) if m else (limite, ".")
        i = fin + 1
        if signe == "\n":
            suivantes = t.lignes(i, 3)
            pleine = next((x for x in suivantes if x.brut), None)
            if pleine and not pleine.reperes and suivantes[0].brut:
                continue                                                      # la phrase continue à la ligne
            soeurs = pleine and {r.genre for r in pleine.reperes} & {r.genre for r in parent}
            if pleine and pleine.reperes and not soeurs and phrases == 0 and not _DEMANDE_DITE.search(avant) and verdict(fin) is not None:
                if dessous := _annonce_dessous(t, pleine):
                    yield dessous
                yield _Annonce(phrase, pleine.debut, False, parent)           # « CONTENU DU MÉMOIRE TECHNIQUE », sans deux-points
            if not pleine or pleine.reperes:
                limite = fin
            signe = "."
        if signe == "(":
            essais += 1
            fermee = t.brut.find(")", i, i + 700)
            if fermee < 0:
                return
            if not (_JUGEMENT.search(avant) or _HORS_SUJET.search(avant) or "valeur" in avant or phrases == 0 and _du_chantier(avant, dite_jusqu_a(fin))):
                yield _Annonce(phrase, i, False, fin=fermee)
            i = fermee + 1
            continue
        if signe == ":":
            essais += 1
            if (sure := verdict(fin)) is not None:
                yield _Annonce(phrase if phrases == 0 else debut, i, sure, parent, jointes=_a_joindre(avant, t.plie[debut:fin], phrases > 0),
                               partielle=bool(_NOTAMMENT.search(t.plie, debut, fin)))
            continue
        if signe == "." and abrege(t, fin):
            continue
        if verdict(fin):                                                      # « … devra comporter les moyens humains, le planning »
            verbe = list(_CONTENU.finditer(t.plie, debut, fin))               # ou « détaillera dans un mémoire environnemental, sa démarche, … »
            liste = verbe[-1].end() if verbe else b + 1 if phrases == 0 and t.brut[b] == "," else b
            if _DETERMINE.match(t.plie, liste) and not _LISTE_AILLEURS.match(t.plie, liste):
                yield _Annonce(phrase if phrases == 0 else debut, liste, False, fin=fin, partielle=True,
                               jointes=_a_joindre(avant, t.plie[debut:liste], phrases > 0))
        if phrases == 0 and _du_chantier(avant, dite_jusqu_a(fin)):
            return                                                            # « … des notes méthodologiques. Elles décriront : »
        phrases, debut = phrases + 1, i
        suite = t.plie[debut:min(limite, debut + 200)]
        if signe == ";" or phrases > 3 or not (_REPRISE.match(suite) or titre and _CANDIDAT.match(suite)):
            return


# ── Les éléments de la liste ──────────────────────────────────────────────────

@dataclass
class _Element:
    libelle: str
    debut: int
    fin: int
    fin_titre: int = 0                                         # la fin de son titre, sans ce qui est écrit dessous
    numero: str = ""                                           # « 1.2 » ; vide pour une puce
    lignes: list[str] = field(default_factory=list)            # ce que l'acheteur écrit dessous
    sous: list[_Element] = field(default_factory=list)         # ses sous-rubriques
    case: bool = False                                         # l'acheteur laisse une case à sa réponse


_DETERMINANT = r"(?:l'|d'|(?:les?|la|un|une|des|du|ses|son|sa|leurs?|toutes?|tous)\s)"
_DETERMINE = re.compile(rf"\s+(?:notamment\s+|au\s+moins\s+)?(?={_DETERMINANT})")
_ET = rf"\s(?:et|ainsi que)\s+(?={_DETERMINANT})"
# Les façons de séparer les éléments écrits à la suite dans une phrase, de la plus sûre à la moins sûre : (séparateur, combien
# il en faut).
_POINT_VIRGULE = (re.compile(r";"), 1)
_RANG = (re.compile(r"(?<!\S)\(?(?:[a-h]|\d{1,2})\s?[.)]\s"), 2)
_PUCE = (re.compile(rf"(?<=\s)[{CLASSE_PUCES}]\s"), 2)
# « …, le cas échéant, … » n'est qu'une incise ; « … et, le cas échéant, un planning » sépare bien deux éléments.
_VIRGULE_ARTICLE = (re.compile(rf",?\s(?:et|ainsi que),?\s+le cas echeant,?\s+(?={_DETERMINANT})|"
                               rf"(?<!cas echeant),(?!\s*le cas echeant)\s*(?:(?:et|ainsi que)\s+)?(?={_DETERMINANT})|{_ET}(?!le cas echeant)"), 1)
_VIRGULE = (re.compile(rf"[,.]\s|{_ET}"), 1)
# « la composition et la provenance des matériaux », « le tri, la collecte et l'évacuation des déchets » : un nom qui ne dit rien sans la
# suite reste avec elle.
_SANS_COMPLEMENT = (
    rf"{_DETERMINANT}\s*(?:nature|origine|provenance|composition|qualite|quantite|quantification|type|destination|durabilite|reparabilite|"
    r"performance|limitation|reduction|maitrise|prevention|gestion|suivi|traitement|tri|collecte|stockage|transport|evacuation|valorisation|"
    r"recyclage|elimination|entretien|maintenance|mise en (?:oeuvre|place))s?")
# « Rubrique 5 : décrire la gestion et la traçabilité des déchets » : le verbe annonce, il ne nomme rien.
VERBE_DE_TETE = re.compile(r"\s*(?:decrire|detailler|presenter|preciser|indiquer|expliquer|exposer|expliciter)\s+")
_SANS_SUITE = re.compile(rf"\s*{_SANS_COMPLEMENT}(?:(?:\s*,|\s+(?:et|ainsi que))\s+{_SANS_COMPLEMENT})*\s*")
# « les mesures prévues pour le tri, l'évacuation et la traçabilité des déchets » : la liste est dans le complément.
_POUR_SANS_SUITE = re.compile(rf"\b(?:pour|concernant|assurer|garantir|faciliter)\s+{_SANS_COMPLEMENT}(?:\s*,\s*{_SANS_COMPLEMENT})*\s*$")
# « la limitation des consommations et des transports » : un seul élément, à deux compléments.
_DE = r"(?:d(?:es|u)\s|de\s(?:la\s|l'))"
_DEUX_COMPLEMENTS = re.compile(rf"\s*{_SANS_COMPLEMENT}\s+{_DE}\s*\w+(?:\s\w+)?\s*")
_SECOND_COMPLEMENT = re.compile(rf"\s*{_DE}\s*\w+(?:\s\w+)?\s*")
# « Il sera également indiqué la durabilité des équipements, la réparabilité des équipements. » : la phrase d'après complète la liste.
_ENSUITE = re.compile(
    rf"\W*(?:il\s+(?:y\s+)?(?:sera|devra etre)\s+(?:egalement|aussi|en outre)\s+{_PASSE}|"
    rf"(?:il|elle|le candidat|l'entreprise|le soumissionnaire)\s+(?:{_CONJUGUE})\s+(?:egalement|aussi|en outre))(?=\s+{_DETERMINANT})")
# « les dispositions relatives à la gestion des déchets, à la réduction des nuisances et au choix des matériaux »
_A = r"(?:a\s+(?:la\s|l')|aux?\s)\s*"
_RELATIVES = re.compile(rf"\b(?:relati(?:f|ve)s?|quant)\s+(?={_A})")
_VIRGULE_A = (re.compile(rf"(?:,|\s(?:et|ainsi que)\s)\s*{_A}"), 1)
_FIN_DE_ZONE = re.compile(rf"[.](?=\s|$)|\n(?=[ \t]*\n)|\n(?=[ \t]*(?:[{CLASSE_PUCES}]|\d{{1,2}}[.)]|(?i:article)\s))")
_REPONSE = re.compile(r"\W*(?:reponses?|commentaires?|observations?)\b.{0,40}$")
_EN_TETE = re.compile(r"\W*(?:n[°o]|numeros?|themes?|thematiques?|rubriques?|elements?|(?:sous[- ])?criteres?|questions?|points?|items?|sujets?|attentes?|"
                      r"attendus?|demandes?|exigences?|informations?|intitules?|libelles?|designations?|descriptions?)\b.{0,60}$")
_ENTETE = re.compile(r"(?:(?:n[°o]?|numeros?|references?|(?:sous[- ])?criteres?|rubriques?|themes?|points|notes?|bareme|ponderation|pages?)(?:\t|$)){2,}")


def _champ(ligne: str) -> bool:
    """Une ligne à remplir ou à signer, un en-tête de tableau, un prix : rien que le mémoire doive traiter."""
    debut = fond(ligne[:60])
    return bool(_REPONSE.match(debut) or _ENTETE.match(debut)) or _hors_memoire(ligne) and not _CONSIGNE.match(debut)


def _element(titre: str, debut: int, fin: int, fin_titre: int, numero: str = "", dessous: Iterable[str] = ()) -> _Element:
    """Un titre coupé (trop long, ou suivi d'une seconde phrase) garde ses mots entiers en tête de ses lignes."""
    court, entier = libelle(titre), " ".join(titre.split()).rstrip(" ;,")
    coupe = court.endswith("…") or len(entier) > len(court) + 20
    return _Element(court, debut, fin, fin_titre, numero, [*([entier] if coupe else []), *dessous])


# « Moyens spécifiques proposés concernant : la propreté, la sécurité et l'hygiène du chantier : matériel et procédure » : le nom vient après.
_EN_SUSPENS = re.compile(r"\b(?:concernant|relati(?:f|ve)s?\s+aux?|portant\s+sur|liee?s?\s+aux?)\s*$")


def _elements(rubriques: Iterable[Rubrique]) -> list[_Element]:
    """Les éléments du premier niveau, avec leurs sous-rubriques. Ce qui est écrit dessous (consignes, sous-éléments) est rangé
    dans leurs lignes ; de même ce qui suit un deux-points ou une case du tableau (« Moyens humains : organigramme, CV »), sauf quand
    c'est lui qui distingue deux éléments (« Sécurité : prévention », « Sécurité : coordination »)."""
    rubriques, sortie = list(rubriques), []
    avant = Counter(_cle(r.titre.partition(":")[0]) for r in rubriques if r.niveau == 0 and ":" in r.titre and "\t" not in r.titre)
    for r in rubriques:
        brut = sans_ses_points(sans_etiquette(r.titre.strip("\t ")))
        titre, signe, suite = brut.partition("\t" if "\t" in brut else ":")
        if signe == ":" and _EN_SUSPENS.search(fond(titre)):
            nom, _, reste = suite.partition(":")
            if nom.strip() and len(titre) + len(nom) <= _MAX_EN_SUSPENS:
                titre, suite = f"{titre.rstrip()} {nom.strip()}", reste
        elif signe == ":" and (not (4 <= len(titre.strip()) <= 90 and suite.strip()) or avant[_cle(r.titre.partition(":")[0])] > 1 and len(brut) <= MAX_TITRE):
            titre, suite = brut, ""
        dessous = [x for x in (" ".join(suite.split()), *r.texte) if len(x) > 3 and not _champ(x)]
        lu = _element(titre, r.debut, r.fin, r.fin_titre, r.numero, dessous)
        lu.case = r.case
        if r.niveau == 0:
            sortie.append(lu)
        elif sortie:
            parent, ligne = sortie[-1], f"- {' '.join(brut.split())}"
            parent.lignes += [ligne, *dessous]
            parent.fin = r.fin
            if r.niveau == 1:
                parent.sous.append(lu)
            elif parent.sous:
                parent.sous[-1].lignes += [ligne, *dessous]
                parent.sous[-1].fin = r.fin
    return sortie


def _elements_dans_la_phrase(t: Texte, debut: int, fin: int | None) -> list[_Element]:
    """« … : la méthodologie ; les moyens humains ; le planning. »"""
    separateurs = (_POINT_VIRGULE, _RANG, _PUCE, _VIRGULE_ARTICLE, _VIRGULE)
    if fin is None:
        limite = min(len(t.brut), debut + 1500)
        fins = (m.start() for m in _FIN_DE_ZONE.finditer(t.brut, debut, limite) if m.group(0) != "." or not abrege(t, m.start()))
        fin = next(fins, limite)
    elif t.brut[debut - 1] != "(":
        separateurs = (_VIRGULE_ARTICLE,)                      # une phrase sans deux-points
    if verbe := VERBE_DE_TETE.match(t.plie, debut, fin):
        debut = verbe.end()
    if (relatives := _RELATIVES.search(t.plie, debut, fin)) and not t.plie[debut:relatives.start()].count(","):
        prefixe = re.compile(_A).match(t.plie, relatives.end(), fin)
        debut = prefixe.end() if prefixe and _VIRGULE_A[0].search(t.plie, prefixe.end(), fin) else debut
        separateurs = (_VIRGULE_A, *separateurs) if prefixe else separateurs
    for separateur, combien in separateurs:
        coupes = [m.span() for m in separateur.finditer(t.plie, debut, fin)]
        if len(coupes) >= combien:
            bornes = [(debut, debut), *coupes, (fin, fin)]
            morceaux: list[tuple[int, int]] = []
            for x, y in zip(bornes, bornes[1:]):
                seul = morceaux and (_SANS_SUITE.fullmatch(t.plie, *morceaux[-1]) or _POUR_SANS_SUITE.search(t.plie, *morceaux[-1])
                                     or _DEUX_COMPLEMENTS.fullmatch(t.plie, *morceaux[-1]) and "," not in t.plie[slice(*x)]
                                     and _SECOND_COMPLEMENT.fullmatch(t.plie, x[1], y[0]))
                morceaux.append((morceaux.pop()[0] if seul else x[1], y[0]))
            if len(morceaux) > 1 and _SANS_SUITE.fullmatch(t.plie, *morceaux[-1]):      # « … et le suivi » : celui de ce qui précède
                fin_du_dernier = morceaux.pop()[1]
                morceaux.append((morceaux.pop()[0], fin_du_dernier))
            return [_element(t.brut[a:b], a, b, b) for a, b in morceaux]
    return []


def _dite_ensuite(t: Texte, fin: int) -> list[_Element]:
    """Ce qu'ajoute la phrase qui suit une liste écrite dans une phrase."""
    if not (reprise := _ENSUITE.match(t.plie, fin, fin + 300)):
        return []
    debut = reprise.end()
    limite = next((m.start() for m in _FIN_DE_ZONE.finditer(t.brut, debut, min(len(t.brut), debut + 600))
                   if m.group(0) != "." or not abrege(t, m.start())), None)
    if limite is None:
        return []
    return _elements_dans_la_phrase(t, debut, limite) or [_element(t.brut[debut:limite], debut, limite, limite)]


def _elements_en_lignes(lignes: list[Ligne], largeur: int) -> list[_Element]:
    """Une liste sans aucun repère : un titre court par ligne, jusqu'à la première phrase."""
    sortie: list[_Element] = []
    avant = ""
    for ligne in lignes:
        brut = ligne.brut.strip()
        if not brut and not sortie:
            continue
        if not brut or ligne.reperes or titre_d_article(ligne) or pied_de_page(ligne):
            break
        if sortie and suit(avant, brut, len(avant) >= 0.8 * largeur):
            sortie[-1].libelle = libelle(f"{sortie[-1].libelle} {brut}")
            sortie[-1].fin = sortie[-1].fin_titre = ligne.fin
        elif brut.endswith((".", ":")) or len(brut) > 100:
            break
        else:
            sortie.append(_Element(libelle(brut), ligne.debut, ligne.fin, ligne.fin))
        avant = ligne.brut
    return sortie


def _retenir(elements: Iterable[_Element], sure: bool, parent: tuple[Repere, ...] = ()) -> list[_Element]:
    """La liste si c'est bien celle des parties du mémoire, sans ce qui n'en est pas une ; sinon rien."""
    gardes, ecartes = [], 0
    for e in elements:
        if len(e.libelle) < 3:
            continue
        if not _hors_memoire(e.libelle):
            gardes.append(e)
        elif parent and gardes:
            break                              # « - La DPGF » après les éléments : la liste des pièces de l'offre a repris
        else:
            ecartes += 1
    du_metier = sum(_du_metier(e.libelle) for e in gardes)
    if len(gardes) < 2 or ecartes >= len(gardes) or du_metier < (1 if sure else max(2, -(-len(gardes) // 2))):
        return []
    return gardes[:MAX_PARTIES_LUES]


# « - la qualité des outils… ⏎ ■ Remise des offres électroniques : » : sous une autre puce, l'article d'après, pas un détail du dernier point.
_ARTICLE_SUIVANT = re.compile(r"(?:la |le )?(?:(?:remise|transmission|depot|envoi|ouverture|presentation|conditions? d\S+ (?:remise|envoi)) (?:electronique |dematerialisee? )?"
                              r"d(?:es|u|e l'|e) (?:offres?|plis?|candidatures?)|copies? de sauvegarde|signature electronique|jugement des|examen des)\b")
_ANNONCE_AUSSI = re.compile(rf"\W*(?:un |une |le |la |l'|votre )?(?:{_OBJET.pattern})[^:;.\n]{{0,60}}:[ \t]*\n")


def _liste_de(t: Texte, annonce: _Annonce) -> list[_Element]:
    if annonce.fin is not None:
        return _retenir(_elements_dans_la_phrase(t, annonce.liste, annonce.fin), annonce.sure)
    lignes = t.lignes(annonce.liste, _MAX_LIGNES)
    premiere = next((x for x in lignes if x.brut.strip()), None)
    if premiere and _ANNONCE_AUSSI.match(t.plie, premiere.debut):
        return []                                              # « … le mémoire justificatif comportant : », puis « Le mémoire technique décrivant : »
    largeur = max(len(x) for x in t.brut[max(0, annonce.liste - 1200):annonce.liste].split("\n"))
    lues = takewhile(lambda r: not (r.niveau and _ARTICLE_SUIVANT.match(fond(r.titre))), lire_liste(t, lignes, annonce.parent, largeur))
    return (_retenir(_elements(lues), annonce.sure, annonce.parent)
            or _retenir(_elements_dans_la_phrase(t, annonce.liste, None), annonce.sure)
            or _retenir(_elements_en_lignes(lignes, largeur), False))


# « Le mémoire technique, en plus d'une présentation de la société, indiquera : » : une partie dite avant la liste. En tête, sauf
# d'une liste numérotée : les chapitres gardent les numéros de l'acheteur.
_EN_PLUS_DE = re.compile(r"\b(?:en plus|en sus|en complement|outre)\s+(?:d'|de\s+)?(?:une\s+|la\s+)?(?:courte\s+|breve\s+)?"
                         r"(presentation\s+(?:generale\s+)?(?:de\s+(?:l'|la\s+|son\s+|sa\s+|votre\s+)?|du\s+)(?:entreprise|societe|candidat|soumissionnaire|groupement))\b")


def _avec_celle_dite_avant(t: Texte, annonce: _Annonce, elements: list[_Element]) -> list[_Element]:
    if not (dite := _EN_PLUS_DE.search(t.plie, annonce.phrase, annonce.liste)):
        return elements
    debut, fin = dite.span(1)
    presentation = _element(t.brut[debut:fin], debut, fin, fin)
    return [*elements, presentation] if any(e.numero for e in elements) else [presentation, *elements]


def _listes_annoncees(t: Texte) -> Iterator[tuple[_Annonce, str, list[_Element]]]:
    """Les listes du texte : ``(annonce, l'objet dont elle dit le contenu, éléments)``."""
    lu = 0
    for n, m in enumerate(_OBJET.finditer(t.plie)):
        if n >= _MAX_OBJETS:
            return
        a = m.start()
        if a < lu or a and t.plie[a - 1].isalnum() or t.plie.endswith("pour ", 0, a):
            continue
        for annonce in _annonces_de(t, a, m.end()):
            if elements := _liste_de(t, annonce):
                if annonce.fin is not None and t.brut[annonce.liste - 1] != "(":
                    elements += [e for e in _dite_ensuite(t, annonce.fin) if _du_metier(e.libelle) and not _hors_memoire(e.libelle)]
                lu = elements[-1].fin
                yield annonce, m.group(0), _avec_celle_dite_avant(t, annonce, elements)
                break


# ── Le cadre de mémoire de l'acheteur ─────────────────────────────────────────

def _parties_de(rubriques: Iterable[Rubrique]) -> int:
    """Combien de rubriques du premier niveau parlent du métier, par leur titre ou par celui d'une sous-rubrique numérotée : « Valeur
    technique », puis « 2.1 Moyens humains »."""
    dites, titre = set(), ""
    for r in rubriques:
        titre = r.titre if r.niveau == 0 else titre
        if (r.niveau == 0 or r.niveau == 1 and r.numero) and not _hors_memoire(titre) and _du_metier(r.titre):
            dites.add(fond(titre))
    return len(dites)


def _ouvre_un_groupe(lignes: list[Ligne], i: int) -> bool:
    """« 2 Valeur technique » suivi de « 2.1 Moyens humains » : le cadre reprend les numéros du règlement et ne commence pas à 1."""
    ouvre = next((r.ecrit for r in lignes[i].reperes if r.rang), "")
    suivante = next((x for x in lignes[i + 1:i + 6] if x.reperes), None)
    return ouvre.isdigit() and suivante is not None and suivante.reperes[0].ecrit == f"{ouvre}.1"


def _titres_en_capitales(t: Texte, lignes: Iterable[Ligne]) -> list[Rubrique]:
    """Un cadre sans numéro ni puce : ses titres sont en capitales, chacun sur sa ligne."""
    sortie: list[Rubrique] = []
    for ligne in lignes:
        brut = ligne.brut.strip()
        if not brut or ligne_de_sommaire(ligne):
            continue
        titre = len(brut) <= 100 and en_capitales(brut) and not _OBJET.search(ligne.plie) and not t.revient(ligne)
        if titre and (_du_metier(brut) or _hors_memoire(brut)):
            sortie.append(Rubrique(0, "", brut, ligne.debut, ligne.fin, ligne.fin))
        elif sortie:
            sortie[-1].texte.append(brut)
            sortie[-1].fin = ligne.fin
    return sortie


_POINTS = r"(\d{1,3}(?:[.,]\d{1,2})?)\s*(?:%|pts?\b\.?|points?\b)"
_AVEC_SES_POINTS = re.compile(rf"(?:\(\s*(?:notee?\s+)?(?:sur\s+)?{_POINTS}[^()]{{0,20}}\)|[\s\xa0][–—:-]\s*{_POINTS})"
                              r"[\s:.;]*(?:\([^()]*\bpages?\b[^()]*\)[\s:.;]*)?$")            # « – 5 points : (3 pages maximum hors CV) »


def _titres_avec_leurs_points(t: Texte, lignes: list[Ligne]) -> list[Rubrique]:
    """Un cadre sans numéro dont les titres sont les sous-critères, chacun avec ses points : « Calendrier prévisionnel (20 points) »,
    « Moyens humains – 5 points : (3 pages maximum) ». Ce que l'acheteur met en puces dessous en fait les sous-rubriques ; l'intitulé du
    groupe suivant, « VALEUR ENVIRONNEMENTALE », n'est pas la fin de celui-ci."""
    titres = [(i, float((m[1] or m[2]).replace(",", "."))) for i, x in enumerate(lignes)
              if x.brut and not x.reperes and "\t" not in x.brut and len(x.brut) <= INTITULE_MAX and (m := _AVEC_SES_POINTS.search(x.plie[-90:]))]
    points = [p for _, p in titres]
    # « Valeur technique (40 points) » porte le total de ceux qui suivent : c'est l'intitulé du groupe, et rien ne s'y répond
    totaux = {i for n, (i, p) in enumerate(titres[:-1]) if p in list(accumulate(points[n + 1:]))[1:]
              and not any(x.reperes or x.brut and not re.search(r"\w", x.brut) for x in lignes[i + 1:titres[n + 1][0]])}
    sortie: list[Rubrique] = []
    for (i, _), fin in zip(titres, [i for i, _ in titres[1:]] + [len(lignes)]):
        if i in totaux:
            continue
        ligne, dessous = lignes[i], lignes[i + 1:fin]
        while fin < len(lignes) and dessous and (not dessous[-1].brut or not dessous[-1].reperes and en_capitales(dessous[-1].brut)
                                                 and len(dessous[-1].brut) <= INTITULE_MAX and not places_a_remplir(dessous[-1].brut)):
            dessous = dessous[:-1]
        puces = lire_liste(t, dessous, cadre=True)
        texte = [x for x in dessous if re.search(r"\w", x.brut) and (not puces or x.debut < puces[0].debut)]       # pas ses pointillés
        sortie.append(Rubrique(0, "", ligne.brut.strip(), ligne.debut, max([ligne.fin, *(x.fin for x in texte)]), ligne.fin,
                               [x.brut.strip() for x in texte]))
        sortie += [replace(r, niveau=r.niveau + 1) for r in puces]
    return sortie


def _listes_qui_recommencent(t: Texte, lignes: list[Ligne]) -> list[Rubrique]:
    """« Généralités : » 1 et 2, puis « Thématiques : » 1 à 5 : les numéros recommencent sous chaque intitulé, et chacun est une rubrique.
    Une liste que le cadre reprend plus bas en était le sommaire. Vide si les numéros ne recommencent pas."""
    ecrites = [x for x in lignes if x.brut]
    intitules = [i for i, (x, suivante) in enumerate(zip(ecrites, ecrites[1:]))
                 if intitule_de_groupe(x.brut, suivante.reperes)]
    groupes = [lire_liste(t, ecrites[i + 1:fin], cadre=True) for i, fin in zip(intitules, [*intitules[1:], len(ecrites)])]
    if len(groupes) < 2 or any(r.rang for x in ecrites[:intitules[0]] for r in x.reperes):        # « 1. Moyens humains », sa liste : des sous-listes
        return []
    cles = [[_cle(libelle(r.titre)) for r in g if r.niveau == 0] for g in groupes]
    gardes = [g for n, g in enumerate(groupes)
              if not any(2 * sum(any(c and c in x for x in autres) for c in cles[n]) > len(cles[n]) for autres in cles[n + 1:])]
    return [r for g in gardes for r in g]


def _cases_par_groupe(t: Texte, lignes: list[Ligne]) -> list[Rubrique]:
    """« I/ Valeur technique/20 », puis 1 à 5, « II/ Démarche environnementale/20 », puis encore 1 à 5, et sous chaque numéro « [Cadre à remplir
    par l'entreprise] » : la réponse s'écrit au numéro, qui fait le chapitre ; le groupe n'est que le critère. Vide si les cases sont ailleurs."""
    ecrites = [x for x in lignes if x.brut]
    debut = next((i for i, (x, suivante) in enumerate(zip(ecrites, ecrites[1:])) if any(r.rang == 1 and r.ecrit.isalpha() for r in x.reperes)
                  and any(r.ecrit == "1" for r in suivante.reperes)), None)
    lues = [r for r in lire_liste(t, ecrites[debut:], cadre=True) if r.numero or r.niveau > 1] if debut is not None else []
    numerotees = [r for r in lues if r.numero and r.niveau <= 1]
    fins = [*(r.debut for r in numerotees[1:]), len(t.brut)]
    a_repondre = [bool(places_a_remplir(t.brut[r.debut:fin])) for r, fin in zip(numerotees, fins) if r.niveau == 1]
    if 3 * sum(a_repondre) < 2 * len(a_repondre):
        return []
    return [replace(r, niveau=r.niveau - 1) for r in lues if r.niveau]


def _reponses_annoncees(t: Texte, lignes: list[Ligne]) -> list[Rubrique]:
    """« - Sous-critère 1 - Méthodologie (30 pts) », ce que l'acheteur y attend, « Réponse du candidat : », puis « 3. Environnement (5 %) » et sa
    réponse : chaque « Réponse du candidat » est un chapitre, celui du titre noté écrit au-dessus, et les puces entre les deux en sont le
    contenu, comme la case d'à côté quand le titre a la sienne. Vide si une seule de ces réponses n'a pas son titre noté. Après la dernière,
    « Délais d'exécution (15 %) » et ses blancs (« - Délai d'intervention urgente : ……… ») en sont un aussi, sans que le cadre redise « Réponse »."""
    places = [i for i, x in enumerate(lignes) if x.brut and annonce_la_reponse(x.brut)]
    if len(places) < 2:
        return []

    def note(x: Ligne) -> bool:
        return bool(x.brut and len(x.brut.split("\t")[0]) <= INTITULE_MAX and _AVEC_SES_POINTS.search(x.plie.split("\t")[0][-90:]))

    reponses = [(avant, place, lignes[place].fin) for avant, place in zip([-1, *places], places)]
    notes = [i for i in range(places[-1] + 1, len(lignes)) if note(lignes[i])]
    for blancs, suivant in zip(notes, [*notes[1:], len(lignes)]):
        if any(x.reperes and x.brut.rstrip().endswith(":") for x in lignes[blancs + 1:suivant]):
            reponses.append((blancs - 1, suivant, max(x.fin for x in lignes[blancs:suivant] if x.brut)))
    sortie: list[Rubrique] = []
    for avant, place, fin in reponses:
        i = next((i for i in range(place - 1, avant, -1) if note(lignes[i])), None)
        if i is None:
            return []
        ligne, dessous = lignes[i], [x for x in lignes[i + 1:place] if re.search(r"\w", x.brut)]
        puces = lire_liste(t, [x for x in dessous if x.reperes], cadre=True)
        titre, *a_cote = (ligne.reste or ligne.brut.strip()).split("\t")
        sortie.append(Rubrique(0, "", titre.strip(), ligne.debut, fin, ligne.debut + len(ligne.brut.split("\t")[0]),
                               [*filter(None, map(str.strip, a_cote)), *(x.brut.strip() for x in dessous if not x.reperes)]))
        sortie += [replace(r, niveau=1) for r in puces if r.niveau == 0]
    return sortie


def _libelles_a_repondre(t: Texte, lignes: Iterable[Ligne]) -> list[Rubrique]:
    """« ENTRETIEN », « Organisation, planning : », « Cliquez ou appuyez ici pour entrer du texte. », « Moyens humains : » et son invite : le titre
    en capitales fait le chapitre, chaque libellé au-dessus d'un champ vide en est une rubrique. Le titre d'au-dessus (« VALEUR TECHNIQUE ») n'est que
    le critère ; ce qui précède le premier, le mode d'emploi du cadre. « Organisation, planning | - Nature des tâches… », dans le tableau des
    résultats attendus, va à la rubrique de ce nom. Vide si un champ n'a ni libellé ni titre."""
    def titre(ligne: Ligne) -> bool:
        brut = ligne.brut.strip()
        return len(brut) <= INTITULE_MAX and en_capitales(brut) and not brut.endswith(":") and not t.revient(ligne)

    ecrites = [x for x in lignes if re.search(r"\w", x.brut)]
    places = [i for i, x in enumerate(ecrites) if invite_a_ecrire(x.brut)]
    sortie: list[Rubrique] = []
    for avant, place in zip([-1, *places], places):
        dessus = ecrites[avant + 1:place]
        if (n := next((n for n in range(len(dessus) - 1, -1, -1) if titre(dessus[n])), None)) is not None:
            tete, dessus = dessus[n], dessus[n + 1:]
            lues = [x.brut.strip().split("\t") for x in dessus[:-1] if not t.revient(x)]
            consignes = ["\t".join(cases[_cle(cases[0]).endswith(_cle(tete.brut)):]) for cases in lues]           # « 3- Entretien », la case du critère
            sortie.append(Rubrique(0, "", tete.brut.strip(), tete.debut, tete.fin, tete.fin, [*filter(None, consignes)], case=not dessus))
        elif not dessus or not sortie:
            return []
        if dessus:
            libelle_ = dessus[-1]
            chapitre = next(r for r in reversed(sortie) if r.niveau == 0)
            siennes = [x for x in chapitre.texte if "\t" in x and _cle(x.split("\t")[0]) == _cle(libelle_.brut)]
            chapitre.texte = [x for x in chapitre.texte if x not in siennes]
            sortie.append(Rubrique(1, "", libelle_.brut.strip(), libelle_.debut, ecrites[place].fin, libelle_.fin,
                                   [x.split("\t", 1)[1] for x in siennes], case=True))
    for r in sortie:
        r.texte = [x.replace("\t", " : ") for x in r.texte]
    return sortie if sum(r.niveau == 0 for r in sortie) > 1 else []


# « ARTICLE | CRITERES | POINTS DEVELOPPES PAR LE CANDIDAT | POINTS », puis « 2.2. Moyens humains Moyens humains adaptés… Notation : … | 6 »
_COLONNE_DE_REPONSE = re.compile(r"\W*(?:(?:points? developpes?|elements? (?:fournis|apportes)|precisions?|descriptions?|commentaires?|developpements?) (?:par|du|de) (?:le |l.\s?)?"
                                 r"(?:candidat|entreprise|soumissionnaire)|reponses?(?: (?:du|de) (?:l.\s?)?(?:candidat|entreprise|soumissionnaire))?)\W*")
_CASE_NUMEROTEE = re.compile(r"\s*(\d{1,2}(?:\.\d{1,2}){1,2})\.?\s+(?=[^\W\d_])")
_POINTS_SEULS = re.compile(r"\W*\d{1,3}(?:[.,]\d+)?\s*(?:points?|pts?|%)?\W*")
_NOUVELLE_PHRASE = re.compile(r"(?<=\w)\s+(?=[A-ZÀ-Ý][a-zà-ÿ]+(?:['’ ]\s?[a-zà-ÿ(]|\s*:))")      # deux paragraphes de la case, mis bout à bout par la lecture


def _rangees_notees(t: Texte, lignes: list[Ligne]) -> list[Rubrique]:
    """Un tableau dont une colonne, vide, attend la réponse du candidat entre le sous-critère numéroté et ses points : chaque rangée est un
    chapitre. Le critère, fusionné à gauche, n'est que le groupe. Vide si l'en-tête ne nomme pas cette colonne, ou si elle est déjà écrite."""
    debut = next((i for i, x in enumerate(lignes) if len(cases := x.plie.split("\t")) >= 3 and any(_COLONNE_DE_REPONSE.fullmatch(c) for c in cases[1:])), None)
    if debut is None:
        return []
    sortie: list[Rubrique] = []
    for ligne in lignes[debut + 1:]:
        if not ligne.brut:
            continue
        cases = ligne.brut.split("\t")
        rang = next((n for n, case in enumerate(cases) if _CASE_NUMEROTEE.match(case)), None)
        if rang is None or len(cases) < 2 or not all(_POINTS_SEULS.fullmatch(c) for c in cases[rang + 1:]) or rang == len(cases) - 1:
            break
        numero = _CASE_NUMEROTEE.match(cases[rang])
        dite, depart = cases[rang][numero.end():], ligne.debut + sum(len(c) + 1 for c in cases[:rang]) + numero.end()
        coupe = _NOUVELLE_PHRASE.search(dite)
        titre = (dite[:coupe.start()] if coupe else dite).strip()
        if len(titre) > MAX_TITRE:
            return []
        sortie.append(Rubrique(0, numero[1], titre, depart - len(numero[0].lstrip()), ligne.debut + len(ligne.brut), depart + len(titre), [dite[coupe.end():].strip()] if coupe else [], case=True))
    return sortie if len(sortie) >= 2 else []


def _rangees_a_remplir(t: Texte, lignes: Iterable[Ligne]) -> list[Rubrique]:
    """« Modes opératoires Décrire les méthodes… | [À compléter par l'entreprise] » : chaque rangée d'un tableau à deux colonnes, l'une dite
    par l'acheteur, l'autre laissée à l'entreprise. Vide, la seconde ne laisse rien dans le texte : c'est l'en-tête (« | Réponse du
    candidat ») qui le dit, pour les rangées qui le suivent ; la question et sa consigne ont alors chacune leur ligne."""
    sortie: list[Rubrique] = []
    laissee = False
    for ligne in lignes:
        dite, *autres = ligne.brut.split("\t")
        a_remplir_ici = bool(autres) and a_remplir(autres[-1])
        if a_remplir_ici and _EN_TETE.match(fond(dite)):
            laissee = True
            continue
        if not ligne.brut or ligne.reperes or autres and not a_remplir_ici:
            laissee = False
            continue
        if laissee and not autres and est_une_consigne(dite) and sortie and sortie[-1].fin + 1 == ligne.debut and not est_une_consigne(sortie[-1].titre):
            sortie[-1].texte.append(dite)
            sortie[-1].fin = ligne.fin
            continue
        titre, consigne = titre_et_consigne(dite)
        dite_a_part = laissee and not places_a_remplir(dite) and (consigne or not titre.endswith((".", ":")))
        if (a_remplir_ici or dite_a_part) and 3 < len(titre) <= MAX_TITRE and not _champ(titre):
            fin_titre = ligne.debut + ligne.brut.find(titre) + len(titre)
            sortie.append(Rubrique(0, "", titre, ligne.debut, ligne.fin, fin_titre, [consigne] if consigne else [], case=True))
    return sortie


def _cle(texte: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", fond(texte)).strip()


def _avec_leurs_rangees(t: Texte, rubriques: list[Rubrique], rangees: list[Rubrique]) -> list[Rubrique]:
    """Les rangées à remplir sous la rubrique qui les porte ; elles en sont les sous-rubriques. Quand ce sont des sous-critères qui les
    portent (« Critère 2 » n'est que le titre du cadre), chacun est un chapitre."""
    portees = [[x for x in rangees if r.fin_titre <= x.debut <= r.fin] for r in rubriques]
    porteuses = {r.niveau for r, siennes in zip(rubriques, portees) if len(siennes) >= 2}
    if len(porteuses) != 1 or (niveau := porteuses.pop()) > 1:
        return rubriques
    cles = Counter(_cle(x) for x in t.brut.split("\n"))         # l'en-tête du cadre revient à chaque page
    sortie: list[Rubrique] = []
    for r, siennes in zip(rubriques, portees):
        if r.niveau < niveau:
            continue
        dites = {_cle(l) for x in siennes for l in t.brut[x.debut:x.fin].split("\n")}
        texte = [x for x in r.texte if cles[_cle(x)] < 2 and _cle(x) not in dites and not places_a_remplir(x) and not a_remplir(x.rpartition("\t")[2])]
        sortie += [replace(r, niveau=r.niveau - niveau, texte=texte), *(replace(x, niveau=1) for x in siennes)]
    return sortie


def _cases_sous_la_grille(t: Texte, lignes: list[Ligne], lues: list[Rubrique]) -> list[Rubrique] | None:
    """« Rappel des critères : 2 Valeur technique, 2.1 Moyens humains… », puis plus bas « 2.1 - Indiquer les moyens humains… » et sa case :
    les chapitres de la grille, avec les rubriques telles que l'acheteur les fait remplir, leurs consignes comprises. Un sous-critère sans
    case (« Respect du nombre de pages ») n'en est pas une. None quand les numéros ne reviennent pas."""
    chapitres = {r.numero: r for r in lues if r.niveau == 0 and r.numero.isdigit()}
    grille: dict[str, Rubrique] = {}
    for r in lues:
        if r.niveau == 1 and r.numero.rpartition(".")[0] in chapitres:
            if r.numero in grille:
                break
            grille[r.numero] = r
    if len(grille) < 2:
        return None
    premier, dernier = next(iter(grille)), max(r.debut for r in grille.values())
    debut = next((i for i, x in enumerate(lignes) if x.debut > dernier and x.reperes and x.reperes[0].ecrit == premier), None)
    if debut is None:
        return None
    cases = lire_liste(t, lignes[debut:], cadre=True)
    redites = [r for r in cases if r.niveau == 0 and r.numero in grille and _racines_precises(r.titre) & _racines_precises(grille[r.numero].titre)]
    if 3 * len(redites) < 2 * len(grille):
        return None
    sortie: list[Rubrique] = []
    chapitre = ""
    for r in cases:
        sien = r.numero.rpartition(".")[0] if r.niveau == 0 else chapitre
        if sien in chapitres and sien != chapitre:
            sortie.append(replace(chapitres[sien], texte=[]))
        chapitre = sien
        if chapitre in chapitres:
            sortie.append(replace(r, niveau=r.niveau + 1))
    return sortie


_TITRE_DU_CADRE = re.compile(r"\W*(?:(?:trame|modele)\s+(?:de\s+|du\s+)?)?(?:cadre\s+(?:de\s+|du\s+)?)?(?:memoire|reponse)\b[^.:;]{0,80}$")
_LIGNES_DE_TETE = 15


def rubriques_du_cadre(t: Texte) -> list[Rubrique]:
    """Les rubriques du cadre de mémoire, sous-rubriques comprises, dans l'ordre de l'acheteur. Une adresse ou une note numérotée
    en tête du document n'est pas le cadre : parmi les listes possibles, celle qui a le plus de rubriques du métier."""
    lignes = t.lignes(0, _MAX_LIGNES_CADRE)
    # « Extension du groupe scolaire / – Site du Port / CADRE DE MÉMOIRE TECHNIQUE » : l'opération et son lieu, pas une première rubrique
    titre = next((i for i, x in enumerate(lignes[:_LIGNES_DE_TETE]) if not x.reperes and en_capitales(x.brut) and _TITRE_DU_CADRE.match(x.plie)), 0)
    lignes = lignes[titre:]
    if annoncees := _reponses_annoncees(t, lignes):
        return annoncees
    if notees := _rangees_notees(t, lignes) or _libelles_a_repondre(t, lignes):
        return notees
    meilleure: list[Rubrique] = []
    note, essais, puces = (0, 1), 0, set()                     # des numéros simples, à défaut « 1.1 », à défaut des puces
    for i, ligne in enumerate(lignes):
        premier = next((r for r in ligne.reperes if r.rang == 1 or r.rang is None and r.genre not in puces), None)
        if premier is None and _ouvre_un_groupe(lignes, i):
            premier = ligne.reperes[0]
        if premier is None or essais >= 15:
            continue
        essais += 1
        if premier.rang is None:
            puces.add(premier.genre)
        lues = lire_liste(t, lignes[i:], cadre=True)
        parties = _parties_de(lues)
        rang = 0 if premier.rang is None or parties < 2 else 1 if "." in premier.ecrit else 2
        if (rang, parties) > note:
            meilleure, note = lues, (rang, parties)
    if not note[0]:
        capitales = _titres_en_capitales(t, lignes)
        if _parties_de(capitales) > max(1, note[1]):
            meilleure = capitales
        notees = _titres_avec_leurs_points(t, lignes)
        if _parties_de(notees) > 1:                            # les sous-critères du règlement l'emportent sur les puces écrites dessous
            meilleure = notees
    elif note[0] == 2:
        recommencees = _listes_qui_recommencent(t, lignes)
        if _parties_de(recommencees) > note[1]:
            meilleure = recommencees
        groupees = _cases_par_groupe(t, lignes)
        if _parties_de(groupees) > max(note[1], _parties_de(recommencees)):
            meilleure = groupees
    meilleure = _cases_sous_la_grille(t, lignes, meilleure) or meilleure
    rangees = _rangees_a_remplir(t, lignes)
    return _avec_leurs_rangees(t, meilleure, rangees) if meilleure else rangees


# ── Les parties attendues ─────────────────────────────────────────────────────

def _extrait(t: Texte, e: _Element, precedent: int, annonce: int) -> str:
    """De quoi retrouver la rubrique dans la pièce : son titre s'il n'y est écrit qu'une fois, sinon avec ce qui le précède."""
    for debut in (e.debut, precedent, annonce):
        if e.fin_titre - debut <= MAX_EXTRAIT and t.unique(debut, e.fin_titre):
            return t.brut[debut:e.fin_titre].strip()
    return ""


# « Présentation d'une offre variante », « À remplir uniquement si une offre variante est proposée » : une rubrique que l'acheteur ne veut
# que de qui en propose une
_SI_VARIANTE = re.compile(r"\W*(?:(?:rubrique |partie |cadre |case )?a (?:completer|remplir|renseigner) )?(?:uniquement |seulement |exclusivement )?"
                          r"(?:si|en cas|dans le cas)\b.{0,60}\bvariantes?\b.{0,60}")


def _condition(e: _Element) -> str | None:
    """Les mots de l'acheteur, sous le titre ou entre parenthèses, quand sa rubrique ne vaut que pour une variante."""
    dites = [*re.findall(r"\(([^()]*)\)\W*$", e.libelle), *e.lignes[:2]]
    return next((dite for dite in dites if "variante" in fond(e.libelle) and _SI_VARIANTE.fullmatch(fond(dite.strip()))), None)


_FOURRE_TOUT = frozenset(("autre", "autres", "autres elements", "autres informations", "autres precisions", "autres points"))      # « - Autres… », au bout d'une liste


def _parties(t: Texte, elements: Iterable[_Element], source: dict, annonce: int, chemin: str = "") -> list[dict]:
    sortie: dict[str, dict] = {}
    precedent = annonce
    for e in elements:
        cle = _cle(e.libelle)
        if len(cle) >= 3 and cle not in sortie and not _hors_memoire(e.libelle) and (e.case or cle not in _FOURRE_TOUT):
            sortie[cle] = {
                "id": "att_" + hashlib.sha1((chemin + cle).encode(), usedforsecurity=False).hexdigest()[:10],
                "libelle": e.libelle, "numero": e.numero, "details": "\n".join(e.lignes)[:MAX_DETAILS],
                "source": {**source, "extrait": source.get("extrait") or _extrait(t, e, precedent, annonce)},
                "case": e.case, "sous": [] if chemin else _parties(t, e.sous[:MAX_PARTIES_LUES], source, e.debut, f"{cle} / ")}
            if condition := _condition(e):
                sortie[cle]["condition"] = condition
        precedent = e.debut
    return list(sortie.values())[:MAX_PARTIES_LUES]


# « Le mémoire technique […] permettant de valider le contenu de la variante (fiches techniques…) », « un chapitre spécifique à chaque PSE » :
# ce que veut le dossier de la variante ou de l'option, pas le plan du mémoire.
_D_UNE_OPTION = re.compile(r"\b(?:contenu|interet)\s+(?:de\s+(?:la|chaque|cette)|des)\s+(?:variantes?|pse|prestations?\s+supplementaires?)\b"
                           r"|\bchapitre\s+(?:\w+\s+){0,2}?(?:a|pour|par)\s+(?:chaque|la|chacune\s+des)\s+(?:variantes?|pse|prestations?\s+supplementaires?)\b")


def _rubrique_deja_lue(source: dict, listes: list[dict]) -> bool:
    """Ce que l'analyse a relevé d'une seule rubrique, que la pièce donne déjà dans sa propre liste : ses exemples, redits par l'IA entre
    parenthèses (« prélèvements, surplus, réemploi »), ne sont pas des rubriques de plus."""
    cite = _MOT.findall(fond(source.get("extrait") or ""))
    return bool(cite) and any(p["source"].get("document") == source.get("document") and p["source"].get("type") != source.get("type")
                              and cite == _MOT.findall(fond(p["libelle"])) for liste in listes for p in liste["parties"])


def _annonce_deja_lue(parties: list[dict], annonces: dict[tuple, int]) -> bool:
    """L'IA a résumé la liste (« compréhension du projet, organisation du chantier… ») en citant la phrase qui l'annonce, et la pièce la donne déjà
    mot à mot dessous : chaque rubrique serait demandée deux fois."""
    source = parties[0]["source"]
    cite = tuple(_MOT.findall(fond(source.get("extrait") or ""))) if source.get("type") == "exigence" else ()
    return len(cite) >= 4 and any(document == source.get("document") and nombre >= len(parties) and (cite == dits or cite == dits[-len(cite):])
                                  for (document, dits), nombre in annonces.items())


def listes_du_memoire(textes: Iterable[dict]) -> list[dict]:
    """Ce que le dossier demande dans le mémoire, liste par liste : ``{"cadre", "plan", "memoire", "jointes", "partielle", "parties"}``.

    ``textes`` : des ``{"texte", "source"}``, avec ``"cadre": True`` pour le cadre de mémoire joint au dossier et ``"plan": False``
    pour une pièce technique (elle ajoute des demandes, elle ne donne pas le plan du mémoire). ``memoire`` : la liste est celle du
    mémoire technique, pas d'une note à part (« note méthodologique » ; celle sur l'environnement, ou le « mémoire environnemental »,
    n'en donne pas le plan). ``jointes`` : ce sont des documents
    à joindre au mémoire (programme, notes) ; les dessins n'y sont pas, la liste des pièces les demande à l'entreprise. ``partielle`` :
    l'acheteur ne dit pas tout (« notamment », ou quelques mots de la phrase même).
    ``parties`` : ``{"id", "libelle", "numero", "details", "source", "case", "sous"}``, dans l'ordre de l'acheteur ; ``details`` = ce
    qu'il écrit dessous, ``case`` : il laisse une case à la réponse, ``sous`` = ses sous-rubriques, ``source["extrait"]`` = le passage à
    montrer (celui de la source, si elle en a un), ``condition`` = ses mots, s'il ne veut la rubrique que d'une variante. ``groupe`` : celui du texte d'un cadre (``plan_chapitres.cadres_reunis``). Rien quand
    il ne donne pas de liste."""
    sortie = []
    annonces: dict[tuple, int] = {}         # (pièce, les mots de la phrase qui annonce la liste) → ses rubriques
    for entree in textes:
        source = entree.get("source") or {}
        if _rubrique_deja_lue(source, sortie):
            continue
        t = Texte(entree.get("texte") or "")
        if entree.get("cadre"):
            lues = [(_Annonce(0, 0, True), "memoire", _elements(rubriques_du_cadre(t)))]
        else:
            lues = [(annonce, objet, [e for e in elements if not (annonce.jointes and dessin(e.libelle))])
                    for annonce, objet, elements in islice(_listes_annoncees(t), _MAX_LISTES)
                    if not _D_UNE_OPTION.search(t.plie, annonce.phrase, annonce.liste)]
        for annonce, objet, elements in lues:
            if parties := _parties(t, elements, source, annonce.phrase):
                if source.get("type") != "exigence":
                    annonces[source.get("document"), tuple(_MOT.findall(t.plie[annonce.phrase:annonce.liste]))] = len(parties)
                a_part = objet.split() == ["memoire", "environnemental"]
                memoire = objet.startswith(("memoire", "offre")) and not a_part
                note = objet.startswith("not") and objet.endswith(("environnementale", "environnementales"))
                sortie.append({"cadre": bool(entree.get("cadre")), "plan": entree.get("plan", True) and not a_part and not note, "memoire": memoire,
                               "note": "Mémoire environnemental" if a_part else objet.capitalize() if note else None, "jointes": annonce.jointes,
                               "partielle": annonce.partielle, "groupe": entree.get("groupe"), "a_cote": bool(entree.get("a_cote")), "parties": parties})
    return [liste for liste in sortie if not _annonce_deja_lue(liste["parties"], annonces)]


def une_demande(libelle: str, details: Iterable[str], source: dict, chapitre: bool = False) -> dict:
    """La liste d'une seule demande, écrite dans une phrase que l'appelant a reconnue (``source["extrait"]``). ``chapitre`` : le dossier lui
    veut un chapitre à elle."""
    parties = _parties(Texte(source["extrait"]), [_Element(libelle, 0, 0, lignes=list(details))], source, 0)
    return {"cadre": False, "plan": False, "memoire": True, "jointes": False, "partielle": True, "groupe": None, "chapitre": chapitre,
            "parties": parties}


def parties_des_listes(listes: Iterable[dict]) -> list[dict]:
    """Toutes leurs parties, à la suite et sans doublon."""
    vues: dict[str, dict] = {}
    for liste in listes:
        for p in liste["parties"]:
            vues.setdefault(p["id"], p)
    return list(vues.values())


def extraire_parties_attendues(textes: Iterable[dict]) -> list[dict]:
    return parties_des_listes(listes_du_memoire(textes))
