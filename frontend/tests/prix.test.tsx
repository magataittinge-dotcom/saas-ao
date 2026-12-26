// 1.4 — Aucun conseil de prix, aucun chiffre sans source : seules les
// pondérations lues dans le règlement de consultation s'affichent.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ClerkProvider } from '@clerk/clerk-react'
import StepMemoire, { cartesPreparation } from '@/routes/project/StepMemoire'
import type { Project } from '@/types'
import { ecran } from './outils/ecran'
import { projet } from './outils/projetsFactices'
import { fichiersSource, lire, sansCommentaires } from './outils/sources'

test('avec une pondération du RC : le chiffre lu et sa source, rien d\'autre', () => {
  const [poids] = cartesPreparation(null, 50).filter((c) => c.libelle === 'Poids dans la note')
  assert.deepEqual([poids.valeur, poids.detail], ['50 %', 'Pondération hors prix relevée dans le règlement.'])
})

test('sans pondération dans le RC : aucun chiffre affiché', () => {
  const [poids] = cartesPreparation(null, 0).filter((c) => c.libelle === 'Poids dans la note')
  assert.deepEqual([poids.valeur, poids.detail], ['Non précisé', 'Le règlement ne donne pas de pondération.'])
})

const CLE = `pk_test_${Buffer.from('exemple.clerk.accounts.dev$').toString('base64')}`

test('un règlement qui classe ses critères sans les pondérer : leurs noms, dans son ordre, sans pourcentage', () => {
  const ecrit = (criteres_jugement: Project['criteres_jugement']) => ecran(
    <ClerkProvider publishableKey={CLE}><StepMemoire project={projet('a', { criteres_jugement })} /></ClerkProvider>, [[['memoire', 'a', undefined], null]],
  )
  const rediger = (c: Project['criteres_jugement']) => ecrit(c).match(/<h2[^>]*>Ce que le règlement note[\s\S]*?<\/ul>/)?.[0].replace(/<[^>]+>/g, '|').replace(/\|+/g, '|') ?? ''
  assert.equal(rediger([{ nom: 'Prix', poids: null, sous_criteres: [] }, { nom: 'Valeur technique', poids: null, sous_criteres: [] }]),
    '|Ce que le règlement note|Prix|Valeur technique|')
  assert.match(rediger([{ nom: 'Prix', poids: 40, sous_criteres: [] }, { nom: 'Valeur technique', poids: 60, sous_criteres: [] }]),
    /^\|Ce que le règlement note\|Prix · \|40\u00a0%\|Valeur technique · \|60\u00a0%\|$/)
  // la pondération ne se dit qu'à la carte du résumé ; sans critère relevé, la section ne s'affiche pas
  assert.equal(ecrit([{ nom: 'Prix', poids: 40, sous_criteres: [] }, { nom: 'Valeur technique', poids: 60, sous_criteres: [] }]).match(/pondération/gi)?.length, 1)
  assert.doesNotMatch(ecrit([]), /Ce que le règlement note/)
})

test('aucun conseil sur le prix ni moyenne inventée dans le code', () => {
  const interdits = [
    'ajustez votre offre', 'offre financière en priorité', 'Le prix domine', 'fera la différence',
    'moyenne constatée', "'60 %'", "'60 %'",
  ]
  for (const f of fichiersSource()) {
    const code = sansCommentaires(lire(f))
    for (const t of interdits) assert.ok(!code.includes(t), `${f} contient « ${t} »`)
  }
})
