// 1.9 — Le mémoire à l'écran : le sommaire mène à des sections de même nom,
// les libellés ont leurs accents, l'éditeur corrige l'orthographe.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import { DocumentView } from '@/routes/project/StepMemoire'
import { sommaireMemoire } from '@/lib/memoireSections'
import type { MemoireContent, Project } from '@/types'
import { lire, sansCommentaires } from './outils/sources'
import { textesAffiches } from './outils/textes'

const CONTENU = {
  preambule: 'Nous avons l’honneur…',
  partie_a: { implantation: 'Reims.', organigramme: 'Équipe.', references: 'Trois chantiers.', engagement_qualitatif: 'Qualibat.' },
  partie_b: { dechets: 'Tri sélectif.', environnement: '' },
  partie_c: { methodologie: 'Phasage.', delai: '4 mois.' },
} as unknown as MemoireContent

const normaliser = (t: string) => t.replace(/&#x27;|&#39;/g, "'").replace(/&amp;/g, '&').trim().toLocaleLowerCase('fr')

/** Le titre (h2/h3) qui suit l'élément d'identifiant `id` dans le HTML rendu. */
function titreDe(html: string, id: string): string | null {
  const i = html.indexOf(`id="${id}"`)
  if (i < 0) return null
  const m = html.slice(i).match(/<h[23][^>]*>([^<]*)<\/h[23]>/)
  return m ? normaliser(m[1]) : null
}

test('chaque entrée du sommaire mène à la section de même nom', () => {
  const html = renderToStaticMarkup(
    <DocumentView content={CONTENU} project={{ name: 'AO test' } as Project} docRef={{ current: null }} />,
  )
  const entrees = sommaireMemoire(CONTENU as never)
  const toutes = entrees.flatMap((e) => [e, ...e.enfants])
  assert.ok(toutes.length >= 10)
  for (const e of toutes) {
    assert.equal(titreDe(html, e.id), normaliser(e.titre), `entrée « ${e.titre} » → #${e.id}`)
  }
  // seules les sections rédigées figurent au sommaire ; aucun identifiant en double
  assert.ok(!toutes.some((e) => e.id === 'sec-environnement'))
  const ids = [...html.matchAll(/ id="([^"]+)"/g)].map((m) => m[1])
  assert.equal(new Set(ids).size, ids.length)
  // le document lu est celui qui sera remis : ni annexes que le Word n'a pas, ni partie sans texte
  assert.doesNotMatch(html, /Annexes/)
  assert.equal(html.split('Trois chantiers.').length - 1, 1)
  const uneSeulePartie = { partie_a: { implantation: 'Reims.' } } as unknown as MemoireContent
  assert.deepEqual(sommaireMemoire(uneSeulePartie as never).map((e) => e.id), ['preambule', 'partie-a'])
  assert.doesNotMatch(renderToStaticMarkup(<DocumentView content={uneSeulePartie} project={{ name: 'AO' } as Project} docRef={{ current: null }} />), /Partie [BC]/)
})

test('un seul titre par partie, celui du plan ; les intertitres du texte viennent juste dessous', () => {
  const contenu = {
    preambule: '# MÉMOIRE TECHNIQUE\n\n### Préambule\n\nBonjour.',
    partie_a: {
      organigramme: '# PARTIE A — PRÉSENTATION GÉNÉRALE\n\n### La direction\n\nUne gérante.\n\n#### Son adjoint\n\nUn conducteur.',
      references: '## A.10 — Nos références\n\nTrois écoles.',
    },
    partie_b: { dechets: '## Tri des déchets sur le chantier\n\nTri sélectif.' },
  } as unknown as MemoireContent
  const html = renderToStaticMarkup(<DocumentView content={contenu} project={{ name: 'AO' } as Project} docRef={{ current: null }} />)
  assert.deepEqual([...html.matchAll(/<h([2-6])[^>]*>([^<]*)<\/h\1>/g)].map((m) => `${m[1]} ${m[2]}`), [
    '2 Préambule', '2 Partie A — Présentation générale', '3 5. Organigramme', '4 La direction', '5 Son adjoint', '3 10. Références chantiers',
    '2 Partie B — Présentation de la prestation', '3 6. Traitement des déchets'])
  for (const texte of ['Bonjour.', 'Trois écoles.', 'Tri sélectif.']) assert.match(html, new RegExp(texte))
})

test('plus aucun libellé sans accent sur l’écran du mémoire', () => {
  const sansAccent = /\b(dedies?|delai|estime|materiel|specifique|particulieres?|experience|ingenieur|echafaudage|articulee|occupe|memoire|genere|redige|reference|equipe|securite|qualite|methodologie|deja)\b/i
  const fautes = ['src/routes/project/StepMemoire.tsx', 'src/components/project/FormulaireMemoire.tsx', 'src/components/project/MemoirePreflight.tsx', 'src/components/project/RewritePassageBar.tsx']
    .flatMap((f) => textesAffiches(f))
    .filter((t) => sansAccent.test(t.texte))
    .map((t) => `${t.fichier}:${t.ligne} « ${t.texte.trim()} »`)
  assert.deepEqual(fautes, [])
})

test('le jour de la visite se demande avec l’essentiel quand le dossier en parle, sinon dans les options', () => {
  const place = (visite?: Parameters<typeof FormulaireMemoire>[0]['visite']) => {
    const html = formulaire({ visite })
    assert.equal(html.split('Visite du site, si vous l’avez faite').length - 1, 1)
    return [html.indexOf('Visite du site, si vous') < html.indexOf('<details') ? 'en haut' : 'options', /Dans le dossier\s: ([^.]*)\./.exec(html)?.[1]]
  }
  assert.deepEqual(place({ statut: 'obligatoire', date: null }), ['en haut', 'obligatoire'])
  assert.deepEqual(place({ statut: 'facultative', date: null }), ['en haut', 'facultative'])
  assert.deepEqual(place({ statut: 'obligatoire', date: '2026-12-08' }), ['en haut', 'obligatoire, le mardi 8 décembre 2026'])
  for (const autre of [undefined, null, { statut: 'aucune' as const, date: null }]) assert.deepEqual(place(autre), ['options', undefined])
  assert.match(sansCommentaires(lire('src/routes/project/StepMemoire.tsx')), /visite=\{champsCritiques\?\.fields\.visite_site\?\.value\}/)
})

test('une date de visite mal écrite retient la rédaction : le mémoire partirait sans dire la visite', () => {
  const formulaireLu = sansCommentaires(lire('src/components/project/FormulaireMemoire.tsx'))
  assert.match(formulaireLu, /<ChampDate [^>]*onFausse=\{setVisiteFausse\}/)
  assert.match(formulaireLu, /onClick=\{onGenerer\} disabled=\{[^}]*visiteFausse\}/)
  assert.match(sansCommentaires(lire('src/components/ui/champ.tsx')), /\{fausse && <ErreurChamp>\{DATE_FAUSSE\}<\/ErreurChamp>\}/)
})

