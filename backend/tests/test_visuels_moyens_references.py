"""Moyens humains et matériels, tableau des références (bloc 3, tranche 4) : seulement des
données saisies, rien d'inventé, le bloc disparaît sans donnée. Données inventées."""
import io
import re
import shutil
import xml.etree.ElementTree as ET
import zipfile
from types import SimpleNamespace

import pytest
from docx import Document

from services.visuels import largeur, moyens, organigramme as org, references
from services.visuels.couleurs import Theme

TH = Theme("#1E40AF")
NS = "{http://www.w3.org/2000/svg}"
needs_soffice = pytest.mark.skipif(not (shutil.which("soffice") or shutil.which("libreoffice")),
                                   reason="LibreOffice absent de l'environnement")


def _cfg(materiel="", vehicules="", postes=None, gerant="Julien Marchal"):
    return SimpleNamespace(gerant_nom=gerant, gerant_titre="Gérant", postes_cles=postes or [],
                           materiel=materiel, vehicules=vehicules)


# ── Lecture des champs libres ────────────────────────────────────────────────

def test_lignes_de_materiel_lues_sans_rien_ajouter():
    items = moyens.lignes_materiel(
        "2 camions benne 3,5 t; Échafaudage de pied (location)\n- Nacelle articulée 16 m, malaxeur électrique",
        "Fourgon atelier\n3 × Nettoyeur haute pression en propre\nfourgon atelier")
    par_nom = {i["nom"]: i for i in items}
    assert par_nom["Camions benne 3,5 t"]["quantite"] == "2"
    assert par_nom["Camions benne 3,5 t"]["statut"] == ""                  # pas de statut écrit : rien d'affiché
    assert par_nom["Échafaudage de pied"]["statut"] == "Location"
    assert par_nom["Nettoyeur haute pression en propre"]["quantite"] == "3"
    assert par_nom["Nettoyeur haute pression en propre"]["statut"] == "En propre"
    assert sum(1 for i in items if i["nom"].lower() == "fourgon atelier") == 1      # doublon retiré
    assert all(i["quantite"] == "" for i in items if i["nom"] in ("Fourgon atelier", "Malaxeur électrique"))


def test_une_quantite_en_lettres_se_lit_et_ne_double_pas_la_liste():
    """La liste dit « 2 camions 6x4 », la description « deux camions 6x4, un fourgon » : le mémoire les montrait deux fois."""
    items = moyens.lignes_materiel({"quantite": 2, "designation": "Camion 6x4"}, "Deux camions 6x4, un fourgon, Vingt-quatre étais.",
                                   "une dizaine de tréteaux\n2 à 3 nacelles\nun ou deux groupes électrogènes\nUnité de ponçage")
    assert [(i["quantite"], i["nom"]) for i in items] == [
        ("2", "Camion 6x4"), ("1", "Fourgon"), ("24", "Étais"), ("", "Une dizaine de tréteaux"), ("", "2 à 3 nacelles"),
        ("", "Un ou deux groupes électrogènes"), ("", "Unité de ponçage")]


def test_une_ligne_de_la_liste_se_dessine_entiere():
    """« Échafaudage de pied, 200 m² » est une ligne de la liste : la virgule n'y sépare rien, contrairement à un texte libre."""
    items = moyens.lignes_materiel({"quantite": 3, "designation": "Échafaudage de pied, console comprise", "unite": None, "famille": None},
                                   {"quantite": 1200, "designation": "Banches (location)", "unite": "m²"}, "3 échafaudages de pieds console comprise")
    assert items == [{"nom": "Échafaudage de pied, console comprise", "quantite": "3", "statut": ""},
                     {"nom": "Banches", "quantite": "1200 m²", "statut": "Location"}]


def _dessin(declares, precisions=None):
    return moyens.construire_materiels(moyens.lignes_materiel(*declares, precisions), TH)


