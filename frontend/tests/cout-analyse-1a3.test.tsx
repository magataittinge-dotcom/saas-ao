// 1a-3 — le front annonce le coût d'une analyse et le fait confirmer. Les deux appels serveur sont remplacés par des
// doublures : on vérifie l'ordre (estimation, confirmation, lancement), le chiffre envoyé (`cout_confirme`) et les phrases.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { AxiosError } from 'axios'
import { renderToStaticMarkup } from 'react-dom/server'
import {
  accordAnalyses, doitConfirmer, ligneCoutLots, libelleLancer, paragraphesConfirmation, phraseCout, phraseSolde,
  MSG_PLAFOND_DUR, PHRASE_AO_OFFERT, PHRASE_ENSEMBLE, PHRASE_MOINS_DE_LOTS, PHRASE_PIECES_EN_DOUBLE, type Estimation,
} from '@/lib/coutAnalyse'
import { lancerAvecDevis, type PortsLancement } from '@/lib/lancementAnalyse'
import LigneCoutLots from '@/components/project/LigneCoutLots'
import { lire, sansCommentaires } from './outils/sources'

const devis = (p: Partial<Estimation> = {}): Estimation => ({
  unites: 1, solde: 28, limite: 30, offre: 'pro', confirmation_requise: false, suffisant: true, depasse_plafond_dur: false, ...p,
})

const refus = (status: number, detail: string) =>
  new AxiosError('refus', 'ERR_BAD_REQUEST', undefined, undefined, { status, data: { detail }, statusText: '', headers: {}, config: {} as never })

/** Des ports qui notent leurs appels ; `estimations` : une réponse par appel d'estimation ; `lancements` : une par lancement. */
function ports(estimations: Estimation[], lancements: (Error | 'ok')[] = ['ok']) {
  const appels: string[] = []
  const envoyes: number[] = []
  const p: PortsLancement = {
    estimer: async () => { appels.push('estimer'); return estimations[Math.min(appels.filter((a) => a === 'estimer').length - 1, estimations.length - 1)] },
    lancer: async (cout) => {
      appels.push('lancer'); envoyes.push(cout)
      const r = lancements[Math.min(envoyes.length - 1, lancements.length - 1)]
      if (r !== 'ok') throw r
      return { started: true }
    },
  }
  return { p, appels, envoyes }
}

// ── Les phrases ──────────────────────────────────────────────────────────────
test('le coût se dit en analyses, avec les pluriels', () => {
  assert.equal(accordAnalyses(1), '1 analyse')
  assert.equal(accordAnalyses(3), '3 analyses')
  assert.equal(phraseCout(2), 'L’analyse de ce dossier compte pour 2 analyses.')
  assert.equal(libelleLancer(3), 'Lancer (3 analyses)')
})

test('le solde : « ce mois » sauf pour l’AO offert ; 0 et 1 s’accordent', () => {
  assert.equal(phraseSolde(devis({ solde: 28 })), 'Il vous en reste 28 ce mois.')
  assert.equal(phraseSolde(devis({ solde: 1 })), 'Il vous en reste 1 ce mois.')
  assert.equal(phraseSolde(devis({ solde: 0 })), 'Il ne vous en reste aucune ce mois.')
  assert.equal(phraseSolde(devis({ offre: 'free', solde: 1 })), 'Il vous en reste 1.')
  assert.doesNotMatch(phraseSolde(devis({ offre: 'free', solde: 0 })), /ce mois/)
})

test('la confirmation : coût, solde, puis le moyen de payer moins (moins de lots, ou pièces en double pour un lot seul)', () => {
  assert.deepEqual(paragraphesConfirmation(devis({ unites: 2 }), 3), [
    'L’analyse de ce dossier compte pour 2 analyses.', 'Il vous en reste 28 ce mois.', PHRASE_MOINS_DE_LOTS])
  assert.equal(PHRASE_MOINS_DE_LOTS, 'Vous pouvez aussi analyser moins de lots à la fois.')
  const seul = paragraphesConfirmation(devis({ unites: 3 }), 1)
  assert.equal(seul[2], 'Ce dossier est volumineux\u00a0: retirez les pièces en double pour réduire ce coût.')
  assert.equal(paragraphesConfirmation(devis({ unites: 3 }), 0)[2], PHRASE_PIECES_EN_DOUBLE, 'dossier entier sans lots')
  assert.match(paragraphesConfirmation(devis({ unites: 3, solde: 1, suffisant: false }), 2)[1], /Il vous en reste 1 ce mois\. Il vous en manque 2\.$/)
})

test('après un 412, la phrase du serveur dit le nouveau chiffre à la place de la phrase de coût', () => {
  const [haut] = paragraphesConfirmation(devis({ unites: 3 }), 2, 'Le dossier a changé depuis le devis : ce lancement compte maintenant pour 3 analyses.')
  assert.match(haut, /^Le dossier a changé depuis le devis/)
})

