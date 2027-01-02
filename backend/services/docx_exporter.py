"""Convertit le content_json d'un mémoire technique en fichier .docx formaté."""
from __future__ import annotations

import logging
import re
from collections.abc import Collection, Iterable, Iterator, Sequence
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import date
from itertools import chain, tee
from typing import Any, NamedTuple

from docx import Document
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_COLOR_INDEX, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor, Twips
from docx.text.paragraph import Paragraph

from services import memoire_markdown as md
from services.accords import MOIS
from services.caracteres import HABITUELS, Caracteres
from services.docx_sommaire import inserer_sommaire, sans_sommaire
from services.heure_paris import aujourdhui as _aujourdhui
from services.marque_ia import marquer_word
from services.raison_sociale import raison_sociale_de
from services.structure_memoire import Chapitre, Section, chapitres_du_memoire, texte_de
from services.texte_libre import espaces_fr, sans_controles
from services.visuels.texte import couper
from services.visuels.texte import largeur as largeur_ecrite
from services.visuels.word import inserer_svg_png, poser_image
from services.word_conforme import enregistrer

# ─── Passages « À compléter » ──────────────────────────────────────────────────
#
# Un « [À COMPLÉTER : X] » restant est une donnée d'entreprise que l'IA n'avait
# pas : il ne part jamais en silence ni entre crochets, il devient un passage
# surligné « À compléter : X » et il est compté (l'écran dira « N passages à
# compléter avant le dépôt »). Même traitement pour un « [📍 … ] » d'un ancien
# mémoire, dont le prompt demandait une consigne de carte.

_A_COMPLETER_RE = re.compile(
    r"\[\s*[ÀA]\s*COMPL[ÉE]TER(?:\s+PAR\s+L['’]ENTREPRISE)?\s*(?::\s*([^\]]{0,300}))?\]", re.IGNORECASE,
)
_PIN_RE = re.compile(r"\[📍[^\]]{0,600}\]")
# R26 — consignes et notes de l'outil restées entre crochets dans d'anciens mémoires
# (« [Ici : … la carte est dessinée par Synorix … ] », « [L'organigramme visuel … ] »,
# « [Insérer une photo … ] ») : jamais imprimées. Ni un lien Markdown « [texte](url) », ni un
# « [À COMPLÉTER : … ] » (traité plus haut : passage surligné et compté).
_CONSIGNE_RE = re.compile(
    r"\[\s*(?:ici\s*:|l['’]organigramme\b|(?:ins[ée]rer|ins[ée]rez|ajouter|ajoutez)\b"
    r"|(?:image|photo|sch[ée]ma|visuel|carte|plan|logo)\b)[^\]\n]{0,600}\](?!\()"
    r"|\[[^\]\n]{0,600}\bsynorix\b[^\]\n]{0,600}\](?!\()",
    re.IGNORECASE,
)
from services.mentions_outil import retirer_mentions_outil  # phrases qui nomment l'outil (recette du 2/11)

_DEBUT_PASSAGE, _FIN_PASSAGE = "\ue000", "\ue001"   # balises privées, jamais imprimées
_PASSAGE_RE = re.compile(f"{_DEBUT_PASSAGE}([^{_FIN_PASSAGE}]*){_FIN_PASSAGE}")


@dataclass(frozen=True)
class PassageACompleter:
    section: str    # titre de la section où il se trouve
    libelle: str    # ce qui est attendu ; vide si l'IA n'a rien précisé


@dataclass
class ExportDocx:
    octets: bytes
    a_completer: list[PassageACompleter] = field(default_factory=list)

    @property
    def nombre(self) -> int:
        return len(self.a_completer)


_COLLECTE: ContextVar[list[PassageACompleter] | None] = ContextVar("docx_a_completer", default=None)
_SECTION: ContextVar[str] = ContextVar("docx_section", default="")


def _libelle_pin(texte: str) -> str:
    """« [📍 INSÉREZ ICI UNE CARTE DE LOCALISATION — … ] » → « carte de localisation »."""
    avant_tiret = texte.strip("[]").split("—")[0]
    nettoye = re.sub(r"^\W*(?:ins[ée]rez ici\s+)?(?:une?\s+)?", "", avant_tiret, flags=re.IGNORECASE)
    return nettoye.strip().lower()


def _marquer_passages(texte: str, *, retirer_marqueur_carte: bool = False) -> str:
    """Remplace chaque passage à compléter par une balise privée portant le
    libellé, et l'enregistre dans l'ordre du document. `retirer_marqueur_carte` :
    la carte est dessinée, l'ancienne consigne « [📍 … ] » n'a plus lieu d'être."""
    if retirer_marqueur_carte:
        texte = _PIN_RE.sub("", texte)
    collecte = _COLLECTE.get()

    def enregistrer(libelle: str) -> str:
        libelle = " ".join(libelle.split())
        if collecte is not None:
            collecte.append(PassageACompleter(_SECTION.get(), libelle))
        return f"{_DEBUT_PASSAGE}{libelle}{_FIN_PASSAGE}"

    # un seul balayage, dans l'ordre du texte
    def remplacer(m: re.Match[str]) -> str:
        if m.group(0).startswith("[📍"):
            return enregistrer(_libelle_pin(m.group(0)))
        return enregistrer(m.group(1) or "")

    marque = re.sub(f"{_PIN_RE.pattern}|{_A_COMPLETER_RE.pattern}", remplacer, texte, flags=re.IGNORECASE)
    return retirer_mentions_outil(_retirer_consignes(marque))


def passage_a_completer(libelle: str, section: str) -> str:
    """Un passage « À compléter » de plus que ceux du texte : surligné et compté comme eux."""
    _SECTION.set(section)
    return _marquer_passages(f"[À COMPLÉTER : {libelle}]")


def _retirer_consignes(texte: str) -> str:
    """Retire les consignes et notes de l'outil entre crochets ; une ligne qui n'était que cela disparaît."""
    lignes: list[str] = []
    for ligne in texte.split("\n"):
        if not _CONSIGNE_RE.search(ligne):
            lignes.append(ligne)
            continue
        reste = _CONSIGNE_RE.sub("", ligne)
        if reste.strip():
            lignes.append(re.sub(r" {2,}", " ", reste).rstrip())
    return "\n".join(lignes)

logger = logging.getLogger(__name__)

MEMOIRE = "Mémoire technique"        # ce que ce document dit être, sauf une note qui en est tirée


