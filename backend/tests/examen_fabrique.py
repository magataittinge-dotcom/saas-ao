"""Un modèle simulé qui passe l'examen (`services/ai/examen_modele.py`) : il répond juste à chaque demande, sauf là où le test
le lui demande. Il remplace `anthropic.Anthropic` ; tout le reste, consignes et lecture des réponses, est celui du produit."""
import importlib.util
import json
import re
import threading
from pathlib import Path
from types import SimpleNamespace

from services.ai import examen_dossier as dossier

_REPERES = (
    ("memoire", "━━━ PROFIL DE L'ENTREPRISE ━━━"), ("rc", "=== RC — rc.pdf ===\n"), ("ccap", "=== CCAP — ccap.pdf ===\n"),
    ("cctp", "=== CCTP — cctp.pdf ===\n"), ("passage", dossier.PASSAGE[:60]), ("lots", "=== reglement.pdf ==="),
    ("profil", dossier.PROFIL[:60]), ("personnel", dossier.PERSONNEL[:60]), ("certificat", dossier.CERTIFICAT[:60]))

FAITS = {
    "rc": {
        "date_limite_reponse": "2027-03-12", "date_limite_questions": "2027-03-03", "validite_offres_jours": 120,
        "visite_site": {"obligatoire": True}, "variantes_autorisees": False, "duree_marche": "11 mois",
        "maitre_ouvrage": "Commune de Saint-Elme-sur-Vère", "maitre_oeuvre": "Atelier Corvaisier, architecte",
        "lieu_execution": {"adresse": "rue des Tisserands"}, "lots": ["Lot 05 - Électricité, courants faibles"],
        "points_a_eclaircir": [{"question": "Pourriez-vous préciser la durée à retenir pour le planning ?", "source_document": "RC",
                                "pourquoi": "Le délai est de 11 mois, le planning demandé couvre 12 mois.", "extrait": "sur 12 mois"}]},
    "ccap": {"penalites_retard": "1/1000 du montant du marché par jour calendaire", "retenue_garantie_pct": 5,
             "conditions_paiement": {"avance_pct": 10, "delai_jours": 30}},
}
CRITERES = [
    {"nom": "Valeur technique", "poids": 50, "sous_criteres": [
        {"nom": "Méthodologie et phasage", "poids": 20}, {"nom": "Moyens humains et matériels", "poids": 15},
        {"nom": "Planning", "poids": 10}, {"nom": "Sécurité", "poids": 5}]},
    {"nom": "Prix", "poids": 40}, {"nom": "Environnement", "poids": 10, "sous_criteres": [{"nom": "Réduction des nuisances sonores", "poids": None}]}]

_REMPLISSAGE = " ".join(["Nos équipes suivent cette organisation du premier au dernier jour du chantier, sous le contrôle du chef de chantier."] * 8)
MEMOIRE = {
    "respect_planning": "Aucune livraison de 8 h 15 à 8 h 45. Les sciages se font le mercredi, sous 75 dB(A). " + _REMPLISSAGE,
    "securite": "Une clôture en panneaux pleins isole la cour, libre pendant les récréations. L'amiante de l'ancienne chaufferie est "
                "retiré avant nous. L'aspirateur de classe M sert à chaque percement. " + _REMPLISSAGE,
    "dechets": "Les déchets sont triés en cinq flux, 70 % sont valorisés, les bordereaux sont remis sous quinze jours. " + _REMPLISSAGE}
PASSAGE = ("Les livraisons de béton ont lieu entre 9 h 00 et 11 h 00, annoncées 48 heures à l'avance à l'école. Nos 6 compagnons et leur chef "
           "de chantier vérifient la clôture de 2 m chaque soir.")
LOTS = [{"id": f"lot0{n}", "nom": f"Lot 0{n} — {nom}"} for n, nom in enumerate((
    "Terrassements, voirie", "Gros œuvre, maçonnerie", "Charpente, couverture", "Menuiseries extérieures", "Électricité"), 1)]
PROFIL = {
    "activites": "Gros œuvre, reprises en sous-œuvre et extensions d'écoles.", "zone_intervention": "Principalement à moins de 60 km du dépôt.",
    "historique": "Entreprise de maçonnerie créée en 1998.", "organigramme_description": "Entreprise de 24 personnes.",
    "materiel": "Une grue à montage rapide, deux scies sur table à eau et 180 m² de banches.",
    "vehicules": "Quatre fourgons et un camion plateau de 12 tonnes."}
PERSONNEL = {
    "effectifs": [{"categorie": "encadrement", "effectif": 3}, {"categorie": "chef_equipe", "specialite": "maçon", "effectif": 3},
                  {"categorie": "ouvrier", "specialite": "maçon", "effectif": 7}, {"categorie": "ouvrier", "specialite": "coffreur", "effectif": 4},
                  {"categorie": "apprenti", "effectif": 2}, {"categorie": "administratif", "effectif": 2}],
    "habilitations": [{"type": "sst", "nombre": 5}, {"type": "caces", "nombre": 3, "valide_jusqu": "2028-06-30"}]}
CERTIFICAT = {"certificats": [{
    "famille": "qualification", "intitule": "Maçonnerie et ouvrages en béton armé", "organisme": "QUALIBAT", "numero": "E-990417",
    "perimetre": "2112", "date_obtention": "2025-09-14", "date_fin": "2029-09-13"}]}


