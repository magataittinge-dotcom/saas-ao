"""De quoi parle une rubrique que l'acheteur demande dans le mémoire, et quelle partie du modèle traite ce sujet.

« Les moyens humains affectés au chantier » parle des hommes ; le modèle en a trois parties (organigramme, rôles, effectifs).
La table sert au plan du mémoire : une rubrique connue garde les parties du modèle, une rubrique inconnue (« Contraintes du site
occupé ») donne une partie nouvelle. Module pur : des mots, ni base ni modèle.
"""
from __future__ import annotations

import re
import unicodedata
from typing import NamedTuple


def _sans_accents(texte: str) -> str:
    t = (texte or "").lower().replace("œ", "oe").replace("æ", "ae").replace("’", "'")
    return "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))


class Sujet(NamedTuple):
    mots: re.Pattern[str]             # dans le titre d'une rubrique, sans accents ni capitales
    principale: str                   # la partie du modèle qui le traite
    gardees: tuple[str, ...]          # celles qu'un chapitre entier sur ce sujet garde, dans l'ordre du mémoire
    jumelles: tuple[str, ...]         # le même sujet vu autrement : elles remplacent la principale quand elle sert déjà ailleurs
    proches: tuple[str, ...]          # voisines : rangées dans le même chapitre, décochées


def _sujet(mots: str, principale: str, gardees: str = "", jumelles: str = "", proches: str = "") -> Sujet:
    return Sujet(re.compile(mots), principale, tuple((gardees or principale).split()), tuple(jumelles.split()), tuple(proches.split()))


_EQUIPE = "partie_a.organigramme partie_a.roles_missions partie_c.effectifs"
_MOYENS = r"\bmoyens\b(?! (?:humain|materiel|en |informatique|de |d'|mis |techniques|logistiques|apportes|(?:prevus?|entrepris|engages?|deployes?)(?: par \w+(?:'\w+| \w+)?)? pour (?!realiser |executer |l'execution |la realisation |les travaux)))"

# « Qualité et pertinence de la méthodologie », « Qualité des moyens humains » : l'acheteur dit comment il note, pas le contrôle des ouvrages.
_NOTEE = (r"(?:(?:,? et |, )(?:de )?(?:la |l')?(?:adequation|pertinence|coherence|clarte|precision|completude|justesse|exhaustivite)|"
          r" d(?:es|e|u) (?:la |l'|votre |notre )?(?:methodolog|moyens|equipe|organisation|reponse|offre|memoire|planning|references|presentation|note))")

# « Qualité du candidat », « expérience de l'entreprise » : elle-même, pas son ouvrage ni son personnel.
_DU_CANDIDAT = r" d(?:es|e|u) ?(?:la |l')?(?:candidats?|soumissionnaires?|entreprises?|societe|titulaire)\b"
_APRES_VENTE = r" d(?:e |es |u |')(?:la |l')?(?:remplacement|garantie|depannage|reparation|validite|paiement|conservation)"

# « Prévention, tri et valorisation des déchets », « prévention des nuisances » : ce ne sont pas les risques de ceux qui travaillent.
_PREVENIR = r"\bprevention\b(?![^.;:]{0,50}\b(?:dechets?|nuisances?|pollutions?|bruits?|poussieres?)\b)"

