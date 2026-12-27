// Export après B7 : un formulaire déposé que le serveur dit « À relire » (ni raison sociale ni SIRET du profil dans son texte).
// La ligne porte le nom du formulaire, comme sur Pièces, et le motif du serveur en note ; la pièce part dans le ZIP, elle est
// comptée à part (« N à relire »), jamais avec « à joindre » ni sous « Aucune pièce n'est encore jointe ». Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { notePiece, titrePiece } from '@/routes/project/StepExport'
import { nomPiece } from '@/lib/nomsPieces'
import { espacesFr } from '@/lib/espacesFr'
import { phraseAVerifier, phraseHorsDossier } from '@/lib/exportDossier'
import { cartesPieces, comptesDetailles, phraseComptesUtiles } from '@/lib/resumePieces'
import { lire, sansCommentaires } from './outils/sources'

const MOTIF = 'Renseignez votre raison sociale ou votre SIRET dans « Mon entreprise » : Synorix pourra relire ce formulaire.'
const dc2 = {
  document_type_required: 'dc2_template', source_kind: 'dce_template', status: 'warning', details: 'DC2 — Déclaration du candidat',
  motif: MOTIF, a_relire: true, jointe: true,
}

test('la ligne d’un formulaire « À relire » porte le nom du formulaire, comme sur Pièces ; le motif en note', () => {
  assert.equal(titrePiece(dc2), nomPiece('dc2_template', null))
  assert.equal(titrePiece(dc2), 'Déclaration du candidat (DC2)')
  assert.equal(notePiece(dc2), espacesFr(MOTIF))
  assert.doesNotMatch(titrePiece(dc2), /Renseignez/)
})

test('un formulaire prêt : son nom, pas de note ; une pièce du coffre garde son libellé', () => {
  assert.equal(titrePiece({ ...dc2, status: 'present', a_relire: false, details: null }), 'Déclaration du candidat (DC2)')
  assert.equal(notePiece({ ...dc2, status: 'present', a_relire: false, motif: null }), null)
  const coffre = { document_type_required: 'urssaf', source_kind: 'vault', status: 'manquant', details: 'Attestation de vigilance URSSAF' }
  assert.equal(titrePiece(coffre), 'Attestation de vigilance URSSAF')
  assert.equal(notePiece(coffre), null)
})

// ── Les comptes de l'Export ─────────────────────────────────────────────────
const coffre = { id: 'c1', document_type_required: 'urssaf', source_kind: 'vault', status: 'manquant', document_group: 'fournir', details: null }
const dc1 = { id: 'f1', document_type_required: 'dc1_template', source_kind: 'dce_template', status: 'manquant', document_group: 'completer', details: null }
const dc2ARelire = { id: 'f2', ...dc2, document_group: 'completer' }
const pret = { id: 'p1', document_type_required: 'kbis', source_kind: 'vault', status: 'present', jointe: true, document_group: 'fournir', details: null }

test('Export : une pièce « À relire » est comptée à part, jamais avec « à joindre » ; elle part dans le dossier', () => {
  const c = comptesDetailles([coffre, dc1, dc2ARelire], null)
  assert.deepEqual({ pretes: c.pretes, aJoindre: c.aJoindre, aRelire: c.aRelire }, { pretes: 0, aJoindre: 2, aRelire: 1 })
  assert.equal(phraseHorsDossier(c), '2 pièces à joindre. Elles ne seront pas dans le dossier.')
  assert.equal(phraseAVerifier(c), '1 formulaire à relire avant le dépôt. Il part dans le dossier tel que vous l’avez déposé.')
})

test('Export : les phrases disent juste (« N à relire », il part dans le dossier)', () => {
  const dire = (aRelire: number, tableaux = { total: 0, aRemplir: 0, aRelire: 0 }) => phraseAVerifier({ ...comptesDetailles([], null), aRelire }, tableaux)
  assert.equal(dire(0), null)
  assert.equal(dire(1), '1 formulaire à relire avant le dépôt. Il part dans le dossier tel que vous l’avez déposé.')
  assert.equal(dire(2), '2 formulaires à relire avant le dépôt. Ils partent dans le dossier tels que vous les avez déposés.')
  // un tableau de prix à relire se compte avec eux, et se nomme
  assert.equal(dire(0, { total: 2, aRemplir: 1, aRelire: 1 }), '1 tableau de prix à relire avant le dépôt. Il part dans le dossier tel que vous l’avez déposé.')
  assert.equal(dire(1, { total: 2, aRemplir: 0, aRelire: 2 }),
    '1 formulaire et 2 tableaux de prix à relire avant le dépôt. Ils partent dans le dossier tels que vous les avez déposés.')
})

test('résumé des pièces : « À relire » a sa case et son compte, hors de « À joindre »', () => {
  const pieces = [coffre, dc1, dc2ARelire, pret]
  const c = comptesDetailles(pieces, null)
  assert.deepEqual({ pretes: c.pretes, aJoindre: c.aJoindre, aRelire: c.aRelire, total: c.total }, { pretes: 1, aJoindre: 2, aRelire: 1, total: 4 })
  assert.equal(phraseComptesUtiles(c), '1 prête · 2 à joindre · 1 à relire')
  const cartes = cartesPieces(pieces, null)
  const relire = cartes.find((k) => k.libelle === 'À relire')
  assert.equal(relire?.valeur, '1')
  assert.equal(cartes.find((k) => k.libelle === 'À joindre')?.valeur, '2')
  // sans formulaire à relire, pas de case vide
  assert.equal(cartesPieces([coffre, pret], null).some((k) => k.libelle === 'À relire'), false)
})

test('l’écran Export prend les comptes de l’étape Pièces, et « Aucune pièce n’est encore jointe » du contenu du dossier', () => {
  const src = sansCommentaires(lire('src/routes/project/StepExport.tsx'))
  assert.match(src, /\{ pieces: comptes, tableaux \} = comptesDuDossier\(detail\.checklist_items, echeance\)/)
  assert.match(src, /phraseHorsDossier\(comptes, tableaux\), phraseAVerifier\(comptes, tableaux\)/)
  assert.match(src, /detail\.pieces_zip\.every\(\(p\) => SANS_ELLE\.has\(p\.genre\)\)/)
  assert.match(src, /SANS_ELLE = new Set\(\['memoire', 'planning', 'note', 'cadre', 'acheteur'\]\)/)
  assert.match(src, /notePiece\(item\)/)
})