def _ecrits(visuel) -> dict[str, tuple[float, float, float, float]]:
    """{texte: (gauche, droite, ligne, taille)} d'un dessin."""
    lus = {}
    for e in ET.fromstring(visuel.svg).iter(NS + "text"):
        dit, taille, x = "".join(e.itertext()), float(e.get("font-size")), float(e.get("x"))
        place = largeur(dit, taille, e.get("font-weight") == "bold")
        gauche = x - {"end": place, "middle": place / 2}.get(e.get("text-anchor"), 0)
        lus[dit] = (gauche, gauche + place, float(e.get("y")), taille)
    return lus


@pytest.mark.parametrize("quantite, unite, taille", [(4, None, 10.0), (1200, "m²", 10.0), (9999, "m² posés", 10.0), (9999, "ml par jour", 8.5), (9999, "ml / semaine", 7.5)])
def test_une_quantite_tient_a_cote_du_nom(quantite, unite, taille):
    lus = _ecrits(_dessin([{"quantite": quantite, "designation": "Banches", "unite": unite}]))
    ecrit = " ".join(str(x) for x in (quantite, unite) if x)
    assert lus[ecrit][3] == taille and lus[ecrit][0] >= -0.05
    assert lus["Banches"][0] >= lus[ecrit][1] + 9 and lus["Banches"][2] == lus[ecrit][2]


def test_une_quantite_trop_longue_se_coupe_avant_le_nom():
    lus = _ecrits(_dessin([{"quantite": 9999, "designation": "Banches", "unite": "ml posés par jour"}]))
    [coupee] = [q for q in lus if q.endswith("…")]
    assert coupee.startswith("9999 ml posés") and lus[coupee][0] >= -0.05 and lus["Banches"][0] >= lus[coupee][1] + 9


def test_le_materiel_se_lit_en_deux_colonnes_sans_pictogramme():
    """Seize cartes avec la même caisse à outils tenaient une demi-page : la quantité et le nom, l'un sous l'autre, en disent autant."""
    noms = ["Mini-pelle", "Étais", "Carotteuse", "Laser rotatif", "Fourgon"]
    dessin = _dessin([{"quantite": n, "designation": nom} for n, nom in zip((1, 60, 2, None, 3), noms)], "Nacelle (location)")
    lus = _ecrits(dessin)
    assert "<path" not in dessin.svg and "Moyens matériels" not in lus                                     # la légende le dit déjà
    gauche, droite = noms[:3], [*noms[3:], "Nacelle"]                                                    # la première colonne jusqu'en bas
    assert [lus[n][2] for n in gauche] == [lus[n][2] for n in droite] == sorted({lus[n][2] for n in noms})
    assert {lus[n][0] for n in gauche} < {lus[n][0] for n in noms} and len({lus[n][0] for n in droite}) == 1
    assert len({round(lus[q][1], 1) for q in ("1", "60", "2")}) == 1                                      # les quantités, alignées à droite
    assert lus["Location"][0] > lus["Nacelle"][1] and lus["Location"][1] <= 482
    assert float(ET.fromstring(dessin.svg).get("viewBox").split()[3]) < 70


def test_un_nom_long_ne_passe_ni_sur_le_statut_ni_sur_la_colonne_voisine():
    nom = "Échafaudage de pied multidirectionnel avec consoles, planchers, garde-corps et filets de protection"
    lus = _ecrits(_dessin([], f"{nom.replace(',', '')} (location)\nÉtais\nGrue"))
    [_, *suite] = morceaux = [n for n in lus if n not in ("Étais", "Grue", "Location")]
    assert suite and " ".join(morceaux) == nom.replace(",", "") and max(lus[n][1] for n in morceaux) < lus["Location"][0]
    assert lus["Étais"][2] > max(lus[n][2] for n in morceaux) and lus["Grue"][0] > lus["Location"][1]
    assert lus["Étais"][0] == 0, "aucune quantité écrite : les noms partent du bord"


