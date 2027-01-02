// Bloc 9, tranche 4 — « L'AO en 30 secondes » : fonction pure, données inventées,
// aucune couleur dans le JSX, aucune valeur de prix, lisible à 390 px.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import { construireCarteAO, dateLongue, type EntreeCarte } from '@/lib/carteAO'
import { CarteAO30sVue } from '@/components/project/CarteAO30s'
import { lire } from './outils/sources'

// Les instants du test sont écrits à l'heure de Paris (UTC+1 en novembre), là où l'appli compte les jours et les heures
// (lib/remiseParis.ts) : `new Date(2026, 10, 10, 9)` voulait dire « 9 h sur la machine », faux hors de Paris.
const paris = (jour: string, heure = '00:00') => new Date(`${jour}T${heure}:00+01:00`)

const SOURCE_RC = { document: 'RC', page: 4, excerpt: 'Les offres sont remises avant le 20 novembre 2026 à 12h00.' }

const entree = (over: Partial<EntreeCarte> = {}): EntreeCarte => ({
  projet: {
    name: 'Rénovation du gymnase',
    selected_lot_name: 'Lot 03 — Menuiseries',
    infos_marche: { objet: 'Rénovation de la toiture du gymnase municipal', maitre_ouvrage: 'Commune de Valdoie-sur-Mer', montant_estime: '350 000 €' } as never,
  },
  champs: {
    date_limite_remise: { value: { date: '2026-11-20', heure: '12h00' }, source: SOURCE_RC },
    visite_site: { value: { statut: 'obligatoire', date: null }, source: { document: 'RC', page: 5, excerpt: 'Visite obligatoire.' } },
    criteres: { value: [{ nom: 'Valeur technique', poids: 60 }, { nom: 'Prix', poids: 40 }], source: { document: 'RC', page: 6, excerpt: 'Jugement des offres' } },
    delai_execution: { value: '6 mois à compter de l’ordre de service', source: { document: 'CCAP', page: 2, excerpt: 'Le délai est de 6 mois.' } },
  },
  pieces: [
    { status: 'present', jointe: true, valable_jusqu_au: '2027-03-01' },
    { status: 'manquant' },
    { status: 'manquant' },
  ],
  conditions: { relevees: 5, aConfirmer: 2 },
  maintenant: paris('2026-11-10', '09:00'),
  ...over,
})

const parId = (faits: ReturnType<typeof construireCarteAO>) => Object.fromEntries(faits.map((f) => [f.id, f]))

test('la carte résume l’AO depuis l’analyse déjà en base, fait par fait', () => {
  const f = parId(construireCarteAO(entree()))
  assert.equal(f.acheteur.valeur, 'Commune de Valdoie-sur-Mer')
  assert.equal(f.objet.valeur, 'Rénovation de la toiture du gymnase municipal')
  assert.equal(f.lots.valeur, 'Lot 03 — Menuiseries')
  assert.equal(f.remise.valeur, 'vendredi 20 novembre 2026 · 12h00')
  assert.equal(f.remise.reste, 'dans 10 jours')
  assert.deepEqual(f.remise.source, SOURCE_RC)
  assert.equal(f.visite.valeur, 'Obligatoire')
  assert.equal(f.visite.reste, 'date à planifier')
  assert.equal(f.visite.action, true)
  assert.equal(f.pieces.valeur, '1 prête · 2 à joindre', 'les mots de l’étape Pièces')
  const finitAvantLaRemise = { status: 'present', jointe: true, valable_jusqu_au: '2026-11-15' }
  assert.equal(parId(construireCarteAO(entree({ pieces: [finitAvantLaRemise] }))).pieces.valeur, '1 à renouveler')
  assert.equal(f.criteres.valeur, 'Valeur technique\u00a060\u00a0% · Prix\u00a040\u00a0%')
  assert.equal(f.criteres.source?.document, 'RC')
  assert.equal(f.delai.valeur, '6 mois à compter de l’ordre de service')
  assert.equal(f.delai.source?.document, 'CCAP')
  assert.equal(f.decision.valeur, '5 conditions relevées dans le dossier')
  assert.equal(f.decision.reste, '2 à confirmer par vous')
})

