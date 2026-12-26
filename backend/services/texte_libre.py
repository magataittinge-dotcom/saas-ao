"""Nettoyage d'un texte libre de l'entreprise avant de le citer dans un prompt (B2/B3).

Pas de caractères de contrôle, pas de lignes de séparation du prompt (━━━), pas de délimiteurs <<< >>> : le texte ne
peut pas fermer lui-même le bloc dans lequel il est placé. 1 000 caractères au plus."""
import re

_MARQUES = re.compile(r"[━═─]+|<{2,}|>{2,}|[\x00-\x08\x0b-\x1f\x7f]")
MAX = 1000

# Des signes invisibles que ni un Word ni un Excel n'acceptent : un seul, et le fichier entier ne se fait pas. \x0b est le retour à la ligne
# de PowerPoint, \x0c le saut de page d'un PDF ; \x80 à \x9f, des signes de Windows mal lus (« l\x92offre »).
_A_LA_LIGNE = (0x0b, 0x0c, 0x2028, 0x2029)
_RENDUS = {**dict.fromkeys([*range(0x09), *range(0x0e, 0x20), 0x7f, *range(0xd800, 0xe000), 0xfffe, 0xffff], ""),
           **{n: bytes([n]).decode("cp1252", "ignore") for n in range(0x80, 0xa0)}}
_INTERDITS = re.compile(f"[{''.join(map(chr, (*_A_LA_LIGNE, *_RENDUS)))}]")


def sans_controles(valeur, saut: str = "\n"):
    """Un texte, ou un JSON plein de textes, sans ces signes ; `saut` prend la place d'un retour à la ligne caché."""
    if isinstance(valeur, str):
        return valeur.translate({**_RENDUS, **dict.fromkeys(_A_LA_LIGNE, saut)}) if _INTERDITS.search(valeur) else valeur
    if isinstance(valeur, dict):
        return {sans_controles(cle, saut): sans_controles(v, saut) for cle, v in valeur.items()}
    return [sans_controles(v, saut) for v in valeur] if isinstance(valeur, list) else valeur


_ESPACES_FR = (
    (re.compile(r"(?:^| )(?=[;?!»])|(?:^| )(?=:(?:\s|$))"), "\u00a0"),                # « moteurs : », même quand « moteurs » finit un passage en gras
    (re.compile(r"(?<=«) ?(?!\s)"), "\u00a0"),
    (re.compile(r"(?<=[\w)])(?=[:;?!](?:\s|$))"), "\u00a0"),                       # « DICT: 30 h »
    (re.compile(r"(?<=\d) ?(?=[%€])"), "\u00a0"),
    (re.compile(r"(?<=\d) (?=\d{3}(?!\d)|(?:m[²³l]?|[ckm]m|k?N|[kM]?Pa|kg|t|°C|k?W|kVA)(?![\w²³]))"), "\u00a0"),
)


def espaces_fr(texte: str) -> str:
    """Les espaces insécables d'un texte français : une ligne ne commence ni par « : » ni par « % », et ne sépare pas « 1 076 t »."""
    for motif, espace in _ESPACES_FR:
        texte = motif.sub(espace, texte)
    return texte


def texte_libre_propre(texte, maximum: int = MAX) -> str:
    t = _MARQUES.sub(" ", str(texte or ""))
    t = "\n".join(re.sub(r"[ \t]+", " ", ligne).strip() for ligne in t.splitlines())
    return re.sub(r"\n{3,}", "\n\n", t).strip()[:maximum]


def ligne_propre(texte, maximum: int = 160) -> str:
    """Une seule ligne (titres, noms), sans guillemets français qui fermeraient une citation."""
    return re.sub(r"\s+", " ", texte_libre_propre(texte, maximum * 2).replace("«", "").replace("»", "")).strip()[:maximum]


def abreger(texte, maximum: int) -> str:
    """Une seule ligne de `maximum` caractères au plus, coupée au dernier mot entier et finie par « … » : un texte lu dans
    un dossier (l'objet d'un avis, un groupement de quinze communes) est parfois plus long que sa colonne, et PostgreSQL
    refuse alors toute la transaction."""
    ligne = " ".join(str(texte or "").split())
    if len(ligne) <= maximum:
        return ligne
    coupe = ligne[:maximum - 1]
    if ligne[maximum - 1] != " " and " " in coupe[maximum // 2:]:
        coupe = coupe.rsplit(" ", 1)[0]
    return coupe.rstrip(" ,;:-–—") + "…"
