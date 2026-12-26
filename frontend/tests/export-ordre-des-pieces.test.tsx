// Le règlement d'un vrai dossier (bâtiment, neuf lots) demandait une déclaration au dépôt et vingt pièces au candidat retenu : à l'écran
// Exporter, la seule à joindre venait après les cas particuliers, et « Pour l'attribution » faisait trois rangées.
import assert from 'node:assert/strict'
import { test } from 'node:test'

import { rangerParEtat } from '@/lib/resumePieces'

const piece = (nom: string, plus: Record<string, unknown> = {}) => ({ nom, status: 'manquant', phase: 'depot', obligation: 'obligatoire', ...plus })
const jointe = { status: 'present', jointe: true }

test('ce que le dépôt attend d’abord, l’attribution à la fin, chaque état une fois', () => {
  const pieces = [
    piece('Traduction', { obligation: 'si_concerne' }),
    piece('DC2', { phase: 'attribution' }),
    piece('Kbis', { phase: 'attribution', ...jointe, valable_jusqu_au: '2027-03-06' }),
    piece('Références', { obligation: 'facultatif', ...jointe }),
    piece('Décennale', { phase: 'attribution', status: 'warning', jointe: true }),
    piece('Attestation fiscale', { ...jointe, valable_jusqu_au: '2027-01-02' }),
    piece('Attestation de visite', { obligation: 'facultatif' }),
    piece('RC professionnelle', jointe),
    piece('Déclaration sur l’honneur'),
  ]
  assert.deepEqual(rangerParEtat(pieces, '2027-02-15').map((g) => [g.statut.mot, g.pieces.map((p) => [p.item.nom, p.validite])]), [
    ['À joindre', [['Déclaration sur l’honneur', null]]],
    ['À renouveler avant le dépôt', [['Attestation fiscale', 'valable jusqu’au 02/01/2027']]],
    ['Prêt', [['Références', null], ['RC professionnelle', null]]],
    ['Si concerné', [['Traduction', null]]],
    ['Facultatif', [['Attestation de visite', null]]],
    ['Pour l’attribution — à préparer', [['DC2', null], ['Décennale', 'date de validité à confirmer']]],
    ['Prêt pour l’attribution', [['Kbis', 'valable jusqu’au 06/03/2027']]],
  ])
})
