"""Dossier de consultation INVENTÉ pour le test de bout en bout (frontend/e2e).

Acheteur, commune, adresse, montants et dates n'existent pas : aucun texte d'un vrai dossier.
Deux lots, une date de remise à venir (aujourd'hui + 40 jours), quatre pièces : règlement (RC),
CCAP, CCTP (PDF) et DPGF (tableur), réunies dans une archive ZIP (le geste du client).

    python -m tests.e2e.dce_invente <dossier>     (depuis backend/) → écrit les quatre fichiers
    python -m tests.e2e.dce_invente <dossier> --parcours-2   → en plus, pour frontend/e2e/parcours-2.mjs : un dossier
        « E2E2 Grebes deux lots » (une DPGF et un acte d'engagement en Word par lot), une DPGF remplie, une attestation d'assurance à
        ranger au coffre-fort avant le parcours, les mêmes pièces hors archive avec huit annexes, le même dossier décompressé (un
        sous-dossier par lot), puis le règlement que l'acheteur corrige et l'additif qu'il publie ensuite (toutes inventées)

Les phrases citées par l'IA simulée (tests/e2e/api_simulee.py) viennent de PHRASES : elles sont
recopiées mot pour mot dans les pièces, pour que l'ancrage des sources les retrouve.
"""
from __future__ import annotations

import io
import sys
import zipfile
from datetime import date, timedelta
from pathlib import Path

ACHETEUR = "Communauté de communes du Val de Lisande"
COMMUNE = "Quintorbe-sur-Lisande"
ADRESSE = "4 chemin des Grèbes, 99871 Quintorbe-sur-Lisande"
OBJET = "Extension de l'école élémentaire des Grèbes"
LOT1 = "Lot 01 - Gros œuvre"
LOT2 = "Lot 02 - Menuiseries extérieures"
# Le nom de l'AO vient du nom du fichier : il sert aussi de marque pour le ménage du test.
NOM_ZIP = "E2E Ecole des Grebes.zip"
MARQUE = "E2E Ecole des Grebes"


def date_remise() -> date:
    return date.today() + timedelta(days=40)


def _fr(d: date) -> str:
    return d.strftime("%d/%m/%Y")


PHRASES = {
    "dc1": "Le candidat produit le formulaire DC1 dûment complété et signé.",
    "dc2": "Le candidat produit le formulaire DC2 ou une déclaration équivalente.",
    "assurance": "Le candidat joint son attestation d'assurance de responsabilité civile décennale en cours de validité.",
    "memoire": "Le candidat remet un mémoire technique présentant la méthodologie, les moyens humains et matériels et le planning.",
    "longueur": "Le mémoire technique est limité à 20 pages, hors page de garde et sommaire.",
    "criteres": "Les offres sont jugées sur la valeur technique pour 60 % et sur le prix pour 40 %.",
    "delai": "Le délai global d'exécution est de six mois à compter de l'ordre de service.",
    "penalites": "Les pénalités de retard sont fixées à 1/3000 du montant du marché par jour calendaire.",
    "retenue": "Une retenue de garantie de 5 % est appliquée sur chaque acompte.",
    "paiement": "Le délai de paiement est de trente jours.",
    "beton": "Les bétons de fondation sont de classe C25/30 et respectent la norme NF EN 206.",
    "coffrage": "Les parements vus sont de type soigné, sans reprise apparente.",
    "planning": "L'entreprise remet un planning détaillé des travaux de son lot sous quinze jours.",
    "menuiseries": "Les menuiseries extérieures sont en aluminium à rupture de pont thermique.",
    "arbres": "Le candidat joint une note sur la protection des arbres conservés pendant les travaux.",
}


