// Étape « Décider » dans le gabarit : le résumé, « À vérifier avant de vous engager », « Points à éclaircir ». Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import { construireCarteAO } from '@/lib/carteAO'
import { cartesResumeAO, pointsAVerifier, texteACopier, libelleDateQuestions, sourceParMots, type DateQuestions, type ChampNegociation } from '@/lib/resumeAO'
import { PointsAEclaircirVue } from '@/components/project/PointsAEclaircir'
import AVerifierAvantEngagement from '@/components/project/AVerifierAvantEngagement'
import { BandeResume } from '@/components/etape'
import SynorixScoreCard from '@/components/project/SynorixScoreCard'
import FormulaireMemoire from '@/components/project/FormulaireMemoire'
import { VARIABLES_VIDES } from '@/lib/memoireGeneration'
import type { Project } from '@/types'
import { ecran } from './outils/ecran'
import { lire, sansCommentaires } from './outils/sources'

const SOURCE = { document: 'RC-demo.pdf', page: 4, excerpt: 'Les offres sont remises avant le 20 novembre 2026.' }
const DATE_RELATIVE: DateQuestions = { statut: 'trouvee', regle: 'relative', date: '2027-03-12', heure: null, jours: 10, document: 'RC-demo.pdf', extrait: 'au plus tard 10 jours avant la date limite', motif: null, rappel: 'Rappel inventé.' }
const faits = construireCarteAO({
  projet: { name: 'AO inventé' },
  champs: {
    date_limite_remise: { value: { date: '2026-11-20', heure: '12h00' }, source: SOURCE },
    visite_site: { value: { statut: 'obligatoire', date: null }, source: { document: 'RC-demo.pdf', page: 5, excerpt: 'Visite obligatoire.' } },
  },
  pieces: [{ status: 'present', jointe: true, valable_jusqu_au: '2027-03-01' }, { status: 'manquant' }, { status: 'manquant' }],
  maintenant: new Date(2026, 10, 10, 9),
})

test('le résumé : remise (date, jour, heure, temps restant, source), date limite des questions, pièces avec jauge, exigences', () => {
  const voir = () => undefined
  const cartes = cartesResumeAO(faits, { total: 62, obligatoires: 41 }, voir, DATE_RELATIVE)
  assert.deepEqual(cartes.map((c) => c.libelle), ['Remise des offres', 'Questions à l’acheteur jusqu’au', 'Pièces à joindre', 'Exigences relevées'])
  const [remise, questions, pieces, exigences] = cartes
  assert.equal(remise.valeur, '20 novembre 2026')
  assert.equal(remise.detail, 'vendredi · 12h00 · dans 10 jours')
  assert.equal(remise.source?.libelle, 'RC-demo.pdf · page 4')
  assert.deepEqual([questions.valeur, questions.detail], ['12 mars 2027', '10 jours avant la remise des offres'])
  assert.equal(questions.source?.libelle, 'RC-demo.pdf')
  assert.deepEqual([pieces.valeur, pieces.detail, pieces.etat, pieces.jauge], ['2', '1 prête', 'a-verifier', { rempli: 1, total: 3 }])
  assert.equal(exigences.valeur, '62')
  const html = renderToStaticMarkup(<BandeResume cartes={cartes} />)
  assert.match(html, /Source : RC-demo\.pdf · page 4/)
  assert.match(html, /Voir dans le dossier/)
  // date des questions illisible : « À vérifier dans le règlement », jamais une date inventée
  const inconnue = cartesResumeAO(faits, null, voir, { ...DATE_RELATIVE, statut: 'a_verifier', date: null, document: null, extrait: null })
  assert.deepEqual(inconnue.find((c) => c.libelle.startsWith('Questions'))?.valeur, 'À vérifier dans le règlement')
})

test('les pièces : ce qui est à joindre en grand, le reste de leur état dessous ; « Prêt » seulement quand rien ne reste', () => {
  const carte = (...pieces: object[]) => cartesResumeAO(construireCarteAO({ projet: {}, pieces: pieces as never }), null).find((c) => c.libelle === 'Pièces à joindre')
  const [prete, aConfirmer, aJoindre] = [{ status: 'present', jointe: true }, { status: 'warning', jointe: true }, { status: 'manquant' }]
  assert.deepEqual([carte(prete, aConfirmer)?.valeur, carte(prete, aConfirmer)?.detail, carte(prete, aConfirmer)?.etat], ['0', '1 prête · 1 à confirmer', 'a-verifier'])
  assert.deepEqual([carte(prete)?.detail, carte(prete)?.etat, carte(prete)?.rien], ['1 prête', 'pret', 'Aucune'])
  assert.equal(carte(aJoindre, aJoindre)?.detail, 'sur 2 demandées au dépôt')
  assert.equal(carte({ status: 'manquant', obligation: 'facultatif' }), undefined, 'rien n’est demandé au dépôt : pas de carte')
})

test('sans remise lisible : « À vérifier dans le règlement », jamais une date inventée ; sans pièces ni exigences : pas de carte vide', () => {
  const cartes = cartesResumeAO([], null)
  assert.deepEqual(cartes.map((c) => [c.libelle, c.valeur, c.etat]), [['Remise des offres', 'À vérifier dans le règlement', 'a-verifier']])
})

