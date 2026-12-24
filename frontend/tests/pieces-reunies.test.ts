// Un fichier qui réunit plusieurs pièces (« CCP.pdf », « DCE.pdf ») : l'écran en connaît le contenu, comme le serveur.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { faitsDepot } from '@/lib/depotDossier'
import { trouverPieceCitee } from '@/lib/pieceCitee'
import { optionsType, reunit } from '@/lib/typesPieces'
import { lire } from './outils/sources'

test('l’écran et le serveur s’accordent sur ce que chaque fichier réunit', () => {
  const serveur = lire('../backend/models/project.py')
  const noms = Object.fromEntries([...serveur.matchAll(/^(TYPE_\w+) = "(\w+)"/gm)].map((m) => [m[1], m[2]]))
  const table = serveur.match(/^PIECES_REUNIES = \{(.+)\}$/m)?.[1] ?? ''
  const reunies = [...table.matchAll(/(TYPE_\w+): \(([^)]+)\)/g)].map((m) => [noms[m[1]], [...m[2].matchAll(/"(\w+)"/g)].map((p) => p[1])] as const)
  assert.deepEqual(reunies.map(([type]) => type), ['ccp', 'pieces_reunies'])
  for (const [type, pieces] of reunies) {
    assert.deepEqual(['rc', 'ccap', 'cctp', 'plan', type].filter((piece) => reunit(type, piece)), pieces)
    assert.ok(optionsType('autre').some((o) => o.value === type), 'le client peut le choisir')
  }
  assert.ok(!reunit('rc', 'rc') && !reunit('additif', 'additif'))
})

test('au dépôt : les pièces qu’un fichier réunit sont reconnues', () => {
  const docs = (...types: string[]) => types.map((type) => ({ type, file_size: 0 })) as never[]
  assert.equal(faitsDepot(docs('pieces_reunies')), '1 fichier. Synorix a reconnu le règlement, les clauses administratives et les clauses techniques.')
  assert.equal(faitsDepot(docs('ccp', 'plan')), '2 fichiers. Synorix a reconnu les clauses administratives et les clauses techniques.')
})

test('« Voir dans le dossier » ouvre le fichier qui réunit la pièce citée, à défaut d’un fichier à elle seule', () => {
  const pieces = [{ type: 'plan', file_name: 'Plans.pdf' }, { type: 'ccp', file_name: 'CCP.pdf' }, { type: 'pieces_reunies', file_name: 'DCE.pdf' }]
  const citee = (source: string, liste = pieces) => trouverPieceCitee(source, liste)?.file_name
  assert.deepEqual([citee('RC p. 4'), citee('règlement de consultation'), citee('CCAP'), citee('CCTP p. 12')], ['DCE.pdf', 'DCE.pdf', 'CCP.pdf', 'CCP.pdf'])
  assert.deepEqual([citee('DPGF'), citee('Plan de masse')], [undefined, undefined])
  assert.equal(citee('CCTP', [...pieces, { type: 'cctp', file_name: 'Cahier technique.pdf' }]), 'Cahier technique.pdf')
})
