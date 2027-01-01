// Les tableaux de prix (DPGF, BPU, DQE) : une seule section, la même aux étapes Pièces et Déposer, et « vérifié » seulement
// quand des lignes ont été lues. Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import StepExport from '@/routes/project/StepExport'
import StepVerification from '@/routes/project/StepVerification'
import LigneARemplir from '@/components/project/LigneARemplir'
import type { ChecklistItem, Project, TableauDePrix, TableauPropose } from '@/types'
import { ecran } from './outils/ecran'

const ao = { id: 'ao', name: 'Groupe scolaire', status: 'en_cours', current_step: 4, completed_steps: { 3: true }, dossier_lu: true } as unknown as Project
const JUSTE: TableauDePrix = { valid: true, warnings: [], notes: [], total_ht: 128450.5, nb_lignes: 42, nb_lignes_remplies: 42, nb_lignes_vides: 0 }
const OUBLI: TableauDePrix = {
  ...JUSTE, valid: false, nb_lignes_remplies: 41, nb_lignes_vides: 1,
  warnings: ['1 ligne sans prix : ligne 7 (Constat d\'huissier)'], notes: ['Onglet sans aucun prix, non compté : « Lot 01 »'],
}
const PDF: TableauDePrix = { ...JUSTE, total_ht: null, nb_lignes: 0, nb_lignes_remplies: 0, notes: ['PDF : la forme n\'est pas vérifiée'] }

const ligne = (over: Partial<ChecklistItem> = {}): ChecklistItem => ({
  id: 'l', project_id: 'ao', document_type_required: 'dpgf_template', source_kind: 'dce_template', status: 'manquant', document_group: 'workflow',
  details: 'Décomposition du prix (DPGF)', template_project_doc_id: 'trame', ...over,
})
const deposee = (tableau: TableauDePrix | null, over: Partial<ChecklistItem> = {}) =>
  ligne({ status: 'present', jointe: true, completed_project_doc_id: 'rempli', depot_nom: 'DPGF.xlsx', tableau, ...over })
