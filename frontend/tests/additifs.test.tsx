// Les additifs et les réponses de l'acheteur, à l'écran : reconnus au dépôt, et ce qu'ils ont changé dit une fois, sur Décider, avec
// la valeur d'avant et le passage. Données inventées. Joué dans un navigateur : e2e/parcours-2.mjs.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import ChangementsAcheteur from '@/components/project/ChangementsAcheteur'
import { exigencesDesAdditifs, pointsChanges, sourceAdditif } from '@/lib/additifs'
import { construireCarteAO, listeCriteres, plusNotes } from '@/lib/carteAO'
import { faitsDepot } from '@/lib/depotDossier'
import { libelleSousCritere } from '@/lib/memoireCriteres'
import { trouverPieceCitee } from '@/lib/pieceCitee'
import { libellePoids } from '@/lib/planMemoire'
import { pointsAVerifier } from '@/lib/resumeAO'
import type { InfosMarche } from '@/types'
import { lire, sansCommentaires } from './outils/sources'

const ADDITIF = 'Additif n°1.pdf'
const par = (avant: unknown, excerpt = 'Le passage de l’additif.') => ({ source: { document: ADDITIF, page: null, excerpt }, avant })
const texte = (html: string) => html.replace(/<[^>]+>/g, ' ').replace(/&nbsp;/g, '\u00a0').replace(/[ \n]+/g, ' ').trim()

const INFOS = {
  date_limite_reponse: '2027-04-03', date_limite_questions: '2027-03-24', duree_marche: '8\n mois', validite_offres_jours: 120, variantes_autorisees: false,
  penalites_retard: '1/1000 du montant par jour', retenue_garantie_pct: 2.5, visite_site: { obligatoire: true, date: '2027-03-12', details: null },
  conditions_paiement: { delai_jours: 30, avance_pct: 10, acomptes: null },
  additifs: {
    'conditions_paiement.avance_pct': par(5), 'conditions_paiement.delai_jours': par('45 jours'), retenue_garantie_pct: par(5),
    penalites_retard: par('1/3000 du montant par jour'), duree_marche: par('6 mois'), validite_offres_jours: par(90), variantes_autorisees: par(true),
    criteres_jugement: par([{ nom: 'Prix', poids: 60 }, { nom: 'Valeur technique', poids: 40 }]), 'visite_site.date': par(null),
    'visite_site.obligatoire': par(false), date_limite_questions: par('15 mars'), date_limite_reponse: par('2027-03-20', 'La remise est reportée au 3 avril 2027 à 16h30.'),
  },
} as unknown as InfosMarche
const PROJET = { infos_marche: INFOS, criteres_jugement: [{ nom: 'Prix', poids: 50, sous_criteres: [] }, { nom: 'Valeur technique', poids: 50, sous_criteres: [] }] }
const REMISE = { date_limite_remise: { value: { date: '2027-04-03', heure: '16h30' }, source: { document: ADDITIF, page: 1, excerpt: 'reportée au 3 avril 2027' } } }

test('chaque fait changé, dans l’ordre où il compte : sa valeur, celle du dossier, et le passage de l’additif', () => {
  const points = pointsChanges(PROJET, REMISE)
  assert.deepEqual(points.map((p) => [p.libelle, p.valeur, p.avant]), [
    ['Remise des offres', 'samedi 3 avril 2027 · 16h30', 'samedi 20 mars 2027 · 16h30'],
    ['Questions à l’acheteur jusqu’au', 'mercredi 24 mars 2027', '15 mars'],
    ['Visite du site', 'Obligatoire', 'Facultative'],
    ['Date de la visite', 'vendredi 12 mars 2027', null],
    ['Critères de jugement', 'Prix\u00a050\u00a0% · Valeur technique\u00a050\u00a0%', 'Prix\u00a060\u00a0% · Valeur technique\u00a040\u00a0%'],
    ['Variantes', 'Non autorisées', 'Autorisées'],
    ['Validité de l’offre', '120\u00a0jours', '90\u00a0jours'],
    ['Délai d’exécution', '8 mois', '6 mois'],
    ['Pénalités de retard', '1/1000 du montant par jour', '1/3000 du montant par jour'],
    ['Retenue de garantie', '2,5\u00a0%', '5\u00a0%'],
    ['Délai de paiement', '30\u00a0jours', '45 jours'],
    ['Avance', '10\u00a0%', '5\u00a0%'],
  ])
  assert.deepEqual(points[0].source, { document: ADDITIF, page: null, excerpt: 'La remise est reportée au 3 avril 2027 à 16h30.' })
  assert.deepEqual(pointsChanges({ infos_marche: { ...INFOS, additifs: undefined }, criteres_jugement: PROJET.criteres_jugement }), [], 'sans additif : rien à dire')
  assert.deepEqual(pointsChanges({ infos_marche: undefined, criteres_jugement: undefined }, null), [])
  assert.deepEqual(pointsChanges({ infos_marche: { additifs: { duree_marche: par('6 mois') } }, criteres_jugement: undefined }), [], 'un fait effacé depuis ne se dit pas')
})

