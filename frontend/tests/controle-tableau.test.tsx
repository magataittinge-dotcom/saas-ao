// Le contrôle de forme d'un tableau de prix déposé (DPGF, BPU) : les mêmes faits aux étapes Pièces et Déposer, et « vérifié »
// seulement quand des lignes ont été lues. Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import StepExport from '@/routes/project/StepExport'
import StepVerification from '@/routes/project/StepVerification'
import type { ChecklistItem, Project, TableauDePrix } from '@/types'

const ao = { id: 'ao', name: 'Groupe scolaire', status: 'en_cours', current_step: 4, completed_steps: { 3: true } } as unknown as Project
const JUSTE: TableauDePrix = { valid: true, warnings: [], notes: [], total_ht: 128450.5, nb_lignes: 42, nb_lignes_remplies: 42, nb_lignes_vides: 0 }
const OUBLI: TableauDePrix = {
  ...JUSTE, valid: false, nb_lignes_remplies: 41, nb_lignes_vides: 1,
  warnings: ['1 ligne sans prix : ligne 7 (Constat d\'huissier)'], notes: ['Onglet sans aucun prix, non compté : « Lot 01 »'],
}
const PDF: TableauDePrix = { ...JUSTE, total_ht: null, nb_lignes: 0, nb_lignes_remplies: 0, notes: ['PDF : la forme n\'est pas vérifiée'] }

function dessiner(cle: string, donnees: unknown, ecran: React.ReactElement) {
  const client = new QueryClient()
  client.setQueryData([cle, 'ao'], donnees)
  return renderToStaticMarkup(<QueryClientProvider client={client}><MemoryRouter>{ecran}</MemoryRouter></QueryClientProvider>).replace(/&#x27;/g, "'")
}
const pieces = (tableau: TableauDePrix | null, over: Partial<ChecklistItem> = {}) => dessiner('checklist', [{
  id: 'l', project_id: 'ao', document_type_required: 'dpgf_template', source_kind: 'dce_template', status: 'present', document_group: 'workflow',
  details: 'Décomposition du prix (DPGF)', completed_project_doc_id: 'rempli', depot_nom: 'DPGF.xlsx', tableau, ...over,
}], <StepVerification project={ao} />)
const deposer = (verification: TableauDePrix) => dessiner('export-detail', {
  compliance_total: 0, compliance_confirmed: 0, compliance_with_source: 0, checklist_total: 0, checklist_present: 0, has_memoire: false, has_dpgf: true,
  compliance_items: [], checklist_items: [], project_documents: [], pieces_zip: [], memoire_info: null, dpgf_info: null, naming_convention: null,
  dpgf_remplie: { file_name: 'DPGF.xlsx', verification },
}, <StepExport project={ao} />)
/** Le bloc du contrôle, sans ses balises. */
const faits = (html: string) => html.match(/<div data-controle-tableau=""[\s\S]*?<\/div>/)?.[0].replace(/<[^>]+>/g, '|').replace(/\|+/g, '|')

test('les deux écrans disent les mêmes faits, avec les mêmes mots', () => {
  for (const tableau of [JUSTE, OUBLI, PDF]) assert.equal(faits(pieces(tableau)), faits(deposer(tableau)))
  assert.equal(faits(pieces(JUSTE)), '|42 lignes à chiffrer · 42 remplies · total HT lu\u00a0: |128\u202f450,50\u00a0€|')
  assert.equal(faits(pieces({ ...JUSTE, total_ht: null, nb_lignes: 1, nb_lignes_remplies: 1 })), '|1 ligne à chiffrer · 1 remplie|')
  assert.equal(faits(pieces(OUBLI)), '|42 lignes à chiffrer · 41 remplies · |1 à remplir| · total HT lu\u00a0: |128\u202f450,50\u00a0€|'
    + "1 ligne sans prix\u00a0: ligne 7 (Constat d'huissier)|Onglet sans aucun prix, non compté\u00a0: «\u00a0Lot 01\u00a0»|")
})

test('« vérifié » seulement quand des lignes ont été lues : un PDF est déposé, sa forme n’est pas vérifiée', () => {
  assert.match(pieces(JUSTE), />Rempli et vérifié</)
  assert.match(deposer(JUSTE), />Forme vérifiée</)
  for (const tableau of [PDF, null]) {
    assert.match(pieces(tableau), />Déposé</)
    assert.doesNotMatch(pieces(tableau), /Rempli et vérifié/)
  }
  assert.match(deposer(PDF), /data-sens="gris"[\s\S]*?>Forme non vérifiée</)
  assert.doesNotMatch(deposer(PDF), /Forme vérifiée|lignes à chiffrer/)
})

test('à relire : le même mot sur les deux écrans, et chaque remarque une seule fois', () => {
  const html = pieces(OUBLI, { status: 'warning', a_relire: true, motif: OUBLI.warnings[0] })
  assert.match(html, /text-ambre-ink[^>]*>[\s\S]{0,400}?À relire</)
  assert.equal(html.split('ligne 7 (Constat').length - 1, 1)
  assert.match(deposer(OUBLI), /data-sens="ambre"[\s\S]*?>À relire</)
  // un PDF peut être à relire pour une autre raison (l'entreprise n'y est pas nommée) : elle se dit aussi
  assert.match(pieces(PDF, { status: 'warning', a_relire: true, motif: 'Votre raison sociale ne s’y lit pas' }), /Votre raison sociale ne s’y lit pas/)
})
