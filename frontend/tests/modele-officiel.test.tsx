// Libellé « Cerfa » (mission V, dernière tranche du bloc 2).
// Source : service-public (fiches F32144 et F32106) classe le DC1, le DC2 et le
// DUME en « Modèle de document » : ils n'ont pas de numéro Cerfa. Le libellé
// écrit « Modèle officiel (ministère de l'Économie) ».
import { test } from 'node:test'
import assert from 'node:assert/strict'
import CandidatureSectionTemplates from '@/components/project/CandidatureSectionTemplates'
import type { ChecklistItem } from '@/types'
import { fichiersSource, lire } from './outils/sources'
import { ecran } from './outils/ecran'

test("formulaire standard absent du DCE : « Modèle officiel », jamais « Cerfa »", () => {
  const item: ChecklistItem = {
    id: 'l', project_id: 'p', document_type_required: 'dc1_template', source_kind: 'dce_template',
    status: 'manquant', document_group: 'completer', signature_required: false,
  }
  const html = ecran(
    <CandidatureSectionTemplates items={[item]} />,
  )
  assert.ok(html.includes('Modèle officiel (ministère de l’Économie)'), html)
  assert.ok(!/cerfa/i.test(html), html)
})

test('le règlement impose son propre modèle : à demander à l’acheteur, jamais le formulaire national à sa place', () => {
  const item: ChecklistItem = {
    id: 'l', project_id: 'p', document_type_required: 'declaration_honneur', source_kind: 'dce_template',
    status: 'manquant', document_group: 'completer', signature_required: false, modele_acheteur: true,
  }
  const html = ecran(<CandidatureSectionTemplates items={[item]} />)
  assert.match(html, /Modèle de l’acheteur, à lui demander s’il n’est pas dans le dossier/)
  assert.doesNotMatch(html, /Modèle officiel|Formulaire officiel/)
  assert.match(ecran(<CandidatureSectionTemplates items={[{ ...item, template_project_doc_id: 't' }]} />), /Modèle de l’acheteur à compléter[\s\S]*Télécharger la trame/)
})

test('aucun fichier du front ne parle plus de Cerfa', () => {
  const fautes = fichiersSource().filter((f) => /cerfa/i.test(lire(f)))
  assert.deepEqual(fautes, [])
})
