"""Un cadre de mémoire d'acheteur, inventé, en Word ou dans un tableur, et le mémoire à y écrire."""
import io

from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls

from services import plan_chapitres, plan_fiches, plan_memoire
from services import structure_memoire as sm

HUMAINS, METHODE = "att_0000000001", "att_0000000002"
EFFECTIF = "Un conducteur de travaux et quatre compagnons."
MATERIEL = "Une mini-pelle et deux échafaudages."
PHASES = "Nous suivons trois phases.\n\n- Préparation\n- Gros œuvre\n\n1. Visite\n2. Piquetage"
NOM, ADRESSE, SIRET = "Entreprise inventée", "1 rue de l'Essai, 44000 Ville", "123 456 789 00012"
CANDIDAT = [("nom", NOM), ("adresse", ADRESSE), ("siret", SIRET)]
LOT = "Lot 2 — Maçonnerie"


def cadre(*blocs, preparer=None) -> bytes:
    """En Word. Un texte : un paragraphe ; une liste de tuples : un tableau, « ¶ » y sépare les paragraphes d'une case."""
    doc = Document()
    for bloc in blocs:
        if isinstance(bloc, str):
            doc.add_paragraph(bloc)
            continue
        tableau = doc.add_table(rows=0, cols=max(len(r) for r in bloc), style="Table Grid")
        for rangee in bloc:
            for cellule, texte in zip(tableau.add_row().cells, rangee):
                cellule.text, *suite = texte.split("¶")
                for ligne in suite:
                    cellule.add_paragraph(ligne)
    if preparer:
        preparer(doc)
    sortie = io.BytesIO()
    doc.save(sortie)
    return sortie.getvalue()


INVITE = "Cliquez ou appuyez ici pour entrer du texte."


def en_champs_word(doc) -> None:
    """Les champs de Word, comme un acheteur les pose : un titre entier dans le sien, une invite sur deux autour du paragraphe, l'autre dedans."""
    def autour(el):
        champ = parse_xml(f'<w:sdt {nsdecls("w")}><w:sdtPr><w:showingPlcHdr/></w:sdtPr><w:sdtContent/></w:sdt>')
        el.addprevious(champ)
        champ[1].append(el)
    for n, p in enumerate([p for p in doc.paragraphs if p.text == INVITE or p.text.startswith("VALEUR")]):
        autour(p._p if p.text != INVITE or n % 2 else p._p.r_lst[0])


CADRE_A_CHAMPS = ("CADRE DE RÉPONSE", "MODALITÉS DE MISE EN PLACE ET DE SUIVI", "Ce cadre est à compléter par les entreprises.",
                  "CADRE DE RÉPONSE A COMPLÉTER PAR LES CANDIDATS",
                  "VALEUR TECHNIQUE", "ENTRETIEN DES PLANTATIONS", "ENGAGEMENTS DES ENTREPRISES :", "Organisation, planning :", INVITE, "Arrosage :", INVITE,
                  "VALEUR ENVIRONNEMENTALE", "POLLUTION DU MILIEU", "ENGAGEMENTS DES ENTREPRISES :", "Dire ce qui protège les sols.", "Air :", INVITE,
                  "Sols et eaux :", INVITE, "DÉCHETS DU CHANTIER", INVITE, "L'entrepreneur tient ces engagements pendant le marché.", "L'Entrepreneur,")


PLACE = "[À compléter par l'entreprise]"
LIGNE_ANNEXES = "Annexes associées à ce sous-critère — nom du fichier et pages : [À compléter ou indiquer « Sans objet »]"


def cadre_par_critere(critere: int, titre: str, *sous_criteres, place: str = PLACE, **plus) -> bytes:
    """Un cadre à deux colonnes, comme un acheteur en donne un par critère : l'en-tête revient à chaque page. Un sous-critère : (ses points,
    son titre, (la question, la consigne)…)."""
    en_tete = ("Cadre de réponse", f"CRITÈRE {critere} — {titre.upper()} — TOTAL 25 POINTS",
               "Opération : RÉNOVATION DE LA HALLE  •  Référence de la consultation : MAPA-03", f"ENTREPRISE : {PLACE}", f"LOT : {PLACE}")
    blocs = []
    for n, (points, sujet, *questions) in enumerate(sous_criteres, 1):
        blocs += [*en_tete, f"Sous critère {critere}.{n}    {points} points", sujet,
                  [("Thématiques et éléments attendus", "À RENSEIGNER PAR L’ENTREPRISE"), *(("¶".join(q), place) for q in questions)], LIGNE_ANNEXES]
    return cadre(*blocs, **plus)


