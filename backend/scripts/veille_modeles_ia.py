"""Les versions des modèles d'IA, à la demande : voir où elles en sont, en examiner, en adopter ou en écarter une.

    scripts/veille_modeles_ia.py                       le constat et les décisions prises : gratuit, ne change rien
    scripts/veille_modeles_ia.py --examiner MODELE     l'examen, face à la version en service : PAYANT, ne change rien
    scripts/veille_modeles_ia.py --adopter MODELE      la version sert partout en une minute, sans examen
    scripts/veille_modeles_ia.py --ecarter MODELE      retour arrière : elle ne sert plus, en une minute

La commande complète sur le serveur, où systemd seul lit les réglages : docs/changer-de-modele.md. Sur un poste, depuis
`backend/` : `venv/bin/python scripts/veille_modeles_ia.py`. Lit ANTHROPIC_API_KEY, DATABASE_URL et les variables de rôle comme
l'application (environnement, puis `.env`). Ce que fait chaque geste : `services/ai/adoption.py`, `services/ai/examen_modele.py`.

Code de sortie : 0 rien à traiter, ou fait ; 1 un modèle configuré est à traiter (déprécié, retiré, inconnu de l'API ou sans
tarif), ou l'examen n'est pas réussi ; 2 impossible (API, page des tarifs ou base injoignable, modèle inconnu).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))


def _arguments(argv) -> argparse.Namespace:
    analyse = argparse.ArgumentParser(description="Versions des modèles d'IA : sans option, le constat (gratuit, ne change rien).")
    geste = analyse.add_mutually_exclusive_group()
    geste.add_argument("--examiner", metavar="MODELE", help="l'examen face à la version en service : payant, ne change rien")
    geste.add_argument("--adopter", metavar="MODELE", help="la version sert partout en une minute, sans examen")
    geste.add_argument("--ecarter", metavar="MODELE", help="la version ne sert plus, en une minute")
    analyse.add_argument("--famille", help="avec --examiner : essayer le modèle sur les étapes d'une autre famille")
    analyse.add_argument("--oui", action="store_true", help="avec --examiner : ne pas demander de confirmation")
    return analyse.parse_args(argv)


def main(argv=None, demander=input) -> int:
    args = _arguments(argv)
    from sqlalchemy.exc import SQLAlchemyError

    from services.ai import adoption, examen_modele, modeles, veille_modeles
    from services.ai.tarifs_officiels import PrixInconnu
    from services.journaux import motif
    modeles.rafraichir(tout_de_suite=True)
    try:
        if args.examiner:
            return _examiner(args, demander)
        if args.adopter or args.ecarter:
            print(_adopter(args.adopter) if args.adopter else _ecarter(args.ecarter))
            print("Servent maintenant, partout en une minute :")
            print("\n".join(_servent()))
            return 0
        return _constater()
    except SQLAlchemyError as exc:
        print(f"La base n'a pas répondu : {motif(exc)}", file=sys.stderr)
    except (veille_modeles.VeilleErreur, adoption.Refusee) as exc:
        print(str(exc), file=sys.stderr)
    except PrixInconnu as exc:
        print(f"Le prix ne se lit pas sur la page officielle ({exc}) : rien n'a été fait.", file=sys.stderr)
    except examen_modele.ExamenInterrompu as exc:
        print(f"L'examen s'est arrêté : {adoption.arret_en_clair(exc)}. Dépensé : {adoption.au_cent(exc.cout_usd)}.", file=sys.stderr)
    return 2


def _constater() -> int:
    from services.ai import veille_modeles
    constat = veille_modeles.constater()
    print(veille_modeles.en_texte(constat))
    decisions = veille_modeles.decisions_lues()
    if decisions:
        print("\nDécisions, la dernière d'abord")
        print("\n".join(f"- {d.decide_le:%d/%m/%Y} : {d.motif.splitlines()[0]}" for d in decisions))
    print("\nCette commande n'a rien changé.")
    return 1 if constat.alertes else 0


def _servent() -> list[str]:
    from services.ai import modeles
    lignes = []
    for role in modeles.roles_anthropic():
        epingle = modeles.forcee(role)
        lignes.append(f"- {role} : {modeles.modele_pour(role)}" + (f", épinglé par {epingle[1]}" if epingle else ""))
    return lignes


def _au_catalogue(modele: str):
    """La ligne du modèle chez Anthropic. Lève `VeilleErreur`."""
    from services.ai import veille_modeles
    version = veille_modeles.lire_modele(veille_modeles._client(), modele)
    if version is None:
        raise veille_modeles.VeilleErreur(f"{modele} est inconnu de l'API.")
    return version


def _adopter(modele: str) -> str:
    from services.ai import adoption, modeles
    return adoption.adopter(modele, None if modeles.du_fichier(modele) else _au_catalogue(modele))


def _ecarter(modele: str) -> str:
    from services.ai import adoption, modeles
    return adoption.ecarter(modele, None if modeles.fiche_de(modele) else _au_catalogue(modele).famille)


def _examiner(args: argparse.Namespace, demander) -> int:
    from services.ai import adoption, examen_modele, modeles
    from services.ai.tarifs_officiels import Tarifs
    version = _au_catalogue(args.examiner)
    famille = args.famille or version.famille
    if famille not in modeles.familles():
        raise adoption.Refusee(f"{version.id} (famille {version.famille}) : préciser --famille {' ou '.join(modeles.familles())}.")
    en_service, epreuves = modeles.versions(famille)[0], examen_modele.epreuves_de(famille)
    fiche = modeles.fiche_de(version.id) or adoption.fiche_du_jour(version, Tarifs())
    print(f"{version.id} va passer : {', '.join(e.nom for e in epreuves)}."
          + (f" {en_service}, en service, les repasse à côté." if version.id != en_service else ""))
    print("De vrais appels, payés sur ANTHROPIC_API_KEY : de l'ordre d'un dollar pour la famille Sonnet, de quelques cents pour Haiku.")
    if not args.oui and demander("Taper OUI pour lancer l'examen : ").strip() != "OUI":
        print("Rien n'a été lancé.")
        return 0
    if version.id == en_service:
        note = examen_modele.passer(en_service, None, epreuves)
        print("\n".join(examen_modele.lignes_de(note, epreuves)))
        print(f"Coût : {adoption.au_cent(note.cout_usd)} ; durée : {note.duree_s:.0f} s.")
        return 0
    examen = examen_modele.comparer(version.id, fiche, en_service, epreuves)
    print("\n".join(examen_modele.lignes_de(examen.nouvelle, epreuves, examen.en_service)))
    print({examen_modele.REUSSI: "Réussi : aussi bien au moins que la version en service.", examen_modele.ECHOUE: "Raté :",
           examen_modele.SANS_CONCLUSION: "Sans conclusion :"}[examen.issue])
    print("".join(f"- {raison}\n" for raison in examen.raisons)
          + f"Coût : {adoption.au_cent(examen.cout_usd)} ; durée : {examen.nouvelle.duree_s:.0f} s "
          f"({examen.en_service.duree_s:.0f} s pour {en_service}).")
    print(f"Rien n'a été changé. L'adopter : {adoption.COMMANDE} --adopter {version.id}.")
    return 0 if examen.issue == examen_modele.REUSSI else 1


if __name__ == "__main__":
    sys.exit(main())