_SUJETS = (    _sujet(r"\borganigramme|\bhierarchi", "partie_a.organigramme", proches="partie_a.roles_missions"),
    _sujet(r"\bcv\b|\bcurriculum|\bqualifications?\b|\bencadrement\b|\bconducteurs?\b|\bchefs? de\b|\bhabilitations?\b|\broles?\b|"
           r"\bcompetences?\b", "partie_a.roles_missions", proches="partie_a.organigramme"),
    _sujet(r"\beffectifs?\b|\bnombre d(?:e |')(?:personnes?|salaries|ouvriers|compagnons|intervenants)", "partie_c.effectifs"),
    _sujet(rf"\bhumaine?s?\b|\bmain[- ]d'oeuvre|{_MOYENS}", "partie_c.effectifs", _EQUIPE),
    # « la sécurité des ouvriers » ne demande pas de présenter les ouvriers
    _sujet(r"^(?!.*\b(?:securite|hygiene|sante|protection|prevention|risques?)\b).*?"
           r"\b(equipes?|personnels?|salaries|ouvriers|compagnons|intervenants)\b", "partie_c.effectifs", _EQUIPE),
    _sujet(r"\bmateriels?\b|\bmaterielles\b|\bengins?\b|\boutillages?\b|\bechafaudages?\b|(?<!fournitures )(?<!fournitures, )(?<!fournitures et )\bequipements?\b(?! de protection)|"
           rf"\bmoyens (?:techniques|logistiques|d'execution)\b|{_MOYENS}", "partie_c.materiels", jumelles="partie_a.materiel",
           proches="partie_a.vehicules partie_a.fournisseurs"),
    # « Stationnement véhicules », « circulation des véhicules » : la tenue du chantier, pas la flotte de l'entreprise
    _sujet("".join(rf"(?<!\b{mot} {de})" for mot in ("stationnement", "circulation", "acces") for de in ("", "de ", "des ", "d'un ")) + r"\bvehicules?\b|\bflotte\b",
           "partie_a.vehicules"),
    _sujet(r"\bmethodolog|\bmethodes?\b|\bmodes? operatoires?\b|\bprocedes?\b(?! (?:a (?:faible|moindre) impact|respectueux))|\bmise en oeuvre\b|\bderoulement\b|"
           r"^(?:l')?execution des (?:travaux|ouvrages|prestations)(?! dans le respect)|^(?:la |notre |votre )?demarche(?= propos| reten| d'exec|$)",
           "partie_c.methodologie", proches="partie_b.demarrage"),
    # un marché d'entretien : ses travaux se commandent un par un
    _sujet(r"\b(?:gestion|prise en charge|traitement) (?:des? |de l'|d')(?:interventions?|commandes?|bons? de commande|demandes?|urgences?)\b|"
           r"\burgences?\b|\bastreintes?\b", "partie_c.methodologie", proches="partie_b.interlocuteur"),
    _sujet(r"\bphasages?\b", "partie_c.methodologie", jumelles="partie_b.respect_planning", proches="partie_b.demarrage"),
    _sujet(r"\borganisation(?! (?:et (?:la |le )?(?:gestion|suivi) (?:des |du |de la )|pour (?:assurer )?(?:la |le |les ))(?:interventions|commandes|urgences|sav\b|service apres[- ]vente|garantie|gpa\b|levees?\b))(?: (?:generale|proposee|envisagee|retenue|mise en place))?(?= (?:du|des|de) (?:chantier|travaux)| de l'(?:operation|intervention)|$| et | pour )|"
           r"\bconduite d(?:u|es|e) (?:chantier|travaux)", "partie_b.demarrage", "partie_b.demarrage partie_c.methodologie partie_c.effectifs",
           proches="partie_b.interlocuteur partie_a.organigramme"),
    # « la préparation des supports » est un travail, pas celle du chantier
    _sujet(r"\binstallations?(?: de| du)? chantier\b|\bdemarrage\b|\bbase[- ]vie\b|"
           r"\bpreparation\b(?!(?: superficielle| prealable)? d(?:e|es|u|'une?) (?:la |l')?(?:supports?|fonds?|surfaces?|sols?|terrains?|murs?|parois?"
           r"|facades?|betons?|mortiers?|melanges?|subjectiles?)\b)", "partie_b.demarrage"),
    # le délai du chantier : « le délai de remplacement d'un article », « la durée de garantie » se lisent avec le service après-vente
    _sujet(rf"\bplannings?\b|\bcalendriers?\b|\bdelais?\b(?!{_APRES_VENTE})|\bdurees?\b(?!{_APRES_VENTE})|\bprogramme (?:d'execution|des? travaux)|\bjalons?\b",
           "partie_c.delai", jumelles="partie_b.respect_planning"),
    _sujet(rf"\bsecurite\b|\bpp?sps\b|{_PREVENIR}|\bhygiene\b|\bsante\b|\brisques?\b", "partie_b.securite",
           jumelles="partie_c.hygiene_securite"),
    # « valorisation des CEE » : les certificats d'économies d'énergie se vendent, les déchets se trient
    _sujet(r"\bdechets?\b|\btri\b|\bso(?:[gs]|gr)ed\b|\brecyclage\b|\bvalorisation\b(?! (?:des? |de (?:ses|vos|leurs) )?(?:cee|certificats?|primes?)\b)|\breemploi\b|\bbsd\b"
           r"|\bproprete\b|\bbonne tenue\b|\bnettoyages?\b",
           "partie_b.dechets"),
    _sujet(r"\bnuisances?\b|\bbruits?\b|\bpoussieres?\b|\briverains?\b", "partie_b.environnement", jumelles="partie_c.mesures_environnementales"),
    _sujet(r"\benvironnement\w*|\becologi\w+|\bdeveloppement durable\b|\bcarbone\b|\bhqe\b|\benerg\w+|\beco-|\bpollutions?\b|\bfaune\b|\bgaz a effet\b|\bemissions?\b(?! (?:sonores?|de (?:bruits?|poussieres?)))|"
           r"\bflore\b|\bbiodiversite\b|\bsop(?:r|a)e\b", "partie_c.mesures_environnementales",
           jumelles="partie_b.environnement", proches="partie_b.dechets"),
    _sujet(rf"\bqualite\b(?!{_NOTEE})(?!{_DU_CANDIDAT})(?! (?:environnementale|ecologique)\b)(?! d(?:es|e|u) (?:materiaux|materiels?|produits?|fournitures?))|\bauto-?controles?\b|\bcontroles?\b|\bs?o?paq\b|\bessais\b",
           "partie_b.qualite_ouvrages", proches="partie_a.engagement_qualitatif"),
    _sujet(r"\bcertifications?\b|\blabels?\b|\bqualibat\b|\brge\b", "partie_a.engagement_qualitatif"),
    # « Références, caractéristiques et qualité des fournitures » : celles des produits
    _sujet(r"\breferences?\b(?!,? (?:et |ou )?caracteristiques?\b)(?! d(?:es|e|u)\b(?! (?:chantiers?|travaux|realisations?|l'entreprise|complexite|nature|taille|meme|importance|candidats?|soumissionnaires?|clients?)))|\bexperiences?\b(?! (?:du|des|de l'))"
           rf"(?!(?: \w+)?(?: sur| par| au travers de)?(?: les?| des)? cv\b)|\bexperiences?(?={_DU_CANDIDAT})|"
           r"\b(?:attestations?|certificats?) d(?:es?|e) (?:clients?|(?:bonne |parfaite )execution|capacites?|satisfaction)\b|"
           r"\bchantiers? (?:similaires?|comparables?|equivalents?)|\brealisations? (?:similaires?|comparables?|recentes?)|"
           r"\bliste d(?:e|es|') (?:chantiers|travaux|realisations|references)", "partie_a.references"),
    _sujet(r"\bfournisseurs?\b|\bfabricants?\b|(?<!livraison des )(?<!recyclage des )(?<!recyclage de )(?<!reemploi des )(?<!reemploi de )(?<!valorisation des )(?<!evacuation des )\b(?:fournitures?|materiaux|produits?)\b|\bfiches? techniques?\b|\bprovenances?\b|"
           r"\bapprovisionnements?\b|(?<! et des )(?<! ou des )\bsous-? ?trait\w+", "partie_a.fournisseurs"),
    _sujet(r"\bparfait achevement\b|\bgpa\b|\bgaranties?\b(?! (?:des? |sur les |du )(?:fournitures?|materiaux|fabricants?)\b)|\bservice apres[- ]vente\b|\bsav\b|\blevees? d(?:es|e) reserves\b|\bmaintenance\b|"
           r"\bentretien\b", "partie_c.gpa"),
    _sujet(r"\binterlocuteurs?\b|\bcommunication\b|\b(?:relations?|organisation de l'entreprise) avec\b|\breunions?\b|\bcoordination\b|\bcoactivite\b", "partie_b.interlocuteur"),
    _sujet(r"\binformatiques?\b|\blogiciels?\b|\bbim\b|\bnumeriques?\b", "partie_a.moyens_informatiques"),
    _sujet(r"\bpresentation (?:generale )?(?:de l'|du |de la |de votre |de notre |de )?(?:entreprise|candidat|societe|groupement|soumissionnaire)|"
           r"^(?:l'|votre |notre )?entreprise$|(?<!monument )(?<!batiment )(?<!edifice )(?<!site )(?<!centre )\bhistorique\b|\borganisation de l'entreprise\b(?! avec\b)", "partie_a.historique",
           "partie_a.historique partie_a.activites partie_a.implantation",
           proches="partie_a.engagement_qualitatif partie_a.moyens_informatiques"),
    _sujet(r"\bimplantation\b(?! (?:du|des|de la|de l') ?(?:chantier|ouvrages?|base|installations?))|\bproximite\b|\bagences?\b",
           "partie_a.implantation"),
    _sujet(r"\bactivites?\b|\bmetiers?\b|\bsavoir[- ]faire\b", "partie_a.activites"),
)