# ─── Couleurs ──────────────────────────────────────────────────────────────────
# Mission finale DOCUMENTS : le mémoire est le document de l'entreprise, pas une publicité pour l'outil.
# Encre neutre et imprimable (aucun bleu de logiciel) ; la hiérarchie tient aux tailles et aux graisses.
_ENCRE    = RGBColor(0x11, 0x18, 0x27)   # titres 1 et titre de couverture
_ENCRE_2  = RGBColor(0x1F, 0x29, 0x37)   # titres 2
_GREY_TXT = RGBColor(0x1F, 0x2D, 0x3D)
_GREY_META= RGBColor(0x4B, 0x55, 0x63)   # légendes, en-tête courant (contraste suffisant imprimé)
_GREY_PG  = RGBColor(0x6B, 0x72, 0x80)   # pied de page, date de couverture
_FOND_ENTETE_TABLEAU = "E5E7EB"          # fond clair, texte foncé : lisible en noir et blanc
_FOND_LIGNE_PAIRE    = "F3F4F6"
_TRAIT_ENTETE        = "4B5563"

# ─── Date en français, sans dépendre de la locale du système ───────────────────

def _date_fr(jour: date) -> str:
    """« Octobre 2026 » : majuscule, car le mot ouvre la ligne de la couverture.
    `strftime("%B")` suit la locale du processus (anglais sur un serveur sans
    locale française) : on n'y touche pas."""
    mois = MOIS[jour.month - 1]
    return f"{mois[0].upper()}{mois[1:]} {jour.year}"


# ─── Helpers document ──────────────────────────────────────────────────────────

def _champ(para, instruction: str, resultat: str = "1", *, taille: float = 9,
           couleur: RGBColor = _GREY_PG):
    """Champ Word complet (begin / instruction / separate / résultat en cache /
    end), un run par étape, mis en forme comme le texte voisin : le résultat en
    cache s'affiche tel quel dans LibreOffice, Word le recalcule."""
    def run(enfant=None, texte: str | None = None):
        r = para.add_run(texte) if texte is not None else para.add_run()
        r.font.size = Pt(taille)
        r.font.color.rgb = couleur
        if enfant is not None:
            r._r.append(enfant)
        return r

    debut = OxmlElement("w:fldChar")
    debut.set(qn("w:fldCharType"), "begin")
    run(debut)
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = f" {instruction} "
    run(instr)
    sep = OxmlElement("w:fldChar")
    sep.set(qn("w:fldCharType"), "separate")
    run(sep)
    run(texte=resultat)
    fin = OxmlElement("w:fldChar")
    fin.set(qn("w:fldCharType"), "end")
    run(fin)


def _effacer_tabulations_du_style(para):
    """Les styles En-tête / Pied de page du modèle portent des tabulations
    (centre 8,25 cm, droite 16,5 cm) qui décalent tout texte après une
    tabulation : on les efface sur le paragraphe."""
    ts = para.paragraph_format.tab_stops
    ts.add_tab_stop(Twips(4680), WD_TAB_ALIGNMENT.CLEAR)
    ts.add_tab_stop(Twips(9360), WD_TAB_ALIGNMENT.CLEAR)


def _souligner(p, espace: int = 4) -> None:
    """Un trait fin sous le paragraphe."""
    bordure = OxmlElement("w:pBdr")
    bas = OxmlElement("w:bottom")
    for cle, val in (("w:val", "single"), ("w:sz", "4"), ("w:space", str(espace)), ("w:color", "D1D5DB")):
        bas.set(qn(cle), val)
    bordure.append(bas)
    p._p.get_or_add_pPr().append(bordure)


def _add_footer_page_numbers(section, premiere: bool = False):
    footer = section.first_page_footer if premiere else section.footer
    footer.is_linked_to_previous = False
    para = footer.paragraphs[0]
    para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _effacer_tabulations_du_style(para)

    r_before = para.add_run("Page ")
    r_before.font.size = Pt(9)
    r_before.font.color.rgb = _GREY_PG
    _champ(para, "PAGE")
    r_sep = para.add_run(" / ")
    r_sep.font.size = Pt(9)
    r_sep.font.color.rgb = _GREY_PG
    _champ(para, "NUMPAGES")


def titre_du_marche(objet: str | None, lot_name: str | None, project_name: str) -> str:
    """Le titre que l'acheteur reconnaît : l'objet du marché lu dans le DCE, sans le lot qui le précède
    (« Lot 05 — Façade — Restructuration de l'école » → « Restructuration de l'école »). Sans objet : le nom
    de l'AO dans l'outil, faute de mieux."""
    objet = " ".join((objet or "").split())
    if not objet:
        return project_name

    def forme(t: str) -> str:
        return re.sub(r"\s+", " ", re.sub(r"[—–-]", "-", t)).strip().casefold()

    lot = " ".join((lot_name or "").split())
    if lot and forme(objet).startswith(forme(lot)) and len(objet) > len(lot):
        reste = objet[len(lot):].lstrip(" —–-:·")
        if reste:
            return reste
    return objet


def poser_proprietes(doc: Document, titre: str, lot_name: str | None, org_name: str, piece: str = MEMOIRE):
    """Propriétés du fichier (Fichier > Propriétés, titre du PDF) : au nom de l'entreprise, en français.
    Jamais « python-docx » ni la date du modèle (2013)."""
    from datetime import datetime, timezone

    cp = doc.core_properties
    cp.title = " — ".join(x for x in (piece, titre, lot_name or "") if x)[:250]
    cp.subject = (lot_name or "")[:250]
    cp.author = org_name
    cp.last_modified_by = org_name
    cp.comments = ""
    cp.keywords = ""
    cp.category = piece[:250]
    cp.language = "fr-FR"
    maintenant = datetime.now(timezone.utc).replace(microsecond=0)
    cp.created = maintenant
    cp.modified = maintenant
    cp.revision = 1


def _langue_par_defaut(doc: Document, langue: str = "fr-FR"):
    """Langue des valeurs par défaut du document (le modèle python-docx dit en-US) : correcteur, césure et
    `/Lang` du PDF en français."""
    defauts = doc.styles.element.find(qn("w:docDefaults"))
    rpr = defauts.find(f"{qn('w:rPrDefault')}/{qn('w:rPr')}") if defauts is not None else None
    if rpr is None:
        return
    lang = rpr.find(qn("w:lang"))
    if lang is None:
        lang = OxmlElement("w:lang")
        rpr.append(lang)
    for attr in ("w:val", "w:eastAsia"):
        lang.set(qn(attr), langue)
    # Ni veuve ni orpheline (absent du modèle python-docx : sans cet élément, la règle n'est pas appliquée).
    ppr = defauts.find(f"{qn('w:pPrDefault')}/{qn('w:pPr')}")
    if ppr is None:
        ppr_defaut = defauts.find(qn("w:pPrDefault"))
        if ppr_defaut is None:
            ppr_defaut = OxmlElement("w:pPrDefault")
            defauts.append(ppr_defaut)
        ppr = OxmlElement("w:pPr")
        ppr_defaut.append(ppr)
    if ppr.find(qn("w:widowControl")) is None:
        ppr.insert(0, OxmlElement("w:widowControl"))   # premier enfant de pPr dans l'ordre du schéma


