// Le fil des étapes d'un AO : « Pièces » n'est pas dite faite tant qu'il en reste à réunir, et dit combien. La page attendait ce
// compte de GET /projects/:id, qui ne l'envoie jamais : l'étape restait cochée en vert au-dessus de « 2 pièces à joindre ».
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { Route, Routes } from 'react-router-dom'
import Project from '@/routes/Project'
import type { ChecklistItem, Project as ProjetAO } from '@/types'
import { ecran } from './outils/ecran'
import { projet } from './outils/projetsFactices'

const dansJours = (n: number) => { const d = new Date(); d.setDate(d.getDate() + n); return d.toLocaleDateString('sv-SE') }
const ligne = (id: string, over: Partial<ChecklistItem> = {}): ChecklistItem => ({
  id, project_id: 'p1', document_type_required: 'urssaf', source_kind: 'vault', status: 'manquant', document_group: 'fournir', details: `Pièce ${id}`, ...over,
})
const PRETE = { status: 'present', jointe: true } as const

/** L'état du rond « Pièces » et le nom lu à voix haute, sur la page d'un AO dont le mémoire est écrit. */
function etapePieces(lignes: ChecklistItem[] | null, over: Partial<ProjetAO> = {}) {
  const ao = projet('p1', { current_step: 6, completed_steps: { 1: true, 2: true, 3: true, 4: true, 5: true }, echeance: { date: dansJours(30), heure: '12h00' }, ...over })
  const html = ecran(<Routes><Route path="/projects/:id/*" element={<Project />} /></Routes>, [[['projects', 'p1'], ao], ...(lignes ? [[['checklist', 'p1'], lignes] as const] : [])], '/projects/p1/export')
  const [, nom, etat] = html.match(/aria-label="(Pièces[^"]*)"[^>]*><span data-etat="([^"]+)"/) ?? []
  return [nom, etat]
}

test('« Pièces » dit ce qui reste, avec les comptes de cette étape', () => {
  assert.deepEqual(etapePieces([ligne('a'), ligne('b'), ligne('c', PRETE)]), ['Pièces, 2 à joindre', 'reste'])
  assert.deepEqual(etapePieces([ligne('a', { ...PRETE, valable_jusqu_au: dansJours(10) })]), ['Pièces, 1 à renouveler', 'reste'], 'elle finit avant la remise')
  assert.deepEqual(etapePieces([ligne('a', PRETE), ligne('t', { document_type_required: 'dpgf_template', source_kind: 'dce_template', document_group: 'workflow' })]),
    ['Pièces, 1 à remplir', 'reste'], 'le tableau de prix compte aussi')
})

test('« Pièces » est faite quand tout est prêt, et ne réclame rien d’un AO qui n’est plus en cours', () => {
  assert.deepEqual(etapePieces([ligne('a', PRETE), ligne('f', { obligation: 'facultatif' })]), ['Pièces', 'faite'])
  assert.deepEqual(etapePieces([ligne('a')], { status: 'soumis' }), ['Pièces', 'faite'])
  assert.deepEqual(etapePieces([ligne('a')], { echeance: { date: dansJours(-3), heure: null } }), ['Pièces', 'faite'])
})

test('liste pas encore lue, ou serveur en panne : « Pièces » n’est dite ni faite, ni à finir', () => {
  assert.deepEqual(etapePieces(null), ['Pièces', 'a-venir'])
})

test('avant l’étape Pièces, rien n’est réclamé', () => {
  assert.deepEqual(etapePieces([ligne('a')], { status: 'analyzed', current_step: 3, completed_steps: { 1: true, 2: true } }), ['Pièces', 'a-venir'])
})
