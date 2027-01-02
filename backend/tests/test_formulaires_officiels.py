"""Le DC1 et le DC2 du ministère (`assets/formulaires/`), proposés quand l'acheteur demande l'un d'eux sans le joindre ; et ce que
tout DC1 ou DC2 peut recevoir du marché et des trois derniers exercices. Entreprise, acheteur et montants inventés."""
import io
import zipfile
from copy import deepcopy

import pytest
from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn

from models.memoire_config import MemoireConfig
from models.organization import Organization
from models.project import Project
from services import formulaire_prerempli as fp, formulaires_preremplis
from services.formulaires_preremplis import OFFICIELS

EXERCICES = [("2025", "2 240 000 €"), ("2022", "1 100 000 €"), ("2024", "2 120 000 €"), ("2023", "1 950 000 €")]
SOCIETE = fp.identite_de(nom="SARL Menuiserie Dupont", siret="12345678200012", adresse="12 rue des Tilleuls, 56100 Lorient", forme="SARL",
                         courriel="contact@dupont.example", telephone="02 97 00 00 00", dirigeant="Camille Martin", chiffre_affaires=EXERCICES)
MARCHE = {"acheteur": "Commune de Belleville", "objet": "Réfection de la halle", "lot": "3"}
CONSIGNE = "(Reprendre le contenu de la mention figurant dans l’avis d’appel à la concurrence.)"


def _word(*blocs) -> bytes:
    doc = Document()
    for bloc in blocs:
        if isinstance(bloc, str):
            doc.add_paragraph(bloc)
            continue
        tableau = doc.add_table(len(bloc), len(bloc[0]))
        for i, rangee in enumerate(bloc):
            for j, texte in enumerate(rangee):
                tableau.cell(i, j).text = texte
    sortie = io.BytesIO()
    doc.save(sortie)
    return sortie.getvalue()


def _lire(octets: bytes) -> list[str]:
    return [t for p in Document(io.BytesIO(octets)).element.body.iter(fp._P) if (t := fp._vue(p)[0]).strip()]


# ── Les deux modèles du ministère ─────────────────────────────────────────────

@pytest.mark.parametrize("type_, mise_a_jour, remplis", [
    ("dc1_template", "01/04/2019", ["acheteur", "objet de la consultation", "numéro du lot", "raison sociale", "adresse", "téléphone", "courriel", "SIRET"]),
    ("dc2_template", "21/11/2023", ["acheteur", "objet de la consultation", "raison sociale", "forme juridique", "adresse", "téléphone", "courriel",
                                    "SIRET", "chiffre d’affaires"])])
def test_le_modele_du_ministere_se_preremplit(type_, mise_a_jour, remplis):
    vierge = OFFICIELS[type_].read_bytes()
    r = fp.preremplir(vierge, SOCIETE, marche=MARCHE)
    assert (r.remplis, r.a_renseigner) == (remplis, [])
    avant, apres = _lire(vierge), _lire(r.octets)
    assert any(f"Date de la dernière mise à jour\u00a0: {mise_a_jour}" in ligne for ligne in avant)
    i = apres.index("Commune de Belleville")
    assert apres[i - 1].startswith("(Reprendre le contenu") and apres[i + 1].startswith("B - Objet")
    assert apres[apres.index("Réfection de la halle") + 1].startswith("C - ")
    ajoutees = [ligne for ligne in apres if ligne not in avant]
    assert sum("SARL Menuiserie Dupont" in ligne for ligne in ajoutees) == 1
    assert len(ajoutees) <= len(remplis) + 2                                 # rien d'autre n'a bougé
    paragraphes = [sum(1 for _ in Document(io.BytesIO(o)).element.body.iter(fp._P)) for o in (vierge, r.octets)]
    assert paragraphes[0] <= paragraphes[1] <= paragraphes[0] + 1            # l'acheteur et l'objet prennent la place d'un blanc


@pytest.mark.parametrize("chemin", OFFICIELS.values(), ids=lambda c: c.stem)
def test_le_modele_ne_nomme_personne(chemin):
    with zipfile.ZipFile(chemin) as archive:
        noms = archive.namelist()
        proprietes = archive.read("docProps/core.xml").decode()
    assert "Direction des affaires juridiques" in proprietes and "<cp:lastModifiedBy></cp:lastModifiedBy>" in proprietes
    assert not [n for n in noms if "comments" in n or "vba" in n.lower() or "embeddings" in n]


# ── Le marché et les exercices, dans tout DC1 ou DC2 ──────────────────────────

