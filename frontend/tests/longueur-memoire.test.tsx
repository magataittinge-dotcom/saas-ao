// La longueur du mémoire : le serveur compte les pages du Word, lit la limite du dossier et dit quand elle est dépassée. Plan, Rédiger,
// relecture et export en parlent avec les mêmes mots.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ClerkProvider } from '@clerk/clerk-react'
import { carteLimite, carteLongueur, depassements, direLongueur, pagesDuChapitre, phraseLongueur, phraseNotes, resteDeLaPlace, type CaracteresImposes, type LimitePages, type LongueurMemoire, type NoteAPart } from '@/lib/longueurMemoire'
import { versLeDossier, type SourcePlan } from '@/lib/planMemoire'
import ChapitrePlan from '@/components/plan/ChapitrePlan'
import LongueurPlan from '@/components/plan/LongueurPlan'
import StepExport from '@/routes/project/StepExport'
import StepMemoire from '@/routes/project/StepMemoire'
import { ecran } from './outils/ecran'
import { projet } from './outils/projetsFactices'
import { lire, sansCommentaires } from './outils/sources'

const RC: SourcePlan = { type: 'champ', document: 'RC', page: 7, extrait: 'Le mémoire technique ne dépassera pas 20 pages.' }
const limite = (plus: Partial<LimitePages> = {}): LimitePages => ({ pages: 20, conseil: false, precision: '', source: RC, chapitres: [], en_tout: null, ...plus })
const longueur = (plus: Partial<LongueurMemoire> = {}): LongueurMemoire =>
  ({ pages: 18, pages_comptees: 18, limite_pages: limite(), limite_dossier: plus.limite_pages ?? limite(), depassement: null, caracteres: null, notes: [], dessins_retires: [], ...plus })
const ARIAL: CaracteresImposes = { police: 'Arial', corps: 9.5, source: { document: 'RC', page: null, extrait: 'police Arial, taille 9,5' } }
const TROP = { pages: 26, pages_comptees: 25, limite_pages: limite({ precision: 'hors page de garde' }), depassement: '25 pages pour 20 au plus, hors page de garde' }
const NOTE: NoteAPart = { nom: 'Mémoire environnemental', pages: 6, limite: limite({ pages: 8 }), depassement: null }
/** Le dossier ne dit rien. */
const LIBRE = { limite_pages: null, limite_dossier: null }

test('la phrase : la limite du dossier, puis les pages que l’acheteur compte quand ce ne sont pas toutes celles du Word', () => {
  const dite = (plus: Partial<LongueurMemoire>) => phraseLongueur(longueur(plus))
  assert.equal(dite({}), 'Limite du dossier\u00a0: 20 pages.')
  assert.equal(dite({ limite_pages: limite({ precision: 'annexes comprises' }) }), 'Limite du dossier\u00a0: 20 pages, annexes comprises.')
  assert.equal(dite({ limite_pages: limite({ conseil: true }) }), 'Longueur conseillée par le dossier\u00a0: 20 pages.')
  const horsGarde = { pages_comptees: 17, limite_pages: limite({ precision: 'hors page de garde' }) }
  assert.equal(dite(horsGarde), '17 pages pour 20 au plus, hors page de garde.')
  assert.equal(dite({ ...horsGarde, pages: 2, pages_comptees: 1 }), '1 page pour 20 au plus, hors page de garde.')
  assert.equal(dite({ ...horsGarde, limite_pages: limite({ conseil: true, precision: 'hors page de garde' }) }), '17 pages pour 20 conseillées, hors page de garde.')
  assert.equal(dite(TROP), '25 pages pour 20 au plus, hors page de garde.')
  assert.equal(dite({ pages: 25, pages_comptees: 25, depassement: '25 pages pour 20 au plus' }), '25 pages pour 20 au plus.')
  assert.equal(dite(LIBRE), 'Aucune limite de pages relevée dans le dossier.')
})

test('des chapitres limités et tout le mémoire aussi : les deux se disent', () => {
  const chapitres = [{ id: 'a', nom: 'Méthodologie', pages: 10 }, { id: 'b', nom: 'Moyens', pages: 10 }, { id: 'c', nom: 'Environnement', pages: 5 }]
  const deux = limite({ pages: 25, chapitres, en_tout: { pages: 25, conseil: false, precision: 'hors annexes', source: RC } })
  assert.equal(direLongueur(deux, null), 'Le dossier limite 3 chapitres, de 5 à 10 pages chacun, et tout le mémoire à 25 pages, hors annexes.')
  assert.equal(carteLimite({ limite_pages: deux, limite_dossier: deux }).detail, 'De 5 à 10 pages chacun, et 25 pages en tout, hors annexes')
  assert.equal(phraseLongueur(longueur({ pages: 18, pages_comptees: 18, limite_pages: deux })),
    'Les 3 chapitres que l’acheteur limite tiennent dans leurs pages, et le mémoire dans les 25 pages admises, hors annexes.')
})

