// La date d'une pièce se donne depuis la liste des pièces : la ligne « Date de validité à confirmer » porte le geste qui la confirme.
// Et chaque type du coffre-fort a son nom, sa rubrique et sa règle de date. Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import CandidatureSectionVault from '@/components/project/CandidatureSectionVault'
import { CATEGORY_TYPES, classementPropose, consigneDates, DOC_TYPE_LABELS, piecesProposees, typeConnu } from '@/lib/vault'
import type { ChecklistItem, Document, DocumentType } from '@/types'
import { ecran } from './outils/ecran'
import { lire, sansCommentaires } from './outils/sources'

const ligne = (over: Partial<ChecklistItem>): ChecklistItem => ({
  id: 'l', project_id: 'ao', document_type_required: 'urssaf', source_kind: 'vault', document_group: 'fournir', details: 'Attestation de vigilance',
  status: 'present', jointe: true, linked_document_id: 'd', piece_nom: 'vigilance.pdf', ...over,
})
const gestes = (over: Partial<ChecklistItem>) => {
  const html = ecran(<CandidatureSectionVault items={[ligne(over)]} onPickFromVault={() => {}} />)
  return [...html.matchAll(/<button[^>]*aria-label="([^"]*)"[^>]*>([^<]*)<\/button>/g)].map(([, nom, texte]) => [nom, texte])
}
const piece = (id: string, type: DocumentType, category: Document['category'] = 'qualifications') => ({ id, type, category, file_name: `${id}.pdf` }) as Document

test('chaque ligne porte le geste qui la fait avancer, et le nomme avec sa pièce', () => {
  const avec = (geste: string) => [[`${geste}\u00a0: Attestation de vigilance`, geste]]
  assert.deepEqual(gestes({ status: 'warning' }), avec('Indiquer la date'))
  assert.deepEqual(gestes({ status: 'warning', phase: 'attribution' }), avec('Indiquer la date'), 'demandée à l’attribution : sa date se donne aussi')
  assert.deepEqual(gestes({ valable_jusqu_au: '2027-03-01' }), avec('Remplacer'))
  assert.deepEqual(gestes({ valable_jusqu_au: '2027-03-01', phase: 'attribution' }), avec('Remplacer'))
  assert.deepEqual(gestes({ signature_required: true }), avec('Remplacer'))
  assert.deepEqual(gestes({ status: 'expire', jointe: false, valable_jusqu_au: '2026-09-30' }), avec('Choisir'))
  assert.deepEqual(gestes({ status: 'manquant', jointe: false, linked_document_id: undefined }), avec('Choisir'))
})

test('sous les dates : celle qui suffit, et combien de temps Synorix compte', () => {
  assert.equal(consigneDates('kbis', '', ''), 'La date d’émission suffit\u00a0: Synorix compte 3 mois à partir de ce jour.')
  assert.equal(consigneDates('chiffre_affaires', '2026-12-01', ''), 'Synorix compte un an à partir de la date d’émission.')
  assert.equal(consigneDates('decennale', '2026-01-01', ''), 'Sans date de fin, la validité de la pièce reste à confirmer.')
  assert.equal(consigneDates('rib', '', ''), 'Cette pièce n’a pas de date de fin\u00a0: elle est prête sans date.')
  for (const sansRien of [consigneDates('decennale', '', '2027-01-31'), consigneDates('kbis', '2026-12-01', '2027-01-31'), consigneDates('autre', '', '')]) assert.equal(sansRien, null)
})

test('une pièce pas encore rangée l’est sous le type que la ligne demande ; une pièce rangée ne bouge pas', () => {
  const aRanger = piece('x', 'autre', 'unclassified')
  assert.deepEqual(classementPropose(aRanger, 'kbis'), { type: 'kbis', category: 'documents_legaux' })
  assert.deepEqual(classementPropose(aRanger, 'qualibat_rge'), { type: 'qualibat', category: 'qualifications' })
  assert.deepEqual(classementPropose(aRanger, 'attestation_visite'), { type: 'autre', category: 'autres' })
  assert.deepEqual(classementPropose(aRanger), { type: 'urssaf', category: 'attestations_sociales_fiscales' })
  assert.deepEqual(classementPropose(piece('y', 'rge'), 'urssaf'), { type: 'rge', category: 'qualifications' })
})

test('« Choisir » une qualification propose d’abord Qualibat et RGE', () => {
  const coffre = [piece('caces', 'caces'), piece('qualibat', 'qualibat'), piece('rge', 'rge')]
  const ids = ({ duType, autres }: ReturnType<typeof piecesProposees>) => [duType, autres].map((l) => l.map((d) => d.id))
  assert.deepEqual(ids(piecesProposees(coffre, 'qualibat_rge', '')), [['qualibat', 'rge'], ['caces']])
  assert.deepEqual(ids(piecesProposees(coffre, 'caces', ' RGE ')), [[], ['rge']])
})

test('« Choisir » une pièce que le coffre-fort ne sait pas ranger propose d’abord celles dont le nom ressemble', () => {
  const nommee = (nom: string, type: DocumentType = 'autre') => ({ ...piece(nom, type), file_name: nom })
  const coffre = [nommee('decennale-1.jpg', 'decennale'), nommee('Déclaration de l’outillage, du matériel .pdf'), nommee('Attestation sur l’honneur relative à l’e.pdf'),
    nommee('Diplômes et titres.pdf'), nommee('Titres.pdf'), nommee('Attestation d’assurance RC professionnel.pdf', 'rc_civile')]
  const proches = (demande: string, nom: string) => piecesProposees(coffre, demande, '', nom).duType.map((d) => d.file_name)
  assert.deepEqual(proches('moyens_materiels', 'Déclaration de l’outillage, du matériel et de l’équipement technique'), ['Déclaration de l’outillage, du matériel .pdf'])
  assert.deepEqual(proches('autre', 'Titres d’études et professionnels'), ['Diplômes et titres.pdf', 'Titres.pdf'])
  assert.deepEqual(proches('autre', 'Attestation de visite'), [])
  assert.deepEqual(proches('decennale', 'Attestation d’assurance décennale'), ['decennale-1.jpg'])
  assert.equal(piecesProposees(coffre, 'autre', '', 'Attestation de visite').autres.length, coffre.length)
  assert.deepEqual(['decennale', 'qualibat_rge', 'autre', 'moyens_materiels'].map(typeConnu), [true, true, false, false])
})

test('aucun type du coffre-fort ne montre sa clé', () => {
  for (const type of Object.values(CATEGORY_TYPES).flat()) assert.ok(DOC_TYPE_LABELS[type] && !/^[a-z_]+$/.test(DOC_TYPE_LABELS[type]), type)
})

test('une date mal écrite marque son champ, et ne part pas comme une date vide', () => {
  const champ = sansCommentaires(lire('src/components/ui/champ.tsx')).split('export function ChampDate')[1].split('export ')[0]
  assert.ok(champ.indexOf('{...props}') < champ.indexOf('aria-invalid={fausse'), 'GroupeChamp passe toujours la clé : la sienne ne doit pas l’emporter')
  assert.match(sansCommentaires(lire('src/components/vault/ClassifyDocumentModal.tsx')), /querySelector\('\[aria-invalid="true"\]'\)/)
})