def test_ce_que_l_acheteur_a_ecrit_reste_seul():
    octets = _word("A - Identification de l’acheteur", CONSIGNE, "Mairie de Belleville", "B - Objet de la consultation", CONSIGNE, "C - Objet de la candidature")
    r = fp.preremplir(octets, {}, marche=MARCHE)
    assert r.remplis == ["objet de la consultation"]
    assert _lire(r.octets) == ["A - Identification de l’acheteur", CONSIGNE, "Mairie de Belleville", "B - Objet de la consultation", CONSIGNE,
                               "Réfection de la halle", "C - Objet de la candidature"]
    assert fp.preremplir(octets, {}).octets is octets                        # rien de lu dans le dossier : rien d'écrit


@pytest.mark.parametrize("consigne, nom, ecrit", [
    ("(préciser l’objet du marché et du lot concerné en cas d’allotissement)", "Menuiseries", "Réfection de la halle\nLot 3 – Menuiseries"),
    ("(préciser l’objet du marché et du lot concerné en cas d’allotissement)", "", "Réfection de la halle\nLot 3"),
    (CONSIGNE, "Menuiseries", "Réfection de la halle")])
def test_l_objet_du_marche_du_dc4(consigne, nom, ecrit):
    r = fp.preremplir(_word("B - Objet du marché public", consigne, "", "C - Objet de la déclaration du sous-traitant"), {}, marche={**MARCHE, "nom_du_lot": nom})
    assert _lire(r.octets) == ["B - Objet du marché public", consigne, ecrit, "C - Objet de la déclaration du sous-traitant"]


def test_le_lot_ne_s_ecrit_que_dans_l_objet_de_la_candidature():
    acceptee = "La présente offre présentée pour le lot n° …… est acceptée"      # l'acheteur y dit quel lot il attribue
    r = fp.preremplir(_word(acceptee, "☐ pour le lot n°……. ou les lots n°………… de la procédure", acceptee), {}, marche=MARCHE)
    assert _lire(r.octets) == [acceptee, "☒ pour le lot n°3 ou les lots n°………… de la procédure", acceptee]


@pytest.mark.parametrize("ligne, attendue", [
    ("☐ au(x) lot(s) n° : ", "☒ au(x) lot(s) n° : 3"),
    ("Le présent acte d'engagement (1), concerne le lot n°…………… dans sa solution de base.", "Le présent acte d'engagement (1), concerne le lot n°3 dans sa solution de base."),
    ("au lot n°……. ou aux lots n°…………… du marché public", "au lot n°3 ou aux lots n°…………… du marché public"),
    ("Le présent marché attribué au lot n° ……… prend effet à sa notification.", None),       # l'acheteur l'écrira
    ("Les pièces se rapportent au lot n° 12 seul.", None)])
def test_le_lot_de_l_acte_d_engagement(ligne, attendue):
    r = fp.preremplir(_word("ACTE D'ENGAGEMENT", ligne, "Raison sociale : ………………"), SOCIETE, marche=MARCHE)
    assert (ligne if attendue is None else attendue).strip() in _lire(r.octets)
    assert ("numéro du lot" in r.remplis) is (attendue is not None)


NOMME = {**MARCHE, "nom_du_lot": "Voirie et réseaux"}
INDIQUER = "(Indiquer l’intitulé du ou des lots tel qu’il figure dans l’avis d'appel à la concurrence.)"


def test_l_intitule_du_lot_s_ecrit_partout_ou_sa_place_l_attend():
    octets = _word("☐ au lot n°……. ou aux lots n°…………… du marché public ;", INDIQUER, "", "CCTP : Cahier des clauses applicable au lot n° …………. – …………………………",
                   "Attribué au lot n° ……… – ………… par l'acheteur")
    r = fp.preremplir(octets, {}, marche=NOMME)
    assert _lire(r.octets) == ["☒ au lot n°3 ou aux lots n°…………… du marché public ;", INDIQUER, "Lot 3 – Voirie et réseaux",
                               "CCTP : Cahier des clauses applicable au lot n° 3 – Voirie et réseaux", "Attribué au lot n° ……… – ………… par l'acheteur"]
    assert r.remplis == ["numéro du lot", "intitulé du lot"]
    sans_nom = _lire(fp.preremplir(octets, {}, marche=MARCHE).octets)
    assert sans_nom[2] == "CCTP : Cahier des clauses applicable au lot n° …………. – …………………………"           # écrit une fois : la seconde place attend aussi son intitulé
    deja = [INDIQUER, "Lot 3 : Voirie"]                                                                   # l'acheteur l'a écrit
    assert _lire(fp.preremplir(_word("au lot n°…… du marché", *deja), {}, marche=NOMME).octets)[1:] == deja