# La mise en page : `pages_memoire` compte les pages avec ces mêmes valeurs.
LARGEUR_UTILE_CM = 17.0              # A4, 21 cm moins 2 × 2 cm de marge
LARGEUR_PAYSAGE_CM = 25.7            # la même page couchée
HAUTEUR_UTILE_CM = 24.7              # 29,7 cm moins 2 × 2,5 cm
TEXTE_PT = 11
TEXTE_TABLEAU_PT = 9.5
ENTETE_PT = 8.5
LARGEUR_CARTE_CM = 15                # deux fois sa hauteur
TITRES = {1: (16, 20, 8), 2: (13, 12, 4), 3: (11.5, 10, 3), 4: (11, 8, 2), 5: (11, 6, 2), 6: (11, 6, 2)}   # taille, écart avant, après
AVANT_INTERTITRE = 6                 # une ligne en gras qui fait titre


def nouveau_document() -> Document:
    """Un Word vide, aux styles du mémoire. Pas de police embarquée : il déclare Calibri (présente dans tout Word). Le PDF sort en
    Carlito grâce à `pdf_export`, qui la montre à LibreOffice."""
    doc = Document()
    _styles(doc)
    return doc


def _setup_doc(org_name: str, titre_entete: str = "", caracteres: Caracteres = HABITUELS) -> Document:
    doc = nouveau_document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21.0), Cm(29.7)   # A4 (le modèle python-docx est en Letter)
    section.top_margin    = Cm(2.5)
    section.bottom_margin = Cm(2.5)
    section.left_margin   = Cm(2.0)
    section.right_margin  = Cm(2.0)

    # Couverture sans en-tête ni pied : première page distincte, laissée vide.
    # Les en-têtes / pieds ci-dessous valent pour les pages suivantes.
    section.different_first_page_header_footer = True

    # En-tête courant : le marché à gauche, l'entreprise à droite, un trait fin dessous ; l'entreprise passe à la ligne quand
    # l'objet du marché, écrit en entier, ne lui laisse pas la place. Raison sociale inconnue : le marché seul (la page de garde
    # porte le passage « À compléter »).
    header = section.header
    header.is_linked_to_previous = False
    hp = header.paragraphs[0]
    hp.alignment = WD_ALIGN_PARAGRAPH.LEFT
    _effacer_tabulations_du_style(hp)
    hp.paragraph_format.tab_stops.add_tab_stop(Cm(LARGEUR_UTILE_CM), WD_TAB_ALIGNMENT.RIGHT)
    _souligner(hp)
    place = LARGEUR_UTILE_CM * 72 / 2.54 / caracteres.etirement(ENTETE_PT)
    marche, entreprise = (couper(texte, ENTETE_PT, place, lignes_max=1)[0] for texte in (titre_entete, org_name))
    a_la_ligne = "\n" if marche and largeur_ecrite(marche, ENTETE_PT) + largeur_ecrite(entreprise, ENTETE_PT) > place - 12 else ""
    for texte in (marche, entreprise and f"{a_la_ligne}\t{entreprise}"):
        if not texte:
            continue
        hr = hp.add_run(texte)
        hr.font.name = "Calibri"
        hr.font.size = Pt(ENTETE_PT)
        hr.font.color.rgb = _GREY_META

    _add_footer_page_numbers(section)
    return doc


def _police_style(style, police: str = "Calibri"):
    """Police posée sur les 4 attributs (ascii, hAnsi, cs, eastAsia) : sinon
    Word et LibreOffice retombent sur la police du thème (Cambria/Calibri) pour
    les titres."""
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    for attr in ("w:asciiTheme", "w:hAnsiTheme", "w:cstheme", "w:eastAsiaTheme"):
        if rfonts.get(qn(attr)) is not None:
            del rfonts.attrib[qn(attr)]
    for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        rfonts.set(qn(attr), police)


def _styles(doc: Document):
    """Styles Word natifs : le patron retouche dans Word sans casser la mise en
    page (modifier « Titre 2 » change tous les titres 2)."""
    st = doc.styles
    normal = st["Normal"]
    normal.font.size = Pt(TEXTE_PT)
    normal.font.color.rgb = _GREY_TXT
    normal.paragraph_format.space_after = Pt(4)
    _police_style(normal)
    langue = OxmlElement("w:lang")
    langue.set(qn("w:val"), "fr-FR")
    normal.element.get_or_add_rPr().append(langue)
    _langue_par_defaut(doc)

    couleurs = {1: _ENCRE, 2: _ENCRE_2, 3: _GREY_TXT}
    for niveau, (taille, avant, apres) in TITRES.items():
        h = st[f"Heading {niveau}"]
        h.font.size = Pt(taille)
        h.font.bold = True
        h.font.italic = niveau >= 5
        h.font.color.rgb = couleurs.get(niveau, _GREY_META)
        _police_style(h)
        h.paragraph_format.space_before = Pt(avant)
        h.paragraph_format.space_after = Pt(apres)
        h.paragraph_format.keep_with_next = True

    for nom in ("List Bullet", "List Bullet 2", "List Number", "List Number 2", "Caption"):
        _police_style(st[nom])
    for nom in ("List Bullet", "List Bullet 2", "List Number", "List Number 2"):
        st[nom].paragraph_format.space_after = Pt(2)


def _centered_line(doc: Document, text: str, *, size: int, color, bold: bool = False,
                   space_after: int = 6):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run(text)
    r.font.name = "Calibri"
    r.font.size = Pt(size)
    r.font.bold = bold
    r.font.color.rgb = color
    p.paragraph_format.space_after = Pt(space_after)
    return p


