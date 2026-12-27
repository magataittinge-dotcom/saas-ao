// L'acte d'engagement déposé et le tableau de prix du même lot : la ligne dit si le total de l'un est écrit dans l'autre. Un fait,
// jamais un avis sur un prix, et jamais un blocage.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import LigneARemplir from '@/components/project/LigneARemplir'
import type { ChecklistItem, MontantOffre } from '@/types'
import { ecran } from './outils/ecran'

const AE: ChecklistItem = {
  id: 'l', project_id: 'p', document_type_required: 'acte_engagement_template', source_kind: 'dce_template', status: 'present',
  document_group: 'completer', signature_required: false, completed_project_doc_id: 'd', depot_nom: 'AE.docx',
}
const ligne = (montant_offre: MontantOffre, plus: Partial<ChecklistItem> = {}) => ecran(<LigneARemplir item={{ ...AE, montant_offre, ...plus }} />)

test('le total est dans l’acte d’engagement : la ligne le dit', () => {
  assert.match(ligne({ total_ht: 124500, tableaux: ['DPGF.xlsx'], ecrit: true }),
    /Total du tableau de prix\s: 124\s500,00\s€ HT, bien écrit dans ce formulaire\./)
})

test('il n’y est pas : à vérifier, sans bloquer la pièce', () => {
  const html = ligne({ total_ht: 124500, tableaux: ['DPGF.xlsx', 'PSE.xlsx'], ecrit: false })
  assert.match(html, /Total des tableaux de prix\s: 124\s500,00\s€ HT\. Ce montant n’a pas été retrouvé dans ce formulaire\s: vérifiez que les deux se répondent\./)
  assert.doesNotMatch(html, /À relire|Je l’ai relu/)
})

test('une pièce écartée n’en dit rien', () => {
  assert.doesNotMatch(ligne({ total_ht: 1, tableaux: ['DPGF.xlsx'], ecrit: false }, { status: 'non_applicable' }), /Total du tableau/)
})

test('un montant en toutes lettres que les chiffres ne redisent pas se signale, sans bloquer', () => {
  const html = ecran(<LigneARemplir item={{ ...AE, montants_en_lettres: [5490] }} />)
  assert.match(html, /En toutes lettres, ce formulaire dit 5\s490,00\s€\. Aucun montant en chiffres n’y est égal\s: vérifiez que les deux se répondent\./)
  assert.doesNotMatch(html, /À relire|Je l’ai relu/)
  assert.doesNotMatch(ecran(<LigneARemplir item={{ ...AE, montants_en_lettres: [5490], status: 'non_applicable' }} />), /En toutes lettres/)
})
