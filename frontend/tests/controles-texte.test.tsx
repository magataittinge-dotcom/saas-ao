// « Contrôles du texte » : les références cherchées dans le mémoire, quand il a une partie pour elles.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ecran } from './outils/ecran'
import ControlesTexte, { type ControleReferences } from '@/components/memoire/ControlesTexte'

const VOIRIE = { id: 'r1', intitule: 'Réfection de la rue des Écoles' }
const lu = (references: ControleReferences) => ecran(<ControlesTexte references={references} breves={null} onAller={() => undefined} />, [])
  .replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ')

test('un mémoire sans partie « Références chantiers » le dit, sans lister ce qui n’y figure pas', () => {
  const texte = lu({ partie: false, retrouvees: [], nonRetrouvees: [VOIRIE] })
  assert.match(texte, /Ce mémoire n’a pas de partie « Références chantiers »/)
  assert.doesNotMatch(texte, /rue des Écoles|retrouvées/)
})

test('sinon, chacune est cherchée ; et de même si le texte en cite une ailleurs', () => {
  assert.match(lu({ partie: true, retrouvees: [], nonRetrouvees: [VOIRIE] }), /Votre référence n’est pas citée dans le texte.*rue des Écoles » n’y figure pas/)
  assert.match(lu({ partie: false, retrouvees: [VOIRIE], nonRetrouvees: [] }), /Votre référence est citée dans le texte/)
  assert.match(lu({ partie: false, retrouvees: [VOIRIE], nonRetrouvees: [{ id: 'r2', intitule: 'Parc' }] }), /1 de vos 2 références retrouvées.*Parc » n’y figure pas/)
})