def _cover_page(
    doc: Document,
    project_name: str,
    org_name: str,
    *,
    logo_image: bytes | None = None,
    lot_name: str | None = None,
    maitre_ouvrage: str | None = None,
    org_address: str | None = None,
    org_siret: str | None = None,
    caracteres: Caracteres = HABITUELS,
):
    """C8b — page de garde sobre : logo (si présent), marché, lot, MOA,
    date, coordonnées entreprise. Sans logo → texte propre, jamais de
    placeholder d'image cassé."""
    # Mission finale DOCUMENTS : la page entière est composée (bloc du marché au premier tiers, bloc de
    # l'entreprise en bas), le titre est l'objet du marché en casse normale (`project_name` a déjà été
    # résolu par `titre_du_marche`), en encre neutre.
    logo_pose = False
    if logo_image:
        try:
            p_logo = doc.add_paragraph()
            p_logo.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p_logo.paragraph_format.space_before = Pt(36)
            image = poser_image(p_logo.add_run(), logo_image, width=Cm(4.5))
            if image.height > image.width:      # un logo en hauteur : la même borne, sur sa hauteur
                image.width, image.height = image.width * image.width // image.height, image.width
            p_logo.paragraph_format.space_after = Pt(30)
            logo_pose = True
        except Exception:
            # Logo illisible → page de garde texte propre, pas d'image cassée.
            pass

    surtitre = _centered_line(doc, "Mémoire technique", size=12, color=_GREY_META, space_after=16)
    surtitre.paragraph_format.space_before = Pt(0 if logo_pose else 150)
    n = len(project_name)      # l'objet d'un avis va jusqu'à 500 caractères
    titre = _centered_line(doc, project_name, size=22 if n <= 60 else 19 if n <= 260 else 14,
                           color=_ENCRE, bold=True, space_after=12)
    titre.paragraph_format.keep_with_next = True
    if lot_name:
        _centered_line(doc, lot_name, size=14, color=_ENCRE_2, space_after=8)
    trait = doc.add_paragraph()
    trait.alignment = WD_ALIGN_PARAGRAPH.CENTER
    trait.paragraph_format.space_after = Pt(10)
    r_trait = trait.add_run("—")
    r_trait.font.size = Pt(12)
    r_trait.font.color.rgb = _GREY_PG
    if maitre_ouvrage:
        _centered_line(doc, f"Maître d'ouvrage : {maitre_ouvrage}", size=11, color=_GREY_META, space_after=0)

    presente = _centered_line(doc, "Présenté par", size=10, color=_GREY_PG, space_after=4)
    presente.paragraph_format.space_before = Pt(120 if logo_pose else 170)
    presente.paragraph_format.keep_with_next = True
    if org_name:
        _centered_line(doc, org_name, size=14, color=_ENCRE, bold=True, space_after=4)
    else:
        # Raison sociale inconnue (SIRET non validé) : un passage « À compléter » surligné et compté, comme
        # ceux du corps (jamais le nom du compte, jamais un blanc silencieux).
        marque = passage_a_completer("raison sociale", "Page de garde")
        p_nom = doc.add_paragraph()
        p_nom.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_nom.paragraph_format.space_after = Pt(6)
        _ajouter_segments(p_nom, [md.Segment(marque)], taille=13)
    if org_address:
        _centered_line(doc, org_address, size=10, color=_GREY_PG, space_after=2)
    if org_siret:
        _centered_line(doc, f"SIRET {org_siret}", size=10, color=_GREY_PG, space_after=2)

    date_couv = _centered_line(doc, _date_fr(_aujourdhui()), size=10, color=_GREY_PG)
    date_couv.paragraph_format.space_before = Pt(10)
    _tenir_sur_une_page(doc, LARGEUR_UTILE_CM * 72 / 2.54 / caracteres.etirement(TEXTE_PT) * caracteres.taille(TEXTE_PT) / TEXTE_PT)

    # Pas de saut de page ici : le sommaire (ou, à défaut, le premier titre)
    # démarre sa page par `page_break_before`, sans paragraphe vide en tête.


class LigneBandeau(NamedTuple):
    texte: str
    taille: float
    couleur: RGBColor
    gras: bool = False
    apres: float = 1.0


BANDEAU_TRAIT_PT = 3          # de sa dernière ligne à son trait


def bandeau(project_name: str, org_name: str, *, lot_name: str | None = None, maitre_ouvrage: str | None = None, org_address: str | None = None,
            org_siret: str | None = None, objet_marche: str | None = None, piece: str = MEMOIRE) -> list[LigneBandeau]:
    """Ce que dirait la page de garde, en tête de la première page : un mémoire de trois pages n'en laisse pas une à son titre.
    `pages_memoire` en compte les lignes."""
    titre = titre_du_marche(objet_marche, lot_name, project_name)
    de_l_acheteur = f" · Maître d'ouvrage : {maitre_ouvrage}" if maitre_ouvrage else ""
    qui = [org_name or passage_a_completer("raison sociale", "Page de garde"), org_address, org_siret and f"SIRET\u00a0{org_siret}", _date_fr(_aujourdhui())]
    lignes = [LigneBandeau(f"{piece}{de_l_acheteur}", 9.5, _GREY_META), LigneBandeau(titre, 14 if len(titre) <= 160 else 11.5, _ENCRE, True)]
    if lot_name:
        lignes.append(LigneBandeau(lot_name, 11, _ENCRE_2))
    return [*lignes, LigneBandeau(" · ".join(filter(None, qui)), 9.5, _GREY_META, apres=6)]


def _poser_bandeau(doc: Document, lignes: list[LigneBandeau]) -> None:
    for ligne in lignes:
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(ligne.apres)
        _ajouter_segments(p, [md.Segment(ligne.texte)], taille=ligne.taille, couleur=ligne.couleur, gras=ligne.gras)
    _souligner(p, espace=BANDEAU_TRAIT_PT)
    _add_footer_page_numbers(doc.sections[0], premiere=True)      # la première page porte du texte : elle se numérote comme les autres


def _tenir_sur_une_page(doc: Document, place: float):
    """La page de garde ne déborde jamais : ses grands blancs se partagent la place que laissent un objet long, un logo carré ou
    une adresse sur deux lignes. ``place`` : la largeur de la page, en points de Calibri."""
    from services.visuels.texte import couper

    pris, blancs = sum(image.height.pt for image in doc.inline_shapes), []
    for p in doc.paragraphs:
        if p.text:
            police = p.runs[0].font
            pris += len(couper(p.text, police.size.pt, place, bool(police.bold), 99)) * police.size.pt * 1.41
        for cote in ("space_before", "space_after"):
            pt = (getattr(p.paragraph_format, cote) or Pt(0)).pt
            if pt < 30:
                pris += pt
            else:
                blancs.append((p.paragraph_format, cote, pt))
    reste, voulu = HAUTEUR_UTILE_CM * 72 / 2.54 - pris, sum(pt for *_, pt in blancs)
    for forme, cote, pt in blancs if reste < voulu else ():
        setattr(forme, cote, Pt(max(pt * reste / voulu, 0)))


# ─── Corps : Markdown de l'IA → styles Word natifs ─────────────────────────────

_CM_PAR_SIGNE = 0.21          # Calibri/Carlito 9,5 pt, gras compris (« À compléter » est en gras en en-tête)
_MARGES_CELLULE_CM = 0.35     # 2 × 90 twips de marge de cellule + bordures


