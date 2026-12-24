// B1 — la pastille de la modale « Choisir une pièce du coffre-fort » ne dit « Prêt » que d'une pièce reconnue, et datée si elle
// doit l'être : c'est le serveur qui juge (services/vault_classifier.py), l'écran le répète avec la date de fin qu'il envoie.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { vaultValidityPill } from '@/lib/vault'
import { documentStatusBadge } from '@/components/common/StatusBadge'
import { textesAffiches } from './outils/textes'

test('une pièce à dater, ou pas encore rangée, reste à confirmer, en ambre', () => {
  for (const status of ['unverified', 'unclassified'] as const) {
    assert.deepEqual(vaultValidityPill({ status }), { label: 'Date de validité à confirmer', tone: 'attention' })
  }
})

test('une pièce prête : sa date de fin, saisie ou tirée de sa date d’émission ; un RIB n’en a pas', () => {
  assert.deepEqual(vaultValidityPill({ status: 'valid', valable_jusqu_au: '2027-03-01' }), { label: 'Prêt — valable jusqu’au 01/03/2027', tone: 'ok' })
  assert.deepEqual(vaultValidityPill({ status: 'valid', valable_jusqu_au: null }), { label: 'Prêt', tone: 'ok' })
  assert.equal(vaultValidityPill({ status: 'expiring_soon', valable_jusqu_au: '2026-11-10' }).label, 'Prêt — valable jusqu’au 10/11/2026')
  // tranche 4 : le jour où la date passe, la pièce est « À renouveler », en rouge, avec sa date de fin
  assert.deepEqual(vaultValidityPill({ status: 'expired', valable_jusqu_au: '2026-03-01' }), { label: 'À renouveler — fin de validité le 01/03/2026', tone: 'alert' })
  // la suivante est déjà là : plus rien à faire, plus de rouge
  assert.deepEqual(vaultValidityPill({ status: 'expired', valable_jusqu_au: '2026-03-01', remplacee: true }), { label: 'Remplacée — fin de validité le 01/03/2026', tone: 'neutral' })
  assert.equal(vaultValidityPill({ status: 'expiring_soon', valable_jusqu_au: '2026-11-10', remplacee: true }).tone, 'ok', 'encore valable, elle peut servir')
})

test('le coffre dit « À renouveler » pour une pièce expirée', () => {
  assert.equal(documentStatusBadge('expired').label, 'À renouveler')
})

test('la modale passe par la règle commune (aucun « Valide » écrit en dur)', () => {
  const textes = textesAffiches('src/components/project/VaultPickerModal.tsx').map((t) => t.texte.trim())
  assert.ok(!textes.includes('Valide') && !textes.includes('Prêt'), 'VaultPickerModal affiche encore un statut en dur')
})