test('une visite de plus ne remplace pas les jours du règlement : les deux se lisent', () => {
  const infos = { visite_site: { obligatoire: true, date: '2026-12-14' }, additifs: { 'visite_site.date': par(null, 'Une visite complémentaire est possible le lundi 14 décembre.') } } as unknown as InfosMarche
  const champs = { visite_site: { value: { statut: 'obligatoire' as const, date: '2026-12-03', jours: ['2026-12-03', '2026-12-08', '2026-12-14'], periode: false, ajoute: '2026-12-14' }, source: null } }
  const [point] = pointsChanges({ infos_marche: infos, criteres_jugement: undefined }, champs)
  assert.deepEqual([point.libelle, point.valeur, point.avant], ['Date de visite ajoutée', 'lundi 14 décembre 2026', 'jeudi 3 décembre 2026, mardi 8 décembre 2026'])
  const html = texte(renderToStaticMarkup(<ChangementsAcheteur points={[point]} exigences={[]} onVoir={() => undefined} onVoirExigences={() => undefined} />))
  assert.match(html, /Déjà proposés\u00a0: jeudi 3 décembre 2026, mardi 8 décembre 2026/)
  assert.doesNotMatch(html, /Avant|ne le disait pas/)
})

test('le jour et l’heure de la remise : une ligne quand un additif change les deux, l’heure seule quand le jour n’a pas bougé', () => {
  const [un, deux] = ['Additif n°1.pdf', 'Additif n°2.pdf']
  const lignes = (additifs: InfosMarche['additifs']) => pointsChanges(
    { infos_marche: { date_limite_reponse: '2027-04-03', heure_limite_reponse: '16h30', additifs }, criteres_jugement: undefined }, REMISE,
  ).map((p) => [p.libelle, p.valeur, p.avant, p.source.document])
  const change = (document: string, avant: unknown) => ({ source: { document, page: null, excerpt: 'Le passage.' }, avant })
  assert.deepEqual(lignes({ date_limite_reponse: change(un, '2027-03-20'), heure_limite_reponse: change(un, '12h00') }),
    [['Remise des offres', 'samedi 3 avril 2027 · 16h30', 'samedi 20 mars 2027 · 12h00', un]])
  assert.deepEqual(lignes({ date_limite_reponse: change(un, '2027-03-20'), heure_limite_reponse: change(deux, '12h00') }), [
    ['Remise des offres', 'samedi 3 avril 2027', 'samedi 20 mars 2027', un], ['Heure de remise des offres', '16h30', '12h00', deux],
  ], 'deux additifs : chacun sa ligne et son passage')
  assert.deepEqual(lignes({ heure_limite_reponse: change(un, '12h00') }), [['Heure de remise des offres', '16h30', '12h00', un]])
  assert.deepEqual(lignes({ heure_limite_reponse: change(un, null) }), [['Heure de remise des offres', '16h30', null, un]], 'le règlement ne la disait pas')
  assert.deepEqual(lignes({ date_limite_reponse: change(un, null), heure_limite_reponse: change(un, null) }), [['Remise des offres', 'samedi 3 avril 2027 · 16h30', null, un]])
})

