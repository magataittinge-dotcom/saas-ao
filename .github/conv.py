"""Diagnostic jetable : une vraie conversion par le chemin du produit, pour lire le niveau d'isolation obtenu ici."""
import logging
import sys

sys.path.insert(0, "backend")
logging.basicConfig(level="INFO", format="%(levelname)s %(name)s : %(message)s")
from services import libreoffice_isole as lo  # noqa: E402

pdf = lo.convertir_en_pdf("Bonjour, essai de conversion.".encode(), ".txt")
print("PDF", len(pdf), "octets", pdf[:5])
