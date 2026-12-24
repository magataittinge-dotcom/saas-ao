// L'écran « Déposer » entier, dessiné avec les données que le serveur lui donne. Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import StepExport from '@/routes/project/StepExport'
import type { Project } from '@/types'

const ao = { id: 'ao', name: 'Groupe scolaire', status: 'en_cours', current_step: 7, completed_steps: { 3: true } } as unknown as Project
const DC1 = {
  id: 'dc1', document_type_required: 'dc1_template', status: 'warning', details: 'DC1 — Lettre de candidature', linked_document_name: null,
  linked_document_id: null, source_kind: 'dce_template', signature_confirmed: false, signature_required: false,
  document_group: 'completer', jointe: false, piece_nom: null, valable_jusqu_au: null, a_relire: true,
  motif: 'Le texte de ce PDF ne se lit pas : relisez-le avant le dépôt.', depot_nom: 'DC1 signé.pdf',
  depose_le: '2026-12-24T08:00:00Z', depose_par: 'Fatima B.',
}
const DETAIL = {
  compliance_total: 0, compliance_confirmed: 0, compliance_with_source: 0, checklist_total: 1, checklist_present: 0,
  has_memoire: false, has_dpgf: false, compliance_items: [], checklist_items: [DC1], project_documents: [], pieces_zip: [],
  memoire_info: null, dpgf_info: null, dpgf_remplie: null, naming_convention: null,
}
function ecran(detail: Partial<Record<keyof typeof DETAIL, unknown>> = {}) {
  const donnees = new QueryClient()
  donnees.setQueryData(['export-detail', 'ao'], { ...DETAIL, ...detail })
  donnees.setQueryData(['checklist-score', 'ao'], { conformes: 0, total: 1 })
  return renderToStaticMarkup(
    <QueryClientProvider client={donnees}><MemoryRouter><StepExport project={ao} /></MemoryRouter></QueryClientProvider>)
}

test('un formulaire déposé se lit comme sur Pièces : son nom, pourquoi il est à relire, le fichier, quand et par qui', () => {
  const html = ecran()
  assert.match(html, />Lettre de candidature \(DC1\)</)
  assert.match(html, />Le texte de ce PDF ne se lit pas\u00a0: relisez-le avant le dépôt\.</)
  assert.match(html, />DC1 signé\.pdf · Déposé le 24\/12\/2026 par Fatima B\.</)
})
