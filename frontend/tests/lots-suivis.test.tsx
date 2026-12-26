// Une entreprise répond à plusieurs lots d'un même appel d'offres : elle passe de l'un à l'autre, chacun garde où il en est, et ce
// qu'elle écrit va dans le mémoire du lot qu'elle regarde. Données inventées.
import { afterEach, test } from 'node:test'
import assert from 'node:assert/strict'
import { ClerkProvider } from '@clerk/clerk-react'
import FormulaireMemoire from '@/components/project/FormulaireMemoire'
import { LotOuvert } from '@/components/project/LotOuvert'
import { CelluleAO } from '@/components/mesao/LigneAO'
import { ecranDuLot } from '@/hooks/useOuvrirLot'
import { enregistrerFichier } from '@/lib/fichierPiece'
import { ailleurs, annoncesDeFin, avecLotsSuivis, etatDuLot, lotRetenu, lotsOuvrables, nomDesLots, nomsCherches, phraseOccupe, pourLeLot, resteUnLot, travaux } from '@/lib/lotsSuivis'
import { VARIABLES_VIDES } from '@/lib/memoireGeneration'
import StepLotSelection, { LotCard } from '@/routes/project/StepLotSelection'
import type { LotSuivi, Project } from '@/types'
import { ecran } from './outils/ecran'
import { projet } from './outils/projetsFactices'
import { fichiersSource, lire, sansCommentaires } from './outils/sources'

const DOSSIER = [{ id: 'lot1', nom: 'Lot 01 — Gros œuvre' }, { id: 'lot2', nom: 'Lot 02 — Façades' }, { id: 'lot3', nom: 'Lot 03 — Peinture' }]
const lot = (n: number, over: Partial<LotSuivi> = {}): LotSuivi => ({ id: `lot${n}`, nom: DOSSIER[n - 1].nom, etape: 4, activite: null, ...over })
const ENTIER: LotSuivi = { id: 'all', nom: null, etape: 4, activite: null }

/** Trois lots au dossier, le 1 et le 2 analysés, le 1 ouvert. */
const ao = (over: Partial<Project> = {}): Project => projet('ao1', {
  current_step: 4, processing_status: 'ready', completed_steps: { '3': true }, lots_detectes: DOSSIER,
  selected_lot: 'lot1', selected_lot_name: DOSSIER[0].nom, lots_analyses: ['lot1', 'lot2'], mes_lots: [lot(1), lot(2)], ...over,
})
const pendant = (activite: LotSuivi['activite'], n = 2) => ao({ mes_lots: [lot(1), lot(2)].map((l) => (l.id === `lot${n}` ? { ...l, activite } : l)) })

test('où en est un lot : en travail, arrêté, analysé, ou son mémoire rédigé', () => {
  assert.deepEqual([lot(1, { activite: 'analyzing' }), lot(1, { activite: 'generating' }), lot(1, { activite: 'error' }), lot(1, { etape: 5 }), lot(1, { etape: 6 })].map((l) => etatDuLot(l).mot),
    ['Analyse en cours', 'Rédaction en cours', 'À relancer', 'Analysé', 'Mémoire rédigé'])
})

test('un lot commencé s’ouvre sans nouvelle analyse ; celui dont la première analyse s’est arrêtée se relance', () => {
  assert.deepEqual(lotsOuvrables(ao({ lots_analyses: ['lot1'], mes_lots: [lot(1), lot(2, { etape: 3, activite: 'error' }), lot(3, { etape: 3, activite: 'analyzing' }), ENTIER] })), ['lot1', 'lot3', 'all'])
  assert.deepEqual(lotsOuvrables(ao({ mes_lots: [lot(1), lot(2, { etape: 3, activite: 'error' })] })), ['lot1', 'lot2'], 'déjà analysé, sa relance arrêtée : ses exigences sont là')
  assert.deepEqual(lotsOuvrables(ao({ lots_analyses: [], mes_lots: [lot(1, { etape: 5, activite: 'error' })] })), ['lot1'], 'sa rédaction arrêtée')
  assert.deepEqual(lotsOuvrables(projet('neuf')), [])
})