/** La section « Tableaux de prix » d'un écran ; les identifiants que React numérote sont retirés. */
const section = (html: string) => html.replace(/&#x27;/g, "'").replace(/ (id|aria-labelledby|aria-controls)="[^"]*"/g, '')
  .match(/<section[^>]*><div[^>]*><h2[^>]*>Tableaux de prix<\/h2>[\s\S]*?<\/section>/)?.[0] ?? ''
const pieces = (...lignes: ChecklistItem[]) => section(ecran(<StepVerification project={ao} />, [[['checklist', 'ao'], [ligne({ id: 'autre', document_group: 'fournir', source_kind: 'vault', document_type_required: 'kbis' }), ...lignes]]]))
const deposer = (...lignes: ChecklistItem[]) => section(ecran(<StepExport project={ao} />, [[['export-detail', 'ao'], {
  compliance_total: 0, compliance_confirmed: 0, compliance_with_source: 0, checklist_total: 0, checklist_present: 0, has_memoire: false,
  compliance_items: [], checklist_items: lignes, project_documents: [], pieces_zip: [], memoire_info: null, naming_convention: null,
}]]))
/** Le bloc du contrôle, sans ses balises. */
const faits = (tableau: TableauDePrix) => pieces(deposee(tableau)).match(/<div data-controle-tableau=""[\s\S]*?<\/div>/)?.[0].replace(/<[^>]+>/g, '|').replace(/\|+/g, '|')

test('les deux écrans montrent la même section, mot pour mot et geste pour geste', () => {
  const cas = [
    [ligne()], [ligne({ template_project_doc_id: undefined })], [ligne({ status: 'non_applicable' })],
    [deposee(JUSTE)], [deposee(PDF, { depot_nom: 'DPGF.pdf' })], [deposee(OUBLI, { status: 'warning', a_relire: true, motif: OUBLI.warnings[0] })],
    [ligne({ id: 'a', lot: 'lot1' }), ligne({ id: 'b', lot: 'lot2' })],
  ]
  for (const lignes of cas) {
    assert.notEqual(pieces(...lignes), '')
    assert.equal(pieces(...lignes), deposer(...lignes))
  }
})

test('un devis demandé sans tableau de l’acheteur s’établit et se dépose : aucune trame à télécharger ni à demander', () => {
  const devis = { details: 'Devis détaillé par bâtiment', template_project_doc_id: undefined }
  const seul = pieces(ligne(devis))
  assert.match(seul, /À établir par vous/)
  assert.match(seul, /Le dossier demande un devis et ne donne pas de tableau à remplir\u00a0: établissez le vôtre/)
  assert.doesNotMatch(seul, /trame/)
  // à côté d'un tableau de l'acheteur, la section garde sa consigne ; sans modèle, une DPGF se demande encore
  assert.match(pieces(ligne({ id: 'a' }), ligne({ id: 'b', ...devis })), /téléchargez la trame/)
  const sansTrame = pieces(ligne({ template_project_doc_id: undefined }))
  assert.match(sansTrame, /Aucune trame repérée dans le dossier/)
  assert.match(sansTrame, /Remplissez votre tableau, puis déposez-le ici/)
  assert.doesNotMatch(sansTrame, /téléchargez la trame/)
})

test('sans trame, Synorix prépare un tableau : la ligne dit ce qu’il porte, et ce qui reste à y écrire', () => {
  const sans = (lu: TableauPropose | null, over: Partial<ChecklistItem> = {}, tableauFourni?: string) =>
    ecran(<LigneARemplir item={ligne({ template_project_doc_id: undefined, ...over })} tableauFourni={tableauFourni} />, lu ? [[['tableau-propose', 'ao', 'l'], lu]] : [])
  const lu = { ouvrages: 24, quantites: 5, options: 2 }
  const html = sans(lu)
  assert.match(html, /Télécharger un tableau à remplir</)
  assert.match(html, /Synorix vous prépare un tableau\s: 24 lignes reprises du cahier des charges, dont 5 avec leur quantité\. Les options s’y chiffrent à part, hors du total\. Vérifiez ses lignes, complétez les quantités et vos prix\s: les totaux se calculent\. Puis déposez-le ici\./)
  assert.match(sans({ ouvrages: 9, quantites: 1, options: 1 }), /9 lignes reprises du cahier des charges, dont 1 avec sa quantité\. L’option s’y chiffre à part/)
  assert.match(sans({ ouvrages: 9, quantites: 0, options: 0 }), /9 lignes reprises du cahier des charges\. Vérifiez ses lignes/)
  assert.match(sans({ ouvrages: 0, quantites: 0, options: 0 }), /Synorix vous prépare un tableau vierge\. Écrivez-y vos ouvrages, leurs quantités et vos prix/)
  // pas encore lu, trame donnée, à demander à l'acheteur, autre tableau fourni, déjà déposé, écarté : rien à préparer
  for (const autre of [sans(null), sans(lu, { template_project_doc_id: 'trame' }), sans(lu, { modele_acheteur: true }), sans(lu, {}, 'Tableau des prix'),
    sans(lu, { completed_project_doc_id: 'd', depot_nom: 'Devis.xlsx', status: 'present' }), sans(lu, { status: 'non_applicable' }),
    sans(lu, { document_type_required: 'bpu_template' })]) assert.doesNotMatch(autre, /vous prépare|tableau à remplir/)
})

test('le contrôle dit des faits : lignes, total lu, ce qui reste à remplir, ce qui n’a pas été compté', () => {
  assert.equal(faits(JUSTE), '|42 lignes à chiffrer · 42 remplies · total HT lu\u00a0: |128\u202f450,50\u00a0€|')
  assert.equal(faits({ ...JUSTE, total_ht: null, nb_lignes: 1, nb_lignes_remplies: 1 }), '|1 ligne à chiffrer · 1 remplie|')
  assert.equal(faits(OUBLI), '|42 lignes à chiffrer · 41 remplies · |1 à remplir| · total HT lu\u00a0: |128\u202f450,50\u00a0€|'
    + "1 ligne sans prix\u00a0: ligne 7 (Constat d'huissier)|Onglet sans aucun prix, non compté\u00a0: «\u00a0Lot 01\u00a0»|")
})

test('plusieurs remarques sur le même onglet : son nom est écrit une fois', () => {
  const warnings = ['Onglet « Récap » : 2 cellules en erreur de calcul', 'Onglet « Lot 3 » : 3 lignes sans prix', "Onglet « Lot 3 » : le total de la ligne 36 n'additionne pas « Stores » (ligne 27)"]
  assert.match(faits({ ...JUSTE, valid: false, warnings }) ?? '',
    /\|Onglet «\sRécap\s»\s: \|?2 cellules en erreur de calcul\|Onglet «\sLot 3\s»\s: \|3 lignes sans prix\|le total de la ligne 36 n'additionne pas «\sStores\s» \(ligne 27\)\|$/)
})

test('« vérifié » seulement quand des lignes ont été lues : un PDF est déposé, sa forme n’est pas vérifiée', () => {
  assert.match(pieces(deposee(JUSTE)), />Rempli et vérifié</)
  for (const tableau of [PDF, null]) {
    const html = pieces(deposee(tableau))
    assert.match(html, />Déposé</)
    assert.doesNotMatch(html, /Rempli et vérifié|lignes à chiffrer/)
  }
})

test('à relire : l’état le dit, et chaque remarque une seule fois', () => {
  const html = pieces(deposee(OUBLI, { status: 'warning', a_relire: true, motif: OUBLI.warnings[0] }))
  assert.match(html, /text-ambre-ink[^>]*>[\s\S]{0,400}?À relire</)
  assert.equal(html.split('ligne 7 (Constat').length - 1, 1)
  // un PDF peut être à relire pour une autre raison (l'entreprise n'y est pas nommée) : elle se dit aussi
  assert.match(pieces(deposee(PDF, { status: 'warning', a_relire: true, motif: 'Votre raison sociale ne s’y lit pas' })), /Votre raison sociale ne s’y lit pas/)
})

test('rien de déposé : « À remplir », la trame de l’acheteur, un bouton qui dit quoi, un fichier qui se glisse', () => {
  const html = pieces(ligne())
  assert.match(html, /data-piece="l" data-depot=""/)
  assert.match(html, />À remplir</)
  assert.match(html, /Modèle de l’acheteur à compléter/)
  assert.match(html, /aria-label="Télécharger la trame\u00a0: Décomposition du prix \(DPGF\)"/)
  assert.match(html, /aria-label="Déposer le tableau\u00a0: Décomposition du prix \(DPGF\)"[\s\S]*?Déposer</)
  assert.match(html, /<input [^>]*accept="\.pdf,\.docx,\.doc,\.odt,\.rtf,\.xlsx,\.xlsm,\.xls,\.ods"/)
  // aucune trame repérée : le geste reste, et l'écran dit quoi faire
  const sansTrame = pieces(ligne({ template_project_doc_id: undefined }))
  assert.match(sansTrame, /demandez-la à l’acheteur, ou déposez votre propre tableau/)
  assert.doesNotMatch(sansTrame, /Télécharger la trame/)
})

test('deux lots, deux tableaux par lot : chaque ligne dit son lot et son tableau, jusque dans ses boutons', () => {
  const html = pieces(
    ligne({ id: 'a', lot: 'lot1', details: 'Tableau des prix (DPGF) : DPGF bâtiment A' }), ligne({ id: 'b', lot: 'lot1', details: 'Tableau des prix (DPGF) : DPGF bâtiment B' }),
    ligne({ id: 'c', lot: 'lot2' }), ligne({ id: 'd', lot: 'all' }),
  )
  assert.equal(html.match(/data-piece=/g)?.length, 4)
  assert.match(html, />Tableau des prix \(DPGF\)\u00a0: DPGF bâtiment A</)
  assert.match(html, /aria-label="Déposer le tableau\u00a0: Tableau des prix \(DPGF\)\u00a0: DPGF bâtiment B, Lot\u00a01"/)
  assert.match(html, /aria-label="Déposer le tableau\u00a0: Décomposition du prix \(DPGF\), Lot\u00a02"/)
  assert.equal(html.match(/<span>Lot\u00a0\d<\/span>/g)?.length, 3, 'une ligne qui vaut pour tout le dossier ne nomme pas de lot')
})

test('« Non concerné » : la ligne se tait et ne reçoit plus de fichier ; elle se reprend d’un geste', () => {
  const html = pieces(deposee(OUBLI, { status: 'non_applicable', jointe: false, motif: OUBLI.warnings[0] }))
  assert.match(html, /aria-label="Je suis concerné\u00a0: Décomposition du prix \(DPGF\)"/)
  assert.match(html, />DPGF\.xlsx</, 'le fichier déposé reste nommé')
  assert.doesNotMatch(html, /data-depot|Télécharger|Remplacer|lignes à chiffrer|ligne 7/)
})

test('aucun tableau demandé : rien à l’étape Pièces ; l’étape Déposer permet de joindre le sien', () => {
  assert.equal(pieces(), '')
  const html = deposer()
  assert.match(html, />Votre tableau de prix</)
  assert.match(html, /déposez le vôtre si le règlement en demande un/)
  assert.match(html, /data-depot=""[\s\S]*?Déposer un tableau</)
})