test("l’éditeur du mémoire corrige l’orthographe en français", () => {
  const code = sansCommentaires(lire('src/components/memoire/BlocsMemoire.tsx'))
  assert.match(code, /spellCheck\s*\n\s*lang="fr"/)
  assert.doesNotMatch(code, /spellCheck=\{false\}/)
})

// ── S5 — l'écran de préparation : l'essentiel et le bouton en haut, le reste sous « Options (facultatif) » ──
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import FormulaireMemoire, { LigneProfil } from '@/components/project/FormulaireMemoire'
import { corpsGeneration, VARIABLES_VIDES } from '@/lib/memoireGeneration'
import type { PreflightSelection } from '@/components/project/MemoirePreflight'

function formulaire(props: Partial<Parameters<typeof FormulaireMemoire>[0]> = {}) {
  return renderToStaticMarkup(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <FormulaireMemoire
          projectId="p1" variables={VARIABLES_VIDES} onVariables={() => {}} onPreflight={() => {}}
          stats={{ filled: 3, total: 18, nom_entreprise: null }} hasMemoire={false} enCours={false} onVoirSource={() => {}}
          erreur={null} onGenerer={() => {}} {...props} />
      </MemoryRouter>
    </QueryClientProvider>)
}

test('les 2 champs obligatoires et le bouton viennent avant les options, qui sont repliées', () => {
  const html = formulaire()
  const iOuvriers = html.indexOf('Nombre d’ouvriers dédiés')
  assert.ok(html.includes('Chefs d’équipe compris, chef de chantier et conducteur de travaux en plus.'), 'le nombre se compte comme dans le mémoire et son dessin')
  const iDelai = html.indexOf('Délai estimé')
  const iBouton = html.indexOf('Rédiger le mémoire')
  const iOptions = html.indexOf('Options (facultatif)')
  assert.ok(iOuvriers > 0 && iDelai > iOuvriers && iBouton > iDelai, 'champs puis bouton')
  assert.ok(iOptions > iBouton, 'les options sont sous le bouton')
  const details = html.match(/<details[^>]*>/)?.[0] ?? ''
  assert.ok(details && !/\bopen\b/.test(details), 'repli fermé par défaut')
  // ce qui est facultatif est dans le repli
  const repli = html.slice(html.indexOf('<details'))
  for (const t of ['Chef de chantier', 'Conducteur de travaux', 'Matériel spécifique au chantier', 'Contraintes particulières']) {
    assert.ok(repli.includes(t), `${t} sous « Options »`)
    assert.ok(html.indexOf(t) > iOptions, `${t} après le bouton`)
  }
})

