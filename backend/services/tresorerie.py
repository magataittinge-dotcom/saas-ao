"""
Traduction trésorerie du CCAP (C19) — déterministe, 0 € API.

On LIT le contrat (faits CCAP déjà extraits par l'analyse + regex ciblées)
et on le traduit « en clair » pour un patron de PME BTP.

FRONTIÈRE FERME (CLAUDE.md) : Synorix ne commente JAMAIS le prix de
l'utilisateur et ne donne AUCUN conseil de chiffrage. Chaque ligne est une
lecture factuelle du contrat, sourcée.

Sortie : liste de lignes {id, label, valeur, explication, formule?, source}.
Champ absent du CCAP → ligne omise (jamais de « non trouvé » anxiogène).
"""
import re
from typing import List, Optional

from models.project import TYPE_AE
from services import additifs, forme_marche, penalites, prix_du_marche
from services.accords import enumerer
from services.critical_fields import _find_in_docs  # helper de sourcing partagé
from services.critical_fields import source_du_passage, textes_normalises
from services.penalites import pourcentage

# Un taux, « 5 % », « cinq (5) % », « 5,00 % » ; celui d'une PME se dit à part (`_taux_d_une_pme`).
_PME = r"\b(?:pme|petites?\s+(?:et|ou)\s+moyennes?)\b"
_TAUX = r"(?<![\d.,])(\d{1,2}(?:[.,]\d{1,2})?)\s*\)?\s*%"
_PAS_D_UNE_PME = rf"(?!(?:\s+du\s+(?:marche|montant))?\s*(?:pour|si|lorsque)\b[^.;%]{{0,120}}?{_PME})"
# Ni « le remboursement de l'avance s'impute quand le montant atteint 60 % », ni « l'avance est portée à 30 % » d'une PME.
_AVANCE_CTX = re.compile(r"avance\b(?:(?!rembours|atteint|impute|precompt|\bportee? a|\bplafon)(?:[^.]|(?<=\d)\.(?=\d))){0,150}?" + _TAUX + _PAS_D_UNE_PME)
_DELAI_PAIEMENT_CTX = re.compile(
    r'(?:delai\s+(?:global\s+)?de\s+paiement|\b(?:payee?s?|reglee?s?)\s+dans\s+(?:un|le)\s+delai)[^.]{0,80}?(\d{1,3})\s*jours', re.DOTALL,
)
_RG_CTX = re.compile(r"retenue\s+de\s+garantie[^.]{0,120}?" + _TAUX + _PAS_D_UNE_PME)
_CAUTION_CTX = re.compile(
    r'(?:remplac\w+[^.]{0,80}?)?(?:garantie\s+a\s+premiere\s+demande|caution)', re.DOTALL,
)
# Ci-dessous, lus dans `_phrases` : d'un seul tenant, sans autre point que celui des phrases.
# Le contrat retient une garantie sans en écrire le taux (« Le titulaire est débiteur de la retenue de garantie objet des articles… »).
_RG_SANS_TAUX = re.compile(r"\b(?:debiteur|redevable) de la retenue de garantie|"
                           r"\bune retenue de garantie (?:est|sera) (?:prelevee|constituee|appliquee|operee|pratiquee|effectuee)")
# « Il n'est pas procédé à la retenue de garantie », « Aucune retenue de garantie ne sera appliquée », pour tout le marché et sans condition.
_SANS_RG = re.compile(r"(?:\b(?:il\s+)?n.(?:est|sera|y\s+a(?:ura)?)\s+pas\s+(?:\w+\s+){0,3}?(?:de\s+(?:la\s+)?|a\s+(?:la|une)\s+|une\s+)|\b(?:aucune|sans|pas\s+de)\s+)retenue\s+de\s+garantie\b"
                      r"|\bretenue\s+de\s+garantie\s*(?:[:=–—-]\s*)?(?:sans\s+objet|neant|aucune)\b"
                      r"|\bretenue\s+de\s+garantie\s+n.(?:est|sera)\s+(?:pas\s+)?(?:prevue|appliquee|prelevee|pratiquee|exigee|demandee|constituee|operee)\b")
