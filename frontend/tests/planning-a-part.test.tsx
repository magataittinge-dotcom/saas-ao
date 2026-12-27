// Le planning que le règlement demande à part du mémoire : Synorix l'écrit dans son propre fichier (backend/services/planning_remis.py).
import { test } from 'node:test'
import assert from 'node:assert/strict'
import StepExport from '@/routes/project/StepExport'
import StepVerification from '@/routes/project/StepVerification'
import type { Project } from '@/types'
import { ecran } from './outils/ecran'

const ao = { id: 'ao', name: 'Groupe scolaire', status: 'en_cours', current_step: 7, completed_steps: { 3: true }, dossier_lu: true } as unknown as Project
const ligne = (type: string, plus: object = {}) => ({ id: type, project_id: 'ao', document_type_required: type, status: 'non_applicable', document_group: 'synorix', details: 'Planning détaillé', phase: 'depot', ...plus })
const pieces = (l: object) => ecran(<StepVerification project={ao} />, [[['checklist', 'ao'], [l]]])

test('« Pièces » dit où il part, et comment donner le sien', () => {
  const phrase = /Dans son propre fichier, d’après le calendrier de votre mémoire\. Le vôtre prend sa place si vous l’ajoutez avec «\sAjouter une pièce\s»\./
  assert.match(pieces(ligne('planning')), phrase)
  assert.match(pieces(ligne('planning')), />Planning détaillé</)
  assert.doesNotMatch(pieces(ligne('planning', { phase: 'attribution' })), /Dans son propre fichier/)
  assert.doesNotMatch(pieces(ligne('memoire_technique')), /Dans son propre fichier/)
  assert.match(pieces(ligne('extrait_memoire', { details: 'Note environnementale' })),
    />Note environnementale<[\s\S]*Dans son propre fichier, avec ce qu’en dit votre mémoire\. Le vôtre prend sa place si vous l’ajoutez sous le même nom avec «\sAjouter une pièce\s»\./)
})

test('« Déposer » : il ne vaut pas pièce jointe par l’entreprise, et se nomme avec le mémoire', () => {
  const contenu = (...genres: string[]) => ecran(<StepExport project={ao} />, [[['export-detail', 'ao'], {
    compliance_total: 0, compliance_confirmed: 0, compliance_with_source: 0, checklist_total: 1, checklist_present: 0, has_memoire: true, compliance_items: [],
    checklist_items: [{ id: 'k', document_type_required: 'kbis', status: 'manquant', details: 'Extrait Kbis', source_kind: 'vault', document_group: 'fournir', lot: null }],
    project_documents: [], naming_convention: null, pieces_zip: genres.map((genre, i) => ({ dossier: '02_Offre', nom: `0${i + 1}_${genre}.pdf`, genre, document_projet_id: null })),
    memoire_info: { version: 1, pages: 12, sections_count: 9, generated_at: '2026-12-24T08:00:00Z', passages_a_completer: 0, depassement: null },
  }]])
  const dit = (html: string) => /le dossier ne contient que ([^<]*?)\. /.exec(html)?.[1]
  assert.equal(dit(contenu('memoire')), 'le mémoire technique')
  assert.equal(dit(contenu('memoire', 'planning')), 'le mémoire technique et le planning')
  assert.equal(dit(contenu('memoire', 'planning', 'cadre')), 'le mémoire technique, le planning et les documents de l’acheteur')
  assert.equal(dit(contenu('memoire', 'planning', 'note')), 'le mémoire technique, le planning et la note demandée à part')
  assert.equal(dit(contenu('memoire', 'note', 'note')), 'le mémoire technique et les notes demandées à part')
  assert.equal(dit(contenu('memoire', 'acheteur')), 'le mémoire technique et les documents de l’acheteur')
  assert.equal(dit(contenu('memoire', 'coffre')), undefined)
})
