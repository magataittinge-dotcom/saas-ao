// Finale (12/11), partie 2 de SERVEUR-2 — les nouveaux refus du serveur (CORRECTIFS-SECURITE § 4) s'affichent avec leur
// phrase. Déjà bons à la relecture : 429 (analyse, mémoire, Refaire, Réécrire, questions, import), 402 quota, 413 partout,
// 507 des dépôts de Mon entreprise. Corrigés ici : 507 du dépôt du DCE et du coffre-fort (messageErreur taisait tout 5xx
// sauf 503), 429 de « Reformuler » (phrase fixe), 402 SIRET (ouvrait la grille des offres au lieu de Mon entreprise).
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { AxiosError, AxiosHeaders } from 'axios'
import { BandeauRangement, type EtatRangement } from '@/components/vault/VaultSavePrompt'
import { messageErreur, reessayable } from '@/lib/erreurs'
import { estRefusSiret } from '@/lib/refus'
import { lire, sansCommentaires } from './outils/sources'

const refus = (status: number, detail: unknown) => new AxiosError('Request failed', 'ERR_BAD_RESPONSE', undefined, undefined, {
  status, statusText: '', headers: {}, config: { headers: new AxiosHeaders() }, data: { detail },
})

const DISQUE = 'Le dépôt est momentanément indisponible. Vos documents déjà déposés sont intacts ; réessayez dans quelques heures.'
const SIRET = 'Pour utiliser votre AO offert, renseignez le SIRET de votre entreprise dans Mon entreprise. '
  + 'Il sera vérifié automatiquement, puis vous pourrez lancer l’analyse.'

test('507 disque presque plein : la phrase du serveur (dépôt du DCE, coffre-fort)', async () => {
  assert.equal(await messageErreur(refus(507, DISQUE), 'défaut'), DISQUE)
  // une panne reste tue : la phrase de l'écran
  assert.equal(await messageErreur(refus(500, 'Internal Server Error'), 'défaut'), 'défaut')
  assert.equal(await messageErreur(refus(502, 'Bad Gateway'), 'défaut'), 'défaut')
})

test('413 stockage plein : la phrase du serveur', async () => {
  const plein = 'Ce dépôt ne tient pas dans votre espace de stockage : vous occupez déjà 5 Go sur 5 Go.'
  assert.equal(await messageErreur(refus(413, plein), 'défaut'), plein)
})

// S-06 : la garde du stockage est aussi sur ces deux dépôts, dont l'écran taisait la raison du refus.
test('refus d’un document rempli (formulaire, tableau de prix) : la phrase du serveur, sur la ligne ; « Réessayer » seulement s’il peut aboutir', () => {
  const src = sansCommentaires(lire('src/hooks/useGestesPiece.tsx'))
  assert.match(src, /setEchec\(\{ message: await messageErreur\(err, defaut\), relancer: reessayable\(err\) \?/)
  for (const statut of [500, 502, 503, 408, 429]) assert.equal(reessayable(refus(statut, 'x')), true, String(statut))
  for (const statut of [400, 402, 404, 409, 413, 422]) assert.equal(reessayable(refus(statut, 'x')), false, String(statut))
  assert.equal(reessayable(new Error('Network Error')), true, 'connexion coupée')
})

test('refus d’une pièce à ranger au coffre-fort : le bandeau reste et dit pourquoi', () => {
  const src = sansCommentaires(lire('src/components/vault/VaultSavePrompt.tsx'))
  assert.match(src, /catch \(err\) \{\s*setEtat\(\{ refus: await messageErreur\(err,/)
  const bandeau = (etat: EtatRangement) => renderToStaticMarkup(createElement(BandeauRangement, {
    suggestion: { docId: 'd', fileName: 'kbis.pdf', type: 'kbis', category: 'documents_legaux' }, etat,
    onEnregistrer: () => {}, onRefuser: () => {},
  }))
  const refuse = bandeau({ refus: DISQUE })
  assert.match(refuse, new RegExp(`role="alert"[^>]*>${DISQUE}`))
  assert.match(refuse, />Enregistrer</)
  assert.match(refuse, />Non merci</)
  assert.match(bandeau('envoi'), /disabled=""[^>]*>Enregistrement…/)
  assert.doesNotMatch(bandeau('range'), /<button/)
  assert.match(bandeau('range'), /enregistré dans votre coffre-fort/)
})

test('402 SIRET reconnu ; 402 quota (même « essai déjà utilisé pour ce SIRET ») non', () => {
  assert.equal(estRefusSiret(SIRET), true)
  assert.equal(estRefusSiret('L’essai gratuit a déjà été utilisé pour ce SIRET. Passez à une offre.'), false)
  assert.equal(estRefusSiret('Quota du mois atteint.'), false)
  assert.equal(estRefusSiret(null), false)
})

test('402 SIRET : le mur mène à Mon entreprise > Identité, pas à la grille des offres', () => {
  const src = sansCommentaires(lire('src/components/common/SubscriptionWall.tsx'))
  assert.match(src, /estRefusSiret\(message\)/)
  // COR-B1 : le lien d'issue est écrit une fois (`versPage`), pour le SIRET comme pour le quota Business
  assert.match(src, /versPage\('\/company\?rubrique=identite', 'Ouvrir Mon entreprise'\)/)
  assert.match(src, /<Link to=\{to\} onClick=\{onClose\}>/)
})

test('429 de « Reformuler » : la phrase du serveur (messageErreur), plus une phrase fixe', () => {
  const src = sansCommentaires(lire('src/components/company/ProfileFreeTextCard.tsx'))
  assert.match(src, /onError: async \(err\) => setError\(await messageErreur\(err,/)
})
