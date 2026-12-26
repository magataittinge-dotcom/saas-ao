// D23 (12/11) — « Supprimer mon compte » dit la vérité selon le cas : immédiate et définitive sans abonnement payé ;
// avec un abonnement, l'arrêt à l'échéance, le compte ouvert jusque-là, pas de remboursement du mois entamé. La rangée
// dit « Suppression prévue le … » avec « Annuler la suppression » ; un 502 ou un 500 montre la phrase du serveur.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { AxiosError, AxiosHeaders } from 'axios'
import {
  PHRASE_IMMEDIATE, dateSuppression, libelleConfirmer, libelleSuppressionPrevue, messageRefusCompte, phraseDialogue,
} from '@/lib/suppressionCompte'
import { lire, sansCommentaires } from './outils/sources'

const refus = (status: number, detail: unknown) => new AxiosError('Request failed', 'ERR_BAD_RESPONSE', undefined, undefined, {
  status, statusText: '', headers: {}, config: { headers: new AxiosHeaders() }, data: { detail },
})

test('date du serveur (UTC sans fuseau) lue en heure de Paris, avec l’année', () => {
  assert.equal(dateSuppression('2030-03-14T10:00:00'), '14\u00a0mars\u00a02030')
  assert.equal(dateSuppression('2030-03-31T23:30:00'), '1er\u00a0avril\u00a02030')       // déjà le 1er à Paris
  assert.equal(dateSuppression(null), '')
})

// PAIEMENT-2 (12/11) : à 1 440, la date se coupait entre le jour et le mois (« le 12 / décembre 2026 »), dans la
// rangée du compte comme dans les dialogues. Les espaces de la date sont insécables : elle tient sur une ligne.
test('la date ne se coupe pas : espaces insécables entre le jour, le mois et l’année', async () => {
  const { phraseAnnulation } = await import('@/lib/suppressionCompte')
  const date = dateSuppression('2026-12-12T10:00:00')
  assert.equal(date, '12 décembre 2026')
  assert.doesNotMatch(date, / /)
  assert.ok(libelleSuppressionPrevue('2026-12-12T10:00:00').endsWith('le 12 décembre 2026'))
  assert.match(phraseDialogue({ immediate: false, fin_de_periode: '2026-12-12T10:00:00' }), /le 12 décembre 2026\./)
  assert.match(phraseAnnulation({ abonnement_repris: true, prochain_prelevement: '2026-12-12T10:00:00' }),
    /le 12 décembre 2026\.$/)
})

test('sans abonnement payé : immédiate et définitive', () => {
  assert.equal(phraseDialogue({ immediate: true, fin_de_periode: null }), PHRASE_IMMEDIATE)
  assert.match(PHRASE_IMMEDIATE, /tout de suite/)
  assert.match(PHRASE_IMMEDIATE, /définitive\u00a0: pour en garder une copie, exportez-les d’abord\.$/)
  assert.equal(libelleConfirmer({ immediate: true }), 'Supprimer définitivement')
})

test('avec un abonnement : la phrase de D23, date comprise', () => {
  assert.equal(phraseDialogue({ immediate: false, fin_de_periode: '2030-03-14T10:00:00' }),
    'Votre abonnement s’arrête le 14\u00a0mars\u00a02030. Votre compte reste ouvert jusqu’à cette date, puis toutes vos données '
    + 'sont supprimées\u00a0: d’ici là, vous pouvez les exporter. Le mois entamé n’est pas remboursé.')
  assert.equal(libelleConfirmer({ immediate: false }), 'Programmer la suppression')
})

test('rangée du compte une fois la demande faite', () => {
  assert.equal(libelleSuppressionPrevue('2030-03-14T10:00:00'), 'Suppression prévue le 14\u00a0mars\u00a02030')
})

test('502 et 500 : la phrase du serveur telle quelle ; sinon la phrase de l’écran', () => {
  const phrase = 'L’abonnement n’a pas pu être résilié : rien n’a été supprimé. Réessayez dans quelques minutes ou écrivez-nous.'
  assert.equal(messageRefusCompte(refus(502, phrase), 'défaut'), phrase)
  assert.equal(messageRefusCompte(refus(500, 'Le compte n’a pas pu être supprimé.'), 'défaut'), 'Le compte n’a pas pu être supprimé.')
  assert.equal(messageRefusCompte(refus(502, ''), 'défaut'), 'défaut')
  assert.equal(messageRefusCompte(new Error('x'), 'défaut'), 'défaut')
})