_SELON_LE_CAS = re.compile(r"\b(?:si|lorsqu\w*|quand|en cas|sauf|excepte|hormis|(?:pour|sur) (?:l|c)es (?:lots?|prestations?|marches|bons?|travaux|tranches?|pme)|inferieure?s?|superieure?s?|en dessous|jusqu)\b")
# « Il est porté à 30 % lorsque le titulaire est une PME », « pour une petite et moyenne entreprise, ce taux est de 3 % »
_TAUX_PME = re.compile(rf"{_PME}[^.%]{{0,60}}?\b(?:taux|avance|retenue) (?:est |sera )?(?:de |fixee? a |portee? a |ramenee? a |reduite? a ){_TAUX}"
                       rf"|{_TAUX}(?:(?!\bhors\b|\bautres\b|\bsauf\b)[^.;%]){{0,170}}?{_PME}")
_AVANCE_OU_RETENUE = re.compile(r"\bavances?\b|\bretenues? de garantie\b")
# L'acheteur peut refuser la caution, jamais la garantie à première demande (code de la commande publique, R2191-36).
_CAUTION_REFUSEE = re.compile(r"retenue de garantie[^.]{0,80}\bne (?:peut|pourra)[^.]{0,40}\bque par une garantie a premiere demande|"
                              r"\bpas accepte de caution|\baccepte aucune caution|\baucune caution\b[^.]{0,40}\b(?:n.est|ne sera) (?:accepte|admis|autorise)|\bn.(?:accepte|admet|autorise)\w* pas (?:qu.|que )?(?:une |la |les |de )?cautions?\b[^.]{0,60}(?:\bremplac|\bsubstitu|\blieu\b|$)|"
                              r"\bretenue de garantie[^.]{0,200}\bcaution[^.]{0,40}\b(?:n.est|ne sera) pas (?:autorise|accepte|admis)")
# « ou, si les deux parties en sont d'accord, par une caution », « La substitution par caution est soumise à l'accord du maître d'ouvrage »
_CAUTION_SUR_ACCORD = re.compile(r"\bcaution\b[^.]{0,80}\b(?:soumise?|subordonnee?) a l.(?:accord|acceptation|agrement)\b|"
                                 r"\b(?:sous reserve de l.accord|si les deux parties en sont d.accord|avec l.accord|apres accord)\b[^.]{0,80}\bcaution\b")
# Pas « demande de garantie possible (si supérieure à 15 000 € TTC) » : ce seuil-là est celui de la garantie.
_AU_DESSUS = re.compile(r"\bavance\b(?:(?!\bgarantie\b)[^.]){0,300}?\bsuperieure? a (\d{2,3}) ?000(?:,00)? ?(?:€|euros?)(?! ?t\.? ?t\.? ?c\b)([^.]{0,120}?\b(?:superieure? a|plus de) (?:deux|0?2) mois)?")
# « lorsque le montant minimum de l'accord-cadre est supérieur à 50 000 € HT » : ni le montant du marché, ni celui des commandes.
_SUR_LE_MINIMUM = re.compile(r"\bavance\b[^.]{0,300}?\bmontant minimum (?:de l.accord.cadre|du marche)\b")
# « l'avance est égale à 5 % d'une somme égale à douze fois le montant […] divisé par cette durée exprimée en mois »
_SUR_DOUZE_MOIS = re.compile(r"\b(?:douze|12) fois (?:le|ce) montant[^.;]{0,120}?\bdivisee? par (?:cette|la|sa) duree\b")
_GARANTIE_AVANCE = re.compile(r"\bavance\b[^.]{0,240}?\bgarantie a premiere demande|\bgarantie a premiere demande[^.]{0,90}?\bavance\b")
# « Si le montant de l'avance est supérieur à 100 000 € TTC, il est appliqué une garantie à première demande ou une caution » : en dessous, rien.
_SEUIL = r"\b(?:superieure?s? a|exced\w+|depass\w+) (\d{2,3}) ?000(?:,00)? ?(?:€|euros?)(?: (h\.? ?t|t\.? ?t\.? ?c)\b)?"
_GARANTIE_AU_DESSUS = re.compile(rf"\bavance\b[^.]{{0,120}}?{_SEUIL}[^.]{{0,160}}?\bgarantie a premiere demande\b")
# « Pour toute avance inférieure à 15 000 € TTC, aucune caution bancaire n'est à fournir. Dans les autres cas, vous devez présenter une garantie… »
_SANS_GARANTIE_EN_DESSOUS = re.compile(r"\bavances?\b[^.]{0,60}?\binferieure?s? a (\d{2,3}) ?000(?:,00)? ?(?:€|euros?)(?: (h\.? ?t|t\.? ?t\.? ?c)\b)?[^.]{0,80}?"
                                       r"\b(?:aucune|pas de) (?:caution|garantie)\b[^.]{0,80}\.[^.]{0,80}\bgarantie a premiere demande\b")
