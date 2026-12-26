// Une pièce que l'entreprise ajoute elle-même à la liste : ce que Synorix n'a pas relevé, ou ce qu'elle joint de plus. Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import CandidatureSectionTemplates from '@/components/project/CandidatureSectionTemplates'
import PiecesAjoutees, { AjoutDePiece } from '@/components/project/PiecesAjoutees'
import { suite } from '@/components/project/RetirerPiece'
import { estAjoutee, nomARemplir } from '@/lib/nomsPieces'
import type { ChecklistItem } from '@/types'
import { ecran } from './outils/ecran'
import { lire } from './outils/sources'

const piece = (over: Partial<ChecklistItem>): ChecklistItem => ({
  id: 'a1', project_id: 'ao', document_type_required: 'ajout_offre', source_kind: 'dce_template', status: 'manquant', document_group: 'completer',
  details: 'Planning', ...over,
})
const section = (items: ChecklistItem[]) => ecran(<PiecesAjoutees projectId="ao" lot="lot1" items={items} onPickFromVault={() => {}} />)

test('sans pièce ajoutée : à quoi elle sert et le geste, pas de liste vide', () => {
  const html = section([])
  assert.match(html, />Pièces que vous ajoutez</)
  assert.match(html, /Ajouter une pièce<\/button>/)
  assert.doesNotMatch(html, /data-liste-pieces/)
})

test('un fichier et une pièce du coffre-fort : la ligne de chacun, sous le nom donné', () => {
  const html = section([piece({}), piece({ id: 'a2', document_type_required: 'ajout_candidature', source_kind: 'vault', document_group: 'fournir', details: 'Certificat Qualibat' })])
  assert.match(html, />Planning<\/p>[\s\S]*Ajoutée par vous[\s\S]*aria-label="Déposer le fichier\s: Planning"/)
  assert.match(html, />Certificat Qualibat<\/p>[\s\S]*aria-label="Choisir\s: Certificat Qualibat"/)
  // le menu ne se dessine pas ici : ses deux lignes portent le geste de retrait
  assert.match(html, /Autres actions pour Planning/)
  assert.match(lire('src/components/project/LigneARemplir.tsx'), /onRetirer=\{ajoutee \? \(\) => setARetirer\('piece'\) : undefined\}/)
  assert.match(lire('src/components/project/CandidatureSectionVault.tsx'), /onRetirer=\{estAjoutee\(item\) \? \(\) => setARetirer\(true\) : undefined\}/)
})

test('le nom est celui que l’entreprise donne, même d’un seul mot ; un formulaire garde son nom usuel', () => {
  assert.equal(nomARemplir(piece({ details: 'DC1' })), 'DC1')
  assert.equal(nomARemplir(piece({ document_type_required: 'autre', details: 'Plan d’action environnemental (PAE)' })), 'Plan d’action environnemental (PAE)')
  assert.equal(nomARemplir(piece({ document_type_required: 'dc1_template', details: 'Le DC1 du dossier' })), 'Lettre de candidature (DC1)')
  assert.deepEqual([estAjoutee(piece({})), estAjoutee(piece({ document_type_required: 'autre' }))], [true, false])
})

test('le dialogue : un nom, un côté du dossier, puis d’où vient le fichier ; rien ne part sans nom', () => {
  const html = ecran(<AjoutDePiece projectId="ao" lot="lot1" onFini={() => {}} onPickFromVault={() => {}} />)
  assert.match(html, /Nom de la pièce/)
  assert.match(html, /value="offre"[^>]*checked=""|checked=""[^>]*value="offre"/)
  assert.match(html, /Avec la candidature/)
  for (const geste of ['Choisir au coffre-fort', 'Déposer un fichier']) assert.match(html, new RegExp(`<button[^>]*disabled=""[^>]*>(?:(?!</button>)[\\s\\S])*${geste}`), geste)
})

test('retirer : ce que devient le fichier est dit', () => {
  assert.match(suite({ depot_nom: 'planning.pdf' }), /planning\.pdf\s», sera effacé/)
  assert.match(suite({ linked_document_id: 'd1' }), /reste dans votre coffre-fort/)
  assert.match(suite({}), /Aucun fichier/)
})

test('l’étape Pièces ne la range pas aussi dans les familles du règlement', () => {
  const ecranPieces = lire('src/routes/project/StepVerification.tsx')
  assert.match(ecranPieces, /items\.filter\(\(i\) => !estAjoutee\(i\)\)/)
  assert.match(ecranPieces, /estAjoutee\(pickerItem\) \? 'autre'/)      // son nouveau fichier entre au coffre-fort sous un type qui existe
})

test('tableau de prix : le format que le règlement demande se lit sur sa ligne', () => {
  const dpgf = piece({ document_type_required: 'dpgf_template', document_group: 'workflow', details: 'DPGF', source_in_rc: 'La DPGF - sous format xls et pdf' })
  const html = (item: ChecklistItem) => ecran(<CandidatureSectionTemplates items={[item]} />)
  assert.match(html(dpgf), /Lu dans le dossier\s: «\sLa DPGF - sous format xls et pdf\s»/)
  assert.doesNotMatch(html({ ...dpgf, source_in_rc: 'La DPGF complétée' }), /Lu dans le dossier/)
  assert.doesNotMatch(html({ ...dpgf, document_type_required: 'dc1_template', document_group: 'completer', details: 'DC1' }), /Lu dans le dossier/)
})