# « Méthodologie de votre entreprise pour gérer les déchets », « méthode de gestion des déchets » parlent des déchets : ce qui précède dit seulement la forme de la réponse.
_POUR = re.compile(r"^(?:notes? sur )?(?:l'|la |les |une |des |notre |votre |vos )?(?:methodologies?|methodes?|demarches?|dispositions?|mesures?|moyens(?= mis en (?:oeuvre|place)\b))"
                   r"(?: (?:de|du|votre|notre|la|l'entreprise|entreprise|candidat|titulaire|soumissionnaire|mises?|en|place|oeuvre|retenues?|proposees?|"
                   r"prevues?|envisagees?|employees?|prises?|adoptees?|suivies?|par|le|specifiques?|particulieres?|concretes?))*"
                   r"(?: (?:pour|afin de|visant a) (?=\w+(?:er|ir|re)\b)| (?:de |d')(?:la )?(?=(?:gestion|traitement|tri|evacuation|reduction|maitrise|prevention|controle)\b))")


# La tenue d'un ouvrage dans le temps n'a pas de partie dans le modèle : ni les engins de l'entreprise (« équipements »), ni le délai (« durée »).
_DANS_LE_TEMPS = re.compile(r"^(?:l'|la |les )?(?:durabilite|reparabilite|longevite|durees? de vie|cycle de vie|"
                            r"(?:duree de )?disponibilite des pieces|pieces? (?:de rechange|detachees?))\b")