# « Si vous êtes une petite ou moyenne entreprise, ce taux est porté à 20 % et s'applique dès que le montant ci-avant atteint 40 000 € HT »
_SEUIL_PME = re.compile(rf"{_PME}[^.]{{0,160}}?\b(?:atteint|superieure?s? a|a partir de|des) (\d{{2,3}}) ?000(?:,00)? ?(?:€|euros?)(?! ?t\.? ?t\.? ?c\b)")
# « Si le montant du marché est supérieur à 200 000 € H.T., le versement de l'avance est conditionné par une garantie… » : tout autre chose.
_GARANTIE_GRAND_MARCHE = re.compile(rf"\bmontant (?:initial |total )?(?:\((?:ht|ttc)\) )?(?:du|d'un) marche\b[^.]{{0,60}}?{_SEUIL}"
                                    r"(?=(?:[^.]|(?<=\bh)\.|(?<=\bt)\.){0,260}?\bgarantie a premiere demande\b)(?=(?:[^.]|(?<=\bh)\.|(?<=\bt)\.){0,260}?\bavance\b)")
_OU_CAUTION = re.compile(r"\bcaution\b[^.,;]{0,40}?,? ou (?:d.)?(?:une )?garantie a premiere demande|\bgarantie a premiere demande,? ou (?:d.)?(?:une )?caution\b")
_AUTRE_GARANTIE = re.compile(r"\b(?:aucune|sans|pas|dispens\w+|retenue)\b")
SANS_RETENUE = "Aucune"
SANS_TAUX = "Prévue au contrat, sans taux écrit"
_POINT_D_UN_CHIFFRE = re.compile(r"(?<=\d)\.(?=\d{3}\b)|(?<=\b[rldx])\. ?(?=\d)")          # « 50.000 € », « R. 2191-4 »


def _sans_retenue(docs: List) -> Optional[dict]:
    """La clause par laquelle le contrat renonce à la retenue de garantie ; None s'il n'y renonce pas, ou seulement selon le cas."""
    for doc, texte, norme in textes_normalises(docs, ("ccap", TYPE_AE, "rc")):
        for m in _SANS_RG.finditer(norme):
            debut = max(norme.rfind(".", 0, m.start()) + 1, m.start() - 200)
            if not _SELON_LE_CAS.search(" ".join(norme[debut:m.end()].split()) + " " + " ".join(norme[m.end():m.end() + 200].split(".")[0].split())):
                return source_du_passage(doc, texte, *m.span())
    return None


def _phrases(docs: List, *pieces: str) -> list[str]:
    return [_POINT_D_UN_CHIFFRE.sub("", " ".join(norm.split())) for _, _, norm in textes_normalises(docs, pieces)]


def _taux_d_une_pme(textes: list[str], sujet: str) -> Optional[str]:
    """Le taux que le contrat réserve aux petites et moyennes entreprises, pour l'« avance » ou la « retenue » : la dernière nommée avant lui."""
    for texte in textes:
        for m in _TAUX_PME.finditer(texte):
            nommees = _AVANCE_OU_RETENUE.findall(texte, max(0, m.start() - 900), m.end())
            if nommees and nommees[-1].startswith(sujet):
                return m[1] or m[2]
    return None


def _dire_le_taux(taux: object, de_quoi: str, pme: Optional[str]) -> str:
    """« 5 % du montant du marché, 30 % pour une PME »."""
    if taux is None:
        return f"{pourcentage(pme)} % {de_quoi} pour une PME" if pme else SANS_TAUX
    dit = f"{pourcentage(taux)} % {de_quoi}"
    return dit if pme is None or pourcentage(pme) == pourcentage(taux) else f"{dit}, {pourcentage(pme)} % pour une PME"


def _ou_une_caution(texte: str, m: re.Match) -> str:
    """« d'une caution personnelle et solidaire ou d'une garantie à première demande » : l'acheteur accepte les deux."""
    return " ou une caution" if _OU_CAUTION.search(texte, max(0, m.start() - 80), m.end() + 40) else ""