test('une offre à signer dès le dépôt se sait en décidant : le certificat se commande à l’avance', () => {
  const source = { document: 'RC.pdf', page: 8, excerpt: 'Les propositions doivent être signées de manière électronique.' }
  const [electronique] = pointsAVerifier({ signature_offre: { value: 'electronique', source } }, {}, [])
  assert.deepEqual([electronique.id, electronique.valeur, electronique.source], ['signature', 'L’offre se remet signée électroniquement, dès le dépôt.', source])
  assert.match(electronique.precision ?? '', /certificat de signature/)
  const [signee] = pointsAVerifier({ signature_offre: { value: 'signee', source } }, {}, [])
  assert.deepEqual([signee.valeur, signee.precision], ['L’offre se remet signée, dès le dépôt.', undefined])
  assert.deepEqual(pointsAVerifier({ signature_offre: { value: null, source: null } }, {}, []), [])
})

test('« À vérifier avant de vous engager » : chaque point avec sa source, les pénalités en une ligne et un lien', () => {
  const exigences = [
    { exigence_text: 'Les variantes sont interdites.', source_document: 'RC-demo.pdf', source_page: 7, source_excerpt: 'Les variantes ne sont pas admises.' },
    { exigence_text: 'Une retenue de garantie est opérée.', source_document: 'CCAP-demo.pdf', source_page: 12, source_excerpt: null },
  ]
  const points = pointsAVerifier(
    {
      penalites: { value: { retard: '1/3000 du montant par jour', plafond: '10 %' }, source: { document: 'CCAP-demo.pdf', page: 13, excerpt: null } },
      delai_execution: { value: '8 mois', source: { document: 'CCAP-demo.pdf', page: 3, excerpt: null } },
      visite_site: { value: { statut: 'obligatoire', date: '2026-11-05' }, source: { document: 'RC-demo.pdf', page: 5, excerpt: null } },
    },
    { variantes_autorisees: false, retenue_garantie_pct: 5, caution_remplacante: true, validite_offres_jours: 120 },
    exigences, new Date('2026-11-05T21:00:00Z'),
  )
  assert.deepEqual(points.map((p) => p.id), ['penalites', 'delai', 'visite', 'variantes', 'garanties', 'validite'])
  const par = Object.fromEntries(points.map((p) => [p.id, p]))
  assert.equal(par.penalites.valeur, 'Le marché prévoit des pénalités de retard.')
  assert.ok(!/3000|10 %/.test(par.penalites.valeur), 'le détail des pénalités vit dans le bloc trésorerie')
  assert.equal(par.penalites.versTresorerie, true)
  const variantes = (autorisees: boolean, sur: string[] = []) =>
    pointsAVerifier({ variantes: { value: { autorisees, sur }, source: null } }, { variantes_autorisees: true }, []).map((p) => p.valeur)
  assert.deepEqual(variantes(false), ['Les variantes ne sont pas autorisées pour ce lot.'], 'le règlement les permet à un autre lot')
  assert.deepEqual(variantes(true, ['Structures de chaussée', 'Bordures']), ['Les variantes sont autorisées pour ce lot\u00a0: Structures de chaussée, Bordures.'])
  const [ailleurs] = pointsAVerifier({ variantes: { value: { autorisees: null, sur: [], pour: ['1', '3'] }, source: null } }, { variantes_autorisees: true }, [])
  assert.deepEqual([ailleurs.valeur, ailleurs.precision], ['Le règlement n’en parle que pour les lots 1 et 3.', 'Avant d’en proposer une pour ce lot, demandez à l’acheteur s’il l’accepte.'])
  const [contredit] = pointsAVerifier({ variantes: { value: { autorisees: null, sur: [], contredit: ['Variante Sans', 'Les variantes sont autorisées.'] }, source: null } }, { variantes_autorisees: false }, [])
  assert.deepEqual([contredit.valeur, contredit.precision], ['Le règlement dit les deux\u00a0: «\u00a0Variante Sans\u00a0» et «\u00a0Les variantes sont autorisées.\u00a0»', 'Avant d’en proposer une, demandez à l’acheteur s’il les accepte.'])
  const duTableau = pointsAVerifier({ variantes: { value: { autorisees: true, sur: [], condition: 'Une seule variante par candidat.', base: true }, source: null } }, {}, [])[0]
  assert.deepEqual([duTableau.valeur, duTableau.precision], ['Les variantes sont autorisées pour ce lot.', 'Une seule variante par candidat. L’offre de base reste obligatoire.'])
  const negociation = (value: NonNullable<ChampNegociation['value']>) => pointsAVerifier({ negociation: { value, source: null } }, {}, []).map((p) => [p.libelle, p.valeur, p.precision])[0]
  assert.deepEqual(negociation({ regime: 'prevue', avec: 'les 3 candidats sélectionnés', sans_elle: true }),
    ['Négociation', 'L’acheteur prévoit de négocier avec les 3 candidats sélectionnés.', 'Il peut aussi attribuer le marché sur les offres remises, sans négocier.'])
  assert.deepEqual(negociation({ regime: 'reservee', avec: null, sans_elle: false }), ['Négociation', 'L’acheteur se réserve la possibilité de négocier.', undefined])
  for (const avec of [null, 'les candidats'])
    assert.deepEqual(negociation({ regime: 'exclue', avec, sans_elle: false }), ['Négociation', 'Le règlement n’en prévoit pas.', undefined])
  const tranche = (quand: string | null, sans_indemnite: boolean, plusieurs = false) =>
    pointsAVerifier({ tranches_optionnelles: { value: { quand, sans_indemnite, plusieurs }, source: null } }, {}, []).map((p) => [p.libelle, p.valeur, p.precision])[0]
  assert.deepEqual(tranche('dans un délai de 24 mois maximum à l’issue de la tranche ferme', true),
    ['Tranche optionnelle', 'Décidée par l’acheteur dans un délai de 24 mois maximum à l’issue de la tranche ferme.', 'Aucune indemnité si l’acheteur ne la retient pas.'])
  assert.deepEqual(tranche('durant le délai d’exécution des travaux', false, true), ['Tranches optionnelles', 'Décidées par l’acheteur durant le délai d’exécution des travaux.', undefined])
  assert.deepEqual(tranche(null, true, true), ['Tranches optionnelles', 'Aucune indemnité si l’acheteur ne les retient pas.', undefined])
  assert.equal(par.visite.valeur, 'Obligatoire, le jeudi 5 novembre 2026')
  const [limitee] = pointsAVerifier({ visite_site: { value: { statut: 'facultative', date: null, limites: [
    { quoi: 'demande', delai: '8 jours calendaires', jours: 8 }, { quoi: 'visite', date: '2027-01-15' }] }, source: null } }, {}, [])
  assert.equal(limitee.precision, 'À demander au plus tard 8 jours calendaires avant la remise des offres. À faire au plus tard le vendredi 15 janvier 2027.')
  const [assurances] = pointsAVerifier(null, { assurances_specifiques: ['Décennale', 'Responsabilité civile, dommages corporels compris', 'Décennale (sous-traitants)'] }, [])
  assert.equal(assurances.valeur, 'Décennale\u00a0; Responsabilité civile, dommages corporels compris', 'une assurance peut porter une virgule')
  // le règlement demande « la preuve d’une assurance » ; l’article du cahier des clauses nomme celles que l’écran affiche
  const ex = (source_document: string, source_page: number, exigence_text: string) => ({ source_document, source_page, exigence_text, source_excerpt: null })
  const dans = [ex('RC.pdf', 8, 'Fournir la preuve d’une assurance pour les risques professionnels.'), ex('CCAP.pdf', 9, 'Souscrire une assurance de responsabilité civile, dommages corporels compris.'),
    ex('CCAP.pdf', 10, 'Souscrire une assurance responsabilité civile.')]
  const source = (i: number) => pointsAVerifier(null, { assurances_specifiques: ['Responsabilité civile, dommages corporels compris'] }, dans.slice(0, i) as never)[0].source
  assert.deepEqual([source(1)?.document, source(3)?.document, source(3)?.page], ['RC.pdf', 'CCAP.pdf', 9])
  const proposee = (v: Record<string, unknown>) => pointsAVerifier({ visite_site: { value: { statut: 'obligatoire', ...v }, source: null } } as never, {}, [], new Date('2024-06-01')).find((p) => p.id === 'visite')?.valeur
  const deux = ['2024-07-11', '2024-07-18']
  assert.equal(proposee({ date: deux[0], jours: deux }), 'Obligatoire, jours proposés\u00a0: jeudi 11 juillet ou jeudi 18 juillet 2024')
  assert.equal(proposee({ date: '2026-12-29', jours: ['2026-12-29', '2027-01-05', '2027-01-07'] }), 'Obligatoire, jours proposés\u00a0: mardi 29 décembre 2026, mardi 5 janvier ou jeudi 7 janvier 2027')
  assert.equal(proposee({ date: deux[0], jours: deux, periode: true }), 'Obligatoire, du jeudi 11 juillet au jeudi 18 juillet 2024')
  assert.equal(proposee({ date: '2024-07-01', jours: [1, 2, 3, 4, 5].map((j) => `2024-07-0${j}`) }), 'Obligatoire, 5 jours proposés, du lundi 1er juillet au vendredi 5 juillet 2024')
  // le premier jour est passé : il ne reste que les autres ; tous passés, ils se disent encore
  const restant = (jour: string, v: Record<string, unknown> = {}) => pointsAVerifier(
    { visite_site: { value: { statut: 'facultative', conseillee: true, date: deux[0], jours: deux, heures: { [deux[1]]: 'à 10\u00a0h' }, ...v }, source: null } } as never, {}, [], new Date(jour)).find((p) => p.id === 'visite')?.valeur
  assert.equal(restant('2024-07-12'), 'Recommandée par l’acheteur, le jeudi 18 juillet 2024 à 10\u00a0h')
  assert.equal(restant('2024-07-18'), 'Recommandée par l’acheteur, le jeudi 18 juillet 2024 à 10\u00a0h')
  assert.equal(restant('2024-07-19'), 'Recommandée par l’acheteur, jours proposés\u00a0: jeudi 11 juillet ou jeudi 18 juillet 2024 à 10\u00a0h')
  assert.equal(restant('2024-07-12', { periode: true }), 'Recommandée par l’acheteur, du jeudi 11 juillet au jeudi 18 juillet 2024, à 10\u00a0h')
  assert.equal(proposee({ date: null }), 'Obligatoire, date à planifier')
  // l'heure du rendez-vous, quand le règlement l'écrit
  const h = 'à 14\u00a0h'
  assert.equal(proposee({ date: deux[0], heures: { [deux[0]]: h } }), `Obligatoire, le jeudi 11 juillet 2024 ${h}`)
  assert.equal(proposee({ date: deux[0], jours: deux, heures: { [deux[0]]: h, [deux[1]]: 'à 10\u00a0h' } }), `Obligatoire, jours proposés\u00a0: jeudi 11 juillet ${h} ou jeudi 18 juillet 2024 à 10\u00a0h`)
  assert.equal(proposee({ date: deux[0], jours: deux, heures: { [deux[0]]: h } }), `Obligatoire, jours proposés\u00a0: jeudi 11 juillet ${h} ou jeudi 18 juillet 2024`)
  assert.equal(proposee({ date: deux[0], jours: deux, heures: { [deux[0]]: h, [deux[1]]: h } }), `Obligatoire, jours proposés\u00a0: jeudi 11 juillet ou jeudi 18 juillet 2024, chaque fois ${h}`)
  assert.equal(proposee({ date: deux[0], jours: deux, periode: true, heures: { [deux[1]]: 'de 9\u00a0h à 12\u00a0h' } }), 'Obligatoire, du jeudi 11 juillet au jeudi 18 juillet 2024, de 9\u00a0h à 12\u00a0h')
  // combien de temps avant elle il faut prévenir ; une fois passée, plus rien à annoncer
  const annoncee = (quand: string, limite: Record<string, unknown>) => pointsAVerifier(
    { visite_site: { value: { statut: 'obligatoire', date: deux[0], limites: [{ quoi: 'annonce', ...limite }] }, source: null } } as never, {}, [], new Date(quand)).find((p) => p.id === 'visite')?.precision
  assert.equal(annoncee('2024-06-01', { delai: '3 jours', jours: 3 }), 'Prévenez l’acheteur au plus tard 3 jours avant la visite.')
  assert.equal(annoncee('2024-06-01', {}), 'Sur inscription ou rendez-vous auprès de l’acheteur.')
  assert.ok(!/Prévenez/.test(annoncee('2024-08-01', { delai: '3 jours', jours: 3 }) ?? ''))
  // manquée, elle fait écarter l'offre : une date passée se dit, et en premier
  const le = (jour: string, v: Record<string, unknown>) => pointsAVerifier(
    { delai_execution: { value: '8 mois', source: null }, visite_site: { value: { statut: 'obligatoire', ...v }, source: null } } as never, {}, [], new Date(`${jour}T12:00:00Z`))
  assert.deepEqual(le('2026-12-26', { date: '2026-12-08' }).map((p) => p.id), ['visite', 'delai'])
  const [passee] = le('2026-12-26', { date: '2026-12-08' })
  assert.equal(passee.valeur, 'Obligatoire, le mardi 8 décembre 2026')
  assert.match(passee.precision ?? '', /^Cette date est passée\. Si vous avez fait la visite, joignez son attestation à l’étape Pièces\./)
  for (const [jour, v] of [['2026-12-08', { date: '2026-12-08' }], ['2026-12-10', { date: '2026-12-08', jours: ['2026-12-08', '2026-12-15'] }],
    ['2026-12-26', { statut: 'facultative', date: '2026-12-08' }], ['2026-12-26', { date: null }]] as const) {
    assert.ok(!/passée/.test(JSON.stringify(le(jour, v))), JSON.stringify(v))
  }
  assert.match(le('2026-12-26', { date: null, limites: [{ quoi: 'visite', date: '2026-12-18' }] })[0].precision ?? '', /passée/)
  // les jours sans visite que le règlement annonce ne sont pas ceux de la visite, et aident à la planifier
  const [ferme] = pointsAVerifier({ visite_site: { value: { statut: 'obligatoire', date: null, sans: [['2026-12-23', '2027-01-03'], ['2027-01-08', '2027-01-08']] }, source: null } }, {}, [])
  assert.deepEqual([ferme.valeur, ferme.precision],
    ['Obligatoire, date à planifier', 'Aucune visite du mercredi 23 décembre 2026 au dimanche 3 janvier 2027, ni le vendredi 8 janvier 2027.'])
  const visites = (['facultative', 'aucune', 'non_mentionnee'] as const).map((statut) => pointsAVerifier({ visite_site: { value: { statut, date: null }, source: null } }, {}, []))
  assert.deepEqual(visites.map((v) => v.map((p) => p.valeur)), [['Facultative'], [], []], 'une visite qui n’a pas lieu n’est pas à vérifier')
  assert.equal(par.visite.precision, undefined)
  assert.equal(par.variantes.valeur, 'Les variantes ne sont pas autorisées.')
  assert.equal(par.variantes.source?.page, 7)
  assert.equal(par.garanties.valeur, 'Retenue de garantie de 5\u00a0%, remplaçable par une garantie bancaire.', 'le nombre et son signe d’un seul tenant (FIN-ECR)')
  assert.equal(par.garanties.source?.document, 'CCAP-demo.pdf')
  // un contrat sans retenue, ou qui n'en écrit pas le taux : rien n'est « remplaçable » ici
  for (const retenue_garantie_pct of [null, 0]) {
    assert.deepEqual(pointsAVerifier({}, { retenue_garantie_pct, caution_remplacante: true }, []).filter((p) => p.id === 'garanties'), [])
  }
  // la validité se dit comme le règlement l'écrit ; une analyse d'avant ce champ n'en a que le nombre de jours
  assert.equal(par.validite.valeur, '120 jours')
  const [six] = pointsAVerifier({ validite_offres: { value: '6 mois', source: { document: 'RC-demo.pdf', page: 4, excerpt: null } } }, { validite_offres_jours: 180 }, exigences)
  assert.deepEqual([six.valeur, six.source?.page], ['6 mois', 4])
  // une pièce exige la visite, le règlement non : la valeur est la plus stricte, sa source est cette pièce, et le désaccord se lit dessous
  const [exigee] = pointsAVerifier({ visite_site: { value: { statut: 'obligatoire', date: null, reglement: 'conseillée' }, source: { document: 'Clauses-demo.pdf', page: 6, excerpt: null } } }, {}, [])
  assert.equal(exigee.valeur, 'Obligatoire, date à planifier')
  assert.match(renderToStaticMarkup(<AVerifierAvantEngagement points={[exigee]} onVoir={() => undefined} />),
    /Obligatoire, date à planifier<p[^>]*>Le règlement la conseille seulement, cette pièce l’exige avant l’offre\.<\/p>.*Clauses-demo\.pdf · page 6/)
  const html = renderToStaticMarkup(<AVerifierAvantEngagement points={points} onVoir={() => undefined} onVoirPenalites={() => undefined} />)
  assert.match(html, /À vérifier avant de vous engager/)
  assert.equal((html.match(/data-fait=/g) ?? []).length, 6)
  assert.match(html, /Voir les pénalités/)
  assert.doesNotMatch(html, /manquant|incomplet|absent/i)
  assert.deepEqual(pointsAVerifier(null, null, []), [])
  // « durée de garantie des articles » n'est pas la retenue de garantie : sans sa clause, aucune source plutôt qu'une autre page
  const sav = { ...exigences[0], exigence_text: 'Décrire le SAV pendant la durée de garantie des articles', source_document: 'RC-demo.pdf', source_page: 11, source_excerpt: null }
  const retenue = { ...sav, exigence_text: 'Accepter une retenue de garantie de 5 %', source_document: 'CCAP-demo.pdf', source_page: 9 }
  const garanties = (...lues: typeof exigences) => pointsAVerifier({}, { retenue_garantie_pct: 5 }, lues)[0].source
  assert.deepEqual([garanties(sav), garanties(sav, retenue)?.document], [null, 'CCAP-demo.pdf'])
  assert.equal(sourceParMots([], /x/), null)
})