TECHNIQUE = (2, "Valeur technique",
             (10, "Méthodologie et organisation du chantier : phasage, modes opératoires et contraintes d'un site qui reste ouvert au public",
              ("Phasage et installation", "Décrire l'ordre des interventions et les zones de stockage."),
              ("Modes opératoires", "Décrire les méthodes retenues pour chaque ouvrage.")),
             (5, "Moyens humains et matériels affectés au chantier",
              ("Encadrement et interlocuteurs", "Indiquer les fonctions et la présence de l'encadrement."),
              ("Matériels mobilisés", "Lister les matériels et leur usage.")))
ENVIRONNEMENT = (3, "Performance environnementale",
                 (3, "Gestion, tri et valorisation des déchets du chantier", ("Identification et tri",), ("Filières de valorisation",)),
                 (2, "Mesures prises contre les nuisances du chantier", ("Bruit et poussières", "Décrire les protections."),
                  ("Propreté du site", "Préciser la fréquence des nettoyages.")))


def memoire_pour(*listes: dict) -> dict:
    """Le mémoire qui suit le plan de ces cadres (`listes_du_memoire`) : « Réponse à Phasage et installation. »"""
    liste = {**listes[0], "parties": [p for l in listes for p in l["parties"]]}
    propose = plan_chapitres.proposer([], [liste])
    plan = plan_fiches.pour_generation(propose, plan_memoire.rattacher_criteres(propose, []), plan_fiches.Moyens([], [], [], None), liste["parties"])
    textes: dict = {"preambule": "Notre engagement.", "partie_a": {}, "partie_b": {}, "partie_c": {}, "_plan": sm.plan_range(plan)}
    for p in plan:
        textes[p["partie"]][p["sous_cle"]] = f"Réponse à {p['titre']}."
    return textes


A_COMPLETER = "A COMPLETER PAR LE CANDIDAT"
CRT = [("Cadre de réponse technique",), ("Candidat :", ""), ("N°", "Question", "Renvoi au mémoire et numéros de pages", "Note"),
       ("1", "Moyens humains et matériels", "", ""), ("1.1", "Équipe dédiée : décrire l'encadrement", A_COMPLETER, ""),
       ("1.2", "Matériel du chantier", A_COMPLETER, ""), ("2", "Méthodologie d'exécution", A_COMPLETER, "")]


def tableur(rangees=CRT, *, preparer=None, titre="CRT", **onglets) -> bytes:
    """En Excel : une rangée par tuple ; `preparer(classeur)` y ajoute fusions, formats, onglets masqués."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    classeur = Workbook()
    classeur.remove(classeur.active)
    for nom, lignes in {titre: rangees, **onglets}.items():
        feuille = classeur.create_sheet(nom)
        for colonne, largeur in zip("ABCD", (12, 45, 60, 10)):
            feuille.column_dimensions[colonne].width = largeur
        for r, rangee in enumerate(lignes, 1):
            for c, texte in enumerate(rangee, 1):
                case = feuille.cell(r, c, texte or None)
                case.font = Font(name="Arial", size=10, bold=texte == A_COMPLETER, color="FFFF0000" if texte == A_COMPLETER else None)
    if preparer:
        preparer(classeur)
    sortie = io.BytesIO()
    classeur.save(sortie)
    return sortie.getvalue()


def contenu(**plus) -> dict:
    """Deux chapitres : « Moyens humains et matériels » (deux parties) et « Méthodologie d'exécution » (une)."""
    def partie(cle, titre, chapitre, titre_du_chapitre):
        a, b = cle.split(".")
        return {"partie": a, "sous_cle": b, "titre": titre, "attendue": None, "chapitre": {"id": chapitre, "titre": titre_du_chapitre}}
    parties = [partie("partie_a.organigramme", "Équipe dédiée", HUMAINS, "Moyens humains et matériels"),
               partie("partie_c.materiels", "Matériel du chantier", HUMAINS, "Moyens humains et matériels"),
               partie("partie_c.methodologie", "Méthodologie d'exécution", METHODE, "Méthodologie d'exécution")]
    return {"preambule": "Notre engagement.", "partie_a": {"organigramme": EFFECTIF}, "partie_b": {},
            "partie_c": {"materiels": MATERIEL, "methodologie": PHASES},
            "_plan": {"parties": sm.numeroter(parties, {HUMAINS: "1", METHODE: "2"})}, **plus}


def lu(docx: bytes) -> list:
    """Le document, dans l'ordre : le texte d'un paragraphe, la liste des cellules d'une rangée (ce qu'elles portent, tableaux compris). Les espaces insécables s'y lisent
    comme des espaces."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    corps, sortie = Document(io.BytesIO(docx)), []
    for el in corps.element.body:
        if el.tag.endswith("}p"):
            sortie.append(Paragraph(el, corps).text.replace("\u00a0", " "))
        elif el.tag.endswith("}tbl"):
            for rangee in Table(el, corps).rows:
                sortie.append(["\n".join(Paragraph(p, corps).text for p in tc.iter() if p.tag.endswith("}p")).replace("\u00a0", " ")
                               for tc in dict.fromkeys(c._tc for c in rangee.cells)])
    return sortie