test('des chapitres limités : ils tiennent, ou celui qui déborde est nommé', () => {
  const chapitres = [{ id: 'a', nom: 'Moyens humains', pages: 2 }, { id: 'b', nom: 'Sécurité', pages: 1 }]
  const dite = (plus: Partial<LongueurMemoire>) => phraseLongueur(longueur({ pages: 11, pages_comptees: 3, limite_pages: limite({ pages: 3, chapitres }), ...plus }))
  assert.equal(dite({}), 'Les 2 chapitres que l’acheteur limite tiennent dans leurs pages.')
  assert.equal(dite({ limite_pages: limite({ pages: 2, chapitres: chapitres.slice(0, 1) }) }), 'Le chapitre que l’acheteur limite tient dans ses pages.')
  assert.equal(dite({ depassement: '2 pages pour 1 au plus dans « Sécurité »' }), '2 pages pour 1 au plus dans « Sécurité ».')
})

test('une limite qui borne plusieurs chapitres ensemble compte chacun d’eux, et ne se dit que sous le premier', () => {
  const chapitres = [{ id: 'g', nom: 'Environnement', pages: 2, avec: ['d', 't', 'm'] }]
  const deux = limite({ pages: 25, chapitres, en_tout: { pages: 25, conseil: false, precision: 'annexes comprises', source: RC } })
  assert.equal(direLongueur(deux, null), 'Le dossier limite 4 chapitres, 2 pages ensemble, et tout le mémoire à 25 pages, annexes comprises.')
  assert.equal(pagesDuChapitre('g', deux, null), '2 pages au plus avec les 3 chapitres suivants')
  assert.equal(pagesDuChapitre('d', deux, null), null)
  assert.equal(pagesDuChapitre('g', limite({ chapitres: [{ ...chapitres[0], avec: ['d'] }] }), null), '2 pages au plus avec le chapitre suivant')
  assert.equal(pagesDuChapitre('g', limite({ chapitres: [{ id: 'g', nom: 'Environnement', pages: 2 }] }), null), '2 pages au plus')
  assert.equal(phraseLongueur(longueur({ pages: 11, pages_comptees: 2, limite_pages: limite({ pages: 2, chapitres }) })),
    'Les 4 chapitres que l’acheteur limite tiennent dans leurs pages.')
  const seuls = [...chapitres, { id: 'x', nom: 'Planning', pages: 1 }]
  assert.equal(direLongueur(limite({ pages: 3, chapitres: seuls }), null), 'Le dossier limite 5 chapitres, de 1 à 2 pages seuls ou ensemble.')
})

test('Plan : chaque chapitre limité dit ses pages, et l’écran n’offre pas un nombre qui vaudrait pour tout le mémoire', () => {
  const chapitres = [{ id: 'a', nom: 'Moyens humains', pages: 2 }, { id: 'b', nom: 'Sécurité', pages: 1 }]
  const cadre = (dossier: LimitePages) =>
    ecran(<LongueurPlan dossier={dossier} choix={null} parties={30} demandees={30} onChoisir={() => {}} onVoirSource={() => {}} />)
  assert.match(cadre(limite({ pages: 3 })), /30 parties pour 3 pages[\s\S]*Pages au plus/)
  const limites = cadre(limite({ pages: 3, chapitres }))
  assert.match(limites, /Le dossier limite 2 chapitres, de 1 à 2 pages chacun\./)
  assert.doesNotMatch(limites, /Pages au plus|30 parties/)

  const chapitre = (pages: string | null) => ecran(
    <ChapitrePlan numero="1" titre="Moyens humains" demande={{ id: 'a', libelle: 'Moyens humains', numero: '1', source: RC }} pages={pages} ajoute={false} nombre={1}
      onRenommer={() => {}} onEntree={() => {}} onVoirSource={() => {}}>{null}</ChapitrePlan>)
  assert.match(chapitre('2 pages au plus'), /, 2 pages au plus</)
  assert.doesNotMatch(chapitre(null), /pages/)
})

