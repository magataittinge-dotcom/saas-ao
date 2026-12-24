// « Retirer le fichier déposé » : un formulaire ou un tableau de prix rempli ne se voyait plus qu'à l'écran Dépôt, parmi les
// pièces de l'acheteur ; il se nomme et se retire là où il a été déposé, sur sa ligne de l'étape Pièces. Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import StepVerification from '@/routes/project/StepVerification'
import type { ChecklistItem, Project } from '@/types'
import { lire, sansCommentaires } from './outils/sources'

const ao = { id: 'ao', name: 'Groupe scolaire', status: 'en_cours', current_step: 4, completed_steps: { 3: true } } as unknown as Project
const ligne = (over: Partial<ChecklistItem>): ChecklistItem => ({
  id: 'l', project_id: 'ao', document_type_required: 'dpgf_template', source_kind: 'dce_template', status: 'manquant',
  document_group: 'workflow', details: 'Décomposition du prix (DPGF)', template_project_doc_id: 'trame', ...over,
})
const ecran = (items: ChecklistItem[]) => {
  const donnees = new QueryClient()
  donnees.setQueryData(['checklist', 'ao'], items)
  return renderToStaticMarkup(
    <QueryClientProvider client={donnees}><MemoryRouter><StepVerification project={ao} /></MemoryRouter></QueryClientProvider>)
}

test('un tableau de prix déposé porte son nom et un menu ; sans dépôt, ni l’un ni l’autre', () => {
  const menu = 'aria-label="Autres actions pour Décomposition du prix (DPGF)"'
  const vide = ecran([ligne({})])
  assert.match(vide, /Déposer le tableau/)
  assert.ok(!vide.includes(menu))
  const depose = ecran([ligne({ status: 'present', completed_project_doc_id: 'rempli', depot_nom: 'DPGF_lot3_chiffrée.xlsx' })])
  assert.match(depose, /DPGF_lot3_chiffrée\.xlsx/)
  assert.ok(depose.includes(menu))
  assert.match(depose, /Remplacer le tableau/)
})

test('un tableau à relire garde le nom de la pièce ; pourquoi il l’est est dit dessous', () => {
  const html = ecran([ligne({ status: 'warning', completed_project_doc_id: 'rempli', depot_nom: 'DPGF_lot3.pdf', a_relire: true, motif: 'Le texte de ce PDF ne se lit pas : relisez-le avant le dépôt.' })])
  assert.match(html, />Décomposition du prix \(DPGF\)</)
  assert.match(html, />Le texte de ce PDF ne se lit pas\u00a0: relisez-le avant le dépôt\.</)
  // une ligne sans libellé (contrôlée avant que le motif ait sa place) porte le nom de son type
  assert.match(ecran([ligne({ details: undefined })]), />Tableau des prix \(DPGF\)</)
})

test('le geste est dans le menu de la ligne, seulement quand un fichier y est déposé', () => {
  const formulaires = sansCommentaires(lire('src/components/project/CandidatureSectionTemplates.tsx'))
  assert.match(formulaires, /onRetirer && item\.completed_project_doc_id && <MenuElement onSelect=\{\(\) => onRetirer\(item\)\}>Retirer le fichier déposé</)
  const etape = sansCommentaires(lire('src/routes/project/StepVerification.tsx'))
  assert.match(etape, /menu=\{item\.completed_project_doc_id && \(/)
  assert.equal(etape.match(/onRetirer=\{setARetirer\}/g)?.length, 2, 'formulaires et tableaux de prix')
})

test('la confirmation retire ce fichier-là, puis relit la liste même après un échec', () => {
  const code = sansCommentaires(lire('src/components/project/RetirerDepot.tsx'))
  assert.match(code, /api\.delete\(`\/projects\/\$\{projectId\}\/documents\/\$\{item\.completed_project_doc_id\}`\)/)
  assert.match(code, /finally \{\s*setEnCours\(false\)\s*await relire\(\)/)
})

const dc1 = (over: Partial<ChecklistItem>) => ligne({
  document_type_required: 'dc1_template', document_group: 'completer', details: 'DC1 — Lettre de candidature',
  completed_project_doc_id: 'rempli', depot_nom: 'DC1 signé.pdf', motif: 'Le texte de ce PDF ne se lit pas : relisez-le avant le dépôt.', ...over,
})

test('« Je l’ai relu » : sous le motif, tant que le fichier est à relire ; relu, la ligne est prête et le geste se défait', () => {
  const aRelire = ecran([dc1({ status: 'warning', a_relire: true })])
  assert.match(aRelire, /relisez-le avant le dépôt\.<\/span><button[^>]*aria-label="Je l’ai relu\u00a0: Lettre de candidature \(DC1\)"[^>]*>Je l’ai relu</)
  const relu = ecran([dc1({ status: 'present', a_relire: false, jointe: true })])
  assert.match(relu, />Prêt</)
  assert.doesNotMatch(relu, /Je l’ai relu|relisez-le/)

  const tableau = { valid: false, warnings: ['1 ligne à 0 € : ligne 3 (Bennes)'], notes: [], total_ht: null, nb_lignes: 2, nb_lignes_remplies: 1, nb_lignes_vides: 1 }
  const prix = (over: Partial<ChecklistItem>) => ecran([ligne({ completed_project_doc_id: 'rempli', depot_nom: 'DPGF.xlsx', motif: tableau.warnings[0], tableau, ...over })])
  assert.match(prix({ status: 'warning', a_relire: true }), /aria-label="Je l’ai relu\u00a0: Décomposition du prix \(DPGF\)"/)
  const prixRelu = prix({ status: 'present' })
  assert.match(prixRelu, />Relu</)
  assert.match(prixRelu, /ligne 3 \(Bennes\)/)            // le fait reste écrit
  assert.doesNotMatch(prixRelu, /Je l’ai relu|Rempli et vérifié/)
})

test('le geste vise le fichier, pas la ligne ; la liste se relit même après un refus ; l’inverse est dans le menu', () => {
  const etape = sansCommentaires(lire('src/routes/project/StepVerification.tsx'))
  assert.match(etape, /api\.post\(`\/projects\/\$\{project\.id\}\/documents\/\$\{item\.completed_project_doc_id\}\/relu`, \{ relu \}\)\s*\} finally \{\s*await refresh\(\)/)
  assert.equal(etape.match(/onRelu=\{handleRelu\}/g)?.length, 2, 'formulaires et tableaux de prix')
  assert.match(etape, /\{done && item\.motif && <MenuElement onSelect=\{\(\) => relire\(false\)\}>/)
  const formulaires = sansCommentaires(lire('src/components/project/CandidatureSectionTemplates.tsx'))
  assert.match(formulaires, /\{onRelu && item\.motif && !item\.a_relire && <MenuElement onSelect=\{\(\) => \{ void relire\(false\) \}\}>/)
})