def textes(report: int = 0) -> dict[str, list[str]]:
    """Pages des trois pièces PDF (une chaîne par page) ; `report` : jours dont l'acheteur repousse la remise."""
    remise = _fr(date_remise() + timedelta(days=report))
    rc = [
        f"REGLEMENT DE LA CONSULTATION\n{ACHETEUR}\n{OBJET}\n\n"
        "Article 1 - Objet de la consultation\n"
        f"La consultation porte sur l'{OBJET.lower()}, {ADRESSE}.\n"
        "Procédure adaptée ouverte (article R2123-1 du code de la commande publique).\n\n"
        "Article 2 - Décomposition en lots\n"
        "Les travaux sont répartis en deux lots :\n"
        f"{LOT1}\n{LOT2}\n"
        "Le candidat peut répondre à un ou plusieurs lots.\n\n"
        "Article 3 - Date limite de remise des offres\n"
        f"Les offres sont remises au plus tard le {remise} à 12h00 sur le profil d'acheteur.",
        "Article 4 - Contenu du dossier de candidature\n"
        f"{PHRASES['dc1']}\n{PHRASES['dc2']}\n{PHRASES['assurance']}\n\n"
        "Article 5 - Contenu de l'offre\n"
        f"{PHRASES['memoire']}\n"
        f"{PHRASES['longueur']}\n"
        "Le candidat joint la DPGF du lot complétée.\n\n"
        "Article 6 - Jugement des offres\n"
        f"{PHRASES['criteres']}",
    ]
    ccap = [
        "CAHIER DES CLAUSES ADMINISTRATIVES PARTICULIERES\n"
        f"{ACHETEUR} - {OBJET}\n\n"
        "Article 1 - Délais\n"
        f"{PHRASES['delai']}\n\n"
        "Article 2 - Pénalités\n"
        f"{PHRASES['penalites']}\n\n"
        "Article 3 - Retenue de garantie\n"
        f"{PHRASES['retenue']}\n\n"
        "Article 4 - Paiement\n"
        f"{PHRASES['paiement']}",
    ]
    cctp = [
        "CAHIER DES CLAUSES TECHNIQUES PARTICULIERES\n"
        f"{OBJET}\n\n"
        f"{LOT1}\n"
        "Article 1.1 - Bétons\n"
        f"{PHRASES['beton']}\n"
        "Article 1.2 - Coffrages\n"
        f"{PHRASES['coffrage']}\n"
        "Article 1.3 - Planning\n"
        f"{PHRASES['planning']}\n\n"
        f"{LOT2}\n"
        "Article 2.1 - Menuiseries\n"
        f"{PHRASES['menuiseries']}",
    ]
    return {"RC": rc, "CCAP": ccap, "CCTP": cctp}


LIGNES_DPGF = {
    LOT1: [["1.1", "Béton de fondation C25/30", "m3", 42], ["1.2", "Coffrage des voiles", "m2", 180], ["1.3", "Dallage sur terre-plein", "m2", 210]],
    LOT2: [["2.1", "Fenêtre aluminium deux vantaux", "u", 14]],
}
PRIX = {"1.1": 145, "1.2": 38.5, "1.3": 52, "2.1": 890}


def dpgf_xlsx(lots: tuple[str, ...] = (LOT1, LOT2), remplie: bool = False) -> bytes:
    """La DPGF (tableur) : une feuille par lot demandé ; `remplie` : telle que l'entreprise la dépose, avec son total."""
    from openpyxl import Workbook

    wb = Workbook()
    for i, lot in enumerate(lots):
        ws = wb.active if i == 0 else wb.create_sheet()
        ws.title = lot.split(" - ")[0]
        ws.append([f"DPGF - {lot}"])
        ws.append(["N°", "Désignation", "Unité", "Quantité", "Prix unitaire HT", "Montant HT"])
        montants = [ligne[3] * PRIX[ligne[0]] for ligne in LIGNES_DPGF[lot]]
        for ligne, montant in zip(LIGNES_DPGF[lot], montants):
            ws.append([*ligne, PRIX[ligne[0]], montant] if remplie else ligne)
        ws.append(["", "TOTAL HT", "", "", "", sum(montants) if remplie else None])
    tampon = io.BytesIO()
    wb.save(tampon)
    return tampon.getvalue()


def acte_engagement_docx(lot: str) -> bytes:
    """L'acte d'engagement d'un lot, en Word : l'acheteur le remet ainsi pour qu'il se remplisse."""
    from docx import Document

    d = Document()
    d.add_heading(f"Acte d'engagement - {lot}")
    d.add_paragraph(f"{OBJET}. Raison sociale : ................ Montant HT : ................")
    tampon = io.BytesIO()
    d.save(tampon)
    return tampon.getvalue()