test('la phrase d’une limite fixée dans le plan : elle le dit, et rappelle celle du dossier quand le mémoire la dépasse', () => {
  const dite = (plus: Partial<LongueurMemoire>) => phraseLongueur(longueur(plus)).replace(/\u00a0/g, ' ')
  const fixee = (pages: number, precision = '') => limite({ pages, precision, source: null })
  assert.equal(dite({ limite_pages: fixee(30), limite_dossier: limite() }), 'Limite de votre plan : 30 pages.')
  assert.equal(dite({ pages: 25, pages_comptees: 25, limite_pages: fixee(30), limite_dossier: limite() }), 'Limite de votre plan : 30 pages ; le dossier en admet 20.')
  assert.equal(dite({ pages: 25, pages_comptees: 25, limite_pages: fixee(30), limite_dossier: limite({ conseil: true }) }), 'Limite de votre plan : 30 pages ; le dossier en conseille 20.')
  assert.equal(dite({ pages: 25, pages_comptees: 25, limite_pages: fixee(30), limite_dossier: null }), 'Limite de votre plan : 30 pages.')
  assert.equal(dite({ pages: 26, pages_comptees: 25, limite_pages: fixee(30, 'hors page de garde'), limite_dossier: limite({ precision: 'hors page de garde' }) }),
    '25 pages pour 30 au plus dans votre plan, hors page de garde ; le dossier en admet 20.')
  assert.equal(dite({ limite_pages: null, limite_dossier: limite() }), 'Vous ne retenez pas la limite du dossier : 20 pages.')
})

test('la case de Rédiger : « Prêt » dans la limite, « À vérifier » au-delà, aucune pastille sans limite', () => {
  const vus: SourcePlan[] = []
  const case_ = (plus: Partial<LongueurMemoire>) => carteLongueur(longueur(plus), false, (s) => vus.push(s))
  assert.deepEqual([case_({}).valeur, case_({}).etat], ['18 pages', 'pret'])
  assert.deepEqual([case_(TROP).valeur, case_(TROP).etat, case_(TROP).detail], ['26 pages', 'a-verifier', '25 pages pour 20 au plus, hors page de garde.'])
  assert.deepEqual([case_(LIBRE).etat, case_(LIBRE).source], [undefined, undefined])
  assert.equal(case_({}).source?.libelle, 'RC · page 7')
  case_({}).source?.onVoir?.()
  assert.deepEqual(vus, [RC])
})

test('une note remise à part a sa propre limite : dite dans la case, à vérifier quand elle la dépasse', () => {
  const note = NOTE, longue = { ...note, pages: 10, depassement: '« Mémoire environnemental » : 10 pages pour 8 au plus' }
  const dit = (...notes: NoteAPart[]) => phraseNotes({ notes }).replace(/\u00a0/g, ' ')
  assert.equal(dit(note), '« Mémoire environnemental », remis à part : 6 pages pour 8 au plus.')
  assert.equal(dit(longue), '« Mémoire environnemental » : 10 pages pour 8 au plus.')
  assert.equal(dit(), '')
  const case_ = (plus: Partial<LongueurMemoire>) => carteLongueur(longueur(plus), false, () => {})
  assert.deepEqual([case_({ notes: [note] }).etat, case_({ notes: [longue] }).etat, case_({ ...LIBRE, notes: [note] }).etat], ['pret', 'a-verifier', 'pret'])
  assert.equal(case_({ ...LIBRE, notes: [note] }).source?.libelle, 'RC · page 7')
  assert.match(case_({ notes: [note] }).detail ?? '', /^Limite du dossier.: 20 pages\. «.Mémoire environnemental/)
  assert.deepEqual(depassements({ depassement: TROP.depassement, notes: [note, longue] }), [TROP.depassement, longue.depassement])
})

test('les dessins laissés de côté dans un mémoire très court : dits dans la case, après la limite, et là seulement', () => {
  const courte = (...dessins_retires: string[]) => longueur({ pages: 7, pages_comptees: 7, limite_pages: limite({ pages: 8 }), dessins_retires })
  const dit = (...dessins: string[]) => carteLongueur(courte(...dessins), false).detail?.replace(/\u00a0/g, ' ')
  assert.equal(dit(), 'Limite du dossier : 8 pages.')
  assert.equal(dit('la carte'), 'Limite du dossier : 8 pages. Pour garder la place au texte, Synorix a laissé de côté la carte.')
  assert.equal(dit('la carte', 'le dessin des matériels', 'le plan d’installation'),
    'Limite du dossier : 8 pages. Pour garder la place au texte, Synorix a laissé de côté la carte, le dessin des matériels et le plan d’installation.')
  assert.equal(phraseLongueur(courte('la carte')).replace(/\u00a0/g, ' '), 'Limite du dossier : 8 pages.')
})

