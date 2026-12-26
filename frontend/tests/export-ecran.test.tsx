// L'écran « Déposer » entier, dessiné avec les données que le serveur lui donne. Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import StepExport from '@/routes/project/StepExport'
import type { Project } from '@/types'
import { ecran as dessiner } from './outils/ecran'

const ao = { id: 'ao', name: 'Groupe scolaire', status: 'en_cours', current_step: 7, completed_steps: { 3: true }, dossier_lu: true } as unknown as Project
const DC1 = {
  id: 'dc1', document_type_required: 'dc1_template', status: 'warning', details: 'DC1 — Lettre de candidature', linked_document_name: null,
  linked_document_id: null, source_kind: 'dce_template', signature_confirmed: false, signature_required: false,
  document_group: 'completer', jointe: true, piece_nom: null, valable_jusqu_au: null, a_relire: true,
  motif: 'Le texte de ce PDF ne se lit pas : relisez-le avant le dépôt.', depot_nom: 'DC1 signé.pdf',
  depose_le: '2026-12-24T08:00:00Z', depose_par: 'Fatima B.', lot: null as string | null,
}
const AE = { ...DC1, id: 'ae', document_type_required: 'acte_engagement_template', status: 'manquant', details: 'Acte d’engagement', jointe: false, a_relire: false, motif: null, depot_nom: null, depose_le: null }
const DETAIL = {
  compliance_total: 0, compliance_confirmed: 0, compliance_with_source: 0, checklist_total: 1, checklist_present: 0,
  has_memoire: false, compliance_items: [], checklist_items: [DC1] as object[], project_documents: [], pieces_zip: [], memoire_info: null, naming_convention: null,
}
const ecran = (lignes: object[] = DETAIL.checklist_items, detail: object = {}) =>
  dessiner(<StepExport project={ao} />, [[['export-detail', 'ao'], { ...DETAIL, ...detail, checklist_items: lignes }]])

test('un formulaire déposé se lit comme sur Pièces : son nom, pourquoi il est à relire, le fichier, quand et par qui', () => {
  const html = ecran()
  assert.match(html, />Lettre de candidature \(DC1\)</)
  assert.match(html, />Le texte de ce PDF ne se lit pas\u00a0: relisez-le avant le dépôt\.</)
  assert.match(html, />DC1 signé\.pdf · Déposé le 24\/12\/2026 par Fatima B\.</)
})

test('dossier entier : un acte d’engagement par lot, chacun dit le sien ; une pièce commune ne dit rien', () => {
  const html = ecran([DC1, { ...AE, lot: 'lot1' }, { ...AE, id: 'ae2', lot: 'lot2' }, { ...AE, id: 'dc2', document_type_required: 'dc2_template', lot: 'all' }])
  assert.match(html, />Acte d’engagement \(AE\) · Lot\u00a01</)
  assert.match(html, />Acte d’engagement \(AE\) · Lot\u00a02</)
  assert.match(html, />Lettre de candidature \(DC1\)</)
  assert.match(html, />Déclaration du candidat \(DC2\)</)
})

test('mémoire que le règlement veut signé : dit sous le mémoire, avec sa source', () => {
  const ligne = { ...DC1, id: 'm', document_type_required: 'memoire_technique', status: 'non_applicable', document_group: 'synorix', source_document: 'RC.pdf', source_page: 8 }
  const memoire = { memoire_info: { version: 1, pages: 12, sections_count: 9, generated_at: '2026-12-24T08:00:00Z' }, has_memoire: true }
  const phrase = /Mémoire technique, version 1<[\s\S]*Le règlement de la consultation demande une signature\. Source\s: RC\.pdf, page 8</
  assert.match(ecran([{ ...ligne, signature_demandee: true }], memoire), phrase)
  assert.doesNotMatch(ecran([{ ...ligne, signature_demandee: false }], memoire), /demande une signature/)
})
