// B8 — avant la rédaction, le plan dit « N parties » et, SEULEMENT si Synorix l'a relevée, la limite de pages du dossier
// avec sa source (services/limite_pages.py ; la même que Rédiger, la relecture et l'export).
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { carteLimite, type LimitePages } from '@/lib/longueurMemoire'
import { lire, sansCommentaires } from './outils/sources'

const limite = (plus: Partial<LimitePages> = {}): LimitePages => ({ pages: 20, conseil: false, precision: '', source: null, ...plus })

test('une limite relevée : « Limite de pages : 20 pages », sa source et « Voir dans le dossier »', () => {
  const vus: unknown[] = []
  const carte = carteLimite(limite({ source: { type: 'exigence', id: 'e1', document: 'RC', page: 7 } }), (s) => vus.push(s))
  assert.equal(carte.libelle, 'Limite de pages')
  assert.equal(carte.valeur, '20 pages')
  assert.equal(carte.detail, undefined)
  assert.equal(carte.source?.libelle, 'RC · page 7')
  carte.source?.onVoir?.()
  assert.deepEqual(vus, [{ type: 'exigence', id: 'e1', document: 'RC', page: 7 }])
})

test('ce qui ne compte pas se lit sous la limite ; une longueur conseillée ne se dit pas une limite', () => {
  assert.equal(carteLimite(limite({ precision: 'hors page de garde et sommaire' })).detail, 'Hors page de garde et sommaire')
  const conseillee = carteLimite(limite({ conseil: true, precision: 'annexes comprises' }))
  assert.deepEqual([conseillee.libelle, conseillee.valeur, conseillee.detail], ['Longueur conseillée', '20 pages', 'Annexes comprises'])
})

test('une limite sans source lisible : la limite, sans lien', () => {
  const carte = carteLimite(limite({ pages: 1 }), () => {})
  assert.equal(carte.valeur, '1 page')
  assert.equal(carte.source, undefined)
  assert.equal(carteLimite(limite({ source: { document: null, page: null } }), () => {}).source, undefined)
})

test('aucune limite relevée : l’écran dit ce que Synorix a lu, jamais ce que le règlement « ne fixe pas »', () => {
  const carte = carteLimite(null)
  assert.equal(carte.libelle, 'Longueur')
  assert.equal(carte.valeur, 'Libre')
  assert.equal(carte.detail, 'Aucune limite de pages relevée dans le dossier.')
  assert.equal(carte.source, undefined)
})

test('l’écran du plan passe par cette fonction, avec l’ouverture de la source', () => {
  assert.match(sansCommentaires(lire('src/routes/project/StepPlan.tsx')), /carteLimite\(vue\.limite_pages, voir\)/)
})