def ecrire(dossier: Path) -> list[Path]:
    from tests.pdf_fabrique import ecrire_pdf

    dossier.mkdir(parents=True, exist_ok=True)
    t = textes()
    sorties = [
        ecrire_pdf(dossier / "RC - Reglement de la consultation.pdf", t["RC"]),
        ecrire_pdf(dossier / "CCAP.pdf", t["CCAP"]),
        ecrire_pdf(dossier / "CCTP.pdf", t["CCTP"]),
    ]
    dpgf = dossier / "DPGF.xlsx"
    dpgf.write_bytes(dpgf_xlsx())
    sorties.append(dpgf)
    # La pièce que l'entreprise joint à l'étape Pièces (hors archive) : un DC2 rempli, inventé lui aussi.
    dc2 = ecrire_pdf(dossier / "DC2 - Entreprise E2E.pdf",
                     ["DECLARATION DU CANDIDAT (DC2)\nEntreprise E2E Batiment\nSIRET fictif : 000 000 000 00000\n"
                      f"Consultation : {OBJET} - {LOT1}"])
    archive = dossier / NOM_ZIP
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorties:
            z.write(f, f.name)
    return [archive, *sorties, dc2]


# Les noms des pièces du second parcours : la DPGF de chaque lot porte le numéro de son lot (le classement par lot les
# rattache), le dossier porte la marque du second test (son ménage ne touche pas aux AO du premier).
NOM_ZIP_DEUX_LOTS = "E2E2 Grebes deux lots.zip"
DPGF_PAR_LOT = {LOT1: "DPGF Lot 01 - Gros oeuvre.xlsx", LOT2: "DPGF Lot 02 - Menuiseries exterieures.xlsx"}
AE_PAR_LOT = {LOT1: "Acte d'engagement Lot 01.docx", LOT2: "Acte d'engagement Lot 02.docx"}
DPGF_REMPLIE = "Notre chiffrage Lot 01.xlsx"      # déposée par l'entreprise, sous le nom qu'elle lui donne
ATTESTATION = "Attestation assurance decennale E2E2.pdf"
REGLEMENT = "RC - Reglement de la consultation.pdf"
DOSSIER_CORRIGE, REPORT = "reglement-corrige", 7       # le même règlement, la remise repoussée d'une semaine
ADDITIF = "Additif n°1.pdf"             # et la remise repoussée d'une semaine encore
DOSSIER_PIECES = "pieces-separees"     # treize fichiers à déposer d'un coup, sans archive
PREMIERE_PIECE = "E2E2 Grebes pieces separees.pdf"      # l'AO prend le nom du premier fichier
DOSSIER_RANGE = "E2E2 Grebes lots ensemble"      # et celui du dossier glissé


def ecrire_pieces_separees(dossier: Path, pieces: list[Path]) -> None:
    """Le dossier « deux lots » tel qu'un client le reçoit par e-mail : des fichiers, le règlement en dernier. L'annexe 7 est longue
    à lire : tout est déposé avant que le règlement soit lu, et rien ne peut dire encore que le marché a deux lots."""
    from tests.pdf_fabrique import ecrire_pdf

    d = dossier / DOSSIER_PIECES
    d.mkdir(parents=True, exist_ok=True)
    ecrire_pdf(d / PREMIERE_PIECE, [f"Lettre d'accompagnement. {ACHETEUR}. {OBJET}."])
    for n in range(1, 8):
        phrase = f"Notice de chantier n° {n}. {COMMUNE}. "
        ecrire_pdf(d / f"Annexe {n:02d} - Notice de chantier.pdf", [phrase * 60] * 600 if n == 7 else [phrase * 12] * 3)
    for f in pieces:
        (d / f.name).write_bytes(f.read_bytes())


