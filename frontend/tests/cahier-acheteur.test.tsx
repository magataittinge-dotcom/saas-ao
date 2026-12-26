// Le CCAP ou le CCTP que le règlement demande avec l'offre : le fichier de l'acheteur part tel quel, rien à faire ; rendu signé, il se dépose.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import CandidatureSectionTemplates from '@/components/project/CandidatureSectionTemplates'
import { nomARemplir } from '@/lib/nomsPieces'
import { titrePiece } from '@/routes/project/StepExport'
import type { ChecklistItem } from '@/types'
import { ecran } from './outils/ecran'

const CCAP = 'Cahier des clauses administratives particulières (CCAP)'
const ligne = (over: Partial<ChecklistItem>): ChecklistItem => ({
  id: 'c', project_id: 'p', document_type_required: 'cahier', source_kind: 'dce_template', document_group: 'completer',
  status: 'present', jointe: true, piece_nom: 'CCAP.pdf', template_project_doc_id: 't', details: CCAP, ...over,
})
const rendu = (...items: ChecklistItem[]) => ecran(<CandidatureSectionTemplates items={items} />)

test('joint tel quel : « Prêt », son nom, son fichier à relire, et une version signée peut le remplacer', () => {
  const html = rendu(ligne({}))
  assert.ok(html.includes(CCAP) && html.includes('Fichier de l’acheteur, joint tel quel') && html.includes('Prêt'), html)
  assert.match(html, /Télécharger le fichier/)
  assert.match(html, /aria-label="Remplacer\s:/)
  assert.doesNotMatch(html, /trame<|À demander|à compléter</)
  assert.equal(titrePiece(ligne({})), CCAP)
})

test('à rendre signé : le fichier de l’acheteur, à signer puis à déposer', () => {
  const html = rendu(ligne({ status: 'manquant', jointe: false, signature_required: true, details: 'CCAP daté et signé' }))
  assert.match(html, /Fichier de l’acheteur, à signer puis à déposer/)
  assert.match(html, /À joindre/)
  assert.match(html, /aria-label="Déposer le fichier signé\s:/)
})

test('écarté du dépôt (à l’attribution, au choix) : ni « joint », ni « à signer »', () => {
  assert.match(rendu(ligne({ status: 'manquant', jointe: false, obligation: 'facultatif' })), /<span>Fichier de l’acheteur<\/span>/)
})

test('ce qui est joint tel quel vient après ce qui reste à faire', () => {
  const html = rendu(ligne({}), ligne({ id: 'v', document_type_required: 'attestation_visite_template', details: null, status: 'manquant', jointe: false }))
  assert.ok(html.indexOf('Attestation de visite') < html.indexOf(CCAP))
})

test('un formulaire garde son nom usuel, un tableau de prix et un cahier celui du serveur', () => {
  assert.equal(nomARemplir({ document_type_required: 'dc2_template', details: 'Renseignez…' }), 'Déclaration du candidat (DC2)')
  assert.equal(nomARemplir({ document_type_required: 'dpgf_template', document_group: 'workflow', details: 'DPGF : bâtiment A' }), 'DPGF : bâtiment A')
  assert.equal(nomARemplir({ document_type_required: 'cahier', details: null }), 'Cahier des clauses de l’acheteur')
})
