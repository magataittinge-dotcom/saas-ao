"""Retrouver au journal du serveur qui a ouvert les données d'une autre entreprise que la sienne (docs/INCIDENTS.md § 4).

    journalctl -u synorix-api --since 2026-12-01 -o short-iso | venv/bin/python scripts/acces_croises.py

Une ligne d'accès dit pour quelle entreprise la requête a été faite, et l'AO, le document ou la pièce qu'elle a ouvert.
Cette commande demande à la base à qui appartient cet objet. Une requête aboutie faite pour une autre entreprise, ou sans
compte, est un accès croisé : il n'y en a aucun tant que l'isolation tient.

Ce qu'elle ne voit pas : une liste qui mélangerait deux entreprises, ou un objet désigné dans le corps de la requête
(rien, dans l'adresse, ne le dit).

La forme exacte à lancer sur le serveur (utilisateur et variables du service) est dans docs/INCIDENTS.md § 4. La sortie
ne porte que des identifiants. Code de sortie : 0 aucun accès croisé, 1 au moins un, 2 rien n'a pu être vérifié.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

_LIGNE = re.compile(r'org=(\S+) user=(\S+) "([A-Z]+) (\S+) HTTP/[\d.]+" (\d{3})')     # services/journaux.FormatAcces
_IDENTIFIANT = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
PUBLIC = "public"                                    # une ligne qui n'appartient à aucune entreprise (avis de marché)
_LOT = 500                                           # identifiants par requête


def objets(requete: str) -> set[str]:
    """Les identifiants des lignes de la base qu'une requête a désignées. Un fichier appartient à l'AO ou à l'entreprise
    dont il porte le dossier ; l'identifiant qui ouvre son propre nom n'est celui d'aucune ligne."""
    return set(_IDENTIFIANT.findall(requete.rsplit("/", 1)[0] if " /api/files/" in requete else requete))


def lire(lignes) -> tuple[int, dict]:
    """(nombre de requêtes lues, {(entreprise, compte, « GET /api/… »): [nombre, première date, dernière date]}). Seules
    restent les requêtes abouties qui désignent un objet."""
    lues, acces = 0, {}
    for ligne in lignes:
        trouve = _LIGNE.search(ligne)
        if not trouve:
            continue
        lues += 1
        entreprise, compte, methode, chemin, statut = trouve.groups()
        if not chemin.startswith("/api/files/"):
            chemin = chemin.split("?")[0]            # un filtre ou une recherche : n'ouvre rien, peut citer un nom
        requete = f"{methode} {chemin}"
        if methode != "OPTIONS" and (statut.startswith("2") or statut == "304") and objets(requete):
            quand = ligne.split(" ", 1)[0]
            vu = acces.setdefault((entreprise, compte, requete), [0, quand, quand])
            vu[0] += 1
            vu[2] = quand
    return lues, acces


def organisation_de(table):
    """(colonne qui dit à quelle entreprise appartient une ligne, table ou jointure où la lire) ; None : donnée publique.
    Déduit des modèles : une table ajoutée demain est couverte."""
    from sqlalchemy import join
    if table.name == "organizations":
        return table.c.id, table
    if "organization_id" in table.c:
        return table.c.organization_id, table
    for cle in table.foreign_keys:
        parent = None if cle.parent.nullable else organisation_de(cle.column.table)
        if parent:
            return parent[0], join(table, parent[1], cle.parent == cle.column)
    return None


def proprietaires(db, identifiants) -> dict[str, str]:
    """{identifiant: entreprise}. Un objet effacé depuis se retrouve au journal des effacements ; les autres n'y sont pas."""
    from sqlalchemy import literal, select
    from database import Base
    from services import journal_effacements
    import models  # noqa: F401 — toutes les tables enregistrées

    de = {ligne["objet"]: ligne["organisation"] for ligne in journal_effacements.lire()[0] if ligne.get("objet")}
    identifiants = sorted(identifiants)
    for table in Base.metadata.sorted_tables:
        if "id" not in table.c:
            continue
        colonne, source = organisation_de(table) or (literal(PUBLIC), table)
        for debut in range(0, len(identifiants), _LOT):
            de.update(db.execute(select(table.c.id, colonne).select_from(source)
                                 .where(table.c.id.in_(identifiants[debut:debut + _LOT]))).tuples().all())
    return {i: de[i] for i in identifiants if i in de}


def main(lignes=None) -> int:
    from database import SessionLocal

    lues, acces = lire(sys.stdin if lignes is None else lignes)
    if not lues:
        print("Aucune requête lue : vérifier la date et le nom du service donnés à journalctl.", file=sys.stderr)
        return 2
    identifiants = {i for _, _, requete in acces for i in objets(requete)}
    db = SessionLocal()
    try:
        de = proprietaires(db, identifiants)
    finally:
        db.close()

    croises = sorted((touchee, entreprise, compte, requete, *vu)
                     for (entreprise, compte, requete), vu in acces.items()
                     for touchee in {de.get(i) for i in objets(requete)} - {None, PUBLIC, entreprise})
    for touchee, entreprise, compte, requete, nombre, debut, fin in croises:
        print(f"entreprise {touchee} : {requete}\n    {nombre} fois, du {debut} au {fin}, par le compte {compte} de "
              f"l'entreprise {entreprise}")
    print(f"Requêtes lues : {lues}. Objets ouverts : {len(identifiants)}. "
          f"Entreprises touchées par un accès croisé : {len({c[0] for c in croises})}.")
    if absents := len(identifiants) - len(de):
        print(f"À qui étaient les objets effacés depuis n'a pas pu être vérifié. Leur nombre : {absents}.")
    return 1 if croises else 0


if __name__ == "__main__":
    sys.exit(main())