# « Valeur technique des équipements mis en œuvre », « équipements installés » : ce que l'entreprise pose et laisse, pas ses engins.
_POSES = re.compile(r"(?P<dit>\b(?:valeur|qualites?|caracteristiques?|performances?|fiches?|perennite|robustesse|fiabilite|marques?|choix)(?: techniques?)? "
                    r"d(?:es|e|e l') ?(?:materiels? et (?:des )?)?)equipements?\b(?: (?:mis en oeuvre|mis en place|poses?|installes?|fournis?|proposes?))?|"
                    r"\bequipements? (?:poses?|installes?|fournis?|proposes?|livres?)\b(?! (?:pour|sur) (?:le |ce |votre |notre )?chantier)")


def dans_le_temps(titre: str) -> bool:
    return bool(_DANS_LE_TEMPS.match(" ".join(_sans_accents(titre).split())))


# « Fourniture de l'organigramme de la société, des CV… » : ce qu'il y a à remettre, pas une fourniture du chantier.
_A_REMETTRE = re.compile(r"\W*(?:fourniture|remise|production) (?:d(?:e|u|es|'une?)? ?(?:la |l')?)(?=(?:organigramme|cv|curriculum|planning|calendrier|plan|schema|"
                         r"reference|qualification|certificat|attestation|note|notice|liste|photo|memoire|so[gs]ed)s?\b)")


def sujets(titre: str) -> list[Sujet]:
    """De quoi parle une rubrique, dans l'ordre où son titre le dit ; vide quand aucune partie du modèle n'en traite. « Effectifs et
    moyens humains » : un seul sujet, le plus large."""
    plie = " ".join(_sans_accents(titre).split())
    if dans_le_temps(plie):
        return []
    plie = _POSES.sub(lambda m: f"{m['dit'] or ''}produits", _A_REMETTRE.sub("", plie, count=1))
    pour = _POUR.match(plie)
    return pour and _dits(plie[pour.end():]) or _dits(plie)


def _dits(plie: str) -> list[Sujet]:
    trouves = sorted((m.start(m.lastindex or 0), i) for i, s in enumerate(_SUJETS) if (m := s.mots.search(plie)))
    dits: dict[str, Sujet] = {}
    for _position, i in trouves:
        s = _SUJETS[i]
        if len(s.gardees) > len(dits.get(s.principale, s).gardees) or s.principale not in dits:
            dits[s.principale] = s
    return list(dits.values())