test('un accord-cadre à bons de commande : le délai est celui d’une commande, facultatif, et il n’y a pas de planning d’ensemble', () => {
  const bouton = (h: string) => h.match(/<button[^>]*data-variante="principal"[^>]*>/)?.[0] ?? ''
  const vide = formulaire({ parCommandes: true })
  assert.ok(vide.includes('Délai d’une commande courante (facultatif)') && !vide.includes('Délai estimé'))
  assert.ok(vide.includes('Indiquez le nombre d’ouvriers dédiés\u00a0: la rédaction') && !vide.includes('Planning des travaux'))
  assert.match(bouton(vide), /disabled=""/)
  const quatre = { ...VARIABLES_VIDES, nb_ouvriers: '4' }
  assert.doesNotMatch(bouton(formulaire({ parCommandes: true, variables: quatre })), /disabled=""/)
  // le règlement note des délais que l'entreprise seule peut donner : l'écran les nomme avant d'écrire
  const notes = formulaire({ parCommandes: true, delaisNotes: 'délai pour la remise du chiffrage' })
  assert.ok(notes.includes('Vos délais (facultatif)') && notes.includes('Le règlement note\u00a0: délai pour la remise du chiffrage. Ce que vous'))
  assert.ok(formulaire({ delaisNotes: 'délai d’exécution' }).includes('Délai estimé'))
  assert.match(bouton(formulaire({ variables: quatre })), /disabled=""/)
  // des phases déjà données restent à l'écran
  const phases = [{ nom: 'Préparation', debut: 1, duree: 1 }] as typeof VARIABLES_VIDES.gantt_phases
  assert.ok(formulaire({ parCommandes: true, variables: { ...quatre, gantt_phases: phases } }).includes('Planning des travaux'))
  assert.ok(formulaire().includes('Planning des travaux'))
  // le dossier demande un planning, ou le note : ses phases se donnent quand même
  assert.ok(formulaire({ parCommandes: true, planningDemande: true }).includes('Saisir mes phases'))
})

test('un seul bouton principal, pas d\'« Étape suivante » grisé, pas d\'« Export .docx » sur cet écran', () => {
  const html = formulaire()
  assert.equal((html.match(/data-variante="principal"/g) ?? []).length, 1, 'un seul bouton principal')
  assert.ok(html.indexOf('data-variante="principal"') < html.indexOf('<details'), 'au-dessus des options')
  assert.ok(!html.includes('Étape suivante'))
  assert.ok(!html.includes('Export .docx'))
  const code = sansCommentaires(lire('src/routes/project/StepMemoire.tsx'))
  assert.doesNotMatch(code, /Export \.docx|lancerExportWord|exportToWord/, 'plus d’export Word sur l’écran Mémoire')
  // l'étape suivante n'existe plus que sur le document rédigé, où elle est active
  assert.match(code, /<BoutonSuite\s+etape="Export"/)  // « Étape suivante : Export » (« Suivant : Export » au téléphone)
  assert.doesNotMatch(code, /disabled=\{!hasMemoire\}/)
})

test('le bouton dit « Rédiger le mémoire », ou « Régénérer le mémoire » quand il existe déjà ; il reste bloqué sans les 2 champs', () => {
  assert.ok(formulaire().includes('Rédiger le mémoire'))
  assert.ok(formulaire({ hasMemoire: true }).includes('Régénérer le mémoire'))
  const bouton = (h: string) => h.match(/<button[^>]*data-variante="principal"[^>]*>/)?.[0] ?? ''
  assert.match(bouton(formulaire()), /disabled=""/)
  assert.doesNotMatch(bouton(formulaire({ variables: { ...VARIABLES_VIDES, nb_ouvriers: '4', delai: '3 mois' } })), /disabled=""/)
  assert.match(bouton(formulaire({ variables: { ...VARIABLES_VIDES, nb_ouvriers: '4', delai: '3 mois' }, enCours: true })), /disabled=""/)
})

