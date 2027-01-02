"""Schéma de méthodologie (bloc 3, tranche 5) : rien d'inventé, sans appel IA ; et la section où va chaque visuel. Données inventées."""
import io
import re
import shutil
import xml.etree.ElementTree as ET
import zipfile
from types import SimpleNamespace

import pytest

from services.visuels import methode, svg_conforme, svg_vers_png
from services.visuels.couleurs import Theme

TH = Theme("#1E40AF")
NS = "{http://www.w3.org/2000/svg}"
needs_soffice = pytest.mark.skipif(not (shutil.which("soffice") or shutil.which("libreoffice")),
                                   reason="LibreOffice absent de l'environnement")

TEXTE = """Notre méthode en six temps.

### Diagnostic et réception des supports
Sondages et relevés.

### Préparation des supports
**Lavage**
Haute pression.

### Pose de l'isolant
**Collage**
**Chevillage**

### Sous-enduit armé et finition
Treillis marouflé.

### Habillage des appuis et réception :
- Appuis, tableaux.
"""


def _textes(svg):
    return ["".join(e.itertext()) for e in ET.fromstring(svg).iter(NS + "text")]


# ── Schéma de méthodologie ───────────────────────────────────────────────────

def test_etapes_tirees_des_sous_titres_dans_l_ordre():
    assert methode.etapes_depuis_texte(TEXTE) == [
        "Diagnostic et réception des supports", "Préparation des supports", "Pose de l'isolant",
        "Sous-enduit armé et finition", "Habillage des appuis et réception"]


@pytest.mark.parametrize("texte, etapes", [
    # le mémoire de l'essai du 25/12 : « Implantation, terrassements… » puis « Implantation » faisaient deux étapes, et « Contrôles » une onzième
    ("### Notre lecture de l'opération\n### Implantation et fondations\n**Implantation**\n**Fouilles**\n### Dallages\n### Élévations\n### Planchers\n### Contrôles et points d'arrêt",
     ["Implantation et fondations", "Dallages", "Élévations", "Planchers"]),
    ("### Dépose\n### Pose\n### Finitions\n### Nos remarques sur le marché\n", ["Dépose", "Pose", "Finitions"]),
    # celles qui se disent des étapes suffisent, quel que soit leur rang
    ("### 0. Trois enjeux du chantier\n### Étape 1. Préparation\n**Phase 2 : Contrôles des supports**\n### Étape 3 : Pose\n### Synthèse", ["Préparation", "Contrôles des supports", "Pose"]),
    ("Étape 1 : Dépose\nÉtape 2 : Pose\n### Dépose\n### Pose\n### Finitions", ["Dépose", "Pose", "Finitions"]),
    # un titre unique au-dessus des autres
    ("## Déroulement\n### Dépose\n### Pose\n### Finitions", ["Dépose", "Pose", "Finitions"]),
    ("**Dépose**\n**Pose**\n**Finitions**\n1. Balayage\n2. Lavage\n3. Séchage", ["Dépose", "Pose", "Finitions"]),
    ("1. Balayage\n2. Lavage\n3. Séchage", ["Balayage", "Lavage", "Séchage"]),
    # un rang qui range des sujets n'est pas un déroulement, et ce qui est dessous non plus
    ("### Dépose\n### Pose\n### Finitions\n### Sécurité\n### Gestion des déchets\n**Tri**\n**Benne**\n**Évacuation**", []),
    ("### Nos moyens\n### La sécurité\n### L'organisation du chantier\n### Les délais", []),
    # Pays d'Iroise : ce que l'acheteur y gagne, en dernier, passait pour la huitième étape
    ("### Reconnaissance du support\n### Préparation\n### Conditions d'application\n### Dosages de référence\n### Répandage et gravillonnage\n### Compactage\n"
     "### Remise en circulation\n### Bénéfice pour la commune\n### L'intérêt de cette méthode",
     ["Reconnaissance du support", "Préparation", "Répandage et gravillonnage", "Compactage", "Remise en circulation"]),
    # Combrit : les références citées en fin de partie n'en sont pas une non plus
    ("### Préparation (S1)\n### Réseaux enterrés (S3)\n### Parvis (S5)\n### Ce que nos chantiers apportent\n### Ce qui relève de la Commune",
     ["Préparation (S1)", "Réseaux enterrés (S3)", "Parvis (S5)"]),
    # des ouvrages ou des réseaux, l'un sous l'autre : pas de flèches entre eux
    ("### Travaux préparatoires\n### Eaux usées\n### Eaux pluviales\n### Gaz médicaux\n### Électricité HTA\n### Réfection des voiries", []),
    ("### Volets du porche\n### Transformation de la porte C3\n### Canalisations\n### Équipements", []),
    # Quiberon : le titre du tableau des systèmes de peinture n'est pas une étape
    ("### Protections\n### Préparation des supports\n### Systèmes de peinture par ouvrage\n### Application des couches\n### Nettoyages",
     ["Protections", "Préparation des supports", "Application des couches", "Nettoyages"]),
    # datés, ils disent un ordre
    ("### Décapage (S1)\n### Eaux pluviales (S3)\n### Bordures (S4 à S5)", ["Décapage (S1)", "Eaux pluviales (S3)", "Bordures (S4 à S5)"]),
])
def test_un_seul_rang_de_titres_et_des_etapes_seulement(texte, etapes):
    assert methode.etapes_depuis_texte(texte) == etapes


