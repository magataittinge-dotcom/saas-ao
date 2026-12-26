// « Voir dans le DCE » : ce que montre le panneau selon le niveau de l'ancre et le format de la
// pièce (rendu statique, données inventées). Les images, pdf.js et les mesures à l'écran sont
// vérifiés par les captures.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import PanneauSource, { PanneauSourceVue, type SelectionSource } from '@/components/project/source/PanneauSource'
import { voirLeFait } from '@/components/project/source/voirLeFait'
import type { ReponseSource } from '@/lib/ancre'
import { api } from '@/services/api'
import { chercherPassage } from '@/services/sources'
import type { ProjectDocument } from '@/types'
import { fichiersSource, lire, sansCommentaires } from './outils/sources'

const base = (sur: Partial<ReponseSource> = {}): ReponseSource => ({
  version: 1, doc_id: 'd1', page: 7, rotation: 0, rects: [[0.1, 0.2, 0.6, 0.25]], niveau: 'passage',
  citation: {
    avant: 'Les menuiseries seront livrées avec leurs vitrages.',
    passage: 'Le titulaire fournit les fiches techniques de tous les produits.',
    apres: 'Elles sont remises avant le démarrage.',
  },
  cadrage: [0, 0.1, 1, 0.4],
  document: { nom: 'cctp.pdf', url: '/api/files/view/a', origine: '/api/files/view/a', expire_dans: 900 },
  ...sur,
})

const rendre = (reponse: ReponseSource | null, sur: Partial<Parameters<typeof PanneauSourceVue>[0]> = {}) =>
  renderToStaticMarkup(
    <PanneauSourceVue
      exigenceId="e1" nombrePages={48} etat={reponse ? 'pret' : 'chargement'} reponse={reponse}
      onReessayer={() => {}} onFermer={() => {}} {...sur}
    />,
  )

