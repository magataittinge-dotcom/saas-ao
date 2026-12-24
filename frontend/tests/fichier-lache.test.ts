// Un fichier lâché à côté d'une zone de dépôt ne fait plus quitter Synorix (le navigateur l'ouvrait à la place de la page).
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { retenirFichiersLaches } from '@/lib/fichierLache'
import { lire, sansCommentaires } from './outils/sources'

/** Un événement de glisser-déposer ; `pris` : une zone de dépôt l'a déjà traité. */
function glisser(type: 'dragover' | 'drop', types: string[], pris = false) {
  const page = new EventTarget()
  if (pris) page.addEventListener(type, (e) => e.preventDefault())
  retenirFichiersLaches(page)
  const dataTransfer = { types, dropEffect: 'copy' }
  const evenement = Object.assign(new Event(type, { cancelable: true }), { dataTransfer })
  page.dispatchEvent(evenement)
  return { retenu: evenement.defaultPrevented, curseur: dataTransfer.dropEffect }
}

test('un fichier hors d’une zone : retenu, et le curseur dit qu’il ne se dépose pas là', () => {
  for (const type of ['dragover', 'drop'] as const) assert.deepEqual(glisser(type, ['Files']), { retenu: true, curseur: 'none' })
})

test('dans une zone de dépôt, la zone décide ; un texte déplacé reste au navigateur', () => {
  assert.deepEqual(glisser('drop', ['Files'], true), { retenu: true, curseur: 'copy' })
  assert.deepEqual(glisser('drop', ['text/plain']), { retenu: false, curseur: 'copy' })
})

test('la règle est posée au démarrage, pour toutes les pages', () => {
  assert.match(sansCommentaires(lire('src/main.tsx')), /^retenirFichiersLaches\(\)$/m)
})
