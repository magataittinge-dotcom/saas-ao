// « Exporter mes données » (Paramètres > Compte) : un clic demande l'archive, puis le navigateur la télécharge lui-même
// (jamais en mémoire : elle peut peser des gigaoctets). Réservé à l'administrateur, comme la suppression du compte.
// Serveur : backend/tests/test_export_donnees.py. Données inventées.
import { afterEach, test } from 'node:test'
import assert from 'node:assert/strict'
import { AxiosError, AxiosHeaders, type InternalAxiosRequestConfig } from 'axios'
import { renderToStaticMarkup } from 'react-dom/server'
import ExportDonnees from '@/components/parametres/ExportDonnees'
import { PHRASE_MEMBRE_EXPORT, exporterMesDonnees, messageRefusExport, phraseExport } from '@/lib/exportDonnees'
import { api } from '@/services/api'
import { useAuthStore } from '@/stores/authStore'
import { lire, sansCommentaires } from './outils/sources'

const refus = (status: number, data: unknown) => new AxiosError('Request failed', 'ERR_BAD_REQUEST', undefined, undefined, {
  status, statusText: '', headers: {}, config: { headers: new AxiosHeaders() }, data,
})
// Un rendu statique lit l'état de départ du magasin, pas l'état courant.
const compte = (role: 'admin' | 'member') => { useAuthStore.getInitialState().user = { id: 'u', email: 'a@example.invalid', name: 'A', role } as never }
const monde = globalThis as { document?: unknown }

afterEach(() => { useAuthStore.getInitialState().user = null; delete monde.document; delete api.defaults.adapter })

test('un clic : l’archive est demandée, puis téléchargée par un lien du navigateur, sans quitter la page', async () => {
  const demandes: string[] = []
  const gestes: string[] = []
  const lien = { href: '', download: 'x', click: () => gestes.push(`clic ${lien.href} [${lien.download}]`), remove: () => gestes.push('retiré') }
  monde.document = { createElement: (nom: string) => { assert.equal(nom, 'a'); return lien }, body: { appendChild: () => gestes.push('posé') } }
  api.defaults.adapter = async (config: InternalAxiosRequestConfig) => {
    demandes.push(`${config.method} ${config.baseURL}${config.url}`)
    return { data: { url: '/api/files/export?org=o&sig=s', fichiers: 48, octets: 327_155_712 }, status: 200, statusText: '', headers: {}, config }
  }
  assert.equal(await exporterMesDonnees(),
    'Téléchargement commencé\u00a0: 48 fichiers, 312,0 Mo. Votre navigateur vous dit quand il est terminé.')
  assert.deepEqual(demandes, ['post /api/users/me/export'])
  assert.deepEqual(gestes, ['posé', 'clic /api/files/export?org=o&sig=s []', 'retiré'])
})

test('la phrase s’accorde, et ne donne pas une taille de rien', () => {
  assert.match(phraseExport({ fichiers: 0, octets: 0 }), /commencé\u00a0: vos données\. /)
  assert.match(phraseExport({ fichiers: 1, octets: 0 }), /commencé\u00a0: 1 fichier\. /)
  assert.match(phraseExport({ fichiers: 1250, octets: 2048 }), /commencé\u00a0: 1\s250 fichiers, 2 Ko\. /)
})

test('un refus se dit en mots : trop de demandes, la phrase du serveur, ou la nôtre pour une panne', async () => {
  assert.equal(await messageRefusExport(refus(429, { detail: 'Trop de demandes à la suite. Réessayez dans 60 minutes.' })),
    'Vous avez déjà demandé plusieurs copies\u00a0: réessayez dans une heure.')
  assert.equal(await messageRefusExport(refus(403, { detail: 'Phrase du serveur.' })), 'Phrase du serveur.')
  for (const panne of [refus(500, { detail: 'Internal Server Error' }), refus(502, '<html>'), new Error('x')]) {
    assert.match(await messageRefusExport(panne), /^La copie de vos données n’a pas pu être préparée\./)
  }
})

test('l’administrateur voit le bouton ; un membre lit à qui s’adresser', () => {
  compte('admin')
  const admin = renderToStaticMarkup(<ExportDonnees />)
  assert.match(admin, /<button[^>]*>.*Exporter mes données<\/button>/)
  assert.ok(!admin.includes(PHRASE_MEMBRE_EXPORT))
  compte('member')
  const membre = renderToStaticMarkup(<ExportDonnees />)
  assert.ok(membre.includes(PHRASE_MEMBRE_EXPORT) && !membre.includes('<button'))
})

test('l’archive ne passe jamais par la mémoire de la page, et le résultat est annoncé', () => {
  const code = sansCommentaires(lire('src/lib/exportDonnees.ts') + lire('src/components/parametres/ExportDonnees.tsx'))
  assert.doesNotMatch(code, /blob|createObjectURL|location\.|window\.open/i)
  assert.match(code, /role=\{resultat\.erreur \? 'alert' : 'status'\}/)
  assert.match(code, /setResultat\(null\)\s*setEnCours\(true\)/)
})
