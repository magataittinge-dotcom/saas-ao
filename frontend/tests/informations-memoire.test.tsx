// Ce que le mémoire attend de l'entreprise se donne une fois, depuis la relecture, et se reporte partout. Textes inventés.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { ListeRelecture } from '@/components/memoire/RelectureMemoire'
import type { SaisieInformations } from '@/components/memoire/InformationsACompleter'
import { estDemandee, phraseReport, reponsesDonnees } from '@/lib/informationsMemoire'
import type { LigneRelecture, ReponseRelecture } from '@/lib/relectureMemoire'
import { lire } from './outils/sources'

const RIEN = () => {}
const demande = (information: string, nombre: number, sections: string[]): LigneRelecture => ({
  type: 'a_completer', libelle: 'À compléter', texte: information[0].toUpperCase() + information.slice(1), detail: null, source: null, nombre,
  ancre: 'sec-0', section: sections[0], information, places: sections.map((section, i) => ({ ancre: `sec-${i}`, section })),
})
const LIGNES: LigneRelecture[] = [
  demande('suppléant du chef de chantier', 3, ['1.2 Équipe', '4.1 Sécurité']),
  demande('nom de la carrière', 1, ['1.4 Fournisseurs']),
  { type: 'a_completer', libelle: 'À compléter', texte: '2 passages', detail: null, ancre: 'sec-gpa', section: '6.1 Garantie', source: null, nombre: 2 },
]
const rendre = (saisie: Partial<SaisieInformations> = {}, lignes = LIGNES) => {
  const donnees: ReponseRelecture = { lignes, nombre: lignes.length, message: null, pages: 12, pages_comptees: 12, limite_pages: null, depassement: null }
  const tout = { reponses: {}, onChange: RIEN, onReporter: RIEN, enCours: false, erreur: null, ...saisie }
  return renderToStaticMarkup(<MemoryRouter><ListeRelecture donnees={donnees} saisie={tout} onAller={RIEN} onSource={RIEN} /></MemoryRouter>)
}

test('chaque information a un seul champ, dit combien de passages l’attendent et mène à chacun', () => {
  const html = rendre()
  assert.equal(html.split('<textarea').length - 1, 2)
  assert.match(html, /<label[^>]*for="([^"]+)"[^>]*>Suppléant du chef de chantier<\/label><textarea[^>]* id="\1"/)
  assert.match(html, /3 passages\s:<\/span><button[^>]*>1\.2 Équipe<\/button><button[^>]*>4\.1 Sécurité<\/button>/)
  assert.match(html, /1 passage\s:<\/span><button[^>]*>1\.4 Fournisseurs<\/button>/)
  assert.equal(html.split('Nom de la carrière').length - 1, 1, 'jamais répétée sous le formulaire')
  assert.match(html, /3<!-- --> <!-- -->points|3 points/, 'l’en-tête du groupe compte aussi les passages sans précision')
})

test('un passage que la rédaction n’a pas précisé se reprend dans le texte, sans champ', () => {
  const html = rendre()
  assert.match(html, /2 passages<\/p>/)
  assert.match(html, /Aller à\s: 6\.1 Garantie/)
  assert.doesNotMatch(rendre({}, [LIGNES[2]]), /<form|<textarea/)
})

test('le bouton attend une réponse, puis dit combien partent', () => {
  assert.match(rendre(), /<button[^>]*disabled=""[^>]*>Reporter dans le mémoire<\/button>/)
  const une = rendre({ reponses: { 'nom de la carrière': 'Carrière du Lot' } })
  assert.match(une, />Carrière du Lot<\/textarea>/)
  assert.doesNotMatch(une, /disabled=""[^>]*>Reporter/)
  assert.match(rendre({ reponses: { 'nom de la carrière': 'A', 'suppléant du chef de chantier': 'B', 'déjà reporté': 'C' } }), />Reporter les 2 réponses</)
  assert.match(rendre({ enCours: true, reponses: { 'nom de la carrière': 'A' } }), /Report en cours…/)
})

test('un refus se lit sous la saisie, qui reste', () => {
  const html = rendre({ erreur: 'Vos réponses n’ont pas pu être reportées.', reponses: { 'nom de la carrière': 'Carrière du Lot' } })
  assert.match(html, /n’ont pas pu être reportées/)
  assert.match(html, />Carrière du Lot<\/textarea>/)
})

test('seules partent les réponses remplies que le mémoire demande encore', () => {
  const demandees = LIGNES.filter(estDemandee)
  assert.equal(demandees.length, 2)
  assert.deepEqual(reponsesDonnees(demandees, { 'nom de la carrière': '  Carrière du Lot ', 'suppléant du chef de chantier': '  ', 'autre': 'x' }),
    [{ information: 'nom de la carrière', texte: 'Carrière du Lot' }])
})

test('ce qui vient de se faire se dit en une phrase', () => {
  assert.equal(phraseReport({ informations: 1, passages: 3 }), 'Réponse reportée dans 3 passages du mémoire.')
  assert.equal(phraseReport({ informations: 1, passages: 1 }), 'Réponse reportée dans 1 passage du mémoire.')
  assert.equal(phraseReport({ informations: 4, passages: 9 }), '4 réponses reportées dans 9 passages du mémoire.')
  assert.equal(phraseReport({ informations: 0, passages: 0 }), 'Le mémoire ne demande plus ces informations. La liste est à jour.')
})

test('le report attend un enregistrement de l’éditeur, va au mémoire du lot affiché, et l’écran relit le texte', () => {
  const tiroir = lire('src/components/memoire/RelectureMemoire.tsx')
  assert.match(tiroir, /scope: \{ id: `memoire-\$\{projectId\}` \}/)
  assert.match(tiroir, /onSuccess: \(fait\) => \{[\s\S]{0,200}onRempli\(\)\s*void refetch\(\)/)
  assert.match(tiroir, /memoire\/informations`, \{[\s\S]{0,140}\}, \{ params: \{ lot \} \}/)
  const etape = lire('src/routes/project/StepMemoire.tsx')
  assert.match(etape, /<DocumentView [^>]* titre=\{memoire\?\.titre\}/)
  assert.match(etape, /onRempli=\{relireLeMemoire\}/)
  assert.match(etape, /const relireLeMemoire = \(\) => \{\s*setEditedContent\(null\)\s*queryClient\.invalidateQueries\(\{ queryKey: \['memoire', project\.id\] \}\)/)
})