@pytest.mark.parametrize("ligne, attendue", [
    ("Lot concerné : ……………………………………", "Lot concerné : 3 – Voirie et réseaux"), ("LOT : ", "LOT : 3 – Voirie et réseaux"),
    ("Intitulé et n° du lot : ……………………", "Intitulé et n° du lot : 3 – Voirie et réseaux"), ("N° et objet du lot : ……………………", "N° et objet du lot : 3 – Voirie et réseaux"),
    ("Objet du lot : …………", "Objet du lot : Voirie et réseaux"), ("Intitulé du lot : …………", "Intitulé du lot : Voirie et réseaux"),
    ("Désignation des ouvrages du lot : …………", None), ("Nombre de pages du lot : …………", None), ("Lot : ………… Montant : …………", None), ("Lot : tous corps d'état", None), ("Le lot : ", None)])
def test_la_ligne_du_lot_d_une_attestation(ligne, attendue):
    r = fp.preremplir(_word("ATTESTATION DE VISITE", ligne, "", "Je soussigné,"), SOCIETE, attestation=True, marche=NOMME)
    assert _lire(r.octets)[1].strip() == (attendue or ligne).strip()
    assert ("intitulé du lot" in r.remplis) is (attendue is not None)


def test_le_numero_seul_quand_la_ligne_ne_demande_que_lui():
    r = fp.preremplir(_word("ACTE D'ENGAGEMENT", "Numéro du lot : …………"), {}, marche=NOMME)
    assert (_lire(r.octets)[1], r.remplis) == ("Numéro du lot : 3", ["numéro du lot"])
    assert _lire(fp.preremplir(_word("AE", "Intitulé du lot : …………"), {}, marche=MARCHE).octets)[1] == "Intitulé du lot : …………"      # intitulé inconnu


def test_la_page_de_garde_prend_son_numero_et_l_engagement_le_sien():
    octets = _word("ACTE D'ENGAGEMENT", (("Aménagement du bourg\nLot n° .......................",),), "concerne le lot n°……", "Lot n° ..........")
    r = fp.preremplir(octets, {}, marche=NOMME)
    assert _lire(r.octets)[1:] == ["Aménagement du bourg\nLot n° .......................", "concerne le lot n°3", "Lot n° .........."]     # une cellule d'un seul tenant : rien
    r = fp.preremplir(_word("ACTE D'ENGAGEMENT", (("Lot n° .......................",),), "concerne le lot n°……", "Lot n° .........."), {}, marche=NOMME)
    assert (_lire(r.octets)[1:], r.remplis) == (["Lot n° 3", "concerne le lot n°3", "Lot n° .........."], ["numéro du lot"])
    assert _lire(fp.preremplir(_word("AE", "Lot n° .......... Montant : ........"), {}, marche=NOMME).octets)[1] == "Lot n° .......... Montant : ........"


def test_un_titre_lot_suivi_de_sa_liste_ou_dans_un_tableau_reste_a_l_acheteur():
    octets = _word("LOT :", "Voirie et espaces verts", (("Lot :", "Montant"), ("", "")))
    assert _lire(fp.preremplir(octets, {}, marche=NOMME).octets) == ["LOT :", "Voirie et espaces verts", "Lot :", "Montant"]
    assert _lire(fp.preremplir(_word("Offre", (("Lot : ………", "Montant : ………"),)), {}, marche=NOMME).octets) == ["Offre", "Lot : ………", "Montant : ………"]


@pytest.mark.parametrize("cases, attendu", [
    (3, ["1 950 000 € (2023)", "2 120 000 € (2024)", "2 240 000 € (2025)"]), (4, ["1 950 000 € (2023)", "2 120 000 € (2024)", "2 240 000 € (2025)"])])
def test_les_trois_derniers_exercices_du_plus_ancien_au_plus_recent(cases, attendu):
    r = fp.preremplir(_word([["", *["Exercice du …… au ……"] * cases], ["Chiffre d’affaires global", *[""] * cases], ["Part du marché", *["%"] * cases]]), SOCIETE)
    assert r.remplis == ["chiffre d’affaires"]
    lignes = _lire(r.octets)
    i = lignes.index("Chiffre d’affaires global")
    assert lignes[i + 1:i + 4] == attendu and lignes[i + 4] == "Part du marché"