test('le lot ouvert est coché d’avance, le dossier entier aussi une fois son analyse lancée', () => {
  const sansLot = { selected_lot: null, selected_lot_name: null }
  assert.deepEqual([ao(), ao(sansLot), ao({ ...sansLot, mes_lots: [lot(1), ENTIER] }), ao({ mes_lots: [lot(1), ENTIER] }), projet('neuf')].map(lotRetenu),
    ['lot1', null, 'all', 'lot1', null])
  const { texte, grise } = principal(lots(ao({ ...sansLot, lots_analyses: ['all'], mes_lots: [ENTIER] })))
  assert.deepEqual([texte, grise], ['Ouvrir l’analyse', false])
})

test('la liste des lots garde ceux qu’on suit sans que le dossier les cite, une seule fois et sans « tout le dossier »', () => {
  const ajoute = { id: 'lot9', nom: 'Lot 9 — Ajouté à la main' }
  assert.deepEqual(avecLotsSuivis(DOSSIER, ao({ mes_lots: [lot(1), { ...ajoute, etape: 4, activite: null }, ENTIER] })), [...DOSSIER, ajoute])
  assert.equal(resteUnLot(ao()), true, 'le lot 3 n’est pas commencé')
  assert.equal(resteUnLot(ao({ mes_lots: [lot(1), lot(2), lot(3)] })), false)
  assert.equal(resteUnLot(ao({ lots_detectes: [DOSSIER[0], { id: '!!', nom: 'DPGF.xlsx' }] })), false, 'un tableur protégé n’est pas un lot')
})

test('ce que Synorix fait d’un autre lot se dit ; pour le lot ouvert, son écran le dit déjà', () => {
  assert.deepEqual(ailleurs(pendant('analyzing')), { sens: 'bleu', texte: 'Lot 02\u00a0: analyse en cours' })
  assert.deepEqual(ailleurs(pendant('error')), { sens: 'ambre', texte: 'Lot 02\u00a0: à relancer' })
  assert.deepEqual(ailleurs(ao({ mes_lots: [lot(1), lot(2, { activite: 'analyzing' }), lot(3, { activite: 'analyzing' })] })), { sens: 'bleu', texte: '2 lots\u00a0: analyse en cours' })
  assert.equal(ailleurs(ao({ mes_lots: [lot(1), { ...ENTIER, activite: 'generating' }] }))?.texte, 'Tout le dossier\u00a0: rédaction en cours')
  assert.equal(ailleurs(ao({ mes_lots: [lot(1), lot(2, { nom: 'Façades', activite: 'analyzing' })] }))?.texte, 'Un autre lot\u00a0: analyse en cours')
  for (const p of [ao(), pendant('analyzing', 1), projet('neuf')]) assert.equal(ailleurs(p), null)
})

test('une analyse ou une rédaction à la fois : la phrase dit laquelle, et ce qu’on pourra faire ensuite', () => {
  assert.equal(phraseOccupe(pendant('analyzing'), 'rédiger ce mémoire'), 'Synorix analyse «\u00a0Lot 02 — Façades\u00a0». Vous pourrez rédiger ce mémoire dès que ce sera fini.')
  assert.match(phraseOccupe(ao({ mes_lots: [lot(1), { ...ENTIER, activite: 'generating' }] }), 'x') ?? '', /^Synorix rédige le mémoire de tout le dossier\./)
  assert.match(phraseOccupe(ao({ mes_lots: [lot(1), lot(2, { activite: 'analyzing' }), lot(3, { activite: 'analyzing' })] }), 'x') ?? '', /^Synorix analyse 2 lots\./)
  for (const p of [ao(), pendant('error'), projet('neuf')]) assert.equal(phraseOccupe(p, 'x'), null)
})