def ecrire_dossier_range(dossier: Path, t: dict[str, list[str]]) -> None:
    """Le dossier « deux lots », décompressé : les pièces de chaque lot portent le même nom, chacune dans son sous-dossier ; le nom des
    clauses techniques ne dit pas ce qu'elles sont ; le plan est d'un format que Synorix ne lit pas."""
    from tests.pdf_fabrique import ecrire_pdf

    d = dossier / DOSSIER_RANGE
    for n, lot in enumerate((LOT1, LOT2), 1):
        (d / f"Lot {n}").mkdir(parents=True, exist_ok=True)
        (d / f"Lot {n}" / "DPGF.xlsx").write_bytes(dpgf_xlsx((lot,)))
        (d / f"Lot {n}" / "Acte d'engagement.docx").write_bytes(acte_engagement_docx(lot))
    ecrire_pdf(d / REGLEMENT, t["RC"])
    ecrire_pdf(d / "CCAP.pdf", t["CCAP"])
    ecrire_pdf(d / "Document1.pdf", t["CCTP"])
    (d / "Plan de masse.dwg").write_bytes(b"AC1032")


def texte_additif() -> list[str]:
    """Ce que l'acheteur publie pendant la consultation : une date, un fait du marché et une pièce de plus."""
    return ["ADDITIF N° 1 AU DOSSIER DE CONSULTATION\n"
            f"{ACHETEUR}\n{OBJET}\n\n"
            "Article 1 - Remise des offres\n"
            f"La date limite de remise des offres est reportée au {_fr(date_remise() + timedelta(days=2 * REPORT))} à 17h00.\n\n"
            "Article 2 - Pénalités\n"
            "Les pénalités de retard sont portées à 1/1000 du montant du marché par jour calendaire.\n\n"
            "Article 3 - Contenu de l'offre\n"
            f"{PHRASES['arbres']}"]


def ecrire_parcours_2(dossier: Path) -> list[Path]:
    """Le dossier « deux lots » (une DPGF et un acte d'engagement par lot), l'attestation à ranger au coffre-fort et une DPGF remplie."""
    from tests.pdf_fabrique import ecrire_pdf

    d = dossier / "deux-lots"
    d.mkdir(parents=True, exist_ok=True)
    t = textes()
    pieces = [
        ecrire_pdf(d / REGLEMENT, t["RC"]),
        ecrire_pdf(d / "CCAP.pdf", t["CCAP"]),
        ecrire_pdf(d / "CCTP.pdf", t["CCTP"]),
    ]
    for lot, nom in DPGF_PAR_LOT.items():
        f = d / nom
        f.write_bytes(dpgf_xlsx((lot,)))
        pieces.append(f)
    archive = dossier / NOM_ZIP_DEUX_LOTS
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for f in pieces:
            z.write(f, f.name)
        for lot, nom in AE_PAR_LOT.items():
            z.writestr(nom, acte_engagement_docx(lot))
    ecrire_pieces_separees(dossier, pieces)
    ecrire_dossier_range(dossier, t)
    (dossier / DOSSIER_CORRIGE).mkdir(exist_ok=True)
    ecrire_pdf(dossier / DOSSIER_CORRIGE / REGLEMENT, textes(report=REPORT)["RC"])
    ecrire_pdf(dossier / ADDITIF, texte_additif())
    remplie = dossier / DPGF_REMPLIE
    remplie.write_bytes(dpgf_xlsx((LOT1,), remplie=True))
    fin = _fr(date.today() + timedelta(days=300))
    attestation = ecrire_pdf(dossier / ATTESTATION, [
        "ATTESTATION D'ASSURANCE DE RESPONSABILITE CIVILE DECENNALE\nEntreprise E2E Batiment\n"
        f"Assureur fictif : Mutuelle E2E\nPériode de validité : du {_fr(date.today())} au {fin}"])
    return [archive, attestation, remplie]


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3) or (len(sys.argv) == 3 and sys.argv[2] != "--parcours-2"):
        print("usage : python -m tests.e2e.dce_invente <dossier> [--parcours-2]")
        sys.exit(2)
    for p in ecrire(Path(sys.argv[1])):
        print(p)
    if len(sys.argv) == 3:
        for p in ecrire_parcours_2(Path(sys.argv[1])):
            print(p)