def test_une_case_qui_ne_dit_que_l_unite_attend_le_montant():
    """Un formulaire de candidature à lui : « ……… € » dans chaque case, et rien ne s'y écrivait."""
    cases = ["\u2002\u2002\u2002\u2002\u2002   \t€", "……… € HT", "euros"]
    r = fp.preremplir(_word([["Chiffre d’affaires global", *cases], ["% dédié au marché", "%", "%", "%"]]), SOCIETE)
    assert _lire(r.octets)[1:4] == ["1 950 000 € (2023)", "2 120 000 € (2024)", "2 240 000 € (2025)"]
    assert fp.preremplir(_word([["Chiffre d’affaires global", "900 000 €", "€", "€"]]), SOCIETE).remplis == []


def test_un_chiffre_d_affaires_deja_ecrit_ou_inconnu():
    tableau = [["Chiffre d’affaires global", "", ""]]
    assert fp.preremplir(_word([["Chiffre d’affaires global", "900 000 €", ""]]), SOCIETE).remplis == []
    r = fp.preremplir(_word(tableau), {**SOCIETE, "ca": ""})
    assert (r.remplis, r.a_renseigner) == ([], ["chiffre d’affaires"])


@pytest.mark.parametrize("libelle, lu", [("Effectifs moyens", True), ("Effectif moyen annuel", True), ("Effectifs moyens de l’entreprise", True),
                                         ("Effectifs", False), ("Effectifs moyens affectés au chantier", False)])
def test_les_effectifs_moyens_se_disent_par_exercice_comme_le_chiffre_d_affaires(libelle, lu):
    tableau = [["Chiffre d’affaires global", "€", "€", "€"], [libelle, "", "", ""]]
    r = fp.preremplir(_word(tableau), {**SOCIETE, "effectifs": "11 (2024)\n12 (2025)"})
    assert r.remplis == ["chiffre d’affaires", *["effectifs"] * lu]
    assert _lire(r.octets)[4:] == ([libelle, "11 (2024)", "12 (2025)"] if lu else [libelle])
    assert fp.preremplir(_word(tableau), SOCIETE).a_renseigner == ["effectif moyen"] * lu


@pytest.mark.parametrize("cases, vides", [
    ((["", "", ""], ["", "", ""]), ["chiffre d’affaires", "effectifs"]), ((["1,2 M€", "", ""], ["", "", ""]), ["effectifs"]),
    ((["€", "€", "€"], ["12", "", ""]), ["chiffre d’affaires"]), ((["société créée en 2026", "", ""], ["3", "", ""]), [])])
def test_une_ligne_annuelle_laissee_vide_se_dit_au_depot(cases, vides):
    def formulaire(ca, effectifs):
        return _word([["Chiffre d’affaires global", *ca], ["Effectifs moyens", *effectifs]])
    assert fp.encore_vides(formulaire(*cases), formulaire(["€"] * 3, [""] * 3)) == vides


# ── La route ──────────────────────────────────────────────────────────────────

@pytest.fixture
def ao(db_session, test_org):
    db_session.add(MemoireConfig(organization_id=test_org.id, chiffre_affaires=[{"annee": "2025", "montant": "2,24 M€"}, {"annee": "2024", "montant": "à venir"}]))
    db_session.add(Project(id="ao-dc", organization_id=test_org.id, name="DCE", maitre_ouvrage="Commune de Belleville",
                           infos_marche={"objet": "Réfection de la halle"}, selected_lot="lot4", selected_lot_name="Lot 04 — Menuiserie"))
    db_session.commit()
    return "/api/projects/ao-dc/formulaires"


def test_le_dc1_et_le_dc2_du_ministere_se_telechargent_pour_cet_appel_d_offres(client, ao):
    assert client.get(f"{ao}/dc1_template/apercu").json()["remplis"][:4] == ["acheteur", "objet de la consultation", "numéro du lot", "raison sociale"]
    r = client.get(f"{ao}/dc1_template")
    assert r.status_code == 200 and r.headers["content-disposition"].endswith("DC1.docx")
    lignes = _lire(r.content)
    assert "Commune de Belleville" in lignes and any("pour le lot n°04 ou les lots" in ligne for ligne in lignes)
    assert "2\u00a0240\u00a0000\u00a0€ (2025)" in _lire(client.get(f"{ao}/dc2_template").content)      # « à venir » n'est pas un montant


def test_le_lot_ouvert_donne_son_numero_et_son_intitule():
    def lot(nom):
        marche = formulaires_preremplis.marche_de(Project(selected_lot_name=nom))
        return marche["lot"], marche["nom_du_lot"]
    assert lot("Lot 04 — Menuiserie - Serrurerie") == ("04", "Menuiserie - Serrurerie")
    assert lot("Lot n° 2a : Fluides") == ("2a", "Fluides")
    assert lot("Lot 7") == ("7", "") and lot(None) == lot("Lot unique") == ("", "")