test('la ligne de l’écran Lots : lots cochés, analyses, solde ; la règle « ensemble » dès 2 lots', () => {
  assert.deepEqual(ligneCoutLots(devis({ unites: 2 }), 3), [
    '3 lots cochés\u00a0: 2 analyses. Il vous en reste 28 ce mois.', PHRASE_ENSEMBLE])
  assert.equal(PHRASE_ENSEMBLE, 'Lire plusieurs lots ensemble coûte moins que les lire un par un.')
  assert.deepEqual(ligneCoutLots(devis(), 1), ['1 lot coché\u00a0: 1 analyse. Il vous en reste 28 ce mois.'])
})

test('un lot seul à plus d’une analyse : la phrase des pièces en double, jamais « moins de lots »', () => {
  const l = ligneCoutLots(devis({ unites: 2 }), 1)
  assert.ok(l.includes(PHRASE_PIECES_EN_DOUBLE))
  assert.ok(!l.join(' ').includes('moins de lots'))
})

test('solde insuffisant : dit calmement ce qui manque ; AO offert et plusieurs lots : « 1 analyse, soit un seul lot »', () => {
  assert.equal(ligneCoutLots(devis({ unites: 4, solde: 3, suffisant: false }), 4).at(-1), 'Il vous en manque 1.')
  const offert = ligneCoutLots(devis({ offre: 'free', unites: 2, solde: 1, suffisant: false }), 2)
  assert.equal(offert[0], '2 lots cochés\u00a0: 2 analyses. Il vous en reste 1.')
  assert.equal(offert.at(-1), PHRASE_AO_OFFERT)
  assert.equal(PHRASE_AO_OFFERT, 'Votre AO offert couvre 1 analyse, soit un seul lot.')
  // Même quand deux petits lots ne comptent que pour 1 analyse : le serveur refuse plusieurs lots à l'offre gratuite.
  const petits = ligneCoutLots(devis({ offre: 'free', unites: 1, solde: 1, suffisant: true }), 2)
  assert.equal(petits.at(-1), PHRASE_AO_OFFERT)
  assert.ok(!petits.includes(PHRASE_ENSEMBLE))
})

test('la ligne est une indication : atténuée pendant le calcul, absente sans estimation, jamais d’erreur', () => {
  assert.equal(renderToStaticMarkup(<LigneCoutLots estimation={undefined} nbLots={0} enCalcul={false} />), '')
  assert.match(renderToStaticMarkup(<LigneCoutLots estimation={undefined} nbLots={0} enCalcul />), /Calcul du coût de l’analyse…/)
  const html = renderToStaticMarkup(<LigneCoutLots estimation={devis({ unites: 2 })} nbLots={3} enCalcul />)
  assert.match(html, /3 lots cochés\u00a0: 2 analyses\. Il vous en reste 28 ce mois\./)
  assert.match(html, /aria-busy="true"/)
  assert.doesNotMatch(html, /rouge|erreur|alert/)
})

// ── Le geste de lancement ────────────────────────────────────────────────────
test('une analyse : pas de fenêtre, et « cout_confirme: 1 » est envoyé', async () => {
  const { p, appels, envoyes } = ports([devis({ unites: 1 })])
  assert.equal(doitConfirmer(devis({ unites: 1 })), false)
  assert.deepEqual(await lancerAvecDevis(p, null), { issue: 'lance' })
  assert.deepEqual(appels, ['estimer', 'lancer'], 'l’estimation précède le lancement')
  assert.deepEqual(envoyes, [1])
})

test('deux analyses : la fenêtre s’ouvre, rien ne part ; la confirmation lance avec cout_confirme: 2 sans réestimer', async () => {
  const { p, appels, envoyes } = ports([devis({ unites: 2 })])
  const premiere = await lancerAvecDevis(p, null)
  assert.equal(premiere.issue, 'confirmer')
  assert.equal(premiere.issue === 'confirmer' && premiere.devis.unites, 2)
  assert.deepEqual(appels, ['estimer'], 'aucun lancement avant la confirmation')
  assert.deepEqual(await lancerAvecDevis(p, 2), { issue: 'lance' })
  assert.deepEqual(envoyes, [2])
  assert.deepEqual(appels, ['estimer', 'lancer'])
})

test('annuler : aucun lancement n’a été fait (la fenêtre n’a rien décompté)', async () => {
  const { p, appels } = ports([devis({ unites: 3 })])
  await lancerAvecDevis(p, null)
  // l'utilisateur ferme la fenêtre : l'appelant n'appelle plus rien
  assert.ok(!appels.includes('lancer'))
})

test('412 : réestimation, fenêtre rouverte avec le nouveau chiffre et la phrase du serveur, aucune relance automatique', async () => {
  const phrase = 'Le dossier a changé depuis le devis : ce lancement compte maintenant pour 3 analyses.'
  const { p, appels, envoyes } = ports([devis({ unites: 3 })], [refus(412, phrase), 'ok'])
  const issue = await lancerAvecDevis(p, 2)
  assert.equal(issue.issue, 'confirmer')
  assert.equal(issue.issue === 'confirmer' && issue.devis.unites, 3)
  assert.equal(issue.issue === 'confirmer' && issue.phraseServeur, phrase)
  assert.deepEqual(appels, ['lancer', 'estimer'], 'un seul lancement refusé, puis une estimation : pas de boucle')
  assert.deepEqual(envoyes, [2])
  // c'est l'utilisateur qui reconfirme, avec le nouveau chiffre
  assert.deepEqual(await lancerAvecDevis(p, 3), { issue: 'lance' })
  assert.deepEqual(envoyes, [2, 3])
})

