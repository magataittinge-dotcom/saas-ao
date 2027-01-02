// Les heures d'insertion que le marché impose, dites avant de décider. Lecture : backend/services/insertion_sociale.py.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { heuresInsertion, type HeuresInsertion } from '@/lib/insertionSociale'
import { pointsAVerifier } from '@/lib/resumeAO'

const source = { document: 'CCAP.pdf', page: 26, excerpt: 'Le nombre d’heures d’insertion est de 280 heures.' }
const dite = (value: HeuresInsertion) => heuresInsertion({ value, source })?.valeur.replace(/\s/g, ' ')

test('combien d’heures, ou quelle part, quand le dossier le dit', () => {
  assert.equal(dite({ heures: 280 }), '280 heures de travail à confier à des personnes en insertion.')
  assert.equal(dite({ heures: 1150 }), '1 150 heures de travail à confier à des personnes en insertion.')
  assert.equal(dite({ part: '7,5' }), '7,5 % des heures de travail à confier à des personnes en insertion.')
  assert.equal(dite({ stage: 35 }), 'Un stagiaire en parcours d’insertion est à accueillir pendant 35 heures.')
  assert.equal(dite({}), 'Des heures de travail sont à confier à des personnes en insertion. Leur nombre reste à vérifier dans le dossier.')
  assert.equal(dite({ cite: false }), 'Des heures d’insertion sont fixées lot par lot ; le vôtre n’est pas dans la liste.')
})

test('rien d’imposé, ou une analyse d’avant ce champ : rien n’est dit', () => {
  assert.equal(heuresInsertion({ value: null, source: null }), null)
  assert.deepEqual(pointsAVerifier({} as Parameters<typeof pointsAVerifier>[0], null, []), [])
})

test('dans « À vérifier avant de vous engager », avec son passage', () => {
  const [point] = pointsAVerifier({ insertion: { value: { part: '5' }, source } } as Parameters<typeof pointsAVerifier>[0], null, [])
  assert.deepEqual([point.id, point.libelle, point.source], ['insertion', 'Clause d’insertion', source])
  assert.match(point.precision ?? '', /intérim d’insertion/)
})

test('un plancher d’heures n’est pas leur nombre', () => {
  assert.equal(heuresInsertion({ value: { heures: 35, plancher: true }, source })?.valeur,
    'Des heures de travail sont à confier à des personnes en insertion. L’acheteur en fixe le nombre\u00a0: 35\u00a0au moins.')
})