def test_les_dessins_lisent_aussi_les_listes():
    from services.visuels.assemblage import construire_visuels
    cfg = _cfg(materiel="Base vie 2 modules")
    cfg.materiel_liste = [{"quantite": 1, "designation": "Échafaudage de pied"}, {"quantite": 1, "designation": "Malaxeur"}]
    cfg.vehicules_liste = [{"quantite": 2, "designation": "Camion benne"}]
    contenu = {"partie_b": {"demarrage": "Texte."}, "partie_c": {"materiels": "Texte."}}
    dessins = {v.nom: v.svg for v in construire_visuels({"materiel_ecarte": ["Malaxeur"]}, cfg, content_json=contenu, images=False)}
    assert set(dessins) == {"moyens matériels"}, "aucun plan d'installation : des cadres posés au hasard desservaient le mémoire"
    assert all(mot in dessins["moyens matériels"] for mot in ("Base vie", "Échafaudage de pied", "Camion benne")) and "Malaxeur" not in dessins["moyens matériels"]
    # corrigé à l'étape « Rédiger » : ce texte-là, et lui seul
    [seul] = construire_visuels({}, cfg, profile_overrides={"materiel": "2 × Grue", "vehicules": ""}, content_json=contenu, images=False)
    assert seul.nom == "moyens matériels" and "Grue" in seul.svg and "Échafaudage" not in seul.svg and "Camion" not in seul.svg


def test_un_materiel_dit_dans_la_liste_puis_dans_les_precisions_ne_compte_qu_une_fois():
    declares = [{"quantite": 1, "designation": "Carotteuse"}, {"quantite": 2, "designation": "Laser"}]
    assert [m["nom"] for m in moyens.lignes_materiel(*declares, "scie à sol et carotteuse\ncarotteuse et laser\nbétonnière et brouettes")] == [
        "Carotteuse", "Laser", "Scie à sol", "Bétonnière et brouettes"]


@pytest.mark.parametrize("texte, dessine", [
    ("Nos matériels sur ce chantier.", True),
    ("| Matériel | Quantité |\n|---|---|\n| Échafaudages de pied | 120 m² |\n| Bétonnières | 1 |", False),
    ("| Matériel | Usage |\n|---|---|\n| Échafaudage de pied et bétonnière | Élévations |", False),
    ("| Matériel | Quantité |\n|---|---|\n| Mini-pelle louée | 1 |", True),
    ("| Matériel | Quantité |\n|---|---|\n| Bétonnière | 1 |", True),                     # un sur trois : le dessin apprend encore
    ("Échafaudage de pied et bétonnière, puis le fourgon.", True),                      # une phrase n'est pas un tableau
])
def test_le_materiel_n_est_pas_dessine_a_cote_du_tableau_qui_le_donne(texte, dessine):
    from services.visuels.assemblage import construire_visuels
    cfg = _cfg(materiel="Échafaudage de pied\nBétonnière", vehicules="Fourgon")
    visuels = construire_visuels({}, cfg, content_json={"partie_c": {"materiels": texte}}, images=False)
    assert ("moyens matériels" in [v.nom for v in visuels]) == dessine


def test_aucun_materiel_aucun_visuel():
    assert moyens.lignes_materiel("", None, "  \n ;") == []
    assert _dessin([]) is None


# ── Humains ──────────────────────────────────────────────────────────────────

POSTES = [
    {"poste": "Conductrice de travaux", "nom": "Sophie Lemaire", "role": ""},
    {"poste": "Compagnon façadier", "nom": "Louis Perrin", "role": ""},
    {"poste": "Compagnon façadier", "nom": "Marc Haddad", "role": ""},
]


def test_humains_par_poste_sans_le_dirigeant_et_ouvriers_saisis():
    cartes = moyens.cartes_humaines(org.personnes_depuis(_cfg(postes=POSTES)), 4)
    assert [(c["role"], c["nombre"]) for c in cartes] == [
        ("Conductrice de travaux", 1), ("Compagnon façadier", 2), ("Ouvriers dédiés au chantier", 4)]
    assert all("Julien Marchal" not in c["noms"] for c in cartes)
    assert [c["role"] for c in moyens.cartes_humaines(org.personnes_depuis(_cfg(postes=POSTES)), None)][-1] == "Compagnon façadier"
    assert moyens.cartes_humaines(org.personnes_depuis(_cfg()), 0) == []
    assert moyens.construire_humains(org.personnes_depuis(_cfg()), None, TH) is None