test('la police et la taille que demande l’acheteur : dites dans la case ; sans limite de pages, sa source est la leur', () => {
  const case_ = (plus: Partial<LongueurMemoire>) => carteLongueur(longueur({ caracteres: ARIAL, ...plus }), false, () => {})
  assert.equal(case_({}).detail, 'Limite du dossier\u00a0: 20 pages. Texte en Arial 9,5, comme le demande l’acheteur.')
  assert.equal(case_({}).source?.libelle, 'RC · page 7')
  assert.equal(case_(LIBRE).detail, 'Aucune limite de pages relevée dans le dossier. Texte en Arial 9,5, comme le demande l’acheteur.')
  assert.equal(case_(LIBRE).source?.libelle, 'RC')
})

test('une partie brève ne s’étoffe que s’il reste un quart de la limite, dans les pages que l’acheteur compte', () => {
  const reste = (pages: number, pages_comptees = pages, limite_pages: LimitePages | null = limite()) => resteDeLaPlace(longueur({ pages, pages_comptees, limite_pages }))
  assert.deepEqual([reste(15), reste(16), reste(25), reste(17, 15), reste(60, 60, null)], [true, false, false, true, true])
  assert.deepEqual([resteDeLaPlace(null), resteDeLaPlace(undefined)], [true, true])
})

test('« Voir dans le dossier » ouvre la pièce, à la page et à la phrase de la limite ; sans pièce, rien', () => {
  const vus: unknown[] = []
  const voir = versLeDossier((s) => vus.push(s))
  voir(RC)
  voir({ document: null, page: null })
  voir({ document: 'CCTP' })
  assert.deepEqual(vus, [{ document: 'RC', page: 7, excerpt: RC.extrait }, { document: 'CCTP', page: null, excerpt: null }])
})

test('le compte n’est pas arrivé, ou n’a pas pu se faire : la case le dit, sans chiffre', () => {
  assert.deepEqual(carteLongueur(undefined, false), { libelle: 'Longueur', valeur: 'Compte en cours' })
  assert.deepEqual(carteLongueur(null, false), { libelle: 'Longueur', valeur: 'Compte en cours' })
  const echec = carteLongueur(undefined, true)
  assert.equal(echec.valeur, 'À compter')
  assert.match(echec.detail ?? '', /Rechargez la page/)
})

const texte = (html: string) => html.replace(/<[^>]+>/g, ' ').replace(/&nbsp;|\u00a0/g, ' ').replace(/\s+/g, ' ').trim()
const CLE = `pk_test_${btoa('exemple.clerk.accounts.dev$')}`
const MEMOIRE = {
  id: 'm', project_id: 'a', lot: '', version: 2, generated_at: '2026-12-20T10:00:00', variables: {},
  content_json: { preambule: 'Bonjour.', partie_a: { presentation: 'Notre entreprise.' }, partie_b: {}, partie_c: {} },
}

test('Rédiger montre les pages comptées par le serveur, la limite et sa source', () => {
  const rediger = (plus: Partial<LongueurMemoire>) => texte(ecran(
    <ClerkProvider publishableKey={CLE}><StepMemoire project={projet('a')} /></ClerkProvider>,
    [[['memoire', 'a', undefined], MEMOIRE], [['export-detail', 'a', 'memoire-info'], { ...longueur(plus), passages_a_completer: 0 }]],
  ))
  assert.match(rediger({}), /Longueur .*18 pages .*Limite du dossier : 20 pages\. Source : RC · page 7 Voir dans le dossier/)
  assert.match(rediger(TROP), /26 pages .*25 pages pour 20 au plus, hors page de garde\./)
  // les sections brèves ne se signalent que si le mémoire a la place de les étoffer
  assert.match(rediger(LIBRE), /Références, sections brèves .*Deux contrôles faits sur le texte de ce mémoire\. .*Sections brèves/)
  assert.match(rediger({}), /Contrôles du texte Références .*Un contrôle fait sur le texte de ce mémoire\./)
  assert.doesNotMatch(rediger({}), /sections brèves/i)
})

test('Rédiger, un accord-cadre : ses phases se saisissent quand le dossier demande un planning', () => {
  const preparer = (...pieces: string[]) => texte(ecran(
    <ClerkProvider publishableKey={CLE}><StepMemoire project={projet('a', { selected_lot: 'lot1' })} /></ClerkProvider>,
    [[['memoire', 'a', 'lot1'], null], [['critical-fields', 'a'], { fields: { forme_marche: { value: { forme: 'bons_de_commande' }, source: null } } }],
      [['checklist', 'a'], pieces.map((p) => ({ id: p, document_type_required: p }))]],
  ))
  assert.match(preparer('dc1_template', 'planning'), /Saisir mes phases/)
  assert.doesNotMatch(preparer('dc1_template'), /Saisir mes phases/)
})

