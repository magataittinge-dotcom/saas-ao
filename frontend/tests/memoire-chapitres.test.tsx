// Un mémoire qui suit les chapitres de l'acheteur : la feuille, le sommaire et l'éditeur portent ses numéros et ses titres,
// dans son ordre. Au plan habituel, rien ne change (memoire-ecran, memoire-editeur, memoire-plan-suivi).
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import { DocumentView } from '@/components/memoire/DocumentMemoire'
import SommaireMemoire from '@/components/memoire/SommaireMemoire'
import { chapitresDuContenu, sectionsDuContenu, sommaireMemoire } from '@/lib/memoireSections'
import { depuisMarkdown, titresEditeur, versMarkdown } from '@/lib/memoireMarkdown'
import { sansTitreRedit } from '@/lib/memoireAffichage'
import type { RattachementCriteres } from '@/lib/memoireCriteres'
import type { MemoireContent, Project } from '@/types'
import { lire } from './outils/sources'

// Le même mémoire que backend/tests/test_structure_memoire.py : l'écran et le Word y lisent les mêmes chapitres.
const FIXTURE = JSON.parse(lire('../backend/tests/fixtures/memoire_par_chapitres.json')) as {
  contenu: MemoireContent; chapitres: [string, [string, string][]][]
}
const contenu = (): MemoireContent => structuredClone(FIXTURE.contenu)
const partie = (c: MemoireContent, p: 'partie_a' | 'partie_b' | 'partie_c') => c[p] as unknown as Record<string, string>

