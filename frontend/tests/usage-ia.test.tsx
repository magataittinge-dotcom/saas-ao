import test from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import AVerifierAvantEngagement from '@/components/project/AVerifierAvantEngagement'
import { pointsAVerifier } from '@/lib/resumeAO'
import { avertirAvantRedaction, usageIA, type UsageIA } from '@/lib/usageIA'
import { lire } from './outils/sources'

const source = { document: 'RC-demo.pdf', page: 6, excerpt: 'Toute offre générée par une intelligence artificielle sera écartée.' }

test('« À vérifier » dit d’abord ce que le dossier demande sur l’IA, avec sa phrase', () => {
  const points = pointsAVerifier({ usage_ia: { value: 'sans_ia', source } }, { duree_marche: '8 mois' }, [])
  assert.deepEqual(points.map((p) => p.id), ['ia', 'delai'])
  const html = renderToStaticMarkup(<AVerifierAvantEngagement points={points} onVoir={() => undefined} />)
  assert.match(html, /L’acheteur demande une offre rédigée sans IA\.<p[^>]*>Le mémoire de Synorix est rédigé avec une IA\s: lisez cette clause/)
  assert.match(html, /RC-demo\.pdf · page 6/)
  assert.deepEqual(pointsAVerifier({ usage_ia: { value: null, source: null } }, {}, []), [])
})

test('avant de rédiger, seulement ce qui engage l’entreprise', () => {
  const averti = (value: UsageIA | null) => avertirAvantRedaction({ value, source })?.valeur
  assert.equal(averti('sans_ia'), 'L’acheteur demande une offre rédigée sans IA.')
  assert.equal(averti('a_declarer'), 'L’acheteur demande de déclarer l’usage d’une IA dans l’offre.')
  assert.deepEqual([averti('adressee_a_l_ia'), averti('citee'), averti(null)], [undefined, undefined, undefined])
  assert.equal(usageIA({ value: 'inconnu' as UsageIA, source }), null)
  assert.equal(usageIA(undefined), null)
})

test('l’écran « Rédiger » le dit dans son message, avec la phrase du dossier à un geste', () => {
  const ecran = lire('src/routes/project/StepMemoire.tsx')
  assert.match(ecran, /message=\{usage && \(\s*<Message ton="attention" titre=\{usage\.valeur\}/)
  assert.match(ecran, /source\.ouvrir\(usage\.source!\)/)
})
