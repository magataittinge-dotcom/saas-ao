"""Un formulaire repris d'un marché précédent : l'acheteur qu'il nomme, ou son lot, n'est pas celui du dossier.

Une entreprise repart volontiers de son dernier DC1 : la rubrique « A - Identification de l'acheteur » y garde alors la ville d'avant, sous la
bonne raison sociale. Trois recoupements, sans IA : l'acheteur écrit dans la rubrique A d'un DC1 ou d'un DC2, le lot coché dans sa rubrique C,
l'acheteur que l'acte d'engagement vierge nommait. Dans le doute, rien : un nom que le dossier reçu écrit quelque part n'est pas celui d'un
autre, un sigle ou un nom commun (« la mairie ») ne prouve rien, un dossier scanné non plus."""
import re
from collections.abc import Iterable
from typing import NamedTuple, Optional

from services.accords import enumerer
from services.listes_texte import fond
from services.lots_cites import lots_cites, lots_ecrits
from services.texte_libre import abreger

DC = ("dc1_template", "dc2_template")

_MOT = re.compile(r"[^\W\d_]{4,}")
_RUBRIQUE_A = re.compile(r"^[^\S\n]*a[^\S\n]*[-–—.][^\S\n]*identification (?:de l.acheteur|du pouvoir adjudicateur)\b[^\n]*\n", re.M)
_RUBRIQUE_C = re.compile(r"^[^\S\n]*c[^\S\n]*[-–—.][^\S\n]*objet de la candidature\b[^\n]*\n", re.M)
_SES_LOTS = re.compile(r"\bpour le lot n[°o](?P<un>.*?)(?:\bou les lots n[°o](?P<des>.*?))?(?:\bde la procedure\b|$)")
_SUIVANTE = re.compile(r"^[^\S\n]*[a-z][^\S\n]*[-–—.][^\S\n]*[a-z]{4,}", re.M)
_CONSIGNE = re.compile(r"[(\[][^()\[\]]*[)\]]")
_RUBRIQUE, _NOM, _MOTS_DU_DOSSIER = 2500, 90, 150
_COMMUNS = frozenset("""
acheteur acheteurs adjudicateur adjudicatrice administration adresse agglomeration appel arrondissement association avenue avis boulevard cedex centre centrale
chambre collectivite college commande commerce commun commune communes communaute concurrence conseil consultation contrat cooperation courriel departement
departemental departementale direction economie ecole education email entite equipement etablissement etablissements etat expansion france general generale grand
grande groupement habitat hopital hopitaux hospitalier hospitaliere hotel http https identification immobilier industrie inter intercommunal intercommunale
intercommunalite international logement lycee madame mail maire mairie maitre maitrise marche marches metropole mixte monsieur mondial mutualise municipal municipale national
nationale numero objet oeuvre office officiel ouvrage pays place politique pouvoir prefecture president presidente profil public publics publique publiques rectorat reference
region regional regionale representant republique responsable routes rural saint sainte sante secretariat section service services siege social sociale societe
syndicat technique techniques telecopie telephone territoire territorial territoriale travaux universitaire universite urbain urbaine ville villes
""".split())


class Marche(NamedTuple):
    acheteur: str               # « Ploërmel Communauté »
    lot: str                    # « 1 » ; vide sans lot
    mots: frozenset[str]        # ceux qu'écrivent les pièces reçues, pliés


def mots_de(textes: Iterable[Optional[str]]) -> frozenset[str]:
    return frozenset(mot for texte in textes if texte for mot in _MOT.findall(fond(texte)))


def motif(texte: Optional[str], type_: str, marche: Marche, *, trame: str = "") -> Optional[str]:
    """Ce qu'il faut relire sur le formulaire déposé ; None : rien ne dit qu'il vient d'ailleurs. `trame` : le texte de l'acte vierge."""
    if not texte:
        return None
    if type_ in DC:
        return _autre_acheteur(texte, marche) or _autre_lot(texte, marche)
    propres = _propres(marche.acheteur)
    if propres and propres & mots_de([trame]) and not propres & mots_de([texte]):
        return f"Ce fichier ne nomme pas l’acheteur, {marche.acheteur} : vérifiez que c’est bien l’acte d’engagement de ce dossier."
    return None


def _autre_acheteur(texte: str, marche: Marche) -> Optional[str]:
    ecrit = _rubrique(texte, _RUBRIQUE_A)
    propres = _propres(ecrit)
    if len(marche.mots) < _MOTS_DU_DOSSIER or not propres or propres & (marche.mots | mots_de([marche.acheteur])):
        return None
    nom = next(ligne for ligne in ecrit.split("\n") if _propres(ligne))
    le_sien = f" (acheteur : {marche.acheteur})" if marche.acheteur else ""
    return (f"L’acheteur écrit en tête de ce formulaire, « {abreger(' '.join(nom.split()), _NOM)} », n’est nommé nulle part dans ce dossier{le_sien} : "
            "vérifiez que ce formulaire ne vient pas d’un marché précédent.")


def _autre_lot(texte: str, marche: Marche) -> Optional[str]:
    ecrit = _SES_LOTS.search(" ".join(fond(_rubrique(texte, _RUBRIQUE_C)).split())) if marche.lot else None
    places = [place for place in ecrit.groups() if place] if ecrit else []
    cites = [lot for place in places for lot in lots_ecrits(f"lot {place}")]
    dits = {lot for place in places for lot in (*lots_cites(f"lot {place}"), *(numero.lstrip("0") or "0" for numero in re.findall(r"\d+[a-z]?", place)))}
    if not cites or any(marche.lot.startswith(lot) or lot.startswith(marche.lot) for lot in dits):       # « 2 à 5 », « 1 / 3 », « 01 » pour le lot 1a
        return None
    return f"Ce formulaire nomme {'le lot' if len(cites) == 1 else 'les lots'} {enumerer(cites)}, et vous préparez ici le lot {marche.lot} : vérifiez la rubrique C."


def _rubrique(texte: str, titre: re.Pattern) -> str:
    """Ce qui est écrit sous le titre, sans la consigne du modèle entre parenthèses, jusqu'au titre suivant."""
    plie = fond(texte)
    if not (m := titre.search(plie)):
        return ""
    fin = _SUIVANTE.search(plie, m.end())
    return _CONSIGNE.sub(" ", texte[m.end():min(fin.start() if fin else len(texte), m.end() + _RUBRIQUE)])


def _propres(nom: str) -> frozenset[str]:
    """Les mots qui distinguent un acheteur d'un autre : ni « communauté » ni « CCPL »."""
    return frozenset(fond(mot) for mot in _MOT.findall(nom or "") if not (mot.isupper() and len(mot) <= 5)) - _COMMUNS