@pytest.mark.parametrize("poste, dit", [
    ("Chef d'équipe", True), ("Cheffe d’équipe façadière", True), ("Chefs d'equipe", True), ("Chef de chantier", False), ("Compagnon", False)])
def test_un_chef_d_equipe_montre_a_part_est_dit_compris_dans_les_ouvriers(poste, dit):
    """« 1 chef d'équipe » à côté de « 4 ouvriers » se lisait cinq personnes ; le texte du mémoire en disait quatre."""
    *_, ouvriers = moyens.cartes_humaines(org.personnes_depuis(_cfg(postes=[{"poste": poste, "nom": "Dominique Petit", "role": ""}])), 4)
    assert (ouvriers["role"], ouvriers["nombre"]) == (f"Ouvriers dédiés au chantier{', chefs d' + chr(39) + 'équipe compris' if dit else ''}", 4)


def _verifier_texte_dans_cartes(svg):
    racine = ET.fromstring(svg)
    cartes = [(float(e.get("x")), float(e.get("y")), float(e.get("width")), float(e.get("height")))
              for e in racine.iter(NS + "rect") if e.get("stroke") not in (None, "none") and float(e.get("width")) > 60]
    assert cartes
    for tx in racine.iter(NS + "text"):
        x, y, taille = float(tx.get("x")), float(tx.get("y")), float(tx.get("font-size"))
        if tx.get("text-anchor", "start") != "start" or taille < 8:
            continue
        for cx, cy, cw, ch in cartes:
            if cx <= x <= cx + cw and cy <= y - 3 <= cy + ch:
                assert x + largeur("".join(tx.itertext()), taille, tx.get("font-weight") == "bold") <= cx + cw
                assert y <= cy + ch


def test_synoptiques_texte_dans_leurs_cartes_et_conformes():
    from services.visuels import svg_conforme
    longue = [{"poste": "Chef d'équipe façadier spécialisé en isolation thermique par l'extérieur", "nom": "Marie-Hélène Dubois-Castellane", "role": ""}]
    svg_h, alt_h = moyens.synoptique_humains(moyens.cartes_humaines(org.personnes_depuis(_cfg(postes=longue + POSTES)), 12), TH)
    items = moyens.lignes_materiel("Échafaudage de pied multidirectionnel de 1 400 m² (location)\nNacelle\nCamion benne\n"
                                   "Base vie\nMalaxeur\nAspirateur classe M\nNettoyeur haute pression\nOutil quelconque")
    svg_m, alt_m = moyens.synoptique_materiels(items, TH)
    _verifier_texte_dans_cartes(svg_h)
    for svg in (svg_h, svg_m):
        assert svg_conforme(svg) == []
        assert max(float(e.get("x", 0)) + float(e.get("width")) for e in ET.fromstring(svg).iter(NS + "rect")
                   if e.get("fill") != "#FFFFFF" or e.get("stroke") != "none") <= 482.5
    assert "Sophie Lemaire" in svg_h and "12" in svg_h and "Moyens humains" in alt_h
    assert "Échafaudage" in alt_m


@pytest.mark.parametrize("combien, dessines, reste", [(1, 1, None), (6, 6, None), (8, 8, None), (9, 7, "+2"), (120, 7, "+113")])
def test_les_silhouettes_disent_le_nombre(combien, dessines, reste):
    """« 5 silhouettes +1 » pour six ouvriers : la sixième tenait."""
    svg, _ = moyens.synoptique_humains(moyens.cartes_humaines([], combien), TH)
    textes = ["".join(e.itertext()) for e in ET.fromstring(svg).iter("{http://www.w3.org/2000/svg}text")]
    assert svg.count("<circle") == dessines and str(combien) in textes
    assert [t for t in textes if t.startswith("+")] == ([reste] if reste else [])


def test_visuels_placés_en_C2_et_C3_et_absents_sans_donnee():
    from services.visuels.assemblage import construire_visuels
    cfg = _cfg(materiel="Échafaudage de pied\nNacelle", postes=POSTES)
    vis = construire_visuels({"nb_ouvriers": 4}, cfg)
    assert {v.section for v in vis} == {("partie_c", "effectifs"), ("partie_c", "materiels")}
    assert construire_visuels({}, _cfg(gerant="")) == []        # aucune donnée : aucun bloc