def _conditions_de_l_avance(textes: list[str], minimum: Optional[str]) -> str:
    """Ce que le contrat demande pour la verser : un montant et une durée au-dessus desquels elle est due, une garantie de la banque.
    `minimum` : celui de l'accord-cadre, quand c'est lui qui ouvre droit à l'avance (« » s'il n'est pas chiffré)."""
    dit = ""
    grands = [(texte, m) for texte in textes for m in _GARANTIE_GRAND_MARCHE.finditer(texte)]
    garanties = [(texte, m) for texte in textes for m in _GARANTIE_AU_DESSUS.finditer(texte)
                 if not any(t is texte and m.start(1) == g.start(1) for t, g in grands)]
    garanties += [(texte, m) for texte in textes for m in _SANS_GARANTIE_EN_DESSOUS.finditer(texte)]
    if lu := next(((texte, m) for texte in textes for m in _AU_DESSUS.finditer(texte)
                   if not any(t is texte and m.start(1) == g.start(1) for t, g in (*garanties, *grands))), None):
        texte, m = lu
        pme = _SEUIL_PME.search(texte, m.start(), m.end() + 400)
        au_dessus = "Prévue au-dessus de" if minimum is None else "Prévue si ce montant minimum dépasse"
        dit += (f" {au_dessus} {m[1]}\u00a0000\u00a0€ HT" + (" et de deux mois de travaux" if m[2] else "")
                + (f", dès {pme[1]}\u00a0000\u00a0€ HT pour une PME." if pme and pme[1] != m[1] else "."))
        if minimum:
            dit += f" Ici, il est de {minimum}."
    if any(map(_SUR_DOUZE_MOIS.search, textes)):
        dit += " Au-delà de douze mois de contrat, elle se calcule sur douze mois seulement."
    if seuils := garanties or grands:
        texte, m = seuils[0]
        de_quoi = (f"Au-dessus de {m[1]}\u00a0000\u00a0€", " d'avance") if garanties else (f"Pour un marché de plus de {m[1]}\u00a0000\u00a0€", "")
        taxes = f" {re.sub(r'[. ]', '', m[2]).upper()}" if m[2] else ""
        dit += (f" {de_quoi[0]}{taxes}{de_quoi[1]}, il faut d'abord une garantie à première demande"
                f"{_ou_une_caution(texte, m)} de votre banque.")
    elif lue := next(((t, m) for t in textes for m in _GARANTIE_AVANCE.finditer(t) if not _AUTRE_GARANTIE.search(m[0])), None):
        dit += f" Pour la recevoir, il faut d'abord une garantie à première demande{_ou_une_caution(*lue)} de votre banque."
    return dit


def _ligne(lid: str, label: str, valeur: str, explication: str,
           source: Optional[dict] = None, formule: Optional[str] = None) -> dict:
    out = {
        "id": lid, "label": label, "valeur": valeur,
        "explication": explication, "source": source,
    }
    if lid == "revision_prix":
        out["formule"] = formule
    return out


# « demeurent fermes pendant la première année d'exécution », « fermes les douze premiers mois »
_FERMES_UN_AN = re.compile(r"\bfermes?\b[^.;]{0,60}?\b(?:(?:premiere|1 ?e?re) (?:annee|periode)|(?:12|douze) premiers mois|periode initiale)\b")
_A_DEMANDER = re.compile(
    r"\brevis(?:ion|ee?s?|er)\b[^.;]{0,80}?\b(?:a l['’]initiative|(?:sur|a la) (?:simple )?demande (?:ecrite |expresse )*) ?(?:du|par le) (?:titulaire|prestataire|cocontractant)"
    r"|\ble (?:titulaire|prestataire|cocontractant) (?:\w+ ){0,4}?(?:demande|proposition) (?:\w+ ){0,2}?de revision")


# « La hausse résultant de la révision est limitée à 3 % », « la révision ne pourra excéder 2,5 % par an »
_HAUSSE_LIMITEE = re.compile(r"\b(?:hausse|augmentation)\b[^.]{0,80}\brevis\w+[^.]{0,40}\b(?:limitee?|plafonnee?) a (\d+(?:,\d+)?) ?%"
                             r"|\brevision\b[^.]{0,80}\bne (?:peut|pourra|saurait) (?:exceder|depasser|etre superieure a) (\d+(?:,\d+)?) ?%")


