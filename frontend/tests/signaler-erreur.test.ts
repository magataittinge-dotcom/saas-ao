// Audit de décembre, point 18 — une erreur de l'interface remonte au serveur (POST /api/erreurs-interface) : plus de
// `window.Sentry` que rien ne chargeait, aucun service tiers dans le navigateur.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { MAX_OCTETS, MAX_PAR_PAGE, aSignaler, corpsDuSignalement, creerSignaleur, installerSignalementErreurs, type Signalement } from '@/lib/signalerErreur'
import { fichiersSource, lire, sansCommentaires } from './outils/sources'

const ORIGINE = 'https://synorix.tech'
const PAGE = () => ({ chemin: '/projects/abc/analyse', origine: ORIGINE })

function erreur(message: string, pile?: string, nom = 'TypeError'): Error {
  const e = new Error(message)
  e.name = nom
  e.stack = pile ?? `${nom}: ${message}\n    at Ny (${ORIGINE}/assets/Project-DkW3x9.js:1:23456)\n    at ${ORIGINE}/assets/index-abc.js:40:1234`
  return e
}

function signaleur() {
  const envois: Signalement[] = []
  return { envois, signaler: creerSignaleur((corps) => { envois.push(JSON.parse(corps)) }, PAGE) }
}

test('une erreur de notre code part une fois, avec son nom, son message, sa pile, la pile des composants et le chemin de la page', () => {
  const { envois, signaler } = signaleur()
  const e = erreur('Cannot read properties of undefined (reading \'lots\')')
  assert.equal(signaler(e, 'ecran', '\n    at Lot\n    at div'), true)
  assert.deepEqual(envois, [{ nom: 'TypeError', message: e.message, pile: e.stack, composants: '\n    at Lot\n    at div', page: '/projects/abc/analyse', origine: 'ecran' }])
  assert.deepEqual(Object.keys(envois[0]).sort(), ['composants', 'message', 'nom', 'origine', 'page', 'pile'], 'rien d’autre que ces six champs')
})

test('la même erreur n’est signalée qu’une fois ; une autre erreur repart', () => {
  const { envois, signaler } = signaleur()
  const e = erreur('x is not a function')
  assert.equal(signaler(e, 'script'), true)
  assert.equal(signaler(e, 'ecran', 'at Lot'), false, 'l’erreur de rendu est aussi vue par la fenêtre en développement')
  assert.equal(signaler(erreur('x is not a function'), 'promesse'), false, 'même nom, même message, même première ligne de pile')
  assert.equal(signaler(erreur('y is not a function'), 'promesse'), true)
  assert.equal(envois.length, 2)
})

test(`au plus ${MAX_PAR_PAGE} signalements par chargement de page : une boucle d’erreurs ne noie pas le serveur`, () => {
  const { envois, signaler } = signaleur()
  const partis = Array.from({ length: 12 }, (_, i) => signaler(erreur(`erreur ${i}`), 'script'))
  assert.equal(partis.filter(Boolean).length, MAX_PAR_PAGE)
  assert.equal(envois.length, MAX_PAR_PAGE)
  assert.deepEqual(partis.slice(MAX_PAR_PAGE), Array(12 - MAX_PAR_PAGE).fill(false))
  assert.equal(MAX_PAR_PAGE, 5, 'le débit de la route du serveur (20 par minute) est réglé sur ce nombre')
})

test('ce qui n’est pas à signaler ne part pas et n’entame pas le plafond de la page', () => {
  const { envois, signaler } = signaleur()
  for (let i = 0; i < 2 * MAX_PAR_PAGE; i += 1) {
    assert.equal(signaler(erreur(`requête interrompue ${i}`, undefined, 'AbortError'), 'promesse'), false)
    assert.equal(signaler(erreur(`extension ${i}`, 'Error: x\n    at f (chrome-extension://abcdefgh/content.js:3:4)'), 'script'), false)
  }
  assert.equal(envois.length, 0)
  const partis = Array.from({ length: MAX_PAR_PAGE }, (_, i) => signaler(erreur(`erreur ${i}`), 'script'))
  assert.deepEqual(partis, Array(MAX_PAR_PAGE).fill(true), 'le plafond reste entier pour nos erreurs')
})

test('ce qui ne dit rien de l’appli n’est pas signalé : morceau retiré par un déploiement, requête interrompue, bruit du navigateur', () => {
  for (const [message, nom] of [
    ['Failed to fetch dynamically imported module: https://synorix.tech/assets/Project-abc.js', 'TypeError'],
    ['Importing a module script failed.', 'TypeError'],
    ['Unable to preload CSS for /assets/Project-abc.css', 'Error'],
    ['Network Error', 'AxiosError'], ['Request failed with status code 500', 'AxiosError'], ['canceled', 'CanceledError'],
    ['The user aborted a request.', 'AbortError'], ['Load failed', 'TypeError'], ['NetworkError when attempting to fetch resource.', 'TypeError'],
    ['ResizeObserver loop completed with undelivered notifications.', 'Error'], ['Script error.', 'Error'],
  ] as const) {
    assert.equal(aSignaler(erreur(message, undefined, nom), ORIGINE), false, `${nom} : ${message}`)
  }
  assert.equal(aSignaler(erreur('Cannot read properties of null'), ORIGINE), true)
})

