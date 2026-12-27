// Étape Pièces : ce que le dépôt exige d'abord. Un règlement réel demandait une déclaration au dépôt et vingt pièces au candidat
// retenu ou selon le cas : la seule à réunir se cherchait au milieu des autres. Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import StepVerification from '@/routes/project/StepVerification'
import type { ChecklistItem, Project } from '@/types'
import { ecran } from './outils/ecran'

const AO = { id: 'ao', name: 'Groupe scolaire', status: 'en_cours', current_step: 4, completed_steps: { 3: true } } as unknown as Project
const ligne = (id: string, over: Partial<ChecklistItem>): ChecklistItem => ({
  id, project_id: 'ao', document_type_required: id, source_kind: 'vault', document_group: 'fournir', details: id, status: 'manquant', ...over,
})
const LIGNES = [
  ligne('Traduction', { obligation: 'si_concerne' }),
  ligne('Vigilance', { phase: 'attribution', status: 'present', jointe: true, linked_document_id: 'd' }),
  ligne('Références', {}),
  ligne('Engagement', { phase: 'attribution', document_group: 'completer', source_kind: 'dce_template' }),
  ligne('Déclaration', { document_group: 'completer', source_kind: 'dce_template' }),
  ligne('Visite', { obligation: 'facultatif', status: 'non_applicable' }),
]
/** Chaque section de l'étape et les pièces qui y sont, dans l'ordre de l'écran. */
const sections = (lignes: ChecklistItem[]) => [...ecran(<StepVerification project={AO} />, [[['checklist', 'ao'], lignes]]).matchAll(/<section[\s\S]*?<\/section>/g)]
  .map(([html]) => [html.match(/<h2[^>]*>([^<]*)/)?.[1], LIGNES.map((l) => l.id).filter((id) => html.includes(`>${id}<`)).sort((a, b) => html.indexOf(`>${a}<`) - html.indexOf(`>${b}<`))] as const)
  .filter(([, pieces]) => pieces.length > 0)

test('les pièces du dépôt d’abord ; celles de l’attribution et du cas particulier à la fin, avec leurs gestes', () => {
  assert.deepEqual(sections(LIGNES), [
    ['Capacités techniques', ['Références']],
    ['Formulaires de l’acheteur', ['Déclaration']],
    ['Selon votre cas', ['Traduction', 'Visite']],
    ['Pour l’attribution', ['Engagement', 'Vigilance']],
  ])
  const html = ecran(<StepVerification project={AO} />, [[['checklist', 'ao'], LIGNES]])
  assert.match(html, /aria-label="Remplacer\s: Vigilance"/)
  assert.match(html, /L’acheteur les demande à l’entreprise retenue\s: elles ne sont pas exigées au dépôt\./)
})

test('effectifs, titres d’études et assurance qualité sont des capacités techniques, la responsabilité civile une assurance', () => {
  const pieces = ["Certificat d'assurance qualité", 'Déclaration des effectifs', "Titres d'études", "Attestation d'assurance RC", "Chiffre d'affaires"]
  const lignes = pieces.map((details, i) => ligne(`p${i}`, { document_type_required: 'autre', details }))
  const html = ecran(<StepVerification project={AO} />, [[['checklist', 'ao'], lignes]]).replace(/&#x27;/g, "'")
  const rang = (texte: string) => { const i = html.indexOf(`>${texte}<`); assert.ok(i > 0, texte); return i }
  const [assurances, financieres, techniques] = ['Assurances', 'Capacités financières', 'Capacités techniques'].map(rang)
  assert.ok(assurances < rang("Attestation d'assurance RC") && rang("Attestation d'assurance RC") < financieres)
  assert.ok(financieres < rang("Chiffre d'affaires") && rang("Chiffre d'affaires") < techniques)
  for (const nom of ["Certificat d'assurance qualité", 'Déclaration des effectifs', "Titres d'études"]) assert.ok(rang(nom) > techniques, nom)
})

test('un règlement qui demande tout au dépôt : aucune section de plus', () => {
  const titres = sections(LIGNES.map((l) => ({ ...l, phase: undefined, obligation: undefined }))).map(([titre]) => titre)
  assert.ok(!titres.includes('Selon votre cas') && !titres.includes('Pour l’attribution'), String(titres))
})

test('mémoire écrit, la suite de l\'étape Pièces est l\'export ; avant, c\'est le plan', () => {
  const suivante = (faites: object) => /tape suivante.*?: ([A-Za-z]+)/s.exec(
    ecran(<StepVerification project={{ ...AO, completed_steps: faites } as typeof AO} />, [[['checklist', 'ao'], LIGNES]]).replace(/<[^>]+>/g, ''))?.[1]
  assert.equal(suivante({ 3: true }), 'Plan')
  assert.equal(suivante({ 3: true, 4: true }), 'Plan')
  assert.equal(suivante({ 3: true, 4: true, 5: true }), 'Export')
})