def _imprimes(texte: str) -> list[tuple[str, bool]]:
    """Ce qui s'imprime d'un texte, dans l'ordre : ses morceaux, et si l'entreprise a quelque chose à y compléter."""
    position = 0
    morceaux: list[tuple[str, bool]] = []
    for m in _PASSAGE_RE.finditer(texte):
        morceaux.append((texte[position:m.start()], False))
        morceaux.append((f"À compléter : {m.group(1)}" if m.group(1) else "À compléter", True))
        position = m.end()
    morceaux.append((texte[position:], False))
    propres = ((t.replace(_DEBUT_PASSAGE, "").replace(_FIN_PASSAGE, ""), a_completer) for t, a_completer in morceaux)
    return [(espaces_fr(t), a_completer) for t, a_completer in propres if t]


def _ajouter_segments(p, segments: list[md.Segment], *, taille: float | None = None,
                      couleur: RGBColor | None = None, gras: bool = False):
    for seg in segments:
        for texte, a_completer in _imprimes(seg.texte):
            r = p.add_run(texte)
            if seg.gras or gras:
                r.bold = True
            if seg.italique:
                r.italic = True
            if taille is not None:
                r.font.size = Pt(taille)
            if a_completer:
                r.font.highlight_color = WD_COLOR_INDEX.YELLOW
                r.font.color.rgb = _GREY_TXT      # lisible sur le surlignage, même en en-tête de tableau
            elif couleur is not None:
                r.font.color.rgb = couleur


def _nouvelle_numerotation(doc: Document) -> int | None:
    """Crée une instance de numérotation qui repart à 1, branchée sur la
    définition abstraite du style « List Number ». Sans cela, toutes les listes
    numérotées du document se suivent (1 à 3, puis 4 à 6…)."""
    try:
        style_ppr = doc.styles["List Number"].element.pPr
        num_id_style = style_ppr.numPr.numId.val
        numbering = doc.part.numbering_part.element
        abstract_id = None
        for num in numbering.findall(qn("w:num")):
            if int(num.get(qn("w:numId"))) == int(num_id_style):
                abstract_id = num.find(qn("w:abstractNumId")).get(qn("w:val"))
        if abstract_id is None:
            return None
        nouvel_id = max(int(n.get(qn("w:numId"))) for n in numbering.findall(qn("w:num"))) + 1
        num = OxmlElement("w:num")
        num.set(qn("w:numId"), str(nouvel_id))
        ref = OxmlElement("w:abstractNumId")
        ref.set(qn("w:val"), abstract_id)
        num.append(ref)
        override = OxmlElement("w:lvlOverride")
        override.set(qn("w:ilvl"), "0")
        start = OxmlElement("w:startOverride")
        start.set(qn("w:val"), "1")
        override.append(start)
        num.append(override)
        numbering.append(num)
        return nouvel_id
    except (KeyError, AttributeError, ValueError):
        return None


def _rendre_liste(doc: Document, liste: md.Liste):
    num_id = _nouvelle_numerotation(doc) if liste.numerotee else None
    base = "List Number" if liste.numerotee else "List Bullet"
    for el in liste.elements:
        style = f"{base} 2" if el.profondeur else base
        p = doc.add_paragraph(style=style)
        if num_id is not None and not el.profondeur:
            p._p.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = num_id
            p._p.pPr.numPr.get_or_add_ilvl().val = 0
        _ajouter_segments(p, el.segments)


def _texte_imprime(texte: str) -> str:
    return "".join(morceau for morceau, _ in _imprimes(texte))


def largeur_utile(doc: Document) -> float:
    """Largeur du texte (cm) sur la page en cours."""
    s = doc.sections[-1]
    return round((s.page_width - s.left_margin - s.right_margin) / Cm(1), 2)


def _largeurs_colonnes(tableau: md.Tableau, utile: float = LARGEUR_UTILE_CM, caracteres: Caracteres = HABITUELS) -> list[float]:
    """Largeurs (cm) proportionnelles au contenu, bornées : ni colonne
    écrasée, ni colonne qui mange la page."""
    signe = _CM_PAR_SIGNE * caracteres.etirement(TEXTE_TABLEAU_PT)
    n = len(tableau.entetes)
    poids = []
    minimums = []
    for j in range(n):
        textes = [tableau.entetes[j]] + [ligne[j] for ligne in tableau.lignes]
        imprimes = ["".join(_texte_imprime(s.texte) for s in segs) for segs in textes]
        # M2 (2/11) : la longueur est celle du texte IMPRIMÉ (un passage s'imprime « À compléter : X », pas « X »)
        longueur = max((len(t) for t in imprimes), default=1)
        poids.append(min(max(longueur, 6), 38))
        # Mission finale : jamais un mot coupé en deux (« À complé/ter », « Directio/n ») — la colonne est
        # au moins aussi large que son mot le plus long (borné : une adresse ou une référence très longue
        # peut, elle, passer à la ligne).
        mot = max((len(m) for t in imprimes for m in re.split(r"[ \t\n]+", t)), default=1)
        minimums.append(min(mot, 16) * signe + _MARGES_CELLULE_CM)
    total = sum(poids)
    largeurs = [utile * w / total for w in poids]
    if sum(minimums) >= utile:
        return [utile * m / sum(minimums) for m in minimums]
    for _ in range(n):                    # relever les colonnes sous leur minimum, pris sur les autres
        manque = sum(max(m - w, 0) for w, m in zip(largeurs, minimums))
        if manque < 1e-6:
            break
        largeurs = [max(w, m) for w, m in zip(largeurs, minimums)]
        marge = [w - m for w, m in zip(largeurs, minimums)]
        dispo = sum(marge)
        largeurs = [w - manque * (mg / dispo) if dispo else w for w, mg in zip(largeurs, marge)]
    return largeurs


def _ombrer(cellule, couleur_hex: str):
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), couleur_hex)
    cellule._tc.get_or_add_tcPr().append(shd)


def _trait_bas(cellule, couleur_hex: str, epaisseur: int = 8):
    """Trait sous la cellule d'en-tête (en huitièmes de point) : sépare l'en-tête sans aplat foncé."""
    bords = OxmlElement("w:tcBorders")
    bas = OxmlElement("w:bottom")
    for cle, val in (("w:val", "single"), ("w:sz", str(epaisseur)), ("w:space", "0"), ("w:color", couleur_hex)):
        bas.set(qn(cle), val)
    bords.append(bas)
    cellule._tc.get_or_add_tcPr().append(bords)