test('plafond dur : message, aucun lancement', async () => {
  const { p, appels } = ports([devis({ unites: 9, depasse_plafond_dur: true })])
  assert.deepEqual(await lancerAvecDevis(p, null), { issue: 'plafond' })
  assert.deepEqual(appels, ['estimer'])
  assert.equal(MSG_PLAFOND_DUR, 'Ce dossier est trop volumineux pour une seule analyse. Analysez-le lot par lot, ou retirez les pièces en double.')
})

test('estimation en échec : l’erreur remonte telle quelle, rien n’est lancé', async () => {
  const echec: PortsLancement = { estimer: async () => { throw refus(503, 'indisponible') }, lancer: async () => { throw new Error('ne doit pas partir') } }
  await assert.rejects(lancerAvecDevis(echec, null), (e: unknown) => (e as AxiosError).response?.status === 503)
})

test('les autres refus du lancement (402, 409…) remontent sans réestimation', async () => {
  const { p, appels } = ports([devis({ unites: 1 })], [refus(402, 'quota')])
  await assert.rejects(lancerAvecDevis(p, null), (e: unknown) => (e as AxiosError).response?.status === 402)
  assert.deepEqual(appels, ['estimer', 'lancer'])
})

// ── Le câblage ───────────────────────────────────────────────────────────────
test('le câblage : mêmes corps pour l’estimation et le lancement, cout_confirme toujours envoyé, 412 sans décompte', () => {
  const service = sansCommentaires(lire('src/services/lancementAnalyse.ts'))
  assert.match(service, /\/analyze\/estimation`, corps/)
  assert.match(service, /\/analyze`, \{ \.\.\.corps, cout_confirme: coutConfirme \}/)
  const hook = sansCommentaires(lire('src/hooks/useLancerLecture.ts'))
  assert.match(hook, /REFUS_AVANT_DECOMPTE = \[400, 409, 412, 422, 429, 503\]/)
  assert.match(hook, /const \{ estimer, lancer: envoyer \} = portsAnalyse\(project\.id, corps\)\s*const issue = await lancerAvecDevis\(\{\s*estimer,\s*lancer: \(cout\) => \{[^\n]*return envoyer\(cout\) \},\s*\}, confirme\)/)
  assert.match(hook, /\$\{MSG_PLAFOND_DUR\} \$\{RIEN_DECOMPTE\}/)
  assert.doesNotMatch(hook, /api\.post\(`\/projects\/\$\{project\.id\}\/analyze`/, 'le lancement ne passe que par le geste commun')
})

test('la relance de l’écran Analyse passe par le même geste, et sa fenêtre', () => {
  const code = sansCommentaires(lire('src/routes/project/StepAnalysis.tsx'))
  assert.match(code, /lancerAvecDevis\(portsAnalyse\(project\.id, \{ lots: \[lotOuvert\(project\)\] \}\), confirme\)/, 'le lot affiché, même si un autre s’est ouvert depuis')
  assert.match(code, /<ConfirmationLecture\b/)
  assert.doesNotMatch(code, /api\.post\(`\/projects\/\$\{project\.id\}\/analyze`/)
})

test('la fenêtre est le dialogue du système : titre, bouton « Lancer (N analyses) », « Annuler » ; l’écran Lots l’ouvre depuis le hook', () => {
  const dialogue = sansCommentaires(lire('src/components/project/LectureLots.tsx'))
  assert.match(dialogue, /<DialogueConfirmation/)
  assert.match(dialogue, /libelleConfirmer=\{demande \? libelleLancer\(demande\.devis\.unites\) : 'Lancer'\}/)
  assert.match(dialogue, /if \(!ouvert\) onAnnuler\(\)/, 'Échap, le voile et « Annuler » ferment sans rien lancer')
  assert.doesNotMatch(dialogue, /createPortal|<button\b|style=\{\{/)
  const lots = sansCommentaires(lire('src/routes/project/StepLotSelection.tsx'))
  assert.match(lots, /onAnnuler=\{lecture\.refuser\}/)
  assert.match(lots, /onConfirmer=\{lecture\.confirmer\}/)
  assert.match(lots, /placeholderData: keepPreviousData/)
  assert.match(lots, /useValeurDifferee\(cleCoches, 400\)/)
})

test('plus aucun texte ne dit « 1 unité par lot »', () => {
  for (const f of ['src/lib/coutLecture.ts', 'src/lib/coutAnalyse.ts', 'src/components/depot/CarteLotUnique.tsx', 'src/components/project/LectureLots.tsx', 'src/routes/project/StepLotSelection.tsx']) {
    const code = sansCommentaires(lire(f))
    assert.doesNotMatch(code, /décompte 1 unité|Chaque lot analysé|libelleUnites|1 unité par lot/, f)
  }
})