test('le profil tient en une ligne : le compte de Mon entreprise, puis « Compléter » (R23)', () => {
  const donnees = { organisation: { name: 'Entreprise Test' }, profil: {}, equipe: [], references: [], documents: [], qualifications: [] }
  const html = renderToStaticMarkup(<MemoryRouter><LigneProfil donnees={donnees} /></MemoryRouter>)
  const texte = html.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, '')
  assert.match(texte, /Profil de l’entreprise : 1 information sur 34 · Compléter/)
  assert.match(html, /<a[^>]*href="\/company"[^>]*>Compléter<\/a>/)
  assert.ok(!html.includes('Profil de votre entreprise'), 'plus de carte de profil')
  assert.equal(renderToStaticMarkup(<MemoryRouter><LigneProfil donnees={null} /></MemoryRouter>), '')
  assert.ok(!formulaire({ stats: null }).includes('Profil de l’entreprise'), 'rien avant le chargement des données')
})

// La charge utile du POST /memoire/generate reste exactement celle d'avant. Copie verbatim de l'ancien code :
const ancienCorps = (variables: typeof VARIABLES_VIDES, pre: PreflightSelection) => ({
  nb_ouvriers: variables.nb_ouvriers ? parseInt(variables.nb_ouvriers) : undefined,
  delai: variables.delai || undefined,
  chef_chantier_nom: variables.chef_chantier_nom || undefined,
  chef_chantier_qualification: variables.chef_chantier_qualification || undefined,
  conducteur_travaux_nom: variables.conducteur_travaux_nom || undefined,
  conducteur_travaux_qualification: variables.conducteur_travaux_qualification || undefined,
  materiel_specifique: variables.materiel_specifique || undefined,
  particularites: variables.particularites || undefined,
  visite_le: variables.visite_le || undefined,
  profile_overrides: pre.profile_overrides || undefined,
  reference_ids: pre.reference_ids || undefined,
  update_profile: pre.update_profile || undefined,
  include_organigramme: pre.include_organigramme || undefined,
  gantt_phases: variables.gantt_phases.length > 0 ? variables.gantt_phases : undefined,      // saisi avec les informations du chantier depuis le 26/12
  annexe_document_ids: pre.annexe_document_ids || undefined,
})

test('la charge utile envoyée au serveur est identique à celle d’avant (même objet, mêmes clés)', () => {
  const vide: PreflightSelection = { profile_overrides: null, reference_ids: null, update_profile: false,
    include_organigramme: false, annexe_document_ids: null }
  const plein: PreflightSelection = { profile_overrides: { materiel: 'Grue' }, reference_ids: ['a', 'b'], update_profile: true,
    include_organigramme: true, annexe_document_ids: ['d1'] }
  const complet = { nb_ouvriers: '4', delai: '3 mois', chef_chantier_nom: 'A. Test', chef_chantier_qualification: 'CACES',
    conducteur_travaux_nom: 'B. Test', conducteur_travaux_qualification: 'Ingénieur', materiel_specifique: 'Nacelle',
    particularites: 'Site occupé', visite_le: '2026-12-01', gantt_phases: [{ nom: 'Gros œuvre', duree_semaines: 6 }] }
  const cas = [
    [VARIABLES_VIDES, vide], [{ ...VARIABLES_VIDES, nb_ouvriers: '4', delai: '3 mois' }, vide],
    [complet, plein], [{ ...complet, nb_ouvriers: '12' }, vide],
  ] satisfies [typeof VARIABLES_VIDES, PreflightSelection][]
  for (const [v, p] of cas) {
    assert.deepEqual(corpsGeneration(v, p), ancienCorps(v, p))
    assert.deepEqual(Object.keys(corpsGeneration(v, p)), Object.keys(ancienCorps(v, p)), 'même ordre de clés')
    assert.equal(JSON.stringify(corpsGeneration(v, p)), JSON.stringify(ancienCorps(v, p)))
  }
  const code = sansCommentaires(lire('src/routes/project/StepMemoire.tsx'))
  assert.match(code, /corpsGeneration\(variables, preflightRef\.current\)/)
  assert.match(code, /corpsGeneration\(variables, preflightRef\.current\)[\s\S]{0,80}\{ params, timeout: 60_000 \}/, 'pour le lot affiché')
})

