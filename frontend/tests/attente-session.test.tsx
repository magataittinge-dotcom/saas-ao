// Une adresse connectée ou inconnue ne reste jamais une page blanche. Tant que Clerk ne sait pas qui est là : un squelette ;
// si le service de connexion n'arrive pas (script bloqué, panne) : l'écran qui le dit. Avant, ces routes ne rendaient rien,
// et pour toujours quand Clerk ne se chargeait pas (vu dans un navigateur le 20/12/2026 sur /dashboard).
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { ClerkProvider } from '@clerk/clerk-react'
import { TableRoutes, coquillePourInconnue } from '@/App'
import { EcranSansSession, ecranSansSession } from '@/components/public/AttenteSession'
import { lire, sansCommentaires } from './outils/sources'

const NB = ' '
const nb = (html: string, motif: RegExp) => (html.match(motif) ?? []).length

// Une clé publique d'exemple, bien formée : sous Node, Clerk ne charge aucun script et reste à l'état « loading ».
const CLE = `pk_test_${Buffer.from('exemple.clerk.accounts.dev$').toString('base64')}`
const sousClerk = (adresse: string) =>
  renderToStaticMarkup(<ClerkProvider publishableKey={CLE}><MemoryRouter initialEntries={[adresse]}><TableRoutes /></MemoryRouter></ClerkProvider>)

test('Clerk en cours de chargement : une adresse connectée ou inconnue montre le squelette d’un écran, jamais rien', () => {
  for (const adresse of ['/dashboard', '/projects', '/projects/ao-1/plan', '/vault', '/company', '/settings/billing', '/adresse-inconnue']) {
    const html = sousClerk(adresse)
    assert.ok(html.startsWith('<div class="conteneur ') && html.includes('data-ecran-en-chargement') && html.includes('role="status"'), `${adresse} : ${html.length} caractères rendus`)
  }
})

test('seul l’échec de Clerk sort de l’attente : hors ligne, l’écran qui se relève seul ; sinon, le service de connexion ne répond pas', () => {
  for (const statut of ['loading', 'ready', 'degraded', undefined, 'un-etat-futur']) {
    assert.equal(ecranSansSession(statut, true), 'attente', String(statut))
    assert.equal(ecranSansSession(statut, false), 'attente', String(statut))
  }
  assert.equal(ecranSansSession('error', true), 'service-muet')
  assert.equal(ecranSansSession('error', false), 'hors-ligne')
})

test('les trois écrans d’une adresse connectée sans session : chacun dit quelque chose, aucun n’est vide', () => {
  const attente = renderToStaticMarkup(<EcranSansSession ecran="attente" />)
  assert.ok(attente.includes('data-ecran-en-chargement') && attente.includes('role="status"') && attente.includes('Chargement de l’écran'))
  assert.ok(attente.startsWith('<div class="conteneur '), 'hors de la coquille, le squelette garde les marges de la page')

  const muet = renderToStaticMarkup(<EcranSansSession ecran="service-muet" />)
  assert.ok(/<h1[^>]*>Votre espace n’a pas pu s’ouvrir<\/h1>/.test(muet))
  assert.equal(nb(muet, /<h1/g), 1)
  assert.ok(muet.includes('role="alert"') && muet.includes('fil-aurore'), 'le cadre des écrans de panne')
  assert.ok(muet.includes('Le service de connexion ne répond pas. Vérifiez votre réseau, puis réessayez.'), 'la même phrase que sur la connexion')
  assert.ok(muet.includes('Vos dossiers et vos documents ne sont pas touchés.'))
  assert.equal(nb(muet, /<button/g), 1, 'un seul geste')
  assert.ok(/<button[^>]*>Réessayer<\/button>/.test(muet))
  assert.ok(muet.includes(`écrivez-nous${NB}: `) && muet.includes('mailto:contact@synorix.tech'), 'qui joindre si cela continue')
  assert.doesNotMatch(muet, /Clerk|script|JavaScript|Error|failed|undefined|!/, 'rien de technique, aucun point d’exclamation')

  const horsLigne = renderToStaticMarkup(<EcranSansSession ecran="hors-ligne" />)
  assert.ok(/<h1[^>]*>Connexion interrompue<\/h1>/.test(horsLigne) && horsLigne.includes('se rechargera seul'))
})

test('adresse inconnue : on attend Clerk sur un squelette ; Clerk en panne, l’écran du site (personne n’est reconnu)', () => {
  assert.equal(coquillePourInconnue(false, undefined, 'loading'), 'attente')
  assert.equal(coquillePourInconnue(false, undefined, undefined), 'attente')
  assert.equal(coquillePourInconnue(false, undefined, 'degraded'), 'attente')
  assert.equal(coquillePourInconnue(false, undefined, 'error'), 'site')
  assert.equal(coquillePourInconnue(true, true, 'ready'), 'appli')
  assert.equal(coquillePourInconnue(true, true, 'degraded'), 'appli')
  assert.equal(coquillePourInconnue(true, false, 'ready'), 'site')
  assert.equal(coquillePourInconnue(true, undefined, 'ready'), 'site')
})

test('la table des routes ne rend plus jamais rien en attendant Clerk', () => {
  const app = sansCommentaires(lire('src/App.tsx'))
  assert.doesNotMatch(app, /return null/)
  assert.match(app, /if \(!isLoaded\) return <AttenteSession \/>/)
  assert.match(app, /if \(coquille === 'attente'\) return <AttenteEcran \/>/)
  const attente = sansCommentaires(lire('src/components/public/AttenteSession.tsx'))
  assert.match(attente, /useClerk\(\)/)
  assert.doesNotMatch(attente, /return null/)
})