def _dire_le_prix(prix: prix_du_marche.Prix, contrat: list[str]) -> tuple[str, str]:
    """(ce qui est écrit, ce que cela veut dire)."""
    valeur, explication = _regime_du_prix(prix, any(map(_FERMES_UN_AN.search, contrat)))
    if prix_du_marche.REVISABLE in prix.regimes and any(map(_A_DEMANDER.search, contrat)):
        explication += " La révision ne se fait pas seule : c'est à vous de la demander."
    if prix_du_marche.REVISABLE in prix.regimes and (m := next(filter(None, map(_HAUSSE_LIMITEE.search, contrat)), None)):
        explication += f" Le contrat limite la hausse à {m[1] or m[2]} %."
    if prix.index_du_lot:
        seul = len(prix.index_du_lot) == 1
        explication += f" Votre lot suit {'l’index' if seul else 'les index'} {enumerer(prix.index_du_lot)}."
    if prix.index_de_la_liste:
        seul = len(prix.index_de_la_liste) == 1
        explication += (f" La liste des index du contrat donne {enumerer(prix.index_de_la_liste)}, que la formule n'emploie pas : demandez à l'acheteur "
                        f"{'lequel' if seul else 'lesquels'} s'{'applique' if seul else 'appliquent'}.")
    if prix.autres_index:
        explication += (f" Certains prix suivent {'un autre index' if len(prix.autres_index) == 1 else 'd’autres index'} "
                        f"({', '.join(prix.autres_index)}) : la clause dit lesquels. La formule ci-dessous vaut pour tous les autres.")
    return valeur, explication


def _regime_du_prix(prix: prix_du_marche.Prix, un_an: bool) -> tuple[str, str]:
    ferme, actualisable, revisable = (r in prix.regimes for r in (prix_du_marche.FERME, prix_du_marche.ACTUALISABLE, prix_du_marche.REVISABLE))
    if ferme and revisable and un_an:
        return "Prix fermes la première année, puis révisables", "Ensuite, ils suivent l'évolution des index BTP selon la formule du contrat."
    if ferme and revisable:
        return "Prix fermes ou révisables selon le cas", "Le contrat prévoit les deux : la clause dit lequel s'applique."
    if revisable:
        return "Prix révisables", "Le montant du marché suit l'évolution des index BTP selon la formule du contrat."
    if actualisable:
        return ("Prix fermes et actualisables" if ferme else "Prix actualisables",
                "Une seule mise à jour est prévue, si les travaux commencent plus de trois mois après la date où le prix est fixé ; "
                "ensuite, il ne change plus.")
    if prix_du_marche.ACTUALISABLE in prix.exclus:
        return "Prix fermes", "Le contrat ne prévoit aucun ajustement : le montant signé reste identique quelle que soit l'évolution des coûts."
    return "Prix fermes", "Le montant signé ne suit pas l'évolution des coûts pendant le chantier."