const texteSeul = (html: string) => html.replace(/<[^>]+>/g, '').replace(/&#x27;|&#39;/g, "'").replace(/&amp;/g, '&')
const feuille = (c: MemoireContent, props: Partial<Parameters<typeof DocumentView>[0]> = {}) => renderToStaticMarkup(
  <DocumentView content={c} project={{ name: 'AO' } as Project} docRef={{ current: null }} {...props} />)

test('les chapitres et leurs sections sont ceux du Word', () => {
  const lus = chapitresDuContenu(contenu())
  assert.deepEqual(lus.map((c) => [c.titre, c.sections.map((s) => [`${s.part}.${s.cle}`, s.ouvre ? '' : s.titre])]), FIXTURE.chapitres)
  assert.deepEqual(lus.map((c) => c.id), ['chapitre-att_0000000001', 'chapitre-att_0000000002', 'chapitre-att_0000000003'])
  // la section qui ouvre un chapitre porte son nom partout où on la cite (contrôles, « Refaire cette partie »)
  assert.equal(sectionsDuContenu(contenu()).find((s) => s.cle === 'methodologie')?.titre, "2. Méthodologie d'exécution")
})

test('un plan rangé à moitié se lit au plan habituel : aucune partie perdue', () => {
  const abimes: ((p: Record<string, unknown>) => void)[] = [
    (p) => { delete p.chapitre }, (p) => { p.numero = null }, (p) => { p.chapitre = 'Moyens' },
    (p) => { p.chapitre = { id: 'att_0000000001', titre: 'Moyens' } }, (p) => { p.chapitre = { id: 1, titre: 'Moyens', numero: '1' } },
    (p) => { p.chapitre = { id: 'att_0000000001', numero: '1' } },
  ]
  for (const abimer of abimes) {
    const c = contenu()
    abimer(c._plan!.parties[1] as unknown as Record<string, unknown>)
    assert.deepEqual(chapitresDuContenu(c).map((x) => x.id), ['partie-a', 'partie-b', 'partie-c'])
    assert.equal(sectionsDuContenu(c).length, 7)
  }
  assert.deepEqual(chapitresDuContenu({ _plan: { parties: [] } }).map((x) => x.sections.length), [0, 0, 0])
})

test('le sommaire : chaque entrée mène au titre de même nom, dans l’ordre de l’acheteur, sans annexes', () => {
  const c = contenu()
  partie(c, 'partie_a').references = 'Trois chantiers.'
  const entrees = sommaireMemoire(c)
  assert.deepEqual(entrees.map((e) => e.titre), [
    'Préambule', '1. Moyens humains et matériels', "2. Méthodologie d'exécution", '4. Délais et qualité'])
  assert.deepEqual(entrees[2].enfants.map((e) => e.titre), ['2.1 Sécurité du chantier', '2.2 Références'])
  const html = feuille(c)
  for (const e of entrees.flatMap((x) => [x, ...x.enfants])) {
    const suite = html.slice(html.indexOf(` id="${e.id}"`))
    assert.equal(texteSeul(/<h[23][^>]*>(.*?)<\/h[23]>/.exec(suite)![1]), e.titre)
  }
  assert.doesNotMatch(html, /Annexes/)
})

test('une section non rédigée n’est pas au sommaire', () => {
  assert.deepEqual(sommaireMemoire(contenu())[2].enfants.map((e) => e.id), ['sec-securite'])
})

test('le texte qui ouvre un chapitre vient droit sous son titre, dit une fois, avec ses gestes', () => {
  const html = feuille(contenu(), { onEtat: () => {}, onRefaire: () => {} })
  assert.equal(texteSeul(html).split("Méthodologie d'exécution").length - 1, 1)      // titre du chapitre ; ni h3, ni la redite du texte
  assert.match(html, /<h2[^>]*>2\. Méthodologie d&#x27;exécution<\/h2><div[^>]*>.*?aria-label="État de la partie 2\. Méthodologie d&#x27;exécution"/)
  assert.match(html, / id="sec-methodologie"/)                                        // l'ancre de la relecture et des contrôles
  assert.equal((html.match(/memoire-etat/g) ?? []).length, 6)                         // une fois par section rédigée
  // un chapitre sans texte à lui n'a pas de geste à côté de son titre
  assert.match(html, /<h2[^>]*>1\. Moyens humains et matériels<\/h2><\/div>/)
})

test('un titre redit en tête du texte ne s’affiche pas deux fois ; un autre titre reste', () => {
  const titre = '2. Méthodologie d’exécution'
  for (const redite of ['## Méthodologie d’exécution', "# 2. Méthodologie d'exécution", '### 2.1 - METHODOLOGIE D’EXECUTION', '## **II. Méthodologie d’exécution**']) {
    assert.equal(sansTitreRedit(`${redite}\n\nTrois phases.`, titre), 'Trois phases.', redite)
  }
  for (const texte of ['## Préparation\n\nTrois phases.', 'Trois phases.', '## Méthodologie d’exécution des enduits\n\nSuite.', '']) {
    assert.equal(sansTitreRedit(texte, titre), texte)
  }
})

const CRITERES: RattachementCriteres = {
  sous_criteres: [
    { critere: 'Valeur', nom: 'Méthode', poids: 30, sections: ['partie_c.methodologie', 'partie_b.securite'], traite: true },
    { critere: 'Valeur', nom: 'Moyens', poids: 20, sections: ['partie_a.organigramme'], traite: true },
  ],
  a_couvrir: [],
}

test('sous-critères et « À refaire » se disent sur le chapitre quand son texte vient droit dessous', () => {
  const html = renderToStaticMarkup(
    <SommaireMemoire entrees={sommaireMemoire(contenu())} activeSection="preambule" onNavigate={() => {}}
      criteres={CRITERES} etats={{ 'partie_c.methodologie': 'a_refaire' }} />)
  const boutons = [...html.matchAll(/<button.*?<\/button>/g)].map((m) => texteSeul(m[0]))
  assert.ok(boutons.includes("2. Méthodologie d'exécutionÀ refaireMéthode · 30\u00a0%"), boutons.join('\n'))
  assert.ok(boutons.includes('2.1 Sécurité du chantier'))            // le critère court depuis le titre du chapitre : pas redit
  assert.ok(boutons.includes('1. Moyens humains et matériels'))      // ce chapitre n'a pas de texte à lui : rien à en dire
  assert.ok(boutons.includes('1.1 Équipe dédiée au chantierMoyens · 20\u00a0%'))
  assert.equal((html.match(/memoire-a-refaire/g) ?? []).length, 1)
})

// ── L'éditeur : aller-retour exact ──────────────────────────────────────────────

/** Le mémoire de la fixture, aux textes piégeux : titres d'éditeur dans le texte, séparateurs, blancs en bordure. */
function piegeux(): MemoireContent {
  const c = contenu()
  partie(c, 'partie_c').methodologie = "# 2. Méthodologie d'exécution\n---\n\n## 2.1 Sécurité du chantier\n## 2. Méthodologie d'exécution\nTrois phases.\n\n"
  partie(c, 'partie_b').securite = "\\# 4. Délais et qualité\n# PRÉAMBULE\n---"
  partie(c, 'partie_a').organigramme = '\n\nUn conducteur.\n---\n'
  return c
}

test('l’éditeur : les titres de l’acheteur découpent le texte, l’aller-retour est exact', () => {
  for (const c of [contenu(), piegeux()]) {
    const md = versMarkdown(c)
    assert.equal(JSON.stringify(depuisMarkdown(md, c)), JSON.stringify(c))
    assert.equal(versMarkdown(depuisMarkdown(md, c)), md)
  }
  const lignes = versMarkdown(contenu()).split('\n')
  assert.deepEqual(lignes.filter((l) => titresEditeur(contenu()).has(l)), [
    '# PRÉAMBULE', '# 1. Moyens humains et matériels', '## 1.1 Équipe dédiée au chantier', '## 1.2 Matériel mis à disposition',
    "# 2. Méthodologie d'exécution", '## 2.1 Sécurité du chantier', '# 4. Délais et qualité', '## 4.1 Délais', '## 4.2 Autocontrôles'])
  // une ligne du texte n'est protégée par « \\ » que si elle est un titre de l'éditeur
  assert.match(versMarkdown(piegeux()), /\n\\# 2\. Méthodologie d'exécution\n---\n\n\\## 2\.1 Sécurité du chantier\n## 2\. Méthodologie d'exécution\n/)
})

test('une retouche du texte qui ouvre un chapitre reste dans sa section', () => {
  const c = contenu()
  const relu = depuisMarkdown(versMarkdown(c).replace('Nous suivons trois phases.', 'Nous suivons quatre phases.'), c)
  assert.equal(partie(relu, 'partie_c').methodologie, partie(c, 'partie_c').methodologie.replace('trois', 'quatre'))
  partie(relu, 'partie_c').methodologie = partie(c, 'partie_c').methodologie
  assert.deepEqual(relu, c)
})

test('ce texte effacé dans l’éditeur l’est dans le mémoire ; saisi, il y entre', () => {
  const c = contenu()
  partie(c, 'partie_c').methodologie = 'Trois phases.'
  const md = versMarkdown(c)
  assert.equal(partie(depuisMarkdown(md.replace('Trois phases.', ''), c), 'partie_c').methodologie, '')

  delete (partie(c, 'partie_c') as Record<string, string | undefined>).methodologie
  assert.deepEqual(depuisMarkdown(versMarkdown(c), c), c)                             // rien d'écrit : rien d'ajouté
  const saisi = versMarkdown(c).replace("# 2. Méthodologie d'exécution\n", "# 2. Méthodologie d'exécution\n\nDeux phases.")
  const relu = depuisMarkdown(saisi, c)
  assert.equal(partie(relu, 'partie_c').methodologie, 'Deux phases.')
  assert.equal(partie(relu, 'partie_b').securite, partie(c, 'partie_b').securite)
})

test('un texte saisi sous un chapitre qui n’a pas de texte à lui rejoint sa première section, jamais perdu', () => {
  const c = contenu()
  const relu = depuisMarkdown(versMarkdown(c).replace('# 4. Délais et qualité\n', '# 4. Délais et qualité\n\nNos délais.\n'), c)
  assert.ok(partie(relu, 'partie_c').delai.startsWith('Nos délais.'))
  assert.ok(partie(relu, 'partie_c').delai.endsWith('Quatre mois.'))
})