def test_profil_local_du_memoire_prime_sur_le_profil():
    from services.visuels.assemblage import construire_visuels
    cfg = _cfg(materiel="Grue", vehicules="Fourgon")
    vis = construire_visuels({}, cfg, profile_overrides={"materiel": "Nacelle articulée", "vehicules": ""})
    svg = next(v.svg for v in vis if v.section == ("partie_c", "materiels"))
    assert "Nacelle articulée" in svg and "Grue" not in svg and "Fourgon" not in svg


# ── Tableau des références ───────────────────────────────────────────────────

def _ref(**kw):
    base = dict(intitule="", adresse=None, maitre_ouvrage=None, lot=None, montant_ht=None, annee=None)
    base.update(kw)
    return SimpleNamespace(**base)


REFS = [
    _ref(intitule="ITE de l'école Jules-Ferry", adresse="Vesle-le-Haut", maitre_ouvrage="Commune de Vesle-le-Haut",
         lot="Lot 3 — Isolation", montant_ht=410000.0, annee=2025),
    _ref(intitule="Façades de la médiathèque", adresse="Fismes-la-Vallée", maitre_ouvrage="Commune", annee=2023),
    _ref(intitule="Isolation du gymnase", adresse=None, maitre_ouvrage="Communauté de communes", annee=2024,
         montant_ht=320500.5),
]


def test_tableau_trie_formate_et_sans_colonne_vide():
    tab = references.tableau_references(REFS, "#1E40AF")
    assert tab["entetes"] == ["Opération", "Lieu", "Maître d'ouvrage", "Année", "Montant"]
    assert [l[0].split("\n")[0] for l in tab["lignes"]] == [
        "ITE de l'école Jules-Ferry", "Isolation du gymnase", "Façades de la médiathèque"]       # année décroissante
    assert tab["lignes"][0][0] == "ITE de l'école Jules-Ferry\nLot 3 — Isolation"
    assert tab["lignes"][0][4] == "410 000 € HT" and tab["lignes"][2][4] == ""      # jamais de montant inventé
    assert abs(sum(tab["largeurs_cm"]) - 17.0) < 0.05
    sans = references.tableau_references([_ref(intitule="Seul", annee=2022)], "#1E40AF")
    assert sans["entetes"] == ["Opération", "Année"]


def test_aucune_reference_aucun_tableau():
    assert references.construire([], "#1E40AF") is None
    assert references.construire([_ref(intitule="  ")], "#1E40AF") is None


def _document(out):
    return zipfile.ZipFile(io.BytesIO(out)).read("word/document.xml").decode("utf-8")


def test_tableau_natif_en_A10_avec_entete_repetee_et_sans_tableau_markdown():
    from services.docx_exporter import build_memoire_docx
    v = references.construire(REFS, "#1E40AF")
    ia = ("Nos références récentes.\n\n| Intitulé | Lieu | MO |\n|---|---|---|\n| Chantier inventé par l'IA | X | Y |\n\n"
          "Fin du texte.")
    out = build_memoire_docx({"partie_a": {"references": ia, "fournisseurs": "Fournisseurs."}}, "P", "E", visuels=[v])
    xml = _document(out)
    assert "Chantier inventé par l'IA" not in xml and "Nos références récentes." in xml and "Fin du texte." in xml
    doc = Document(io.BytesIO(out))
    assert len(doc.tables) == 1
    tbl = doc.tables[0]
    assert [c.text for c in tbl.rows[0].cells] == ["Opération", "Lieu", "Maître d'ouvrage", "Année", "Montant"]
    assert len(tbl.rows) == 4 and "Jules-Ferry" in tbl.rows[1].cells[0].text
    assert "w:tblHeader" in xml and "w:cantSplit" in xml
    texte = re.sub(r"<[^>]+>", "|", xml)
    assert texte.rindex("10. Références chantiers") < texte.index("Jules-Ferry") < texte.rindex("11. Fournisseurs")