def _rendre_tableau(doc: Document, tableau: md.Tableau, caracteres: Caracteres = HABITUELS):
    """Vrai tableau Word : en-tête répété sur chaque page."""
    from services.visuels.word import corps_de_la_marque, tenir_les_rangees

    n = len(tableau.entetes)
    if n == 0:
        return
    largeurs = _largeurs_colonnes(tableau, largeur_utile(doc), caracteres)
    t = doc.add_table(rows=1, cols=n)
    t.style = doc.styles["Table Grid"]
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    tbl_pr = t._tbl.tblPr
    marges = OxmlElement("w:tblCellMar")
    for cote, valeur in (("top", 50), ("left", 90), ("bottom", 50), ("right", 90)):
        e = OxmlElement(f"w:{cote}")
        e.set(qn("w:w"), str(valeur))
        e.set(qn("w:type"), "dxa")
        marges.append(e)
    tbl_pr.append(marges)
    bordures = OxmlElement("w:tblBorders")
    for cote in ("top", "left", "bottom", "right", "insideH", "insideV"):
        e = OxmlElement(f"w:{cote}")
        e.set(qn("w:val"), "single")
        e.set(qn("w:sz"), "4")
        e.set(qn("w:space"), "0")
        e.set(qn("w:color"), "D1D5DB")
        bordures.append(e)
    tbl_pr.append(bordures)
    for col, largeur in zip(t.columns, largeurs):
        col.width = Cm(largeur)

    def remplir(cellule, segments, largeur, *, entete=False):
        cellule.width = Cm(largeur)
        p = cellule.paragraphs[0]
        p.paragraph_format.space_after = Pt(0)
        corps_de_la_marque(p, TEXTE_TABLEAU_PT)
        _ajouter_segments(
            p, segments, taille=TEXTE_TABLEAU_PT, gras=entete,
            couleur=_ENCRE if entete else None,
        )

    for j, segs in enumerate(tableau.entetes):
        cellule = t.rows[0].cells[j]
        remplir(cellule, segs, largeurs[j], entete=True)
        _ombrer(cellule, _FOND_ENTETE_TABLEAU)
        _trait_bas(cellule, _TRAIT_ENTETE)
    for k, ligne in enumerate(tableau.lignes):
        row = t.add_row()
        for j, segs in enumerate(ligne):
            remplir(row.cells[j], segs, largeurs[j])
            if k % 2 == 1:
                _ombrer(row.cells[j], _FOND_LIGNE_PAIRE)
    tenir_les_rangees(t)
    # respiration après le tableau
    espace = doc.add_paragraph()
    espace.paragraph_format.space_after = Pt(2)


def _add_map_image(doc: Document, map_image: bytes, caption: str):
    """Insert a map PNG image with a caption below it."""
    p_img = doc.add_paragraph()
    p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
    poser_image(p_img.add_run(), map_image, width=Cm(min(LARGEUR_CARTE_CM, largeur_utile(doc))))
    p_img.paragraph_format.space_before = Pt(8)
    p_img.paragraph_format.space_after = Pt(4)
    p_img.paragraph_format.keep_with_next = True

    p_cap = doc.add_paragraph()
    p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r_cap = p_cap.add_run(caption)
    r_cap.font.name = "Calibri"
    r_cap.font.size = Pt(9)
    r_cap.font.italic = True
    r_cap.font.color.rgb = _GREY_META
    p_cap.paragraph_format.space_after = Pt(12)


def _ajouter_visuel(doc: Document, svg: str, png: bytes, largeur_cm: float,
                    texte_alt: str, legende: str | None = None, paysage: bool = False):
    """Pose un visuel (SVG vectoriel + PNG de repli + texte alternatif) et sa légende.
    `paysage` : sur une page A4 paysage ; le bloc suivant ramène le portrait (`_en_portrait`)."""
    if paysage:
        _changer_orientation(doc, paysage=True)
    p_img = doc.add_paragraph()
    p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_img.paragraph_format.space_before = Pt(8)
    p_img.paragraph_format.space_after = Pt(4)
    p_img.paragraph_format.keep_with_next = bool(legende)
    inserer_svg_png(p_img, svg, png, largeur_cm, texte_alt)
    if legende:
        p_cap = doc.add_paragraph()
        p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r_cap = p_cap.add_run(legende)
        r_cap.font.name = "Calibri"
        r_cap.font.size = Pt(9)
        r_cap.font.italic = True
        r_cap.font.color.rgb = _GREY_META
        p_cap.paragraph_format.space_after = Pt(12)


def _changer_orientation(doc: Document, *, paysage: bool):
    """Nouvelle section (nouvelle page) en A4 paysage ou portrait."""
    s = doc.add_section(WD_SECTION.NEW_PAGE)
    # python-docx clôt la section dans un paragraphe vide : au bas d'une page pleine, Word en ferait une page blanche.
    # Le dernier paragraphe écrit la clôt à sa place.
    vide = doc.element.body.sectPr.getprevious()
    dernier = vide.getprevious()
    if dernier.tag == qn("w:p"):
        dernier.get_or_add_pPr().append(vide.pPr.find(qn("w:sectPr")))
        vide.getparent().remove(vide)
        if not dernier.findall(qn("w:r")):      # la ligne vide sous un tableau : elle non plus ne passe pas seule à la page suivante
            forme = Paragraph(dernier, doc).paragraph_format
            forme.space_after, forme.line_spacing = Pt(0), Pt(1)
    portrait_l, portrait_h = Cm(21.0), Cm(29.7)
    s.orientation = WD_ORIENT.LANDSCAPE if paysage else WD_ORIENT.PORTRAIT
    s.page_width, s.page_height = (portrait_h, portrait_l) if paysage else (portrait_l, portrait_h)
    s.different_first_page_header_footer = False   # pas de « première page » sur ces sections
    # Le même en-tête, l'entreprise au bord droit de cette page-ci.
    s.header.is_linked_to_previous = False
    entete = s.header._element
    for p in list(entete):
        entete.remove(p)
    for p in doc.sections[0].header._element:
        entete.append(deepcopy(p))
    [arret] = s.header.paragraphs[0]._p.pPr.xpath("w:tabs/w:tab[@w:val='right']")
    arret.set(qn("w:pos"), str(Cm(LARGEUR_PAYSAGE_CM if paysage else LARGEUR_UTILE_CM).twips))


def _en_portrait(doc: Document):
    """À l'arrivée du bloc suivant, pas dès le dessin posé : un mémoire qui finit sur son planning finirait par une page blanche. Un document
    couché dès sa première page le reste."""
    if doc.sections[-1].orientation == WD_ORIENT.LANDSCAPE != doc.sections[0].orientation:
        _changer_orientation(doc, paysage=False)