test('un script qui n’est pas le nôtre n’est pas signalé : extension du navigateur, pile sans aucun fichier de notre origine', () => {
  const extension = erreur('boom', 'Error: boom\n    at f (chrome-extension://abcdefgh/content.js:3:4)\n    at https://synorix.tech/assets/index-abc.js:1:1')
  assert.equal(aSignaler(extension, ORIGINE), false)
  assert.equal(aSignaler(erreur('boom', 'f@moz-extension://1234/content.js:3:4'), ORIGINE), false)
  assert.equal(aSignaler(erreur('boom', 'Error: boom\n    at f (https://js.stripe.com/v3/:1:99)'), ORIGINE), false, 'Stripe seul')
  assert.equal(aSignaler(erreur('boom', 'Error: boom\n    at f (https://synorix.tech.exemple.test/assets/x.js:1:1)'), ORIGINE), false, 'une origine qui commence comme la nôtre')
  const mixte = erreur('boom', 'Error: boom\n    at f (https://clerk.synorix.tech/npm/clerk.js:1:99)\n    at g (https://synorix.tech/assets/index-abc.js:2:3)')
  assert.equal(aSignaler(mixte, ORIGINE), true, 'un script tiers appelé par notre code : notre code est en cause')
  assert.equal(aSignaler(erreur('boom', 'Error: boom'), ORIGINE), true, 'pile sans adresse : on ne sait pas, on signale')
})

test('une promesse rejetée avec un texte est signalée sans pile ; avec un objet, ou rien, elle ne l’est pas', () => {
  const { envois, signaler } = signaleur()
  assert.equal(signaler('quota dépassé', 'promesse'), true)
  assert.deepEqual([envois[0].nom, envois[0].message, envois[0].pile], ['Error', 'quota dépassé', ''])
  for (const raison of [{ status: 401, data: { email: 'jean.dupont@exemple.fr' } }, null, undefined, 42, '']) {
    assert.equal(signaler(raison, 'promesse'), false)
  }
  assert.equal(envois.length, 1)
})

test('le signalement ne lève jamais : envoi impossible, page illisible', () => {
  const casse = creerSignaleur(() => { throw new Error('réseau') }, PAGE)
  assert.equal(casse(erreur('a'), 'script'), false)
  const sansPage = creerSignaleur(() => undefined, () => { throw new Error('pas de fenêtre') })
  assert.equal(sansPage(erreur('b'), 'script'), false)
})

test('le corps est coupé champ par champ et tient toujours sous le plafond du serveur, même en caractères de plusieurs octets', () => {
  const long = corpsDuSignalement(erreur('m'.repeat(5000), 'p'.repeat(20000)), 'ecran', 'c'.repeat(9000), '/x'.repeat(400))
  const lu: Signalement = JSON.parse(long)
  assert.deepEqual([lu.message.length, lu.pile.length, lu.composants.length, lu.page.length], [1000, 6000, 3000, 300])
  assert.ok(new TextEncoder().encode(long).length <= MAX_OCTETS)
  const accents = corpsDuSignalement(erreur('é'.repeat(5000), '漢'.repeat(20000)), 'script', '€'.repeat(9000), '/p')
  assert.ok(new TextEncoder().encode(accents).length <= MAX_OCTETS, 'au-delà du plafond, la pile des composants tombe et le reste est recoupé')
  const recoupe: Signalement = JSON.parse(accents)
  assert.deepEqual([recoupe.message.length, recoupe.pile.length, recoupe.composants], [300, 2000, ''])
  assert.ok(MAX_OCTETS < 16 * 1024, 'le serveur refuse au-delà de 16 Ko (routers/erreurs_interface.py)')
})

test('branché sur la fenêtre : une erreur de script et une promesse rejetée sont signalées ; un événement sans erreur est ignoré', () => {
  const ecouteurs: Record<string, (evenement: never) => void> = {}
  const fenetre = { addEventListener: (type: string, ecouteur: (evenement: never) => void) => { ecouteurs[type] = ecouteur } } as unknown as Window
  const vus: [unknown, string][] = []
  installerSignalementErreurs(fenetre, (raison, origine) => { vus.push([raison, origine]); return true })
  assert.deepEqual(Object.keys(ecouteurs).sort(), ['error', 'unhandledrejection'])
  const e = erreur('boom')
  ecouteurs.error({ error: e } as never)
  ecouteurs.error({ error: null, message: 'Script error.' } as never)
  ecouteurs.unhandledrejection({ reason: 'refus' } as never)
  assert.deepEqual(vus, [[e, 'script'], ['refus', 'promesse']])
})

test('l’envoi : vers notre serveur seulement, sans cookie, jeton ni adresse de la page, et qui survit à la fermeture de la page', () => {
  const code = sansCommentaires(lire('src/lib/signalerErreur.ts'))
  assert.match(code, /fetch\(`\$\{API_URL\}\/api\/erreurs-interface`/)
  assert.match(code, /credentials: 'omit'/)
  assert.match(code, /referrerPolicy: 'no-referrer'/)
  assert.match(code, /keepalive: true/)
  assert.doesNotMatch(code, /Authorization|getToken|localStorage|sessionStorage|document\.cookie|location\.(?:href|search|hash)/)
})

test('branché au démarrage, avant la vérification de la clé de connexion, et sur l’écran d’erreur ; plus aucun `window.Sentry` dans le code', () => {
  const demarrage = sansCommentaires(lire('src/main.tsx'))
  const appel = demarrage.indexOf('installerSignalementErreurs()')
  assert.ok(appel > 0 && appel < demarrage.indexOf('if (!CLERK_KEY)'), 'une erreur du démarrage est signalée aussi')
  assert.match(sansCommentaires(lire('src/App.tsx')), /componentDidCatch\([^)]*\) \{[\s\S]*?signalerErreur\(error, 'ecran'/)
  for (const fichier of fichiersSource('src')) {
    assert.doesNotMatch(sansCommentaires(lire(fichier)), /\bSentry\b/, `${fichier} : le navigateur ne parle qu’à notre serveur`)
  }
  assert.doesNotMatch(lire('package.json'), /@sentry\//, 'aucun SDK de suivi dans le navigateur')
})