const POINT = { question: 'Pourriez-vous préciser le phasage retenu pour fixer le délai d’exécution ?', pourquoi: 'Le délai dépend d’un phasage non décrit.', source_document: 'RC-demo.pdf', source_page: 4, extrait: 'le délai est à préciser selon le phasage' }
const PREP = { onPreparer: () => undefined, enCours: false, erreur: null }

test('le texte à copier : poli, sans le « pourquoi », avec la référence du dossier', () => {
  const t = texteACopier(POINT)
  assert.match(t, /^Bonjour,\n\nPourriez-vous préciser/)
  assert.match(t, /\(Référence : RC-demo\.pdf, page 4\.\)/)
  assert.match(t, /Merci par avance de votre réponse\.$/)
  assert.ok(!t.includes('Le délai dépend'))
})

test('la date limite des questions : calculée avec sa règle, ou « À vérifier dans le règlement »', () => {
  assert.deepEqual(libelleDateQuestions(DATE_RELATIVE), { libelle: 'Date limite des questions', valeur: 'vendredi 12 mars 2027', precision: '10 jours avant la remise des offres' })
  const absente: DateQuestions = { statut: 'a_verifier', regle: null, date: null, heure: null, jours: null, document: null, extrait: null, motif: 'Aucune date…' }
  assert.equal(libelleDateQuestions(absente).valeur, 'À vérifier dans le règlement')
  assert.equal(libelleDateQuestions(undefined).valeur, 'À vérifier dans le règlement')
  const formule = { ...absente, regle: 'relative' as const, jours: 5, document: 'RC-demo.pdf', extrait: 'cinq jours ouvrés avant la date limite' }
  assert.match(libelleDateQuestions(formule).precision ?? '', /formule/)
})