def test_les_cartes_portent_les_numeros_du_texte():
    """Pays d'Iroise, 1/01 : « 5. Gravillonnage » portait le 4 sur le schéma (« 3. Conditions d'application » n'est pas un geste), et le titre d'un
    tableau de dosages faisait une septième étape."""
    texte = ("### 1. Reconnaissance et préparation\n### 2. Préparation du support\n### 3. Conditions d'application\n### 4. Répandage du liant\n"
             "### 5. Gravillonnage\n### 6. Compactage\n### Formules indicatives au bitume fluxé\n")
    assert methode.etapes_numerotees(texte) == {
        1: "Reconnaissance et préparation", 2: "Préparation du support", 4: "Répandage du liant", 5: "Gravillonnage", 6: "Compactage"}
    visuel = methode.construire(texte, TH)
    assert [x for x in _textes(visuel.svg) if x.isdigit()] == ["1", "2", "4", "5", "6"] and "5. Gravillonnage" in visuel.texte_alt
    # sans numéros, ou s'ils ne se suivent pas : la place de chacune
    assert list(methode.etapes_numerotees("### Dépose\n### Pose\n### Finitions")) == [1, 2, 3]
    assert list(methode.etapes_numerotees("### 1. Dépose\n### 1. Pose\n### 2. Finitions")) == [1, 2, 3]
    assert methode.etapes_numerotees("### 1. Dépose\n### Pose\n### Finitions") == {1: "Dépose", 2: "Pose", 3: "Finitions"}


def test_pas_de_schema_sans_assez_ni_trop_d_etapes_et_pas_d_instruction():
    assert methode.etapes_depuis_texte("Texte sans intertitre.\n- une puce\n- une autre") == []
    assert methode.etapes_depuis_texte("### Un\n### Deux") == []
    assert methode.etapes_depuis_texte("\n".join(f"### Étape numéro {i}" for i in range(13))) == []
    assert methode.etapes_depuis_texte("### [À COMPLÉTER : étape]\n### Dépose des portes\n### Pose des châssis\n### Un dernier titre") == \
        ["Dépose des portes", "Pose des châssis", "Un dernier titre"]
    assert methode.construire("", TH) is None and methode.construire(None, TH) is None


def test_le_schema_ne_montre_que_les_etapes_du_texte():
    v = methode.construire(TEXTE, TH)
    assert v.section == ("partie_c", "methodologie")
    textes = _textes(v.svg)
    assert svg_conforme(v.svg) == []
    for etape in methode.etapes_depuis_texte(TEXTE):
        assert etape in " ".join(textes).replace("  ", " ") or all(m in " ".join(textes) for m in etape.split())
    # rien d'autre que les numéros et les mots des étapes : l'acheteur n'a pas à lire d'où Synorix les tire
    mots_etapes = set(" ".join(methode.etapes_depuis_texte(TEXTE)).split())
    autres = [x for x in textes if not x.isdigit() and not set(x.split()) <= mots_etapes]
    assert autres == []
    assert "5 étapes" in v.texte_alt
    assert svg_vers_png(v.svg)[:8] == b"\x89PNG\r\n\x1a\n"


