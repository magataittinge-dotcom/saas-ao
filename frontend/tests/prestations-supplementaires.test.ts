import assert from 'node:assert/strict'
import { test } from 'node:test'
import { prestationsImposees, type PrestationsImposees } from '@/lib/prestationsSupplementaires'
import { pointsAVerifier } from '@/lib/resumeAO'

const source = { document: 'RC.pdf', page: 6, excerpt: 'Chaque candidat doit chiffrer les prestations supplémentaires suivantes :' }
const dite = (value: PrestationsImposees) => prestationsImposees({ value, source })
const une = (code: string, nom: string | null = null) => ({ code, nom, lot: 'lot1' })

test('les prestations imposées sont nommées, et le règlement qui écarte l’offre muette le dit', () => {
  assert.deepEqual(dite({ prestations: [une('PSE 1', 'Reprise des bordures'), une('PSE 2')], ecartee: true }), {
    valeur: 'À chiffrer dans votre offre\u00a0: PSE 1 (Reprise des bordures), PSE 2.', precision: 'Le règlement écarte une offre qui n’y répond pas.', source,
  })
  assert.deepEqual(dite({ prestations: [], ecartee: false }), { valeur: 'Votre offre doit les chiffrer.', precision: undefined, source })
})

test('un règlement qui n’en impose pas n’en dit rien', () => {
  assert.equal(prestationsImposees({ value: null, source: null }), null)
  assert.equal(prestationsImposees(undefined), null)
})

test('elles sont dans « À vérifier avant de vous engager », avec leur passage', () => {
  const champs = { prestations_supplementaires: { value: { prestations: [une('PSE 1')], ecartee: false }, source } } as Parameters<typeof pointsAVerifier>[0]
  assert.deepEqual(pointsAVerifier(champs, null, []).map((p) => [p.id, p.libelle, p.source]), [['prestations', 'Prestations supplémentaires (PSE)', source]])
})