test('Rédiger, avant la rédaction : la limite que le mémoire suivra, avec sa source', () => {
  const plan = { resume: { parties: 9 }, valide: true, chapitres: [], plan_acheteur: null, limite_pages: limite(), limite_dossier: limite() }
  const preparer = (plus: object) => texte(ecran(
    <ClerkProvider publishableKey={CLE}><StepMemoire project={projet('a', { selected_lot: 'lot1' })} /></ClerkProvider>,
    [[['memoire', 'a', 'lot1'], null], [['plan-memoire', 'a', 'lot1'], { ...plan, ...plus }]],
  ))
  assert.match(preparer({}), /Plan Prêt 9 parties .*Limite de pages 20 pages Source : RC · page 7 Voir dans le dossier/)
  assert.match(preparer({ limite_pages: limite({ pages: 15, source: null }) }), /Limite de pages 15 pages Fixée dans votre plan Poids dans la note/)
  // le passage s'ouvre aussi depuis cet écran : le panneau y est posé, comme sur le mémoire rédigé
  assert.equal(sansCommentaires(lire('src/routes/project/StepMemoire.tsx')).match(/\{source\.panneau\}/g)?.length, 2)
})

test('Export : un mémoire trop long n’est pas « Prêt », et sa section dit de combien', () => {
  const detail = (plus: Partial<LongueurMemoire>, passages: number) => ({
    compliance_total: 0, compliance_confirmed: 0, compliance_with_source: 0, checklist_total: 0, checklist_present: 0, has_memoire: true, compliance_items: [],
    checklist_items: [], project_documents: [], pieces_zip: [], naming_convention: null,
    memoire_info: { version: 2, generated_at: '2026-12-20T10:00:00', sections_count: 20, passages_a_completer: passages, ...longueur(plus) },
  })
  const exporter = (plus: Partial<LongueurMemoire>, passages = 0) => texte(
    ecran(<StepExport project={projet('a', { current_step: 7, dossier_lu: true })} />, [[['export-detail', 'a'], detail(plus, passages)]]))
  assert.match(exporter({}), /Mémoire technique Prêt 18 pages .* 18 pages, 20 sections · rédigé le 20 déc\. Prêt Mémoire en Word .* Dossier prêt pour le dépôt/)
  assert.match(exporter(TROP), /Mémoire technique À vérifier 26 pages .* rédigé le 20 déc\. 25 pages pour 20 au plus, hors page de garde Mémoire en Word .* Avant le dépôt : mémoire technique à resserrer/)
  assert.match(exporter(TROP, 3), /rédigé le 20 déc\. 3 passages à compléter avant le dépôt 25 pages pour 20 au plus, hors page de garde Mémoire en Word .* : mémoire technique à compléter et à resserrer/)
  const noteLongue = { ...NOTE, pages: 10, depassement: '« Mémoire environnemental » : 10 pages pour 8 au plus' }
  assert.match(exporter({ notes: [noteLongue] }), /rédigé le 20 déc\. « Mémoire environnemental » : 10 pages pour 8 au plus Mémoire en Word .* : mémoire technique à resserrer$/)
  assert.match(exporter({}, 3), /Mémoire technique À vérifier 18 pages .* rédigé le 20 déc\. 3 passages à compléter avant le dépôt Mémoire en Word .* : mémoire technique à compléter$/)
})

test('la relecture dit la longueur sous sa liste, sauf trop longue : la liste le dit déjà', () => {
  assert.match(sansCommentaires(lire('src/components/memoire/RelectureMemoire.tsx')),
    /\{depassements\(data\)\.length === 0 && <p [^>]*>Longueur&nbsp;: \{nbPages\(data\.pages\)\}\. \{phraseLongueur\(data\)\} \{phraseNotes\(data\)\}<\/p>\}/)
})

test('les champs lus ici sont ceux que le serveur envoie', () => {
  const schemas = lire('../backend/schemas/export.py')
  const champs = (classe: string) => [...(schemas.split(`class ${classe}(BaseModel):`)[1] ?? '').split('\nclass ')[0].matchAll(/^ {4}(\w+):/gm)].map((m) => m[1])
  assert.deepEqual(champs('LongueurMemoire'), Object.keys(longueur()))
  assert.deepEqual(champs('NoteAPart'), Object.keys(NOTE))
  assert.deepEqual(champs('LimitePages'), Object.keys(limite()))
  assert.deepEqual(champs('CaracteresImposes'), Object.keys(ARIAL))
  assert.deepEqual(champs('SourceLimite'), Object.keys(RC).filter((c) => c !== 'type'))
})