test('la fin d’un travail s’annonce pour les autres lots seulement, réussie ou arrêtée', () => {
  assert.deepEqual(travaux(ao({ processing_status: 'analyzing', mes_lots: [lot(1), lot(2, { activite: 'analyzing' })] })), { lot1: 'analyzing', lot2: 'analyzing' })
  assert.deepEqual(travaux(projet('neuf', { processing_status: 'extracting_text' })), {}, 'lire les pièces n’est pas un travail sur un lot')
  const finis = { lot1: 'analyzing', lot2: 'analyzing', lot3: 'analyzing' } as const
  assert.deepEqual(annoncesDeFin(finis, ao({ mes_lots: [lot(1), lot(2), lot(3, { activite: 'error' })] })), [
    { message: 'L’analyse est terminée\u00a0: «\u00a0Lot 02 — Façades\u00a0».', ton: 'succes' },
    { message: 'L’analyse s’est arrêtée avant la fin\u00a0: «\u00a0Lot 03 — Peinture\u00a0».', ton: 'attention' },
  ])
  assert.deepEqual(annoncesDeFin(finis, ao({ mes_lots: [lot(1), lot(2), lot(3)] })), [{ message: 'L’analyse est terminée\u00a0: 2 lots.', ton: 'succes' }])
  assert.deepEqual(annoncesDeFin({ lot1: 'generating' }, ao()), [])
})

test('ouvrir un lot : on reste à la même étape s’il en est là, sinon on va à la sienne ; on quitte le dépôt et les lots', () => {
  const redige = ao({ current_step: 6, completed_steps: { '3': true, '4': true, '5': true } })
  assert.deepEqual(['analysis', 'verification', 'memoire', 'export'].map((e) => ecranDuLot(e, redige)), ['analysis', 'verification', 'memoire', 'export'])
  assert.deepEqual(['analysis', 'verification', 'plan', 'memoire', 'export'].map((e) => ecranDuLot(e, ao())), ['analysis', 'verification', 'verification', 'verification', 'verification'])
  assert.deepEqual(['upload', 'lots', ''].map((e) => ecranDuLot(e, ao())), ['verification', 'verification', 'verification'])
  assert.equal(ecranDuLot('memoire', ao({ current_step: 3, processing_status: 'analyzing' })), 'analysis')
})

test('un seul lot : son nom, sans menu ; plusieurs : son nom ouvre la liste, et le travail en cours ailleurs se voit', () => {
  assert.equal(ecran(<LotOuvert project={ao({ mes_lots: [lot(1)] })} />), 'Lot 01 — Gros œuvre')
  const html = ecran(<LotOuvert project={pendant('generating')} />)
  assert.match(html, /<button[^>]*data-variante="lien"[^>]*>Lot 01 — Gros œuvre<span class="sr-only">, changer de lot<\/span>/)
  assert.match(html, /aria-haspopup="menu"/)
  assert.match(html, /<span data-sens="bleu"[^>]*>.*Lot 02 : rédaction en cours<\/span>/)
  assert.match(ecran(<LotOuvert project={ao({ selected_lot: null, selected_lot_name: null, mes_lots: [lot(1), ENTIER] })} />), />Tout le dossier</)
})

