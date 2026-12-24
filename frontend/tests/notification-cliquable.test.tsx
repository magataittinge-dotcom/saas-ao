// Une notification mène à la page dont elle parle, et un lien ouvert sans être connecté y ramène après la connexion.
// Vu le 24/12/2026 : « AO École, remise demain » ne s'ouvrait pas ; le lien d'un e-mail finissait sur l'accueil.
// Les deux gestes sont joués dans un vrai navigateur par e2e/parcours.mjs.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { LigneNotification } from '@/components/layout/NotificationBell'
import { CLE_RETOUR, garderRetour } from '@/lib/sessionExpiree'
import { lire, sansCommentaires } from './outils/sources'

const NOTE = { id: 'n1', type: 'deadline_j1', titre: 'AO École — remise demain', corps: 'Demain à 12h00.', read: false, created_at: '2026-03-10T05:00:00' }
const ligne = (lien: string | null) => renderToStaticMarkup(
  <MemoryRouter><LigneNotification n={{ ...NOTE, lien }} onOuvrir={() => {}} /></MemoryRouter>)

test('une notification qui a une page est un lien vers elle ; sans page, un bouton', () => {
  assert.match(ligne('/projects/abc/memoire'), /^<a [^>]*href="\/projects\/abc\/memoire"/)
  assert.match(ligne(null), /^<button type="button"/)
  for (const lien of ['/vault', null]) assert.ok(ligne(lien).includes('AO École — remise demain') && ligne(lien).includes('Demain à 12h00.'))
})

test('jamais un lien hors de l’appli, même si le serveur en rendait un', () => {
  for (const lien of ['https://pirate.example', '//pirate.example', 'javascript:alert(1)', '/%2F%2Fpirate.example', '']) {
    assert.match(ligne(lien), /^<button /, lien)
  }
})

function stockage() {
  const m = new Map<string, string>()
  return { getItem: (c: string) => m.get(c) ?? null, setItem: (c: string, v: string) => { m.set(c, v) }, removeItem: (c: string) => { m.delete(c) } }
}

test('la page demandée sans être connecté est gardée pour après la connexion, si elle est de l’appli', () => {
  const s = stockage()
  for (const refusee of ['//pirate.example', '/login', '/']) garderRetour(() => s, refusee)
  assert.equal(s.getItem(CLE_RETOUR), null)
  garderRetour(() => s, '/projects/abc?lot=2')
  assert.equal(s.getItem(CLE_RETOUR), '/projects/abc?lot=2')
  assert.doesNotThrow(() => garderRetour(() => { throw new Error('stockage refusé') }, '/vault'))
})

test('après une déconnexion voulue, la page quittée n’est pas gardée', () => {
  const app = sansCommentaires(lire('src/App.tsx'))
  assert.match(app, /if \(!dejaConnecte\) garderRetour\(\(\) => window\.sessionStorage, pathname \+ search\)\s*navigate\('\/login', \{ replace: true \}\)/)
  assert.match(app, /if \(isSignedIn\) dejaConnecte = true/)
})
