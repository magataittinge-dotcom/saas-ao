// Les tableaux de prix dans les comptes : hors du score du serveur (pièces à fournir et à compléter), ils se nomment à part,
// sur Pièces comme sur Déposer. Avant, l'écran Déposer pouvait dire « prêt » sans eux. Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import StepExport from '@/routes/project/StepExport'
import StepVerification from '@/routes/project/StepVerification'
import { cartePrix, comptesTableaux, phraseComptesUtiles, phraseResumePieces } from '@/lib/resumePieces'
import type { ChecklistItem, Project } from '@/types'
import { ecran } from './outils/ecran'

const A_REMPLIR = { status: 'manquant' }
const DEPOSE = { status: 'present', jointe: true }
const A_RELIRE = { status: 'warning', a_relire: true }
const AUCUNE = { pretes: 0, aJoindre: 0, aRenouveler: 0, total: 0, autres: 0 }

test('un tableau est à remplir, à relire ou déposé ; « Non concerné » n’est plus compté', () => {
  assert.deepEqual(comptesTableaux([]), { total: 0, aRemplir: 0, aRelire: 0 })
  assert.deepEqual(comptesTableaux([A_REMPLIR, A_REMPLIR, A_RELIRE, DEPOSE, { status: 'non_applicable' }]), { total: 4, aRemplir: 2, aRelire: 1 })
})

test('le résumé et la barre de l’étape Pièces les nomment ; tous déposés, ils se taisent', () => {
  const pieces = { ...AUCUNE, pretes: 2, aJoindre: 1, total: 3 }
  const reste = comptesTableaux([A_REMPLIR, A_RELIRE])
  assert.equal(phraseResumePieces(pieces, reste), '2 pièces prêtes sur 3 pièces demandées au dépôt · 1 tableau de prix à remplir · 1 tableau de prix à relire.')
  assert.equal(phraseComptesUtiles(pieces, reste), '2 prêtes · 1 à joindre · 1 tableau de prix à remplir · 1 tableau de prix à relire')
  assert.equal(phraseComptesUtiles(pieces, comptesTableaux([DEPOSE])), '2 prêtes · 1 à joindre')
  // un dossier qui ne demande qu'un tableau de prix : la phrase n'est pas vide
  assert.equal(phraseResumePieces(AUCUNE, comptesTableaux([A_REMPLIR, A_REMPLIR])), '2 tableaux de prix à remplir.')
  assert.equal(phraseResumePieces(AUCUNE, comptesTableaux([DEPOSE])), '')
})

test('la case du résumé de Déposer : ce qui reste, sinon « Déposé » ; aucune case sans tableau', () => {
  const dire = (...lignes: object[]) => cartePrix(comptesTableaux(lignes as never)).map((c) => `${c.libelle} : ${c.valeur} (${c.etat})`)
  assert.deepEqual(dire(), [])
  assert.deepEqual(dire(A_REMPLIR), ['Tableau de prix : À remplir (neutre)'])
  assert.deepEqual(dire(A_RELIRE), ['Tableau de prix : À relire (a-verifier)'])
  assert.deepEqual(dire(DEPOSE), ['Tableau de prix : Déposé (pret)'])
  assert.deepEqual(dire(DEPOSE, A_REMPLIR, A_RELIRE), ['Tableaux de prix : 1 à remplir (neutre)'])
  assert.deepEqual(dire(DEPOSE, DEPOSE), ['Tableaux de prix : 2 déposés (pret)'])
})

const ao = { id: 'ao', name: 'Groupe scolaire', status: 'en_cours', current_step: 7, completed_steps: { 3: true } } as unknown as Project
const kbis = { id: 'k', project_id: 'ao', document_type_required: 'kbis', source_kind: 'vault', document_group: 'fournir', details: 'Extrait Kbis', status: 'present', jointe: true, piece_nom: 'kbis.pdf' } as ChecklistItem
const prix = (over: object) => ({ id: 't', project_id: 'ao', document_type_required: 'dpgf_template', source_kind: 'dce_template', document_group: 'workflow', details: 'Tableau des prix (DPGF)', ...over }) as ChecklistItem
const MEMOIRE = { version: 1, generated_at: '2026-12-20T10:00:00', sections_count: 20, estimated_pages: 30, passages_a_completer: 0 }
const deposer = (lignes: ChecklistItem[], memoire: object | null = MEMOIRE) => ecran(<StepExport project={ao} />, [[['export-detail', 'ao'], {
  compliance_total: 0, compliance_confirmed: 0, compliance_with_source: 0, checklist_total: 1, checklist_present: 1, has_memoire: !!memoire, compliance_items: [],
  checklist_items: lignes, project_documents: [], pieces_zip: [], memoire_info: memoire, naming_convention: null,
}]]).replace(/<[^>]+>/g, '|').replace(/\|+/g, '|')

test('Déposer : « prêt » seulement quand le tableau de prix et le mémoire le sont aussi', () => {
  assert.match(deposer([kbis, prix(DEPOSE)]), /\|Dossier prêt pour le dépôt\|/)
  assert.match(deposer([kbis]), /\|Dossier prêt pour le dépôt\|/, 'aucun tableau demandé')
  const aRemplir = deposer([kbis, prix(A_REMPLIR)])
  assert.match(aRemplir, /\|Avant le dépôt\u00a0: 1 tableau de prix à remplir\|/)
  assert.match(aRemplir, /\|1 tableau de prix à remplir\. Il ne sera pas dans le dossier\.\|/)
  assert.match(deposer([kbis, prix(A_RELIRE)]), /\|1 tableau de prix à relire avant le dépôt\. Il part dans le dossier tel que vous l’avez déposé\.\|/)
  assert.match(deposer([kbis, prix(DEPOSE)], null), /\|Avant le dépôt\u00a0: mémoire technique à rédiger\|/)
  assert.match(deposer([kbis, prix(DEPOSE)], { ...MEMOIRE, passages_a_completer: 2 }), /\|Avant le dépôt\u00a0: mémoire technique à compléter\|/)
})

test('Déposer : un tableau de prix déposé suffit pour que le dossier ne soit pas dit sans pièce', () => {
  const aJoindre = { ...kbis, status: 'manquant', jointe: false } as ChecklistItem
  assert.match(deposer([aJoindre, prix(A_REMPLIR)]), /Aucune pièce n’est encore jointe/)
  assert.doesNotMatch(deposer([aJoindre, prix(DEPOSE)]), /Aucune pièce n’est encore jointe/)
  assert.doesNotMatch(deposer([aJoindre, prix(A_RELIRE)]), /Aucune pièce n’est encore jointe/)
})

test('Pièces : le résumé compte le tableau à remplir', () => {
  const html = ecran(<StepVerification project={ao} />, [[['checklist', 'ao'], [kbis, prix(A_REMPLIR)]]])
  assert.match(html, /1 pièce demandée au dépôt[^<]*elle est prête · 1 tableau de prix à remplir\.</)
})