def build_tresorerie(infos_marche: Optional[dict], docs: List, lot: Optional[str] = None) -> List[dict]:
    """Tableau « Trésorerie du marché » — uniquement les faits présents. `lot` : le lot ouvert, « lot2 »."""
    infos = infos_marche or {}
    paiement = infos.get("conditions_paiement") or {}
    contrat = _phrases(docs, "ccap", "rc", TYPE_AE)
    lignes: List[dict] = []

    # ── Avance ────────────────────────────────────────────────────────────────
    avance_pct = paiement.get("avance_pct")
    pme = _taux_d_une_pme(contrat, "avance")
    m, source = _find_in_docs(docs, _AVANCE_CTX, ("ccap", "rc"))
    if m and (avance_pct is None or pme and pourcentage(avance_pct) == pourcentage(pme)):
        avance_pct = m.group(1)
    if avance_pct is not None or pme or any(map(_AU_DESSUS.search, contrat)):
        minimum = None
        if any(map(_SUR_LE_MINIMUM.search, contrat)):
            forme = forme_marche.du_lot({"value": forme_marche.du_dossier(docs)[0]}, lot)["value"] or {}
            minimum = forme.get("minimum") or ""
        lignes.append(_ligne(
            "avance", "Avance",
            _dire_le_taux(avance_pct, "du montant du marché" if minimum is None else "du montant minimum de l'accord-cadre", pme),
            "Somme versée au démarrage, avant tout travail facturé — elle se "
            "rembourse ensuite sur vos situations." + _conditions_de_l_avance(contrat, minimum),
            additifs.source(infos, "conditions_paiement.avance_pct") or source or _find_in_docs(docs, re.compile(r"\bavance\b[^.]{0,200}?\bsuperieure?\s+a"), ("ccap", "rc", TYPE_AE))[1],
        ))

    # ── Délai de paiement ─────────────────────────────────────────────────────
    delai = paiement.get("delai_jours")
    m, source = _find_in_docs(docs, _DELAI_PAIEMENT_CTX, ("ccap", "rc"))
    if delai is None and m:
        delai = int(m.group(1))
    if delai is not None:
        lignes.append(_ligne(
            "delai_paiement", "Délai de paiement",
            f"{delai} jours",
            "Temps maximum entre votre facture (situation) et le virement de "
            "l'acheteur public.",
            additifs.source(infos, "conditions_paiement.delai_jours") or source,
        ))

    # ── Retenue de garantie ───────────────────────────────────────────────────
    rg_pct = infos.get("retenue_garantie_pct")
    pme = _taux_d_une_pme(contrat, "retenue")
    m, source = _find_in_docs(docs, _RG_CTX, ("ccap", "rc"))
    if m and (rg_pct is None or pme and pourcentage(rg_pct) == pourcentage(pme)):
        rg_pct = m.group(1)
    if rg_pct is not None or pme or any(map(_RG_SANS_TAUX.search, contrat)):
        caution = infos.get("caution_remplacante")
        if caution is None:
            m_caution, _ = _find_in_docs(docs, _CAUTION_CTX, ("ccap",))
            caution = bool(m_caution)
        explication = "Part de chaque paiement bloquée jusqu'à la fin de la garantie de parfait achèvement"
        if any(map(_CAUTION_REFUSEE.search, contrat)):
            explication += (", remplaçable par une garantie à première demande de votre banque pour garder la trésorerie. "
                            "Le contrat n'accepte pas la caution.")
        elif any(map(_CAUTION_SUR_ACCORD.search, contrat)):
            explication += ", remplaçable par une garantie à première demande de votre banque pour garder la trésorerie, ou par une caution si l'acheteur l'accepte."
        elif caution:
            explication += " — remplaçable par une caution bancaire pour garder la trésorerie."
        else:                                                     # un droit du titulaire, même quand le contrat n'en dit rien (R2191-36)
            explication += ". Le code de la commande publique permet de la remplacer par une garantie à première demande."
        lignes.append(_ligne(
            "retenue_garantie", "Retenue de garantie",
            _dire_le_taux(rg_pct, "de chaque situation", pme),
            explication,
            additifs.source(infos, "retenue_garantie_pct") or source or _find_in_docs(docs, re.compile(r"retenue\s+de\s+garantie"), ("ccap",))[1],
        ))
    elif source := _sans_retenue(docs):
        lignes.append(_ligne("retenue_garantie", "Retenue de garantie", SANS_RETENUE, "Rien n'est retenu sur vos situations à ce titre.", source))

    # ── Pénalités de retard ───────────────────────────────────────────────────
    lues = penalites.du_dossier(docs, infos.get("penalites_retard"))
    dite = infos.get("penalites_retard")
    repris = sum(re.search(rf"(?<!\d){montant.replace(' ', '[ .]?')}(?!\d)", dite or "") is not None for montant in lues.bareme)
    du_bareme = bool(lues.bareme) and repris < 2       # « P = V x R / 1000 » en reprend un par hasard
    retard = lues.retard if du_bareme or not dite else penalites.en_clair(dite)
    if retard:
        plafond = f", plafonnées à {lues.plafond} du montant" if lues.plafond else ", sans plafond" if lues.sans_plafond else ""
        if lues.majoree and not re.search(r"au[- ]del[àa]|major", retard, re.IGNORECASE):
            retard += f", puis {lues.majoree}"
        lignes.append(_ligne(
            "penalites", "Pénalités de retard", retard if penalites.dit_son_plafond(retard) else retard + plafond,
            "Montant retenu automatiquement par jour de dépassement du délai contractuel."
            + (f" Le dossier écrit aussi la formule {lues.formule} : demandez à l'acheteur laquelle s'applique." if du_bareme and lues.formule else ""),
            additifs.source(infos, "penalites_retard") or lues.source or lues.source_du_plafond,
        ))

    # ── Révision de prix ──────────────────────────────────────────────────────
    prix = prix_du_marche.du_dossier(docs, lot or "")
    if prix:
        lignes.append(_ligne("revision_prix", "Révision de prix", *_dire_le_prix(prix, contrat), prix.source, formule=prix.formule))

    return lignes