def test_texte_du_schema_dans_ses_cartes():
    from services.visuels import largeur
    longues = "\n".join(f"### Étape {i} : mise en œuvre très détaillée de la phase numéro {i} sur toutes les façades" for i in range(1, 8))
    v = methode.construire(longues, TH)
    racine = ET.fromstring(v.svg)
    cartes = [(float(e.get("x")), float(e.get("y")), float(e.get("width")), float(e.get("height")))
              for e in racine.iter(NS + "rect") if e.get("stroke") not in (None, "none") and float(e.get("width")) > 60]
    assert len(cartes) == 7
    for tx in racine.iter(NS + "text"):
        x, y = float(tx.get("x")), float(tx.get("y"))
        for cx, cy, cw, ch in cartes:
            if cx <= x <= cx + cw and cy <= y - 3 <= cy + ch and tx.get("text-anchor", "start") == "start":
                assert x + largeur("".join(tx.itertext()), float(tx.get("font-size")), tx.get("font-weight") == "bold") <= cx + cw
                assert y <= cy + ch


# ── Assemblage et placement ──────────────────────────────────────────────────

def test_assemblage_selon_les_donnees():
    from services.visuels.assemblage import construire_visuels
    cfg = SimpleNamespace(gerant_nom=None, gerant_titre=None, postes_cles=[],
                          materiel="Échafaudage de pied\nBase vie", vehicules="")
    contenu = {"partie_c": {"methodologie": TEXTE}}
    vis = construire_visuels({"gantt_phases": [{"nom": "Pose", "duree_semaines": 4}]}, cfg, content_json=contenu)
    legendes = [v.legende for v in vis]
    assert [x for x in legendes if x in ("Schéma de la méthodologie", "Planning prévisionnel des travaux")] == [
        "Schéma de la méthodologie", "Planning prévisionnel des travaux"]          # schéma avant Gantt
    # sans donnée : rien
    vide = SimpleNamespace(gerant_nom=None, gerant_titre=None, postes_cles=[], materiel="", vehicules="")
    assert construire_visuels({}, vide, content_json={"partie_c": {"methodologie": "Texte plat."}}) == []


def test_le_schema_suit_la_methodologie_et_le_gantt_le_delai():
    from services.docx_exporter import build_memoire_docx
    from services.visuels.assemblage import construire_visuels
    cfg = SimpleNamespace(gerant_nom=None, gerant_titre=None, postes_cles=[], materiel="Échafaudage\nBase vie", vehicules="")
    contenu = {"partie_b": {"demarrage": "Démarrage.", "interlocuteur": "Interlocuteur."},
               "partie_c": {"methodologie": TEXTE}}
    vis = construire_visuels({"gantt_phases": [{"nom": "Pose", "duree_semaines": 4}]}, cfg, content_json=contenu)
    out = build_memoire_docx(contenu, "P", "E", visuels=vis)
    xml = zipfile.ZipFile(io.BytesIO(out)).read("word/document.xml").decode("utf-8")
    paras = re.findall(r"<w:p[ >].*?</w:p>", xml, re.S)
    texte = [re.sub(r"<[^>]+>", "", p) for p in paras]
    i_c1 = max(i for i, x in enumerate(texte) if "1. Méthodologie détaillée" in x)
    i_c3 = max(i for i, x in enumerate(texte) if "3. Matériels dédiés" in x)
    i_c7 = max(i for i, x in enumerate(texte) if "7. Délai de travaux" in x)
    assert len([i for i, p in enumerate(paras) if "svgBlip" in p and i_c1 < i < i_c3]) == 1            # le schéma
    assert len([i for i, p in enumerate(paras) if "svgBlip" in p and i > i_c7]) == 1                   # le Gantt, là où se détaille le planning
    legendes = [x for x in texte if x in ("Schéma de la méthodologie", "Planning prévisionnel des travaux")]
    assert legendes == ["Schéma de la méthodologie", "Planning prévisionnel des travaux"]


# ── La section d'un visuel n'est pas toujours au plan ─────────────────────────