test('le règlement écrit « lundi » un jour qui est un mardi : le fait le dit sous la date, sauf si l’échéance suivie est une autre', () => {
  const champs = { date_limite_remise: { value: { date: '2027-02-16', heure: '12h00', jour_ecrit: 'lundi' }, source: SOURCE_RC } }
  const remise = (projet: EntreeCarte['projet']) => parId(construireCarteAO({ projet, champs, maintenant: paris('2027-01-04', '09:00') })).remise
  assert.equal(remise({}).valeur, 'mardi 16 février 2027 · 12h00')
  assert.equal(remise({}).note, 'Le règlement écrit «\u00a0lundi\u00a0», et ce jour est un mardi\u00a0: à faire confirmer par l’acheteur.')
  assert.match(remise({ deadline: '2027-02-15', echeance: { date: '2027-02-15', heure: '12h00' } }).note ?? '', /^Le règlement indique le mardi 16 février/)
})

test('le règlement écrit l’année d’avant : le fait donne la bonne et dit ce qui la prouve', () => {
  const value = { date: '2027-01-15', heure: '12h00', annee_ecrite: { annee: 2026, preuve: 'la visite y est prévue le 2 décembre 2026' } }
  const { remise } = parId(construireCarteAO({ projet: {}, champs: { date_limite_remise: { value, source: SOURCE_RC } }, maintenant: paris('2027-01-04', '09:00') }))
  assert.equal(remise.valeur, 'vendredi 15 janvier 2027 · 12h00')
  assert.equal(remise.note, 'Le règlement écrit «\u00a02026\u00a0», alors que la visite y est prévue le 2 décembre 2026\u00a0: Synorix retient 2027. Vérifiez la date sur la plateforme de l’acheteur.')
})

test('jamais de montant ni d’avis de prix : le montant estimé n’est pas repris', () => {
  const texte = JSON.stringify(construireCarteAO(entree()))
  assert.ok(!texte.includes('350 000'), 'le montant du marché ne figure pas dans la carte')
  assert.ok(!/€|euro|trop cher|compétitif|marge|tarif/i.test(texte))
})

test('un fait sans donnée n’est pas affiché', () => {
  const vide = construireCarteAO({ projet: {}, maintenant: paris('2026-11-10') })
  assert.deepEqual(vide, [])
  const partiel = parId(construireCarteAO({ projet: { infos_marche: { objet: 'Objet inventé' } } }))
  assert.deepEqual(Object.keys(partiel), ['objet'])
})

test('temps restant : demain, aujourd’hui avec l’heure, date passée', () => {
  const avec = (date: string, heure: string | null, maintenant: Date) =>
    parId(construireCarteAO({ projet: { echeance: { date, heure } }, maintenant })).remise
  assert.equal(avec('2026-11-11', null, paris('2026-11-10', '09:00')).reste, 'demain')
  const jour = avec('2026-11-10', '14h00', paris('2026-11-10', '09:00'))
  assert.equal(jour.reste, 'aujourd’hui, avant 14h00')
  assert.equal(jour.action, true)
  // FIN-B1 : une remise passée ne se redit pas dans le fait (le bandeau de l'AO le dit, une fois, avec le geste)
  assert.equal(avec('2026-11-01', null, paris('2026-11-10', '09:00')).reste, undefined)
  // sans champ lu dans le RC : l’échéance consolidée de l’AO, sans source
  assert.equal(avec('2026-11-30', null, paris('2026-11-10')).source, null)
})