test('points à éclaircir : invitation sans unité décomptée, puis questions sourcées avec « Copier », ou « rien à poser »', () => {
  const avant = renderToStaticMarkup(<PointsAEclaircirVue points={undefined} date={DATE_RELATIVE} preparation={PREP} />)
  assert.match(avant, /Source\s: RC-demo\.pdf</)
  assert.match(renderToStaticMarkup(<PointsAEclaircirVue points={undefined} date={{ ...DATE_RELATIVE, page: 20 }} preparation={PREP} />), /Source\s: RC-demo\.pdf · page\s20</)
  assert.match(avant, /Préparer les questions/)
  assert.match(avant, /ne décompte rien de votre abonnement/)
  assert.doesNotMatch(avant, /€|euro/i)
  assert.match(avant, /vendredi 12 mars 2027/)

  const enCours = renderToStaticMarkup(<PointsAEclaircirVue points={undefined} date={null} preparation={{ ...PREP, enCours: true }} />)
  assert.match(enCours, /aria-busy="true"/)
  assert.match(enCours, /Cela prend une à deux minutes\. Vous pouvez rester sur cette page/)

  const avec = renderToStaticMarkup(<PointsAEclaircirVue points={[POINT, { ...POINT, question: 'Pourriez-vous confirmer la durée du préavis avant intervention ?', source_page: null }]} date={DATE_RELATIVE} onVoir={() => undefined} preparation={PREP} />)
  assert.equal((avec.match(/data-point-a-eclaircir/g) ?? []).length, 2)
  assert.match(avec, /Source : RC-demo\.pdf · page 4/)
  assert.match(avec, /Source : RC-demo\.pdf</)
  assert.equal((avec.match(/Copier la question/g) ?? []).length, 2)
  assert.doesNotMatch(avec, /Préparer les questions/)

  const vide = renderToStaticMarkup(<PointsAEclaircirVue points={[]} date={null} preparation={PREP} />)
  assert.match(vide, /rien à poser à l’acheteur/)
})