def _places(*gardees, chapitre={"id": "chap_1", "titre": "Moyens et méthode", "numero": "1"}):
    """Où va chaque visuel d'un mémoire qui ne garde que ces sections."""
    from services.visuels.assemblage import construire_visuels
    cfg = SimpleNamespace(gerant_nom="Alix Morel", gerant_titre="Gérance", vehicules="Benne", materiel="Échafaudage de pied\nBase vie", postes_cles=[
        {"poste": "Conduite de travaux", "nom": "Camille Roy", "role": ""}, {"poste": "Chef d'équipe", "nom": "Dominique Petit", "role": ""}])
    parties = [{"partie": s.split(".")[0], "sous_cle": s.split(".")[1], "titre": s, "numero": f"1.{n}", "chapitre": chapitre} for n, s in enumerate(gardees, 1)]
    visuels = construire_visuels(
        {"include_organigramme": True, "nb_ouvriers": 4, "gantt_phases": [{"nom": "Pose", "duree_semaines": 4}]}, cfg,
        references=[SimpleNamespace(intitule="École inventée", adresse=None, maitre_ouvrage="Commune", lot=None, montant_ht=None, annee=2024)],
        content_json={"partie_c": {"methodologie": TEXTE} if "partie_c.methodologie" in gardees else {}, "_plan": {"parties": parties}})
    return {v.legende.split(" — ")[0] or v.texte_alt.split(" : ")[0]: ".".join(v.section) for v in visuels}


def test_chaque_visuel_va_dans_sa_section_quand_l_acheteur_la_demande():
    assert _places("partie_a.organigramme", "partie_a.references", "partie_b.demarrage", "partie_c.methodologie", "partie_c.effectifs",
                   "partie_c.materiels", "partie_c.delai") == {
        "Organigramme du chantier": "partie_a.organigramme", "Schéma de la méthodologie": "partie_c.methodologie",
        "Planning prévisionnel des travaux": "partie_c.delai",
        "Moyens humains": "partie_c.effectifs", "Moyens matériels": "partie_c.materiels",
        "Références de l'entreprise": "partie_a.references"}


@pytest.mark.parametrize("gardees, places", [
    (("partie_a.roles_missions", "partie_a.materiel", "partie_b.respect_planning"), {
        "Organigramme du chantier": "partie_a.roles_missions", "Moyens humains": "partie_a.roles_missions",
        "Moyens matériels": "partie_a.materiel", "Planning prévisionnel des travaux": "partie_b.respect_planning"}),
    (("partie_a.organigramme", "partie_a.vehicules", "partie_c.methodologie"), {
        "Organigramme du chantier": "partie_a.organigramme", "Moyens humains": "partie_a.organigramme", "Moyens matériels": "partie_a.vehicules",
        "Schéma de la méthodologie": "partie_c.methodologie", "Planning prévisionnel des travaux": "partie_c.methodologie"}),
    (("partie_a.organigramme", "partie_a.roles_missions"), {
        "Organigramme du chantier": "partie_a.organigramme", "Moyens humains": "partie_a.roles_missions"}),
    (("partie_c.effectifs",), {"Organigramme du chantier": "partie_c.effectifs", "Moyens humains": "partie_c.effectifs"}),
    (("partie_b.dechets",), {})])                                               # rien de tel n'est demandé : aucun visuel
def test_sinon_il_va_dans_la_plus_proche_ou_il_ne_sort_pas(gardees, places):
    assert _places(*gardees) == places


def test_au_plan_habituel_les_visuels_suivent_aussi_les_parties_gardees():
    """Un visuel dont la section était retirée du plan ne sortait nulle part."""
    assert _places("partie_a.roles_missions", "partie_b.respect_planning", chapitre=None) == {
        "Organigramme du chantier": "partie_a.roles_missions", "Moyens humains": "partie_a.roles_missions",
        "Planning prévisionnel des travaux": "partie_b.respect_planning"}
    assert _places("partie_b.dechets", chapitre=None) == {}


@needs_soffice
def test_textes_du_schema_dans_le_pdf():
    from services.docx_exporter import build_memoire_docx
    from services.pdf_export import docx_to_pdf
    from services.pdf_lecture import lire_pages
    contenu = {"partie_c": {"methodologie": "Texte."}}
    texte = " ".join(lire_pages(docx_to_pdf(build_memoire_docx(contenu, "P", "E", visuels=[methode.construire(TEXTE, TH)])))).replace("\n", " ")
    assert "Diagnostic et réception des supports" in texte
