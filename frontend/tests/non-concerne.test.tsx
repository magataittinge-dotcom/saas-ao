// « Non concerné » sur une pièce (B2 §7 n°8) : un bouton par pièce (coffre et
// formulaires), réversible (« Je suis concerné »), et la pièce sort des comptes.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import CandidatureSectionVault from '@/components/project/CandidatureSectionVault'
import CandidatureSectionTemplates from '@/components/project/CandidatureSectionTemplates'
import { comptesDuDossier } from '@/lib/resumePieces'
import type { ChecklistItem } from '@/types'
import { ecran } from './outils/ecran'

const ligne = (over: Partial<ChecklistItem>): ChecklistItem => ({
  id: 'l', project_id: 'p', document_type_required: 'urssaf', source_kind: 'vault',
  status: 'manquant', document_group: 'fournir', details: 'Pièce inventée', ...over,
})

test('la pièce « Non concerné » sort des comptes', () => {
  const { pieces } = comptesDuDossier([ligne({ id: 'a' }), ligne({ id: 'b', status: 'non_applicable' }), ligne({ id: 'c', status: 'present', jointe: true })], null)
  assert.deepEqual([pieces.total, pieces.aJoindre, pieces.pretes, pieces.autres], [2, 1, 1, 0])
})

test('pièce du coffre : bouton « Non concerné », puis « Je suis concerné »', () => {
  const html = ecran(
    <CandidatureSectionVault
      items={[ligne({ id: 'a', details: 'Attestation URSSAF' }), ligne({ id: 'b', details: 'DC4 sous-traitance', status: 'non_applicable' })]}
      onPickFromVault={() => {}} onOpenVault={() => {}}
    />,
  )
  assert.equal(html.split('>Je suis concerné<').length - 1, 1, html)
  assert.ok(html.includes('aria-label="Je suis concerné\u00a0: DC4 sous-traitance"'), 'la lecture d’écran dit de quelle pièce')
  assert.equal(html.split('>Choisir<').length - 1, 1, 'la pièce non concernée ne propose plus de choisir')
  assert.ok(html.includes('Non concerné'))
})

test('formulaire non concerné : plus d’import proposé, reprise possible', () => {
  const html = ecran(
    <CandidatureSectionTemplates
      items={[ligne({ id: 'd', document_type_required: 'dc4_template', source_kind: 'dce_template', document_group: 'completer', status: 'non_applicable' })]}
    />,
  )
  assert.ok(html.includes('Je suis concerné'), html)
  assert.ok(!/>Déposer<|>Remplacer<|Formulaire officiel|data-depot/.test(html), 'ni bouton, ni lien, ni fichier glissé')
})