def _poser_visuel(doc: Document, visuel):
    if visuel.tableau:
        from services.visuels.word import ajouter_tableau
        ajouter_tableau(doc, visuel.tableau, visuel.legende)
        return
    try:
        png = visuel.png             # un visuel qui ne se rastérise pas disparaît, l'export continue
    except Exception:
        logger.warning("Visuel %s omis : PNG de repli impossible", visuel.section, exc_info=True)
        return
    _ajouter_visuel(doc, visuel.svg, png, visuel.largeur_cm, visuel.texte_alt, visuel.legende, visuel.paysage)


# ─── Le corps, dans l'ordre où il s'imprime ────────────────────────────────────

CARTE = "carte"                      # dans `derouler` : la place de la carte de situation
PARTIE_DE_LA_CARTE = "implantation"


def dessins_poses(content_json: dict[str, Any], visuels: Sequence, *, carte: bool) -> tuple[list, bool]:
    """Les visuels que le Word portera, et s'il portera la carte : un plan peut ne pas avoir gardé la partie qui les présente."""
    sections = [section for chapitre in chapitres_du_memoire(content_json) for section in chapitre.sections]
    presentes = {(section.partie, section.cle) for section in sections}
    return ([v for v in visuels if v.section in presentes],
            carte and any(section.cle == PARTIE_DE_LA_CARTE and texte_de(content_json, section) for section in sections))


def _blocs_du_texte(text: str, *titres: str, niveau_base: int, carte: bool = False) -> Iterator[md.Bloc]:
    """Le Markdown d'une section, en blocs ; ses titres au niveau qu'ils ont dans le Word.
    `titres` : ceux qui viennent d'être imprimés au-dessus (un texte qui les redit ne les
    imprime pas deux fois) ; `niveau_base` : le niveau du dernier, sous lequel descendent
    ceux du texte."""
    text = _marquer_passages(text, retirer_marqueur_carte=carte)
    for bloc in md.sous_titre(md.analyser(text), *titres):
        yield md.Titre(min(niveau_base + bloc.niveau, 6), bloc.segments) if isinstance(bloc, md.Titre) else bloc


def titre_imprime(niveau: int, texte: str) -> md.Titre:
    return md.Titre(niveau, [md.Segment(texte)])


def derouler_preambule(content_json: dict[str, Any], avec_titre: bool = True) -> Iterator:
    preambule = content_json.get("preambule", "")
    if preambule and preambule.strip():
        _SECTION.set("Préambule")
        if avec_titre:
            yield titre_imprime(1, "Préambule")
        yield from _blocs_du_texte(preambule, "Préambule", "Mémoire technique", niveau_base=1)


def a_un_contenu(content_json: dict[str, Any], section: Section, visuels: Sequence) -> bool:
    return bool(texte_de(content_json, section)) or any(v.section == (section.partie, section.cle) for v in visuels)


def _parties_numerotees(content_json: dict[str, Any]) -> bool:
    """Un chapitre de l'acheteur a ses parties, « 2.1 », au sommaire : les intertitres d'un autre, qui n'en a pas, n'y prennent pas leur rang."""
    return any(s.intitule for chapitre in chapitres_du_memoire(content_json) if not chapitre.habituel for s in chapitre.sections)


def derouler_section(content_json: dict[str, Any], chapitre: Chapitre, section: Section, *, carte: bool, visuels: Sequence,
                     avec_titre: bool = True, avec_numero: bool = True) -> Iterator:
    """Le titre d'une section, son texte, ses visuels. Rien si elle n'a ni texte ni visuel."""
    from services.visuels.modele import retirer_gabarits

    if not a_un_contenu(content_json, section, visuels):
        return
    text = texte_de(content_json, section)
    ses_visuels = [v for v in visuels if v.section == (section.partie, section.cle)]
    _SECTION.set(section.intitule or chapitre.titre)
    if section.intitule and avec_titre:            # sinon le texte vient droit sous le titre du chapitre
        yield titre_imprime(2, section.intitule if avec_numero else section.intitule.partition(" ")[2])
    avec_carte = carte and section.cle == PARTIE_DE_LA_CARTE
    yield from _blocs_du_texte(retirer_gabarits(text, ses_visuels), section.intitule or "", chapitre.titre, carte=avec_carte,
                               niveau_base=2 if section.intitule or len(chapitre.sections) > 1 or _parties_numerotees(content_json) else 1)
    if avec_carte:
        yield CARTE
    yield from ses_visuels


def derouler(content_json: dict[str, Any], *, carte: bool = False, visuels: Sequence = (), en_haut: Collection[str] = ()) -> Iterator:
    """Le corps du mémoire, bloc après bloc : titres, textes, listes, tableaux (`memoire_markdown`),
    la place de la carte (`CARTE`) et les visuels. Le Word s'écrit d'après lui, et `pages_memoire`
    en compte les pages : les deux parlent du même document. `en_haut` : les chapitres qui commencent une page ; le premier du mémoire y
    est déjà, avec le préambule."""
    yield from derouler_preambule(content_json)
    for n, chapitre in enumerate(chapitres_du_memoire(content_json)):
        # Aucune section écrite : le titre du chapitre ne s'imprime pas non plus (sinon « PARTIE B » sortait seul, suivi de rien).
        blocs = chain.from_iterable(derouler_section(content_json, chapitre, section, carte=carte, visuels=visuels) for section in chapitre.sections)
        if (premier := next(blocs, None)) is not None:
            yield replace(titre_imprime(1, chapitre.imprime), en_haut=n > 0 and chapitre.id in en_haut)
            yield premier
            yield from blocs


def poser(doc: Document, blocs: Iterable, *, map_image: bytes | None = None, map_caption: str | None = None,
          caracteres: Caracteres = HABITUELS) -> None:
    """Écrit ces blocs à la fin du Word. ``caracteres`` : ceux que `_passer_en` lui donnera ensuite."""
    for bloc, suivant in md.deux_a_deux(blocs):
        if not getattr(bloc, "paysage", False):
            _en_portrait(doc)
        if isinstance(bloc, md.Titre):
            titre = doc.add_heading("", level=bloc.niveau)
            _ajouter_segments(titre, bloc.segments)
            if bloc.en_haut:
                titre.paragraph_format.page_break_before = True
        elif isinstance(bloc, md.Liste):
            _rendre_liste(doc, bloc)
        elif isinstance(bloc, md.Tableau):
            _rendre_tableau(doc, bloc, caracteres)
        elif isinstance(bloc, md.Paragraphe):
            p = doc.add_paragraph()
            if md.annonce(bloc, suivant):
                p.paragraph_format.keep_with_next = True
            if md.intertitre(bloc, suivant):
                p.paragraph_format.space_before = Pt(AVANT_INTERTITRE)
            _ajouter_segments(p, bloc.segments)
        elif bloc == CARTE:
            _add_map_image(doc, map_image, map_caption or "")
        else:
            _poser_visuel(doc, bloc)


