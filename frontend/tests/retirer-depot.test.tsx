// Un formulaire ou un tableau de prix rempli se nomme, se relit et se retire là où il a été déposé : sur sa ligne. Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import StepVerification from '@/routes/project/StepVerification'
import type { ChecklistItem, Project } from '@/types'
import { ecran as dessiner } from './outils/ecran'
import { lire, sansCommentaires } from './outils/sources'

const ao = { id: 'ao', name: 'Groupe scolaire', status: 'en_cours', current_step: 4, completed_steps: { 3: true } } as unknown as Project
const ligne = (over: Partial<ChecklistItem>): ChecklistItem => ({
  id: 'l', project_id: 'ao', document_type_required: 'dpgf_template', source_kind: 'dce_template', status: 'manquant',
  document_group: 'workflow', details: 'Décomposition du prix (DPGF)', template_project_doc_id: 'trame', ...over,
})
const ecran = (items: ChecklistItem[]) => dessiner(<StepVerification project={ao} />, [[['checklist', 'ao'], items]])

test('un tableau de prix déposé porte son nom, se remplace, et se télécharge sous la forme où il a été déposé', () => {
  const vide = ecran([ligne({})])
  assert.match(vide, /aria-label="Déposer le tableau\u00a0: Décomposition du prix \(DPGF\)"/)
  assert.doesNotMatch(vide, /version déposée/)
  const depose = ecran([ligne({ status: 'present', jointe: true, completed_project_doc_id: 'rempli', depot_nom: 'DPGF_lot3_chiffrée.xlsx' })])
  assert.match(depose, />DPGF_lot3_chiffrée\.xlsx</)
  assert.match(depose, /aria-label="Remplacer\u00a0: Décomposition du prix \(DPGF\)"/)
  assert.match(depose, /aria-label="Autres actions pour Décomposition du prix \(DPGF\)"/)
  assert.match(depose, />Télécharger la version déposée</)
})

test('un tableau à relire garde le nom de la pièce ; pourquoi il l’est est dit dessous', () => {
  const html = ecran([ligne({ status: 'warning', completed_project_doc_id: 'rempli', depot_nom: 'DPGF_lot3.pdf', a_relire: true, motif: 'Le texte de ce PDF ne se lit pas : relisez-le avant le dépôt.' })])
  assert.match(html, />Décomposition du prix \(DPGF\)</)
  assert.match(html, />Le texte de ce PDF ne se lit pas\u00a0: relisez-le avant le dépôt\.</)
  assert.match(html, />Voir la version déposée</)
  // une ligne sans libellé (contrôlée avant que le motif ait sa place) porte le nom de son type
  assert.match(ecran([ligne({ details: undefined })]), />Tableau des prix \(DPGF\)</)
})

test('« Retirer » : dans le menu de la ligne, seulement quand un fichier y est déposé ; le bon fichier, et la liste relue même après un échec', () => {
  assert.match(sansCommentaires(lire('src/components/project/LigneARemplir.tsx')), /\{depot && <MenuElement onSelect=\{\(\) => setARetirer\('fichier'\)\}>Retirer le fichier déposé</)
  const code = sansCommentaires(lire('src/components/project/RetirerDepot.tsx'))
  assert.match(code, /api\.delete\(`\/projects\/\$\{item\.project_id\}\/documents\/\$\{item\.completed_project_doc_id\}`\)/)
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
  const prixRelu = prix({ status: 'present', jointe: true })
  assert.match(prixRelu, />Relu</)
  assert.match(prixRelu, /ligne 3 \(Bennes\)/)            // le fait reste écrit
  assert.doesNotMatch(prixRelu, /Je l’ai relu|Rempli et vérifié/)
})

test('« Je l’ai relu » vise le fichier, pas la ligne ; la liste se relit même après un refus ; l’inverse est dans le menu', () => {
  const code = sansCommentaires(lire('src/components/project/LigneARemplir.tsx'))
  assert.match(code, /api\.post\(`\/projects\/\$\{item\.project_id\}\/documents\/\$\{depot\}\/relu`, \{ relu \}\)\s*\} finally \{\s*await relire\(\)/)
  assert.match(code, /\{depot && item\.motif && !item\.a_relire && <MenuElement onSelect=\{\(\) => marquerRelu\(false\)\}>/)
})