test('les faits de l’écran sont ceux que le serveur peut changer', () => {
  const serveur = lire('../backend/services/additifs.py')
  const table = serveur.slice(serveur.indexOf('_FAITS: dict'), serveur.indexOf('CRITERES = '))
  const connus = [...table.matchAll(/^ {4}"([a-z_.]+)": \(/gm)].map((m) => m[1])
  const ecran = lire('src/lib/additifs.ts').match(/const FAITS[^{]*\{\n([\s\S]*?)\n\}/)?.[1] ?? ''
  const dits = [...ecran.matchAll(/^ {2}'?([a-z_.]+)'?: \[/gm)].map((m) => m[1])
  assert.ok(connus.length >= 11, 'la table du serveur est lue')
  assert.deepEqual([...dits].sort(), [...connus, 'criteres_jugement'].sort())
})

test('la section : la valeur d’avant sous la nouvelle, la source, et les exigences ajoutées par chaque additif', () => {
  const pieces = [{ type: 'rc', file_name: 'RC.pdf' }, { type: 'additif', file_name: 'Additif n°10.pdf' }, { type: 'additif', file_name: 'Additif n°2.pdf' }, { type: 'additif', file_name: 'Réponses.pdf' }]
  const exigences = exigencesDesAdditifs(['RC.pdf', 'Additif n°10.pdf', 'Additif n°2.pdf', 'Additif n°2.pdf'].map((source_document) => ({ source_document })), pieces)
  assert.deepEqual(exigences, [{ piece: 'Additif n°2.pdf', nombre: 2 }, { piece: 'Additif n°10.pdf', nombre: 1 }], 'dans l’ordre des numéros, sans les pièces muettes')
  const html = renderToStaticMarkup(<ChangementsAcheteur points={pointsChanges(PROJET, REMISE).slice(0, 4)} exigences={exigences} onVoir={() => undefined} onVoirExigences={() => undefined} />)
  const dit = texte(html)
  assert.match(dit, /Ce que l’acheteur a changé Ses additifs et ses réponses l’emportent sur le reste du dossier\./)
  assert.match(dit, /Remise des offres samedi 3 avril 2027 · 16\u00a0h\u00a030 Avant\u00a0: samedi 20 mars 2027 · 16\u00a0h\u00a030 Source\u00a0: Additif n°1\.pdf Voir dans le dossier/)
  assert.match(dit, /Date de la visite vendredi 12 mars 2027 Le dossier ne le disait pas\./)
  assert.match(dit, /Exigences 2 exigences ajoutées par «\u00a0Additif n°2\.pdf\u00a0» Voir ces exigences Exigences 1 exigence ajoutée par «\u00a0Additif n°10\.pdf\u00a0» Voir cette exigence/)
  assert.doesNotMatch(dit, /manquant|incomplet|absent|!/i)
  const section = (points: typeof PROJET | null, ajoutees: typeof exigences) =>
    renderToStaticMarkup(<ChangementsAcheteur points={points ? pointsChanges(points) : []} exigences={ajoutees} onVoir={() => undefined} onVoirExigences={() => undefined} />)
  assert.match(texte(section(null, exigences)), /Ce que l’acheteur a changé .*2 exigences ajoutées/, 'des exigences ajoutées, aucun fait changé')
  assert.match(texte(section(PROJET, [])), /Ce que l’acheteur a changé .*Remise des offres/, 'des faits changés, aucune exigence ajoutée')
  assert.equal(section(null, []), '')
})

test('Décider donne à la section l’heure de remise, et dit quand la pièce d’un fait n’est plus au dossier', () => {
  assert.match(sansCommentaires(lire('src/routes/project/StepAnalysis.tsx')), /pointsChanges\(project, critiques\?\.fields\)/)
  // Une liste de pièces pas encore lue n'est pas une liste vide : le serveur tranche.
  const dire: Record<string, RegExp> = {
    'src/routes/project/StepAnalysis.tsx': /if \(!voirLeFait\(project\.id, source, documentsLus \? projectDocs : undefined, setSelection\)\) annoncer\(PASSAGE_INTROUVABLE, 'erreur'\)/,
    'src/components/memoire/RelectureMemoire.tsx': /if \(!voirLeFait\(projectId, source, docs, setSelection\)\) setAvis\(PASSAGE_INTROUVABLE\)/,
    'src/hooks/useSourceChamp.tsx': /setIntrouvable\(!voirLeFait\(projectId, source, pieces, setSelection\)\)/,
  }
  for (const [f, regle] of Object.entries(dire)) assert.match(sansCommentaires(lire(f)), regle, f)
})

test('Décider : la section suit la décision ; « Voir ces exigences » remplit la recherche, qui ouvre les catégories', () => {
  const code = sansCommentaires(lire('src/routes/project/StepAnalysis.tsx'))
  const ordre = ['titre="Le marché en bref"', '<ChangementsAcheteur', '<AVerifierAvantEngagement', 'titre="Les exigences du dossier"'].map((m) => code.indexOf(m))
  assert.ok(ordre.every((n, i) => n > 0 && (i === 0 || n > ordre[i - 1])), `ordre des sections : ${ordre}`)
  assert.match(code, /onVoirExigences=\{\(piece\) => \{ setSearch\(piece\); allerA\(idExigences\) \}\}/)
  assert.match(code, /<div id=\{idExigences\}/)
  assert.match(code, /key=\{search\.trim\(\) \? `\$\{cat\}-recherche` : cat\}/)
})

test('« À vérifier » : la source est l’additif qui a changé le fait, pas l’exigence du règlement qui dit le contraire', () => {
  const exigences = [
    { exigence_text: 'Les variantes sont admises.', source_document: 'RC.pdf', source_page: 7, source_excerpt: null },
    { exigence_text: 'Le délai de validité des offres est de 90 jours.', source_document: 'RC.pdf', source_page: 3, source_excerpt: null },
    { exigence_text: 'Une retenue de garantie de 5 % est opérée.', source_document: 'CCAP.pdf', source_page: 9, source_excerpt: null },
  ]
  const sources = (infos: InfosMarche) => Object.fromEntries(pointsAVerifier(null, infos, exigences).map((p) => [p.id, p.source?.document]))
  assert.deepEqual(sources(INFOS), { penalites: ADDITIF, delai: ADDITIF, variantes: ADDITIF, garanties: ADDITIF, validite: ADDITIF })
  assert.deepEqual(sources({ ...INFOS, additifs: { variantes_autorisees: par(true) } }), { penalites: undefined, delai: undefined, variantes: ADDITIF, garanties: 'CCAP.pdf', validite: 'RC.pdf' })
  assert.equal(sourceAdditif(null, 'variantes_autorisees'), null)
})

test('une date saisie par le client, une autre dans l’additif : c’est l’additif qui est nommé, jamais « le règlement »', () => {
  const projet = { deadline: '2027-04-10', echeance: { date: '2027-04-10', heure: null }, echeance_dossier: { date: '2027-04-03', heure: '16h30' }, infos_marche: INFOS }
  const note = (p: typeof projet) => construireCarteAO({ projet: p, champs: REMISE, maintenant: new Date('2027-03-01T09:00:00+01:00') }).find((f) => f.id === 'remise')?.note
  assert.equal(note(projet), '«\u00a0Additif n°1.pdf\u00a0» indique le samedi 3 avril 2027, 16h30.')
  assert.equal(note({ ...projet, infos_marche: { ...INFOS, additifs: { duree_marche: par('6 mois') } } }), 'Le règlement indique le samedi 3 avril 2027, 16h30.')
  assert.equal(note({ ...projet, infos_marche: { ...INFOS, additifs: { heure_limite_reponse: par('12h00') } } }), '«\u00a0Additif n°1.pdf\u00a0» indique le samedi 3 avril 2027, 16h30.')
})

test('des critères classés sans pondération : leurs noms, jamais « null % » ; une décimale prend sa virgule', () => {
  assert.equal(listeCriteres([{ nom: ' Prix ', poids: null }, { nom: 'Valeur\ntechnique', poids: 37.5 }, { nom: '', poids: 10 }]), 'Prix · Valeur technique\u00a037,5\u00a0%')
  assert.deepEqual([libellePoids('Délais', 7.5), libelleSousCritere('Moyens', 12.5), libellePoids('Prix', null)], ['Délais · 7,5\u00a0%', 'Moyens · 12,5\u00a0%', 'Prix'])
})

test('ce qui pèse le plus dans la note se dit sous les critères, quand le règlement le chiffre', () => {
  const sous = [{ nom: 'Moyens humains', poids: 8 }, { nom: 'Moyens matériels', poids: 8 }, { nom: 'Méthodologie', poids: 12 }, { nom: 'Planning détaillé à la semaine', poids: 22 }, { nom: 'Déchets', poids: 10 }]
  const criteres = (sous_criteres: { nom: string; poids: number | null }[], poids = 60) => [{ nom: 'Prix', poids: 90, sous_criteres: [] }, { nom: 'Délais', poids: 10 }, { nom: 'Valeur technique', poids, sous_criteres }]
  const dit = '«\u00a0Valeur technique\u00a0»\u00a0: Planning détaillé à la semaine (22), Méthodologie (12), Déchets (10), sur 60.'
  assert.equal(plusNotes(criteres(sous)), `Le plus noté dans ${dit}`)
  assert.equal(construireCarteAO({ projet: { criteres_jugement: criteres(sous) } } as never).find((f) => f.id === 'criteres')?.note, `Le plus noté dans ${dit}`)
  // sans chiffre, ou un chiffre qui n'est pas celui de la note, ou un critère par lot : rien
  assert.equal(plusNotes(criteres(sous.map((s) => ({ ...s, poids: null })))), undefined)
  assert.equal(plusNotes(criteres(sous, 35)), undefined)
  assert.equal(plusNotes(criteres(sous.map((s, i) => ({ ...s, nom: `Lot ${i} – ${s.nom}` })))), undefined)
  assert.equal(plusNotes([{ nom: 'Prix', poids: 100 }]), undefined)
  const long = plusNotes(criteres([{ nom: `Adéquation des moyens humains et matériels avec le chantier (${'détail '.repeat(20)})`, poids: 32.5 }, { nom: 'Autre', poids: 27.5 }]))
  assert.equal(long, 'Le plus noté dans «\u00a0Valeur technique\u00a0»\u00a0: Adéquation des moyens humains et matériels avec le chantier… (32,5), Autre (27,5), sur 60.')
})

test('au dépôt : les additifs sont nommés, le tableau des prix et l’acte d’engagement aussi', () => {
  const docs = (...types: string[]) => types.map((type) => ({ type, file_size: 0 })) as never[]
  assert.equal(faitsDepot(docs('rc', 'dpgf_template', 'acte_engagement_template', 'additif')), '4 fichiers. Synorix a reconnu le règlement, le tableau des prix, l’acte d’engagement et un additif.')
  assert.equal(faitsDepot(docs('bpu_template', 'additif', 'additif')), '3 fichiers. Synorix a reconnu le tableau des prix et 2 additifs.')
  assert.equal(faitsDepot(docs('dqe_template', 'autre')), '2 fichiers. Synorix a reconnu le tableau des prix.')
})

test('la pièce citée : « Additif au règlement.pdf » n’est pas le règlement, et il s’ouvre quand c’est lui qui est cité', () => {
  const pieces = [{ type: 'additif', file_name: 'Additif au règlement.pdf' }, { type: 'rc', file_name: 'Règlement.pdf' }, { type: 'dpgf_template', file_name: 'Prix.xlsx' }, { type: 'acte_engagement_template', file_name: 'A.E..pdf' }]
  const citee = (source: string, liste = pieces) => trouverPieceCitee(source, liste)?.file_name
  assert.equal(citee('RC p. 4'), 'Règlement.pdf')
  assert.equal(citee('Règlement.pdf'), 'Règlement.pdf')
  for (const liste of [pieces, [...pieces].reverse()]) assert.equal(citee('Additif au règlement.pdf, p. 2', liste), 'Additif au règlement.pdf')
  assert.equal(citee('Additif'), 'Additif au règlement.pdf')
  assert.equal(citee('Additif', [...pieces, { type: 'additif', file_name: 'Additif n°2.pdf' }]), undefined, 'deux additifs : lequel ? introuvable, dit comme tel')
  assert.deepEqual([citee('DPGF'), citee('AE')], ['Prix.xlsx', 'A.E..pdf'])
})