def test_les_autres_modeles_du_ministere_ne_sont_pas_proposes(client, ao, db_session):
    assert client.get(f"{ao}/dc4_template").status_code == client.get(f"{ao}/dc4_template/apercu").status_code == 404
    db_session.add(Organization(id="org-voisine", name="Voisine"))
    db_session.add(Project(id="ao-voisin", organization_id="org-voisine", name="Voisin"))
    db_session.commit()
    assert client.get("/api/projects/ao-voisin/formulaires/dc1_template").status_code == 404


def _cases(*lignes) -> bytes:
    """Des lignes à cocher de Word (« FORMCHECKBOX »), chacune (cochée d'avance ?, texte)."""
    doc = Document()
    for cochee, texte in lignes:
        p = doc.add_paragraph()
        champ = '<w:checkBox><w:sizeAuto/><w:default w:val="0"/>' + ("<w:checked/>" if cochee else "") + "</w:checkBox>"
        for contenu in (f'<w:fldChar w:fldCharType="begin"><w:ffData><w:enabled/>{champ}</w:ffData></w:fldChar>',
                        '<w:instrText xml:space="preserve"> FORMCHECKBOX </w:instrText>', '<w:fldChar w:fldCharType="separate"/>', '<w:fldChar w:fldCharType="end"/>'):
            p._p.append(parse_xml(f'<w:r {nsdecls("w")}>{contenu}</w:r>'))
        p.add_run(texte)
    sortie = io.BytesIO()
    doc.save(sortie)
    return sortie.getvalue()


def _cochees(octets: bytes) -> list[bool]:
    return [any(e.get(qn("w:val"), "1") == "1" for e in c.iter(qn("w:checked"))) for c in Document(io.BytesIO(octets)).element.body.iter(qn("w:checkBox"))]


TOUS, VARIANTE, LE_LOT = " à tous les lots;", " à la variante suivante : ", "\tuniquement au lot(s) suivant(s)\u00a0: "


def test_la_coche_tous_les_lots_posee_d_avance_passe_au_lot_choisi():
    """Vu sur un vrai acte d'engagement : « tous les lots » coché par l'acheteur. Signé tel quel, il engage sur des lots sans offre."""
    r = fp.preremplir(_cases((True, TOUS), (False, VARIANTE), (False, LE_LOT)), SOCIETE, marche=MARCHE)
    assert r.remplis == ["numéro du lot"]
    assert _lire(r.octets)[2].strip() == "uniquement au lot(s) suivant(s)\u00a0: 3"
    assert _cochees(r.octets) == [False, False, True]


def test_un_numero_que_l_acheteur_a_deja_ecrit_ne_se_repete_pas():
    """« au lot n°07 ou aux lots n°7 » : l'acte, déjà au nom du lot, le disait deux fois."""
    for ecrit, attendu in (("au lot n°03 ou aux lots n°…………… du marché public ;", "au lot n°03 ou aux lots n°…………… du marché public ;"),
                           ("au lot n°13 ou aux lots n°…………… du marché public ;", "au lot n°13 ou aux lots n°3 du marché public ;")):
        r = fp.preremplir(_cases((False, TOUS), (False, ecrit)), SOCIETE, marche=MARCHE)
        assert (r.remplis, _cochees(r.octets), _lire(r.octets)[-1]) == (["numéro du lot"], [False, True], attendu)


def test_la_case_du_lot_se_coche_ou_son_numero_s_ecrit():
    """« au lot n°12 », écrit à côté d'une case vide : l'acte d'un vrai cinéma partait avec le lot et sans la coche."""
    r = fp.preremplir(_cases((False, TOUS), (True, VARIANTE), (False, LE_LOT)), SOCIETE, marche=MARCHE)
    assert (r.remplis, _cochees(r.octets)) == (["numéro du lot"], [False, True, True])
    deux = Document(io.BytesIO(_cases((False, TOUS), (False, LE_LOT))))
    ligne = deux.paragraphs[-1]._p
    ligne.append(deepcopy(next(ligne.iter(qn("w:checkBox"))).getparent().getparent().getparent()))       # deux cases : laquelle est celle du lot ?
    sortie = io.BytesIO()
    deux.save(sortie)
    assert not any(_cochees(fp.preremplir(sortie.getvalue(), SOCIETE, marche=MARCHE).octets))
    sans_lot = fp.preremplir(_cases((True, TOUS), (False, LE_LOT)), SOCIETE, marche={})
    assert (sans_lot.remplis, _cochees(sans_lot.octets)) == ([], [True, False])
