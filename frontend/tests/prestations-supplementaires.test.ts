import assert from 'node:assert/strict'
import { test } from 'node:test'
import { prestationsImposees, type PrestationsImposees } from '@/lib/prestationsSupplementaires'
import { pointsAVerifier } from '@/lib/resumeAO'

const source = { document: 'RC.pdf', page: 6, excerpt: 'Chaque candidat doit chiffrer les prestations supplémentaires suivantes :' }
const dite = (value: PrestationsImposees) => prestationsImposees({ value, source })
const une = (code: string, nom: string | null = null) => ({ code, nom, lot: 'lot1' })

test('les prestations imposées sont nommées, et le règlement qui écarte l’offre muette le dit', () => {
  assert.deepEqual(dite({ prestations: [une('PSE 1', 'Reprise des bordures'), une('PSE 2')], ecartee: true }), {
    valeur: 'À chiffrer dans votre offre\u00a0: PSE 1 (Reprise des bordures), PSE 2.', precision: 'L’acheteur écarte une offre qui n’y répond pas.', source,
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

test('une variante que l’acheteur exige se dit à part, par son seul nom quand elle n’a pas de numéro', () => {
  const champs = { variantes_exigees: { value: { prestations: [une('Variante exigée', 'Garde-corps bois'), une('Variante 2', 'Sol souple')], ecartee: true }, source } }
  const [point] = pointsAVerifier(champs as Parameters<typeof pointsAVerifier>[0], null, [])
  assert.deepEqual([point.id, point.libelle, point.valeur], ['variantes-exigees', 'Variantes exigées', 'À chiffrer dans votre offre\u00a0: Garde-corps bois, Variante 2 (Sol souple).'])
  assert.equal(point.precision, 'L’acheteur écarte une offre qui n’y répond pas.')
})

test('des options que le règlement n’impose pas se disent à chiffrer à part, et l’offre reste valable sans elles', () => {
  const champs = { options: { value: { prestations: [une('Option 2', 'Bancs du vestiaire'), une('Option', 'Miroirs')], ecartee: false, libres: true }, source } }
  const [point] = pointsAVerifier(champs as Parameters<typeof pointsAVerifier>[0], null, [])
  assert.deepEqual([point.id, point.libelle, point.valeur, point.precision], ['options', 'Options', 'À chiffrer à part\u00a0: Option 2 (Bancs du vestiaire), Miroirs.',
    'D’après le règlement, une offre qui n’y répond pas reste valable.'])
  // celles que le règlement liste par leur numéro gardent leur nom
  const pse = { options: { value: { prestations: [une('PSE 1', 'Vernissage')], ecartee: false, libres: false }, source } }
  const [listee] = pointsAVerifier(pse as Parameters<typeof pointsAVerifier>[0], null, [])
  assert.deepEqual([listee.libelle, listee.valeur, listee.precision], ['Prestations supplémentaires (PSE)', 'À chiffrer à part\u00a0: PSE 1 (Vernissage).', undefined])
  assert.deepEqual(pointsAVerifier({ options: { value: null, source: null } } as Parameters<typeof pointsAVerifier>[0], null, []), [])
})