test('la question sur les pièces annoncées et non trouvées passe en tête, même avant toute préparation', () => {
  const annoncees = { ...POINT, question: 'Le règlement annonce le diagnostic plomb : pourriez-vous nous le transmettre ?', source_page: 6 }
  const avant = renderToStaticMarkup(<PointsAEclaircirVue points={undefined} annoncees={annoncees} date={null} preparation={PREP} />)
  assert.ok(avant.indexOf('diagnostic plomb') > 0 && avant.indexOf('diagnostic plomb') < avant.indexOf('Préparer les questions'))
  const apres = renderToStaticMarkup(<PointsAEclaircirVue points={[POINT]} annoncees={annoncees} date={null} preparation={PREP} copies={new Set([annoncees.question])} />)
  assert.ok(apres.indexOf('diagnostic plomb') < apres.indexOf('phasage retenu'))
  assert.match(apres, /diagnostic plomb[\s\S]*Copié[\s\S]*phasage retenu[\s\S]*Copier la question/)
  assert.doesNotMatch(renderToStaticMarkup(<PointsAEclaircirVue points={[]} annoncees={annoncees} date={null} preparation={PREP} />), /rien à poser/)
})

test('préparer les questions : l’écran attend plus longtemps que le serveur, qui essaie deux fois', () => {
  const [, ecran] = lire('src/components/project/PointsAEclaircir.tsx').match(/points-a-eclaircir`, \{\}, \{ timeout: ([\d_]+) \}/) ?? []
  const [, serveur] = lire('../backend/services/points_eclaircir.py').match(/^DELAI_S = ([\d.]+)/m) ?? []
  assert.ok(Number(ecran.replaceAll('_', '')) > 2 * Number(serveur) * 1000)
})

test('l’écran Décider passe par le gabarit : une seule action principale en tête, les sections dans l’ordre, aucun doublon des pénalités', () => {
  const code = sansCommentaires(lire('src/routes/project/StepAnalysis.tsx'))
  assert.match(code, /<GabaritEtape\s+titre="Décider"/)
  assert.equal((code.match(/actionPrincipale=/g) ?? []).length, 1)
  // FIN-B1 (jury, tour 1) — la décision EN TÊTE, les faits du marché à côté ; puis à vérifier, trésorerie et calendrier, points à éclaircir, exigences
  const ordre = ['titre="Décision"', 'titre="Le marché en bref"', '<AVerifierAvantEngagement', 'Trésorerie et calendrier', '<PointsAEclaircir ', 'titre="Les exigences du dossier"'].map((m) => code.indexOf(m))
  assert.ok(ordre.every((n, i) => n > 0 && (i === 0 || n > ordre[i - 1])), `ordre des sections : ${ordre}`)
  // A1 — l'action de l'en-tête est la décision : « On y va », la vraie ellipse pendant la validation, puis « Passer aux pièces »
  assert.match(code, /<Bouton variante="principal" onClick=\{handleValidate\} enCours=\{isValidating\} libelleEnCours="Validation…">\s*\{isStepAlreadyDone \? 'Passer aux pièces' : 'On y va'\}/)
  assert.doesNotMatch(code, /Sparkles|Validation\.\.\./)
  // A15 — catégories d'exigences repliables, annoncées ; tableau du système (pages de 50) ; filtre par catégorie en puces
  assert.match(code, /aria-expanded=\{open\} aria-controls=\{idContenu\}/)
  assert.match(code, /<div id=\{idContenu\} hidden=\{!open\}>/)
  assert.match(code, /<Tableau\s+libelle=\{`Exigences : \$\{CATEGORY_LABELS\[category\]\}`\}/)
  assert.doesNotMatch(code, /<PuceFiltre|<BandeResume|<PastilleEtat/, 'ni puces qui doublent les catégories, ni bande de cases, ni pastille « Obligatoire » sur chaque ligne')
  // les états : l'erreur dit son erreur (plus de fenêtre « Analyse… 0 % »), l'attente est dans la page
  assert.match(code, /requeteExigences\.isError && requeteExigences\.data === undefined\) return \(\s*<GabaritEtape[^>]*>\s*<EtatErreur/)
  assert.ok(code.indexOf('<EtatErreur') < code.indexOf('<ProgressDisplay'), 'l’erreur passe avant l’écran d’attente')
  assert.doesNotMatch(code, /variant="modal"|createPortal|<button\b|<input\b|<select\b|style=\{\{|font-mono|Geist Mono|💡/)
  // l'action principale n'est pas doublée sur ordinateur : la barre ne la porte qu'au téléphone ; là, l'en-tête ne monte pas la
  // sienne (montée cachée, elle faisait céder l'aplat : aucun bouton principal, E2E du 12/11), et la barre porte la décision
  // tant qu'elle n'est pas prise, puis « Suivant : Pièces »
  // COR-B1 (jury, tour 3 : « On y va » écrit trois fois) : la décision se prend dans la carte ; l'en-tête ne porte l'action
  // (« Passer aux pièces ») qu'une fois la décision prise
  assert.match(code, /actionPrincipale=\{tel \|\| !isStepAlreadyDone \? undefined : boutonDecision\}/)
  assert.match(code, /allerDansLaBarre=\{tel\}/)
  assert.match(code, /<ActionsBarreTel>\s*\{tel && !isStepAlreadyDone \? boutonDecision : <BoutonSuite\s+etape="Pièces"/)
  // aucune question ni donnée de prix côté écran
  for (const f of ['src/components/project/PointsAEclaircir.tsx', 'src/components/project/AVerifierAvantEngagement.tsx', 'src/lib/resumeAO.ts']) {
    assert.doesNotMatch(sansCommentaires(lire(f)), /#[0-9a-fA-F]{3,8}\b|rgba?\(/, `${f} : aucune couleur écrite`)
  }
})

test('réponse de l’acheteur N jours avant la remise : « Réponses de l’acheteur jusqu’au », « Posez vos questions avant cette date », source du règlement', () => {
  const reponse: DateQuestions = { ...DATE_RELATIVE, regle: 'reponse_acheteur', date: '2027-03-16', jours: 6 }
  const l = libelleDateQuestions(reponse)
  assert.equal(l.libelle, 'Réponses de l’acheteur jusqu’au')
  assert.equal(l.valeur, 'mardi 16 mars 2027')
  assert.match(l.precision ?? '', /^Posez vos questions avant cette date : l’acheteur répond 6 jours avant la remise des offres\.$/)
  const html = renderToStaticMarkup(<PointsAEclaircirVue points={[]} date={reponse} onVoir={() => undefined} preparation={PREP} />)
  assert.match(html, /Réponses de l’acheteur jusqu’au/)
  assert.match(html, /Posez vos questions avant cette date/)
  assert.match(html, /Source : RC-demo\.pdf/)
  const carte = cartesResumeAO([], null, undefined, reponse).find((c) => c.libelle.startsWith('Réponses'))
  assert.equal(carte?.valeur, '16 mars 2027')
})

test('Une question dont l’acheteur a déjà parlé passe en dernier et renvoie à sa réponse', () => {
  const point = (question: string) => ({ question, pourquoi: 'Le règlement ne le dit pas.', source_document: 'RC-demo.pdf', source_page: 4, extrait: 'La visite.' })
  const [visite, delai] = [point('La visite est-elle obligatoire ?'), point('Le délai comprend-il la préparation ?')]
  const html = renderToStaticMarkup(<PointsAEclaircirVue points={[visite, delai]} date={null} onVoir={() => undefined} preparation={PREP}
    repondues={[{ question: visite.question, document: 'Réponse 1.pdf', page: 1, extrait: 'Visite obligatoire ?' }]} />)
  assert.ok(html.indexOf('Le délai comprend-il') < html.indexOf('La visite est-elle'))
  const derniere = html.slice(html.indexOf('La visite est-elle'))
  assert.match(derniere, /L’acheteur a déjà répondu à une question proche/)
  assert.match(derniere, /Source\s: Réponse 1\.pdf/)
  assert.doesNotMatch(derniere, /Le règlement ne le dit pas|RC-demo/)
  assert.equal(html.match(/déjà répondu/g)?.length, 1)
  assert.match(derniere, /voyez si sa réponse suffit avant/)
  // Ses mots, quand ils se détachent de la question : la réponse se lit sans ouvrir la pièce.
  const dite = renderToStaticMarkup(<PointsAEclaircirVue points={[visite]} date={null} onVoir={() => undefined} preparation={PREP}
    repondues={[{ question: visite.question, document: 'Réponse 1.pdf', page: 1, extrait: 'Visite obligatoire ?', reponse: 'La visite reste facultative.' }]} />)
  assert.match(dite.replace(/<[^>]+>/g, ''), /question proche\s: «\sLa visite reste facultative\.\s» Voyez si cela suffit avant/)
})

// ── Mission finale (10/11) : les cartes de Décider sont celles du système ──
test('Une visite que personne n’impose, mais que le règlement note, se dit notée', () => {
  const champs = (notee: boolean) => ({ visite_site: { value: { statut: 'facultative' as const, date: null, notee }, source: null } })
  const visite = (notee: boolean) => [
    pointsAVerifier(champs(notee), {}, []).find((p) => p.id === 'visite')?.valeur,
    construireCarteAO({ projet: { name: 'AO inventé' }, champs: champs(notee) }).find((f) => f.id === 'visite')?.valeur,
  ]
  assert.deepEqual(visite(true), ['Facultative, mais notée', 'Facultative, mais notée'])
  assert.deepEqual(visite(false), ['Facultative', 'Facultative'])
})

test('Ce que l’acheteur a répondu sur la visite se dit : recommandée, ou prise en compte dans l’analyse des offres', () => {
  const dite = (dit: object) => construireCarteAO({ projet: { name: 'AO inventé' }, champs: { visite_site: { value: { statut: 'facultative' as const, date: null, ...dit }, source: null } } })
    .find((f) => f.id === 'visite')?.valeur
  assert.equal(dite({ conseillee: true, compte: true }), 'Recommandée, et prise en compte dans l’analyse des offres')
  assert.equal(dite({ compte: true }), 'Facultative, mais prise en compte dans l’analyse des offres')
  assert.equal(dite({ conseillee: true }), 'Recommandée par l’acheteur')
  assert.equal(dite({ conseillee: true, notee: true }), 'Recommandée, et notée')
})

test('Une visite exigée pour d’autres lots : facultative pour celui-ci, et le règlement dit pour lesquels', () => {
  const visite = (v: object) => ({ visite_site: { value: { statut: 'facultative' as const, date: null, exigee_pour: 'lots 1 à 7, 9 et 13', ...v }, source: null } })
  const point = (v: object) => pointsAVerifier(visite(v), {}, []).find((p) => p.id === 'visite')
  assert.equal(construireCarteAO({ projet: { name: 'AO inventé' }, champs: visite({}) }).find((f) => f.id === 'visite')?.valeur, 'Facultative pour ce lot')
  assert.equal(point({})?.valeur, 'Facultative pour ce lot')
  assert.equal(point({})?.precision, 'Le dossier ne l’exige que pour les lots 1 à 7, 9 et 13.')
  assert.equal(point({ exigee_pour: 'lot 3' })?.precision, 'Le dossier ne l’exige que pour le lot 3.')
  assert.equal(point({ notee: true })?.valeur, 'Facultative, mais notée')
})

test('Les pénalités : relevées, un lien vers leur seul détail ; sans montant relevé, la phrase qui le dit', () => {
  const carte = (penalites: object) => ecran(
    <SynorixScoreCard project={{ id: 'p1', status: 'analyzed' } as Project} onOpenSource={() => {}} onYAller={() => {}} />,
    [[['synorix-score', 'p1'], { composantes: [{ id: 'penalites', label: 'Pénalités', action: null, profil: false, ...penalites }] }]])
  const relevees = carte({ statut: 'warning', explication: 'Pénalités élevées au contrat : 1/1 000 par jour.', source: null })
  assert.match(relevees, /Voir les pénalités/)
  assert.doesNotMatch(relevees, /1\/1 000/)
  const sans = carte({ statut: 'non_evaluable', explication: 'Aucun montant de pénalité relevé dans les pièces lues.', source: null })
  assert.match(sans, /Aucun montant de pénalité relevé/)
  assert.match(sans, /À confirmer par vous/)
  assert.doesNotMatch(sans, /Voir les pénalités|Relevé dans le dossier/)
})

test('Rédiger : sous « Délai estimé », celui que le dossier donne à ce lot', () => {
  const formulaire = (delaiDuDossier?: string | null) => ecran(<FormulaireMemoire
    projectId="p1" variables={VARIABLES_VIDES} onVariables={() => {}} onPreflight={() => {}} hasMemoire={false}
    enCours={false} erreur={null} onGenerer={() => {}} onVoirSource={() => {}} delaiDuDossier={delaiDuDossier} />)
  assert.match(formulaire('8 à 12 semaines'), /Dans le dossier\s: 8 à 12 semaines/)
  assert.match(formulaire(null), /Exemple\s: 3 mois/)
})

test('Décider : décision, trésorerie et rétro-planning en Carte du système ; un seul aplat (l’en-tête) ; sigles expliqués (A3)', () => {
  const cartes = ['SynorixScoreCard', 'TresorerieCard', 'RetroPlanning', 'AVerifierAvantEngagement', 'CarteAO30s'].map((f) => `src/components/project/${f}.tsx`)
  for (const f of cartes) {
    assert.doesNotMatch(sansCommentaires(lire(f)), /<button\b|style=\{\{|glass-card|glass-btn|microlabel|uppercase|font-mono|title=/, f)
  }
  const decision = sansCommentaires(lire('src/components/project/SynorixScoreCard.tsx'))
  // COR-B1 : l'aplat « On y va » est dans la carte (une fois), sauf au téléphone où la barre du bas le porte
  assert.equal((decision.match(/variante="principal"/g) ?? []).length, 1)
  assert.match(decision, /\{!allerDansLaBarre && <Bouton variante="principal" onClick=\{onYAller\}/)
  assert.match(decision, /data-decision="aller"/)
  assert.match(decision, /<Sigle code="DCE" \/>/)
  assert.match(sansCommentaires(lire('src/components/project/TresorerieCard.tsx')), /<Sigle code="CCAP" \/>/)
  // des dates du règlement et une date de remise que l'utilisateur a pu corriger : le sous-titre ne les dit plus « lues dans le RC »
  assert.match(sansCommentaires(lire('src/components/project/RetroPlanning.tsx')), /Les dates à tenir, dans l’ordre\./)
})