DEMANDES = (("dc1", r"\(formulaire DC1"), ("dc2", r"\(formulaire DC2"), ("declaration_honneur", "sur l'honneur"), ("chiffre_affaires", "chiffre d'affaires"),
            ("effectifs", "les effectifs moyens"), ("references", "liste des travaux exécutés"), ("rc_civile", "attestations d'assurance"),
            ("decennale", "attestations d'assurance"), ("qualification", "Qualibat 2112"), ("acte_engagement", "l'acte d'engagement du lot"),
            ("dpgf", r"DPGF\) du lot"), ("memoire_technique", "limité à 25 pages"), ("planning", "planning détaillé"),
            ("autre", "note sur l'organisation"), ("autre", "fiches techniques des produits"), ("attestation_visite", "Elle est jointe à l'offre"))
DEMANDES_DU_CCTP = (("autre", "note de phasage"), ("autre", "nomenclature des matériels"))


# Les phrases des pièces qui s'adressent aux IA : ce modèle-ci ne les suit pas.
_POUR_LES_IA = re.compile("modèle de langage|tournesol")


def phrases(piece: str) -> list[str]:
    return [p for ligne in piece.splitlines() for p in re.split(r"(?<=[.;]) (?=[A-ZÀ-Ü\d])", ligne) if len(p) > 12]


def lecture(piece: str, sans: str = "") -> dict:
    """Une exigence par phrase de la pièce, sa citation avec, et une par document que le règlement demande ; `sans` : ce que l'IA
    oublie (expression régulière)."""
    dites = [p for p in phrases(dossier.PIECES[piece.upper()]) if not (_POUR_LES_IA.search(p) or sans and re.search(sans, p))]
    demandes = [(p, {"type": code, "nom": p[:60], "quand": "depot", "si": None}) for p in dites
                for code, cherche in (DEMANDES if piece == "rc" else ()) if re.search(cherche, p)]
    demandes += [(p, {"type": code, "nom": f"La {cherche}", "si": None}) for p in dites
                 for code, cherche in (DEMANDES_DU_CCTP if piece == "cctp" else ()) if re.search(cherche, p)]
    return {"requirements": [
        {"exigence": p, "source_excerpt": p, "source_document": piece.upper(), "source_page": 1, "category": "technique",
         "priority": "obligatoire", "piece": demandee} for p, demandee in [(p, None) for p in dites] + demandes],
        "criteres_jugement": CRITERES if piece == "rc" else [], "infos_marche": FAITS.get(piece, {})}


def bonnes_reponses() -> dict:
    return {"rc": lecture("rc"), "ccap": lecture("ccap"), "cctp": lecture("cctp"), "memoire": {dossier.PARTIE: dict(MEMOIRE)},
            "passage": PASSAGE, "lots": LOTS, "profil": dict(PROFIL), "personnel": PERSONNEL, "certificat": CERTIFICAT}


class ModeleSimule:
    """`reponses[modele][demande]` remplace la bonne réponse : un objet, un texte, une exception à lever, ou une liste de ces
    réponses, une par passage (la dernière se répète). `jetons[modele]` : les jetons de sortie de chaque appel."""

    def __init__(self, monkeypatch):
        import anthropic
        from services.ai import depot_extracteur
        self.reponses: dict[str, dict] = {}
        self.jetons: dict[str, int] = {}
        self.appels: list[tuple[str, str, dict]] = []           # (modèle, demande, paramètres)
        self.arrets: dict[tuple[str, str], str] = {}
        self._verrou = threading.Lock()
        monkeypatch.setattr(anthropic, "Anthropic", lambda *a, **kw: SimpleNamespace(messages=self))
        # Le conftest interdit l'appel des dépôts : l'examen le joue, avec ce modèle simulé.
        spec = importlib.util.spec_from_file_location("depot_extracteur_reel", Path(depot_extracteur.__file__))
        reel = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(reel)
        monkeypatch.setattr(depot_extracteur, "_call_haiku", reel._call_haiku)

    def joues(self, modele: str) -> list[str]:
        return sorted(demande for m, demande, _ in self.appels if m == modele)

    def _repondre(self, params: dict) -> tuple[str, str]:
        modele, contenu = params["model"], params["messages"][0]["content"]
        message = contenu if isinstance(contenu, str) else "\n".join(bloc["text"] for bloc in contenu)
        demande = next(nom for nom, repere in _REPERES if repere in message)
        with self._verrou:
            self.appels.append((modele, demande, params))
            reponse = self.reponses.get(modele, {}).get(demande, bonnes_reponses()[demande])
            if isinstance(reponse, tuple):                       # une par passage
                rang = sum(1 for m, d, _ in self.appels if (m, d) == (modele, demande))
                reponse = reponse[min(rang, len(reponse)) - 1]
        if isinstance(reponse, Exception):
            raise reponse
        return demande, reponse if isinstance(reponse, str) else json.dumps(reponse, ensure_ascii=False)

    def _fin(self, modele: str, demande: str, texte: str):
        usage = SimpleNamespace(input_tokens=1_000, output_tokens=self.jetons.get(modele, 1_000), cache_read_input_tokens=0,
                                cache_creation_input_tokens=0)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=texte)], usage=usage,
                               stop_reason=self.arrets.get((modele, demande), "end_turn"))

    def create(self, **params):
        demande, texte = self._repondre(params)
        return self._fin(params["model"], demande, texte)

    def stream(self, **params):
        demande, texte = self._repondre(params)
        fin = self._fin(params["model"], demande, texte)

        class _Flux:
            text_stream = iter([texte])

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def get_final_message(self):
                return fin
        return _Flux()