test('aucun mot interdit ni point d’exclamation dans les phrases', () => {
  const src = lire('src/lib/suppressionCompte.ts') + lire('src/components/parametres/SuppressionCompte.tsx')
  assert.doesNotMatch(src, /manquant|incomplet|absent|!\s*['’`]/i)
})

test('Paramètres > Compte porte la rangée, dans la carte du compte, avec les composants du système', () => {
  const settings = sansCommentaires(lire('src/routes/Settings.tsx'))
  const carteCompte = settings.slice(settings.indexOf('>Compte<'), settings.indexOf('>Entreprise<'))
  assert.match(carteCompte, /<ExportDonnees \/>\s*<SuppressionCompte \/>/)      // la copie se propose avant l'effacement
  const comp = sansCommentaires(lire('src/components/parametres/SuppressionCompte.tsx'))
  assert.match(comp, /from '@\/components\/ui\/dialogue'/)
  assert.match(comp, /DialogueConfirmation/)
  assert.match(comp, /api\.get<ApercuSuppression>\('\/users\/me\/suppression'\)/)
  assert.match(comp, /api\.delete<[^>]+>\('\/users\/me'\)/)
  assert.match(comp, /api\.post\('\/users\/me\/annuler-suppression'\)/)
  assert.match(comp, /Annuler la suppression/)
  assert.match(comp, /suppression_prevue_le/)
})

// Point 74 de DECISIONS.md : supprimer le compte efface toute l'organisation ; le serveur le réserve à l'administrateur
// (backend/tests/test_suppression_reservee_admin.py). Un membre ne voit pas le bouton : une phrase dit à qui s'adresser.
test('point 74 : un membre ne voit ni « Supprimer mon compte » ni « Annuler la suppression » ; la phrase dit à qui s’adresser', async () => {
  const { PHRASE_MEMBRE } = await import('@/lib/suppressionCompte')
  assert.match(PHRASE_MEMBRE, /réservée à l’administrateur de votre entreprise/)
  assert.doesNotMatch(PHRASE_MEMBRE, /!/)
  const comp = sansCommentaires(lire('src/components/parametres/SuppressionCompte.tsx'))
  assert.match(comp, /const membre = useAuthStore\(\(s\) => s\.user\?\.role === 'member'\)/)
  // les deux boutons ne sont rendus que hors du cas « membre »
  assert.match(comp, /\{membre \? \(\s*<span[^>]*>\{PHRASE_MEMBRE\}<\/span>\s*\) : prevue \?/)
})

// Relecture du 12/11, P1-3 : « Annuler la suppression » relançait tous les abonnements ouverts, en un clic, sans un mot.
// Le serveur ne reprend plus que l'abonnement que la demande avait arrêté ; l'écran demande une confirmation qui dit
// que l'abonnement reprend, avec la date du prochain prélèvement (ou qu'il reste arrêté).
test('P1-3 : la confirmation de « Annuler la suppression » dit que l’abonnement reprend, date comprise', async () => {
  const { phraseAnnulation, libelleConfirmerAnnulation } = await import('@/lib/suppressionCompte')
  assert.equal(phraseAnnulation({ abonnement_repris: true, prochain_prelevement: '2030-03-14T10:00:00' }),
    'Votre compte et toutes vos données sont conservés. Votre abonnement reprend : prochain prélèvement le 14\u00a0mars\u00a02030.')
  assert.equal(phraseAnnulation({ abonnement_repris: true, prochain_prelevement: null }),
    'Votre compte et toutes vos données sont conservés. Votre abonnement reprend : il se renouvelle à la fin de la période en cours.')
  assert.equal(phraseAnnulation({ abonnement_repris: false, prochain_prelevement: null }),
    'Votre compte et toutes vos données sont conservés. Votre abonnement reste arrêté, comme avant votre demande.')
  assert.equal(libelleConfirmerAnnulation({ abonnement_repris: true }), 'Reprendre l’abonnement')
  assert.equal(libelleConfirmerAnnulation({ abonnement_repris: false }), 'Garder mon compte')
})

test('P1-3 : « Annuler la suppression » lit l’aperçu puis ouvre une confirmation (plus d’appel direct au clic)', () => {
  const comp = sansCommentaires(lire('src/components/parametres/SuppressionCompte.tsx'))
  const bouton = comp.slice(comp.indexOf('<Bouton variante="secondaire"'), comp.indexOf('Annuler la suppression\n'))
  assert.match(bouton, /onClick=\{\(\) => \{ void ouvrir\(true\) \}\}/)
  assert.doesNotMatch(bouton, /annuler\(\)/)
  const dialogue = comp.slice(comp.indexOf('{apercuAnnulation && ('))
  assert.match(dialogue, /<DialogueConfirmation/)
  assert.match(dialogue, /description=\{phraseAnnulation\(apercuAnnulation\)\}/)
  assert.match(dialogue, /onConfirmer=\{\(\) => \{ void annuler\(\) \}\}/)
  assert.doesNotMatch(dialogue.slice(0, dialogue.indexOf('/>')), /\bdanger\b/)   // reprendre n'est pas un geste dangereux
})