@needs_soffice
def test_moyens_et_references_dans_le_pdf():
    from services.docx_exporter import build_memoire_docx
    from services.pdf_export import docx_to_pdf
    from services.pdf_lecture import lire_pages
    from services.visuels.assemblage import construire_visuels
    cfg = _cfg(materiel="2 camions benne\nÉchafaudage de pied (location)", postes=POSTES)
    vis = construire_visuels({"nb_ouvriers": 4}, cfg, references=REFS)
    contenu = {"partie_a": {"references": "Texte."}, "partie_c": {"effectifs": "Équipe.", "materiels": "Matériels."}}
    texte = " ".join(lire_pages(docx_to_pdf(build_memoire_docx(contenu, "P", "E", visuels=vis))))
    for attendu in ("Moyens humains", "Sophie Lemaire", "Moyens matériels", "Échafaudage de pied", "Opération", "gymnase", "320"):
        assert attendu in texte


# ── Export complet : références choisies au pre-flight, isolation entre organisations ─────

def test_export_prend_les_references_choisies_de_son_organisation(db_session, test_org):
    from models.memoire import MemoireTechnique
    from models.organization import Organization
    from models.project import Project
    from models.reference import Reference
    from routers.memoire import build_project_memoire_docx

    autre = Organization(id="autre-org", name="Autre")
    db_session.add(autre)
    db_session.add(Project(id="proj-ref", organization_id=test_org.id, name="AO"))
    db_session.add_all([
        Reference(id="r1", organization_id=test_org.id, intitule="Chantier choisi", annee=2024),
        Reference(id="r2", organization_id=test_org.id, intitule="Chantier non choisi", annee=2023),
        Reference(id="r3", organization_id="autre-org", intitule="Chantier d'une autre entreprise", annee=2024),
    ])
    db_session.commit()
    p = db_session.get(Project, "proj-ref")
    m = MemoireTechnique(project_id="proj-ref", content_json={"partie_a": {"references": "Texte."}},
                         variables={"reference_ids": ["r1", "r3"]})   # r3 : id étranger, ignoré par le scope org
    xml = _document(build_project_memoire_docx(p, m, test_org, db_session))
    assert "Chantier choisi" in xml
    assert "Chantier non choisi" not in xml and "autre entreprise" not in xml

    m.variables = {}              # pas de sélection : toutes les références de l'organisation
    xml = _document(build_project_memoire_docx(p, m, test_org, db_session))
    assert "Chantier choisi" in xml and "Chantier non choisi" in xml and "autre entreprise" not in xml


def test_la_selection_de_references_est_conservee_avec_le_memoire():
    from routers.memoire import _variables_stockees
    v = {"nb_ouvriers": 4}
    assert _variables_stockees(v, {"reference_ids": ["r1"], "references_du_plan": ["r1", "r2"], "materiel_ecarte": ["Nacelle"], "personnes_ecartees": ["m1"]}) == {
        "nb_ouvriers": 4, "reference_ids": ["r1"], "references_du_plan": ["r1", "r2"], "materiel_ecarte": ["Nacelle"], "personnes_ecartees": ["m1"]}
    assert v == {"nb_ouvriers": 4}                     # l'original (envoyé au générateur) reste intact
    assert _variables_stockees(v, {"reference_ids": [], "references_du_plan": None, "materiel_ecarte": (), "personnes_ecartees": ()}) == {"nb_ouvriers": 4, "reference_ids": []}
    assert _variables_stockees(v, {"reference_ids": None, "references_du_plan": ["r1"], "materiel_ecarte": [], "personnes_ecartees": []}) == {"nb_ouvriers": 4}


def test_le_tableau_des_references_ne_parle_pas_a_l_entreprise():
    """Sa légende disait à l'acheteur « d'après vos références saisies », et tombait seule en haut de la page suivante."""
    from docx import Document
    from services.visuels.word import ajouter_tableau
    visuel = references.construire(REFS, "#1E40AF")
    assert visuel.legende == "" and " vos " not in visuel.texte_alt
    doc = Document()
    ajouter_tableau(doc, visuel.tableau, visuel.legende)
    assert [p.text for p in doc.paragraphs] == [""]             # la ligne vide de tous nos tableaux, pas une légende sans mots