test('Mes AO, l’Accueil et la recherche ne taisent pas les autres lots', () => {
  assert.deepEqual([ao(), ao({ mes_lots: [lot(1), lot(2), lot(3)] }), ao({ mes_lots: [lot(1)] }), ao({ selected_lot: null, selected_lot_name: null, mes_lots: [lot(1), ENTIER] }), projet('neuf')].map(nomDesLots),
    ['Lot 01 et 1 autre lot', 'Lot 01 et 2 autres lots', 'Lot 01 — Gros œuvre', 'Tout le dossier et 1 autre lot', ''])
  assert.match(nomsCherches(ao()), /Lot 01 — Gros œuvre.*Lot 02 — Façades/)
  assert.match(ecran(<CelluleAO projet={ao()} />), />Lot 01 et 1 autre lot</)
  assert.match(ecran(<CelluleAO projet={ao({ mes_lots: [lot(1)] })} />), />Lot 01 — Gros œuvre</)
  for (const f of ['src/components/mesao/ALaUne.tsx', 'src/components/dashboard/BandeAO.tsx', 'src/lib/intelligence/action.ts']) assert.match(sansCommentaires(lire(f)), /nomDesLots\(/, f)
  for (const f of ['src/components/layout/CommandPalette.tsx', 'src/routes/Projects.tsx']) assert.match(sansCommentaires(lire(f)), /nomsCherches\(p\)/, f)
})

test('la rangée d’un lot commencé dit où il en est ; les autres gardent sa place dès qu’un lot est commencé', () => {
  const rangee = (suivi?: LotSuivi | null) => ecran(<LotCard lot={DOSSIER[1]} selected={false} onSelect={() => {}} suivi={suivi} />)
  assert.match(rangee(lot(2, { activite: 'analyzing' })), /data-etat-lot="bleu"[^>]*sm:w-40[^>]*>.*Analyse en cours/)
  assert.match(rangee(null), /<span aria-hidden="true" class="[^"]*sm:w-40[^"]*"><\/span>/)
  assert.doesNotMatch(rangee(), /sm:w-40|data-etat-lot/)
})

const CLE = `pk_test_${Buffer.from('exemple.clerk.accounts.dev$').toString('base64')}`
const lots = (p: Project) => ecran(<ClerkProvider publishableKey={CLE}><StepLotSelection project={p} /></ClerkProvider>, [
  [['project-documents', 'ao1'], [{ file_name: 'RC.pdf', related_lots: null }]],
  [['projects', 'ao1', 'lots'], { etat: 'trouves', lots: DOSSIER, ecartes: null }],
])
/** Le bouton principal de l'écran : son texte, et s'il est grisé. */
const principal = (html: string) => {
  const [, attributs, texte] = html.match(/<button([^>]*data-variante="principal"[^>]*)>([^<]*)</) ?? []
  return { texte, grise: / disabled=/.test(attributs ?? '') }
}

test('l’écran Lots : le lot ouvert est coché et se rouvre, même pendant l’analyse d’un autre ; tout le dossier aussi', () => {
  assert.deepEqual(principal(lots(ao())), { texte: 'Ouvrir ce lot', grise: false })
  const occupe = lots(pendant('analyzing'))
  assert.deepEqual(principal(occupe), { texte: 'Ouvrir ce lot', grise: false })
  assert.match(occupe, /Synorix analyse «\u00a0Lot 02 — Façades\u00a0»\. Vous pourrez analyser un autre lot dès que ce sera fini\./)
  assert.match(occupe, /<button[^>]* disabled=[^>]*>Analyser de nouveau</)
  assert.deepEqual(principal(lots(ao({ selected_lot: null, selected_lot_name: null, mes_lots: [lot(1)] }))), { texte: 'Analyser les lots choisis', grise: true })
})

test('deux analyses arrêtées ensemble se relancent ensemble : les deux lots sont cochés d’avance', () => {
  const arretes = (n: number[]) => [1, 2, 3].map((i) => lot(i, n.includes(i) ? { etape: 3, activite: 'error' } : {}))
  const cochees = (html: string) => [...html.matchAll(/data-lot="(\w+)"(?:(?!data-lot=)[\s\S])*?aria-pressed="(\w+)"/g)].filter((m) => m[2] === 'true').map((m) => m[1])
  const deux = lots(ao({ lots_analyses: ['lot1'], mes_lots: arretes([2, 3]) }))
  assert.deepEqual(cochees(deux), ['lot2', 'lot3'])
  assert.deepEqual(principal(deux), { texte: 'Analyser 2 lots', grise: false })
  assert.deepEqual(cochees(lots(ao())), ['lot1'], 'rien d’arrêté : le lot ouvert')
  assert.deepEqual(cochees(lots(ao({ mes_lots: [lot(1), lot(2, { activite: 'error' })] }))), ['lot1'], 'déjà analysé : sa relance se demande')
})

test('un lot ajouté à la main et analysé reste dans la liste après un rechargement', () => {
  const html = lots(ao({ mes_lots: [lot(1), { id: 'lot9', nom: 'Lot 9 — Désamiantage', etape: 4, activite: null }] }))
  assert.match(html, /data-lot="lot9"[\s\S]*Désamiantage[\s\S]*Analysé/)
})

test('la rédaction attend qu’un autre lot soit fini : le bouton est grisé, et la raison est écrite à côté', () => {
  const html = ecran(<FormulaireMemoire projectId="ao1" variables={{ ...VARIABLES_VIDES, nb_ouvriers: '4', delai: '3 mois' }} onVariables={() => {}} onPreflight={() => {}}
    stats={null} hasMemoire={false} enCours={false} erreur={null} onGenerer={() => {}} attente={phraseOccupe(pendant('analyzing'), 'rédiger ce mémoire')} />)
  assert.deepEqual(principal(html), { texte: 'Rédiger le mémoire', grise: true })
  assert.match(html, /Vous pourrez rédiger ce mémoire dès que ce sera fini\./)
  assert.doesNotMatch(html, /Indiquez le nombre d’ouvriers/)
})

const dom = globalThis as { document?: unknown }
afterEach(() => { delete dom.document })

test('un fichier reçu s’enregistre sous le nom que le serveur lui donne : il porte le lot', () => {
  const lien = { href: '', download: '', click() {} }
  dom.document = { createElement: () => lien }
  const nom = (entete?: string, secours = 'Dossier de réponse') => {
    enregistrerFichier({ data: new Blob(['x'], { type: 'application/zip' }), headers: entete ? { 'content-disposition': entete } : {} }, secours)
    return lien.download
  }
  assert.equal(nom("attachment; filename=\"Dossier_Lot_02.zip\"; filename*=UTF-8''Dossier%20Lot%2002%20Fa%C3%A7ades.zip"), 'Dossier Lot 02 Façades.zip')
  assert.match(nom(), /^Dossier de réponse/)
})

/** Le début d'un texte jusqu'à la parenthèse qui ferme l'appel. */
function arguments_(reste: string): string {
  let ouvertes = 1
  for (let i = 0; i < reste.length; i++) {
    if (reste[i] === '(') ouvertes += 1
    if (reste[i] === ')' && --ouvertes === 0) return reste.slice(0, i)
  }
  return reste
}

test('ce qui se lit ou s’écrit dans un mémoire, un plan ou un dossier nomme le lot de l’écran', () => {
  assert.deepEqual([pourLeLot({ selected_lot: 'lot2' }), pourLeLot({ selected_lot: null })], [{ lot: 'lot2' }, { lot: '' }])
  // Une route propre à un lot, appelée sans son lot, écrirait dans le lot ouvert entre-temps par un collègue.
  const DU_LOT = /^`\/projects\/[^`]*\/(memoire|plan-memoire|export\/docx|export\/zip|compliance|complete-step|dpgf-upload)(?![\w-]|\/(criteres|relecture|preflight|\$\{action))/
  const appels = fichiersSource().flatMap((f) => sansCommentaires(lire(f)).split(/\bapi\.(?:get|post|put|patch)(?:<.+>)?\(\s*(?=`)/).slice(1)
    .filter((reste) => DU_LOT.test(reste)).map((reste) => `${f} : ${arguments_(reste)}`))
  assert.ok(appels.length >= 15, `${appels.length} appels trouvés`)
  assert.deepEqual(appels.filter((a) => !/\bparams\b|\blot: /.test(a)), [])
})

test('ce qu’aucun rendu ne montre : un lot ne garde rien de l’autre, rien de saisi ne se perd, rien ne part pour le mauvais lot', () => {
  const REGLES: [fichier: string, regle: RegExp, pourquoi: string][] = [
    ['src/routes/Project.tsx', /<StepAnalysis\s+key=\{lot\}[\s\S]*<StepVerification key=\{lot\}[\s\S]*<StepPlan key=\{lot\}[\s\S]*<StepMemoire key=\{lot\}[\s\S]*<StepExport\s+key=\{lot\}/, 'un autre lot s’ouvre : son étape repart de zéro'],
    ['src/routes/project/StepPlan.tsx', /(scope: \{ id: `plan-\$\{project\.id\}` \}[\s\S]*){2}/, 'un envoi du plan plus ancien n’arrive jamais en dernier'],
    ['src/routes/project/StepPlan.tsx', /useEffect\(\(\) => \(\) => partir\.current\?\.\(\), \[\]\)/, 'le dernier geste part quand on quitte le plan'],
    ['src/routes/project/StepMemoire.tsx', /scope: \{ id: `memoire-\$\{project\.id\}` \}/, 'un envoi du mémoire plus ancien n’arrive jamais en dernier'],
    ['src/components/memoire/EditeurMemoire.tsx', /reste\.current = modifie \? \(\) => onSave\(/, 'ce qu’on tapait s’enregistre quand l’éditeur disparaît'],
    ['src/components/memoire/EditeurMemoire.tsx', /reste\.current = null; onClose\(\) \}\}>Fermer sans enregistrer</, 'ce qu’on abandonne ne s’enregistre pas'],
    ['src/routes/project/StepAnalysis.tsx', /portsAnalyse\(project\.id, \{ lots: \[lotOuvert\(project\)\] \}\)/, 'relancer analyse le lot ouvert, pas tout le dossier'],
    ['src/routes/project/StepAnalysis.tsx', /analysisRunning \|\| \(items\.length === 0 && !autreLotAuTravail\)/, 'l’avancement d’un autre lot ne se montre pas sur celui-ci'],
    ['src/routes/project/StepAnalysis.tsx', /donneesAJour: projetRelu,/, 'l’écran ne clignote pas à chaque relecture de l’appel d’offres'],
    ['src/routes/project/StepLotSelection.tsx', /onDelete=\{suivis\.has\(lot\.id\) \? undefined : /, 'un lot commencé ne se retire pas de la liste'],
    ['src/routes/project/StepLotSelection.tsx', /nbLots: lecture\.demande\.corps\.lots\.filter\(\(l\) => l !== TOUS\)\.length/, '« tout le dossier » n’est pas un lot dans la fenêtre du coût'],
    ['src/hooks/useLancerLecture.ts', /annuler: envoyee \? undefined : annuler/, 'une analyse envoyée ne s’annule plus'],
    ['src/hooks/useLancerLecture.ts', /if \(!refuse\) void queryClient\.invalidateQueries\(\{ queryKey: \['projects', project\.id\]/, 'sans réponse, l’analyse a pu partir : l’appel d’offres se relit'],
    ['src/hooks/useProject.ts', /refetchOnWindowFocus: 'always',\s+refetchInterval: [^\n]*travaux\(data\)[^\n]*5_000/, 'le lot ouvert par un collègue et la fin d’un travail se voient'],
    ['src/components/project/EcransLecture.tsx', /const enRoute = phase === 'in_progress'/, 'la fenêtre d’attente ne montre pas l’échec d’une analyse précédente'],
  ]
  for (const [fichier, regle, pourquoi] of REGLES) assert.match(sansCommentaires(lire(fichier)), regle, `${fichier}\u00a0: ${pourquoi}`)
})