def _passer_en(doc: Document, caracteres: Caracteres, garde: Iterable) -> None:
    entetes = [bloc._element for s in doc.sections for bloc in (s.header, s.footer, s.first_page_footer) if not bloc.is_linked_to_previous]
    passer_en((doc.styles.element, doc.element.body, *entetes), caracteres, garde)


def passer_en(racines: Iterable, caracteres: Caracteres, garde: Iterable = ()) -> None:
    """La police et les tailles que l'acheteur impose, partout où la mise en page habituelle en pose ; une seule fois par élément. La page de
    garde garde ses tailles : ses titres sont tous plus grands."""
    if caracteres[:3] == HABITUELS[:3]:
        return
    garde = set(garde)
    for racine in racines:
        for polices in racine.iter(qn("w:rFonts")):
            for attribut, valeur in polices.attrib.items():
                if valeur == HABITUELS.police:
                    polices.set(attribut, caracteres.police)
        for taille in racine.iter(qn("w:sz"), qn("w:szCs")):
            if not garde.intersection(taille.iterancestors(qn("w:p"))):
                taille.set(qn("w:val"), f"{2 * caracteres.taille(int(taille.get(qn('w:val'))) / 2):.0f}")


# ─── Point d'entrée public ─────────────────────────────────────────────────────

def build_memoire_docx(
    content_json: dict[str, Any],
    project_name: str,
    org_name: str,
    *,
    map_image: bytes | None = None,
    map_caption: str | None = None,
    visuels: list | None = None,
    logo_image: bytes | None = None,
    lot_name: str | None = None,
    maitre_ouvrage: str | None = None,
    org_address: str | None = None,
    org_siret: str | None = None,
    objet_marche: str | None = None,
    garde: bool = True,
    sommaire: bool = True,
    piece: str = MEMOIRE,
    caracteres: Caracteres = HABITUELS,
    en_haut: Collection[str] = (),
) -> bytes:
    """Retourne les bytes du .docx prêt à être streamé en réponse HTTP.
    `objet_marche` : l'objet lu dans le DCE ; il titre la page de garde, l'en-tête et les propriétés
    (sinon `project_name`, le nom de l'AO dans l'outil).
    `garde=False` : un bandeau à la place de la page de garde (`limite_pages.presentation`).
    `piece` : ce qu'est ce document, quand ce n'est qu'une note tirée du mémoire (`notes_remises`).
    `caracteres` : la police et la taille qu'impose l'acheteur (`services/caracteres.py`).
    `en_haut` : les chapitres dont il compte les pages (`limite_pages.chapitres_limites`)."""
    # Un seul signe interdit, où qu'il soit, et le Word entier échouerait : ici, une fois pour tous les textes.
    content_json = sans_controles(content_json)
    project_name, org_name, map_caption, lot_name, maitre_ouvrage, org_address, org_siret, objet_marche, piece = (
        sans_controles(t, " ") for t in (project_name, org_name, map_caption, lot_name, maitre_ouvrage, org_address, org_siret, objet_marche, piece))
    titre = titre_du_marche(objet_marche, lot_name, project_name)
    doc = _setup_doc(org_name, titre, caracteres)
    poser_proprietes(doc, titre, lot_name, org_name, piece=piece)
    marquer_word(doc)
    if garde:
        _cover_page(
            doc, titre, org_name,
            logo_image=logo_image, lot_name=lot_name, maitre_ouvrage=maitre_ouvrage,
            org_address=org_address, org_siret=org_siret, caracteres=caracteres,
        )
    else:
        _poser_bandeau(doc, bandeau(project_name, org_name, lot_name=lot_name, maitre_ouvrage=maitre_ouvrage, org_address=org_address,
                                    org_siret=org_siret, objet_marche=objet_marche, piece=piece))

    page_de_garde = [p._p for p in doc.paragraphs] if garde else []
    ancre = doc.add_paragraph()._p         # le sommaire prendra cette place, une fois les titres écrits
    a_poser, lus = tee(derouler(content_json, carte=bool(map_image), visuels=visuels or (), en_haut=en_haut))      # posés un à un, `_SECTION` à jour
    poser(doc, a_poser, map_image=map_image, map_caption=map_caption, caracteres=caracteres)
    if sommaire:
        from services.pages_memoire import sommaire_serre     # ce module-là compte les pages d'après celui-ci
        inserer_sommaire(doc, ancre, serre=sommaire_serre([bloc for bloc in lus if isinstance(bloc, md.Titre)], caracteres))
    else:
        sans_sommaire(doc, ancre, apres_la_garde=garde)
    _passer_en(doc, caracteres, page_de_garde)
    return enregistrer(doc)


def compter_passages_a_completer(content_json: dict[str, Any] | None, *, raison_sociale_vide: bool = False) -> int:
    """Nombre de passages « À compléter » du mémoire, SANS construire le Word (pas de carte ni de visuels :
    l'écran d'export l'appelle à chaque ouverture). Mêmes sections et même règle que l'export. Seuls les
    « [À COMPLÉTER : … ] » sont comptés ; l'ancienne consigne « [📍 … ] » d'un vieux mémoire ne l'est pas (l'export
    la retire quand la carte est dessinée).
    `raison_sociale_vide` : la page de garde porte alors un passage « À compléter » de plus, compté ici aussi."""
    cj = content_json or {}
    textes = [texte_de(cj, section) for chapitre in chapitres_du_memoire(cj) for section in chapitre.sections]
    if isinstance(cj.get("preambule"), str):
        textes.append(cj["preambule"])
    return sum(len(_A_COMPLETER_RE.findall(t)) for t in textes) + (1 if raison_sociale_vide else 0)


def build_memoire_docx_ex(*args: Any, **kwargs: Any) -> ExportDocx:
    """Comme `build_memoire_docx` (mêmes paramètres), mais renvoie aussi les
    passages « À compléter » du document (nombre et libellés, dans l'ordre),
    pour que l'écran dise « N passages à compléter avant le dépôt »."""
    collecte: list[PassageACompleter] = []
    jeton_collecte = _COLLECTE.set(collecte)
    jeton_section = _SECTION.set("")
    try:
        octets = build_memoire_docx(*args, **kwargs)
    finally:
        _COLLECTE.reset(jeton_collecte)
        _SECTION.reset(jeton_section)
    return ExportDocx(octets, collecte)


# ─── Compatibilité avec routers/export.py ──────────────────────────────────────

class DocxExporter:
    """Façade conservée pour la rétrocompatibilité avec routers/export.py."""

    def export(self, content_json: dict, organization) -> bytes:
        org_name = raison_sociale_de(organization) if organization else ""
        project_name = content_json.get("_project_name", "Projet")
        return build_memoire_docx(content_json, project_name, org_name)