test('visite facultative, aucune ou non mentionnée : rien à faire, et la source quand le dossier le dit', () => {
  const source = { document: 'RC.pdf', page: 7, excerpt: 'Aucune visite sur site n’est prévue.' }
  const v = (statut: 'facultative' | 'aucune' | 'non_mentionnee', lue: typeof source | null = null) => parId(construireCarteAO({
    projet: {}, champs: { visite_site: { value: { statut, date: null }, source: lue } },
  })).visite
  assert.equal(v('facultative').valeur, 'Facultative')
  assert.equal(v('non_mentionnee').valeur, 'Non mentionnée dans le dossier')
  assert.deepEqual(v('aucune', source), { id: 'visite', libelle: 'Visite du site', valeur: 'Aucune visite prévue', reste: undefined, action: false, source })
  for (const statut of ['facultative', 'non_mentionnee'] as const) assert.equal(v(statut).action, false)
})

test('les critères de l’AO servent de repli quand le RC n’a pas été lu', () => {
  const f = parId(construireCarteAO({ projet: { criteres_jugement: [{ nom: 'Prix', poids: 30 }, { nom: 'Technique', poids: 70 }] } }))
  assert.equal(f.criteres.valeur, 'Prix\u00a030\u00a0% · Technique\u00a070\u00a0%')
  assert.equal(f.criteres.source, null)
})

test('date longue en français', () => {
  assert.equal(dateLongue('2026-11-20'), 'vendredi 20 novembre 2026')
  assert.equal(dateLongue('2027-01-01'), 'vendredi 1er janvier 2027')
})

test('le rendu : titre, source cliquable, classes sémantiques, aucune couleur en dur', () => {
  const html = renderToStaticMarkup(<CarteAO30sVue faits={construireCarteAO(entree())} onOpenSource={() => {}} />)
  assert.ok(html.includes('L’AO en 30 secondes'))
  assert.ok(html.includes('carte-ao-30s__fait--large'))
  assert.ok(html.includes('carte-ao-30s__valeur--action'))
  assert.ok(html.includes('aria-label="Voir dans le dossier : Remise des offres"'))
  assert.ok(!/style=|#[0-9a-f]{3,8}\b/i.test(html), 'aucun style en ligne ni couleur')
  for (const code of ['CarteAO30s.tsx', '../../lib/carteAO.ts']) {
    const src = code.startsWith('..') ? lire('src/lib/carteAO.ts') : lire(`src/components/project/${code}`)
    assert.ok(!/#[0-9a-fA-F]{3,8}\b|rgba?\(/.test(src), `${code} ne porte aucune couleur`)
  }
})

test('lisible à 390 px : une colonne, pas de défilement horizontal, cibles de 44 px', () => {
  const css = lire('src/styles/pieces.css')
  const faits = css.match(/\.carte-ao-30s__faits\s*\{[^}]*\}/)?.[0] ?? ''
  assert.ok(/grid-template-columns:\s*minmax\(0,\s*1fr\)/.test(faits), 'une seule colonne par défaut')
  assert.ok(/@media \(min-width: 640px\)[\s\S]*repeat\(2/.test(css), 'deux colonnes seulement à partir de 640 px')
  assert.ok(/\.carte-ao-30s__fait\s*\{[^}]*overflow-wrap:\s*anywhere/.test(css), 'les longs textes passent à la ligne')
  assert.ok(/\.carte-ao-30s__source\s*\{[^}]*min-height:\s*44px/.test(css), 'cible tactile de 44 px')
  assert.ok(!/min-width:\s*\d{3,}px(?![^{]*@media)/.test(faits), 'aucune largeur minimale fixe')
})

test('le résumé est en tête de l’étape Décider, avant tout autre bloc, et le bandeau critique ne double plus les mêmes faits', () => {
  const code = lire('src/routes/project/StepAnalysis.tsx')
  // FIN-B1 (jury, tour 1) : plus de bande de quatre cases égales ; la décision vient en tête, les faits du marché à côté
  assert.ok(!code.includes('<BandeResume'), 'plus de bande de cases sur Décider')
  const i = code.indexOf('<SectionEtape titre="Décision">')
  assert.ok(i > 0 && i < code.indexOf('<SectionEtape titre="Le marché en bref"'), 'la décision précède les faits du marché')
  assert.ok(!code.includes('<CriticalBanner'), 'plus de second résumé de la remise, de la visite et du délai')
  assert.ok(!code.includes('HÉROS DE SYNTHÈSE'))
})