test('le formulaire et le repli ne gardent aucun libellé sans accent', () => {
  const sansAccent = /\b(dedies?|delai|estime|materiel|specifique|particulieres?|experience|ingenieur|echafaudage|articulee|occupe|memoire|genere|redige|reference|equipe|securite|qualite|methodologie|deja)\b/i
  const fautes = textesAffiches('src/components/project/FormulaireMemoire.tsx').filter((t) => sansAccent.test(t.texte))
  assert.deepEqual(fautes.map((t) => t.texte), [])
})

// ── Les références cochées d'avance à l'étape « Rédiger » ──
import MemoirePreflight from '@/components/project/MemoirePreflight'
import { ecran } from './outils/ecran'

const reference = (id: string, selected: boolean) => ({ id, intitule: `Chantier ${id}`, lot: null, maitre_ouvrage: 'Ville de Lorval', annee: 2024, montant_ht: null, selected })
const avantRedaction = (references_du_plan: boolean, effectifs: string[] = []) => ecran(<MemoirePreflight projectId="ao" onChange={() => {}} />, [[['memoire-preflight', 'ao'], {
  lot: 'lot2', profil: { effectifs }, references: [reference('a', true), reference('b', false), reference('c', true)], references_du_plan,
  quota: { used: 0, limit: 5 }, organigramme_available: true, vault_documents: [],
}]])

test('les effectifs saisis en nombres se voient sous le champ « Équipe / effectifs », et rien ne s’affiche sans eux', () => {
  assert.match(avantRedaction(true, ['3 maçons', '1 chef d’équipe']), /Déjà dans votre profil\u00a0: 3 maçons\u00a0; 1 chef d’équipe/)
  assert.doesNotMatch(avantRedaction(true), /Déjà dans votre profil/)
})

test('les références cochées d’avance sont celles que dit le serveur, et l’écran dit d’où elles viennent', () => {
  const duPlan = avantRedaction(true)
  const liste = duPlan.slice(duPlan.indexOf('Références à citer'))
  assert.match(liste, /^Références à citer \(2 sélectionnées\)/)
  assert.deepEqual([...liste.matchAll(/role="checkbox" aria-checked="(true|false)"/g)].slice(0, 3).map(([, coche]) => coche), ['true', 'false', 'true'])
  assert.match(duPlan, /reprises de votre plan, à ajuster librement/)
  assert.doesNotMatch(duPlan, /pré-sélection selon le lot/)
  assert.match(avantRedaction(false), /pré-sélection selon le lot, à ajuster librement/)
})

test('un plan enregistré, validé ou changé fait relire les références cochées d’avance, et la limite de pages', () => {
  const plan = sansCommentaires(lire('src/routes/project/StepPlan.tsx'))
  assert.match(plan, /const relireAilleurs = \(reponse: VuePlan\) => \{\s*queryClient\.setQueryData<Project>[^\n]*\s*void queryClient\.resetQueries\(\{ queryKey: \['memoire-preflight', project\.id\] \}\)\s*void queryClient\.invalidateQueries\(\{ queryKey: \['export-detail', project\.id\], refetchType: 'none' \}\)\s*\}/)
  // à la réponse d'un enregistrement ou d'une validation (`lire`), et au changement de plan
  assert.equal(plan.match(/relireAilleurs\(reponse\)/g)?.length, 2)
  assert.match(plan, /const lire = useCallback\([^)]*\) => \{\s*relireAilleurs\(reponse\)/)
})

test('la feuille porte le titre de la page de garde ; à défaut, le nom de l’AO', () => {
  const feuille = (titre?: string | null) => renderToStaticMarkup(
    <DocumentView content={CONTENU} project={{ name: 'DCE test' } as Project} titre={titre} docRef={{ current: null }} />)
  const avec = feuille('Réfection de la voirie du bourg')
  assert.match(avec, /Mémoire technique<\/p><p[^>]*>Réfection de la voirie du bourg<\/p>/)
  assert.doesNotMatch(avec, /DCE test/)
  assert.match(feuille(null), /Mémoire technique<\/p><p[^>]*>DCE test<\/p>/)
})