const MOTS_INTERDITS = /manquant|incompl[eè]t|\babsente?s?\b|!/i
const texte = (html: string) => html.replace(/<[^>]+>/g, ' ').replace(/&[a-z]+;|&#\d+;/g, ' ').replace(/\s+/g, ' ')

test('passage : citation (avant, passage surligné, après), loupe, trois onglets, Passage choisi', () => {
  const html = rendre(base())
  assert.ok(html.includes('<mark>Le titulaire fournit les fiches techniques de tous les produits.</mark>'), html)
  assert.ok(html.includes('Les menuiseries seront livrées') && html.includes('Elles sont remises'))
  assert.ok(html.includes('Passage retrouvé') && !html.includes('dans la page'), 'R15 : le mot « page » n\'est dit qu\'une fois')
  assert.ok(!/page\s+page/i.test(texte(html)), 'R15 : pas de « page page »')
  assert.ok(html.includes('page 7 sur 48'))
  assert.ok(html.includes('Sur la page') && html.includes('source-squelette'), 'la loupe est demandée au serveur')
  const onglets = [...html.matchAll(/role="tab"[^>]*aria-selected="(true|false)"[^>]*>([^<]+)</g)].map((m) => [m[2], m[1]])
  assert.deepEqual(onglets, [['Passage', 'true'], ['Page', 'false'], ['Document', 'false']])
  assert.ok(html.includes('Voir la page entière'), 'un toucher sur la loupe ouvre la vue Page')
})

test('la citation se lit aux lecteurs d\'écran : début et fin du passage annoncés, légende de la page', () => {
  const html = rendre(base())
  assert.ok(html.includes('aria-label="Passage cité"'))
  assert.ok(html.includes('Début du passage cité') && html.includes('Fin du passage cité'))
  assert.ok(html.includes('Texte exact de la page 7 · cctp.pdf'))
})

test('pièce scannée : son texte est dit reconnu, jamais exact', () => {
  const reponse = base()
  const html = rendre({ ...reponse, document: { ...reponse.document!, scannee: true } })
  assert.ok(html.includes('Texte reconnu automatiquement sur la page 7 · cctp.pdf') && !html.includes('Texte exact'), html)
})

test('niveau « page » : pas de surlignage, « Page citée par Synorix »', () => {
  const html = rendre(base({ niveau: 'page', rects: [], citation: null, cadrage: null }))
  assert.ok(html.includes('Page citée par Synorix'), html)
  assert.ok(!html.includes('<mark>') && !html.includes('source-surligne'))
  assert.ok(html.includes('Sur la page'), 'la page citée reste montrée')
  // jury et testeur, tour 1 : l'écran dit que le passage n'a pas été retrouvé, avant de montrer l'extrait
  assert.ok(html.includes('Passage non retrouvé mot pour mot dans la pièce'), html)
  assert.ok(html.indexOf('Passage non retrouvé') < html.indexOf('Extrait cité par Synorix') || !html.includes('Extrait cité par Synorix'))
})

test('niveau « aucun » : texte positif sobre et lien vers la pièce, pas d’onglets', () => {
  const html = rendre(base({ niveau: 'aucun', page: null, rects: [], citation: null, cadrage: null }))
  assert.ok(html.includes('Cette exigence s’appuie sur la pièce dans son ensemble.'), html)
  assert.ok(html.includes('href="/api/files/view/a"') && html.includes('Ouvrir la pièce'))
  assert.ok(!html.includes('role="tab"'))
})

test('la pièce citée a quitté le dossier : le passage est dit introuvable, sans lien', () => {
  const html = rendre(base({ niveau: 'aucun', page: null, rects: [], citation: null, cadrage: null, document: null }))
  assert.ok(html.includes('Passage introuvable dans le dossier.') && !html.includes('Ouvrir la pièce'), html)
})

test('Word sans PDF converti : repli positif et lien vers la pièce déposée', () => {
  const html = rendre(base({
    niveau: 'aucun', page: null, rects: [], citation: null, cadrage: null,
    document: { nom: 'note.docx', url: null, origine: '/api/files/view/n.docx', expire_dans: 900 },
  }))
  assert.ok(html.includes('n’a pas d’aperçu à l’écran pour le moment'), html)
  assert.ok(html.includes('href="/api/files/view/n.docx"'))
  assert.ok(!html.includes('role="tab"'))
})

test('Word converti : la même chaîne que le PDF, le nom est celui du Word', () => {
  const html = rendre(base({ document: { nom: 'note.docx', url: '/api/files/view/n.pdf', origine: '/api/files/view/n.docx', expire_dans: 900 } }))
  assert.ok(html.includes('note.docx') && html.includes('role="tab"'))
  assert.ok(html.includes('href="/api/files/view/n.pdf#page=7"'), 'ouvre le PDF converti à la page citée')
})

test('PDF sans aperçu Document : deux onglets seulement', () => {
  const html = rendre(base({ document: { nom: 'x.pdf', url: null, origine: null, expire_dans: 900 } }))
  assert.equal([...html.matchAll(/role="tab"/g)].length, 2)
})

test('format tableur : aiguillé vers la vue de TAB ; sans elle, un texte positif', () => {
  const tableur = base({ format: 'tableur', niveau: 'passage' })
  const branche = rendre(tableur, { rendreTableur: (r) => <p data-test="tab">DPGF {r.doc_id}</p> })
  assert.ok(branche.includes('<p data-test="tab">DPGF d1</p>'), branche)
  assert.ok(!branche.includes('<mark>'))
  const repli = rendre(tableur)
  assert.ok(repli.includes('Cette pièce est un tableur'), repli)
})

test('format inconnu : texte positif, jamais une erreur', () => {
  const html = rendre(base({ format: 'schema-futur' }))
  assert.ok(html.includes('Cette exigence s’appuie sur la pièce') || html.includes('n’a pas d’aperçu'), html)
})

test('chargement et échec : dits en positif, « Réessayer » proposé', () => {
  assert.ok(rendre(null).includes('Recherche du passage dans la pièce'))
  const echec = rendre(null, { etat: 'echec' })
  assert.ok(echec.includes('n’a pas pu s’afficher') && echec.includes('Réessayer'))
})

const FAIT = { document: 'rc.pdf', page: 3, excerpt: ' Remise des offres avant le 12 mars. ' }
const SANS_ANCRE = { rects: [], citation: null, cadrage: null } as const
/** Ce que le panneau reçoit quand le serveur répond `reponse` à la recherche du passage d'un fait, et ce qui lui a été demandé. */
async function passageDuFait(reponse: ReponseSource, fait: Parameters<typeof chercherPassage>[1] = FAIT) {
  const envoi = api.post
  const demandes: unknown[] = []
  api.post = (async (...a: unknown[]) => { demandes.push(a); return { data: reponse } }) as typeof api.post
  try { return { lu: await chercherPassage('ao1', fait), demandes } } finally { api.post = envoi }
}

test('un fait du marché : son passage est cherché dans sa pièce, et surligné comme celui d’une exigence', async () => {
  const { lu, demandes } = await passageDuFait(base())
  assert.deepEqual(demandes, [['/projects/ao1/passage', { document: 'rc.pdf', page: 3, extrait: 'Remise des offres avant le 12 mars.' }]])
  const html = rendre(lu, { exigenceId: null })
  assert.ok(html.includes('<mark>Le titulaire fournit les fiches techniques de tous les produits.</mark>') && html.includes('Texte exact de la page 7 · cctp.pdf'), html)
  assert.ok(html.includes('Passage retrouvé') && !html.includes('non retrouvé'))
  assert.ok(!html.includes('Sur la page'), 'pas d’images du serveur : elles sont rangées par exigence')
  assert.deepEqual([...html.matchAll(/role="tab"[^>]*>([^<]+)</g)].map((m) => m[1]), ['Passage', 'Document'])
})

test('un fait dont le passage n’est pas retrouvé : l’extrait lu, sans surlignage, et la page connue', async () => {
  const { lu } = await passageDuFait(base({ niveau: 'page', page: 3, ...SANS_ANCRE }))
  const html = rendre(lu, { exigenceId: null })
  assert.ok(html.includes('Remise des offres avant le 12 mars.') && !html.includes('<mark>'))
  // jury, tour 3 : le fait une fois. L'en-tête dit « Page citée par Synorix », sans coche ; la phrase du corps dit que le
  // passage n'est pas retrouvé mot pour mot ; la légende de l'extrait ne le redit plus.
  assert.ok(html.includes('Page citée par Synorix') && html.includes('data-passage-non-retrouve'))
  assert.equal(html.split('non retrouvé mot pour mot').length - 1, 1)
  assert.ok(!html.includes('lucide-check'))
  // un classeur sans aperçu en pages : ni « page », ni panneau blanc ; la phrase et « Ouvrir la pièce »
  const vueClasseur = rendre(base({ format: 'tableur', niveau: 'aucun', page: null, ...SANS_ANCRE, document: { nom: 'DPGF Lot 01.xlsx', url: null, origine: '/api/files/view/dpgf', expire_dans: 900 } }), { exigenceId: null })
  assert.ok(vueClasseur.includes('Cette pièce est un tableur') && vueClasseur.includes('Ouvrir la pièce') && !vueClasseur.includes('page 1'), vueClasseur)
  assert.ok(!html.includes('Sur la page'))
  assert.deepEqual([...html.matchAll(/role="tab"[^>]*>([^<]+)</g)].map((m) => m[1]), ['Passage', 'Document'])
  assert.equal((await passageDuFait(base({ niveau: 'page', ...SANS_ANCRE }), { ...FAIT, excerpt: null })).lu.citation, null, 'aucun extrait : rien à citer')
})

test('un fait s’ouvre dans sa pièce ; retirée du dossier, elle est dite introuvable ; pas encore lue, le serveur tranche', () => {
  const montres: unknown[] = []
  const voir = (pieces: ProjectDocument[] | undefined) => voirLeFait('ao1', FAIT, pieces, (s) => montres.push(s))
  const piece = (file_name: string) => ({ file_name, file_url: `/uploads/${file_name}`, page_count: 12 }) as ProjectDocument
  assert.deepEqual([voir([piece('ccap.pdf')]), montres.length], [false, 0])
  assert.deepEqual([voir([piece('ccap.pdf'), piece('rc.pdf')]), voir(undefined)], [true, true])
  assert.deepEqual(montres, [{ type: 'fait', projetId: 'ao1', source: FAIT, nombrePages: 12 }, { type: 'fait', projetId: 'ao1', source: FAIT, nombrePages: undefined }])
})

test('une autre source est choisie : le panneau repart de zéro ; pendant la recherche, il nomme déjà la pièce d’un fait', () => {
  const panneau = (selection: SelectionSource) => PanneauSource({ selection, onFermer: () => {} })
  const fait = (sur: Partial<typeof FAIT> = {}): SelectionSource => ({ type: 'fait', projetId: 'ao1', source: { ...FAIT, ...sur } })
  const cles = [fait(), fait({ excerpt: 'Une visite est obligatoire.' }), fait({ document: 'ccap.pdf' }), { type: 'exigence', id: 'e1' } as const, { type: 'exigence', id: 'e2' } as const].map((s) => panneau(s).key)
  assert.equal(new Set(cles).size, 5, cles.join(' ; '))
  assert.equal(panneau(fait()).key, cles[0], 'la même source ne se relit pas')
  const html = renderToStaticMarkup(panneau(fait()))
  assert.ok(html.includes('rc.pdf') && html.includes('Recherche du passage dans la pièce'), html)
})

test('aucun texte du panneau ne dit « manquant », « incomplet », « absent » ni ne crie', () => {
  const cas = [
    rendre(base()), rendre(null), rendre(null, { etat: 'echec' }),
    rendre(base({ niveau: 'page', rects: [], citation: null })),
    rendre(base({ niveau: 'aucun', page: null, rects: [], citation: null })),
    rendre(base({ document: { nom: 'n.docx', url: null, origine: null, expire_dans: 900 }, niveau: 'aucun' })),
    rendre(base({ format: 'tableur' })), rendre(base({ format: 'x' })),
  ]
  for (const html of cas) assert.ok(!MOTS_INTERDITS.test(texte(html)), texte(html))
})

test('le panneau n’ajoute aucune couleur en dur : jetons seulement', () => {
  const fautes: string[] = []
  const fichiers = fichiersSource('src/components/project/source')
  for (const f of fichiers) {
    const code = sansCommentaires(lire(f))
    for (const m of code.matchAll(/#[0-9A-Fa-f]{3,8}\b|rgba?\(/g)) fautes.push(`${f} : ${m[0]}`)
  }
  assert.deepEqual(fautes, [])
})

test('vue Document : pdf.js lit par plages, sans pré-chargement ni flux complet (mesuré : le flux envoie le fichier en plus)', () => {
  const code = lire('src/components/project/source/VueDocument.tsx')
  assert.match(code, /disableAutoFetch:\s*true/)
  assert.match(code, /disableStream:\s*true/)
  assert.match(code, /rangeChunkSize:\s*65536/)
  assert.match(code, /renderTextLayer=\{false\}/, 'sans recherche : pas de couche de texte')
})

test('R14 : source d\'un fait sans page — l\'extrait est montré, aucune promesse de page ni de surlignage', async () => {
  const sansPage = base({ niveau: 'aucun', page: null, ...SANS_ANCRE })
  const html = rendre((await passageDuFait(sansPage)).lu, { exigenceId: null })
  const t = texte(html)
  assert.ok(t.includes('Remise des offres avant le 12 mars.'))
  assert.ok(t.includes('Ce fait est lu dans la pièce') && t.includes('non retrouvé mot pour mot'))
  // Un Word sans aperçu : personne n'a cherché l'extrait, l'écran ne dit pas qu'il n'y est pas
  const word = (await passageDuFait({ ...sansPage, document: { nom: 'additif.docx', url: null, origine: '/api/files/view/a.docx', expire_dans: 900 } })).lu
  const w = texte(rendre(word, { exigenceId: null }))
  assert.ok(w.includes('Remise des offres avant le 12 mars.') && w.includes('n’a pas d’aperçu') && !w.includes('non retrouvé'), w)
  assert.ok(!/Cette exigence|surlign|passage retrouvé/i.test(t), t)
  assert.ok(!html.includes('<mark>'))
  // une exigence sans page garde sa phrase
  assert.ok(texte(rendre(base({ niveau: 'aucun', page: null, rects: [], citation: null }))).includes('Cette exigence s’appuie sur la pièce dans son ensemble.'))
})
