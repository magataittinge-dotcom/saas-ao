// Pièces du dossier — décision de Mohamed du 25/10 (point 3) : « Jointe » est
// un fait vérifiable (le fichier part dans le ZIP), affiché avec son nom et sa
// date de validité. L'écran Export ne liste que ce que le ZIP contient
// (pieces_zip) et n'affiche plus aucune fraction « x/y ».
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ligneEtatDossier, phraseAVerifier, phraseHorsDossier } from '@/lib/exportDossier'
import { comptesDetailles, type ComptesPieces } from '@/lib/resumePieces'
import { statutPiece } from '@/lib/statutPiece'
import { lire, sansCommentaires } from './outils/sources'
import { textesAffiches } from './outils/textes'

test('« Prêt — valable jusqu’au … » seulement si c’est un fait, sinon « À joindre »', () => {
  const dire = (p: Parameters<typeof statutPiece>[0]) => statutPiece(p).texte
  assert.equal(dire({ status: 'present', jointe: true, valable_jusqu_au: '2027-03-01' }), 'Prêt — valable jusqu’au 01/03/2027')
  assert.equal(dire({ status: 'present', jointe: true, valable_jusqu_au: null }), 'Prêt')
  // « present » sans fait vérifiable (fichier parti du serveur…) : jamais « Prêt »
  for (const status of ['present', 'warning', 'manquant']) assert.equal(dire({ status, jointe: false }), 'À joindre', status)
  assert.equal(dire({ status: 'expire', jointe: false }), 'À renouveler')
  assert.equal(dire({ status: 'non_applicable', jointe: false }), 'Non concerné')
})

test('l’écran Export : plus de « pièces conformes x/y », liste du ZIP = pieces_zip', () => {
  const textes = textesAffiches('src/routes/project/StepExport.tsx').map((t) => t.texte)
  for (const ancien of ['pièces conformes', 'Pièces Administratives', 'conformes)', 'Pièces du dossier ZIP (${detail.project_documents']) {
    assert.ok(!textes.some((t) => t.includes(ancien)), ancien)
  }
  const code = lire('src/routes/project/StepExport.tsx')
  assert.ok(code.includes('detail.pieces_zip'), 'la liste du ZIP vient de pieces_zip')
  assert.ok(!code.includes('detail.project_documents'), 'plus les documents du DCE dans la liste du ZIP')
})

// ── S6 — Export à un seul bouton : l'avertissement des pièces est une ligne au-dessus du bouton ──

const comptes = (over: Partial<ComptesPieces> = {}): ComptesPieces => ({ ...comptesDetailles([], null), ...over })

test('la ligne dit combien de pièces ne seront pas dans le dossier : celles à joindre, et celles dont la validité est passée', () => {
  assert.equal(phraseHorsDossier(comptes({ aJoindre: 6 })), '6 pièces à joindre. Elles ne seront pas dans le dossier.')
  assert.equal(phraseHorsDossier(comptes({ aJoindre: 1 })), '1 pièce à joindre. Elle ne sera pas dans le dossier.')
  assert.equal(phraseHorsDossier(comptes({ aJoindre: 4, aRenouveler: 1, perimees: 1 })), '4 pièces à joindre et 1 à renouveler. Elles ne seront pas dans le dossier.')
  assert.equal(phraseHorsDossier(comptes({ aRenouveler: 1, perimees: 1 })), '1 pièce à renouveler. Elle ne sera pas dans le dossier.')
  assert.equal(phraseHorsDossier(comptes()), null)
  // une pièce à confirmer, à relire, ou qui périme avant la remise part dans le dossier : elle n'est pas dite dehors
  assert.equal(phraseHorsDossier(comptes({ aConfirmer: 2, aRelire: 1, aRenouveler: 1 })), null)
  // un tableau de prix encore à remplir reste dehors lui aussi : il se nomme
  assert.equal(phraseHorsDossier(comptes(), { total: 1, aRemplir: 1, aRelire: 0 }), '1 tableau de prix à remplir. Il ne sera pas dans le dossier.')
  assert.equal(phraseHorsDossier(comptes({ aJoindre: 2, aRenouveler: 1, perimees: 1 }), { total: 3, aRemplir: 1, aRelire: 2 }),
    '2 pièces à joindre, 1 à renouveler et 1 tableau de prix à remplir. Ils ne seront pas dans le dossier.')
  assert.equal(phraseHorsDossier(comptes(), { total: 2, aRemplir: 0, aRelire: 2 }), null)
})

test('ce qui part et reste à vérifier : une date, une signature, une fin de validité avant la remise, un texte à relire', () => {
  assert.equal(phraseAVerifier(comptes({ aJoindre: 3, pretes: 2, aRenouveler: 1, perimees: 1 })), null)
  assert.equal(phraseAVerifier(comptes({ aConfirmer: 1 })), '1 pièce à confirmer avant le dépôt. Elle part dans le dossier telle que vous l’avez déposée.')
  assert.equal(phraseAVerifier(comptes({ aConfirmer: 2, aRenouveler: 3, perimees: 2 })),
    '2 pièces à confirmer et 1 à renouveler avant le dépôt. Elles partent dans le dossier telles que vous les avez déposées.')
  assert.equal(phraseAVerifier(comptes({ aConfirmer: 1, aRelire: 1 }), { total: 2, aRemplir: 0, aRelire: 2 }),
    '1 pièce à confirmer, 1 formulaire et 2 tableaux de prix à relire avant le dépôt. Ils partent dans le dossier tels que vous les avez déposés.')
  assert.equal(phraseAVerifier(comptes({ aConfirmer: 1, aRelire: 1 })),
    '1 pièce à confirmer et 1 formulaire à relire avant le dépôt. Ils partent dans le dossier tels que vous les avez déposés.')
})

test('aucune des deux phrases n’alarme, et chaque pièce demandée est prête, dehors ou à vérifier : jamais deux fois', () => {
  const pieces = [
    { status: 'present', jointe: true }, { status: 'manquant' }, { status: 'expire', valable_jusqu_au: '2026-09-01' }, { status: 'warning', jointe: true },
    { status: 'present', jointe: true, valable_jusqu_au: '2026-12-01' }, { status: 'warning', jointe: true, a_relire: true },
  ]
  const c = comptesDetailles(pieces, '2027-03-01')
  const [dehors, dedans] = [phraseHorsDossier(c)!, phraseAVerifier(c)!]
  assert.equal(dehors, '1 pièce à joindre et 1 à renouveler. Elles ne seront pas dans le dossier.')
  assert.equal(dedans, '1 pièce à confirmer, 1 à renouveler et 1 formulaire à relire avant le dépôt. Ils partent dans le dossier tels que vous les avez déposés.')
  const nombres = (t: string) => (t.match(/\d+/g) ?? []).reduce((s, n) => s + Number(n), 0)
  assert.equal(c.pretes + nombres(dehors) + nombres(dedans), pieces.length)
  assert.doesNotMatch(dehors + dedans, /manquant|incomplet|absent|erreur|attention|!/i)
})

test('l\'export a un seul bouton principal ; « Mémoire en Word » et « Mémoire en PDF » sont deux boutons visibles ; le contenu est en sections', () => {
  const code = sansCommentaires(lire('src/routes/project/StepExport.tsx'))
  assert.equal((code.match(/variante="principal"/g) ?? []).length, 1, 'un seul bouton principal')
  assert.ok(code.includes('Télécharger le dossier'))
  assert.doesNotMatch(code, /Exporter quand même|showGateWarning|Télécharger le dossier ZIP|Livrables|Points de contrôle/)
  assert.doesNotMatch(code, /var\(--warning-bg\)/, 'plus de bouton orange')
  // G10 : les deux sorties du mémoire sont deux boutons visibles sur ordinateur (plus de repli « Autres formats » caché)
  assert.equal((code.match(/Mémoire en Word/g) ?? []).length, 1, 'Word : écrit une fois, servi par la barre et par le menu du téléphone')
  assert.equal((code.match(/Mémoire en PDF/g) ?? []).length, 1)
  assert.ok(code.indexOf('Mémoire en PDF') > code.indexOf('Mémoire en Word'))
  assert.ok(code.indexOf('Télécharger le dossier') < code.indexOf('formatsMemoire()'))
  assert.doesNotMatch(code, /<details/)
  // Le contenu est en sections du gabarit (titres en bas de casse : pas de capitales criées), plus d'accordéon « Avant d'envoyer »
  for (const t of ['Pièces demandées', 'Mémoire technique', 'Exigences relevées', 'Contenu du dossier']) assert.ok(code.includes(`titre="${t}"`), t)
  assert.doesNotMatch(code, /Avant d&apos;envoyer|AccordionSection/)
})

test('le héros de l’export dit ce qu’il reste à faire, sans couleur d’alarme (décision du 1/11)', () => {
  const rien = { pieces: comptes({ pretes: 2 }), tableaux: { total: 1, aRemplir: 0, aRelire: 0 }, memoire: null }
  assert.equal(ligneEtatDossier(rien), 'Dossier prêt pour le dépôt')
  assert.equal(ligneEtatDossier({ ...rien, pieces: comptes({ aJoindre: 3 }) }), 'Avant le dépôt\u00a0: 3 pièces à joindre')
  assert.equal(ligneEtatDossier({ ...rien, pieces: comptes({ aJoindre: 1, aRenouveler: 2, perimees: 1, aConfirmer: 1, aRelire: 2 }) }),
    'Avant le dépôt\u00a0: 1 pièce à joindre · 2 à renouveler · 1 à confirmer · 2 formulaires à relire')
  assert.equal(ligneEtatDossier({ ...rien, pieces: comptes({ aConfirmer: 2 }) }), 'Avant le dépôt\u00a0: 2 pièces à confirmer')
  // chaque reste est nommé : plus de « 2 points de contrôle à vérifier » qui ne disait pas lesquels
  assert.equal(ligneEtatDossier({ ...rien, tableaux: { total: 3, aRemplir: 1, aRelire: 2 } }), 'Avant le dépôt\u00a0: 1 tableau de prix à remplir · 2 tableaux de prix à relire')
  assert.equal(ligneEtatDossier({ ...rien, memoire: 'à rédiger' }), 'Avant le dépôt\u00a0: mémoire technique à rédiger')
  assert.equal(ligneEtatDossier({ ...rien, pieces: comptes({ aRelire: 1 }), memoire: 'à compléter' }), 'Avant le dépôt\u00a0: 1 formulaire à relire · mémoire technique à compléter')
  const src = sansCommentaires(lire('src/routes/project/StepExport.tsx'))
  assert.ok(!/finaliser avant le dépôt/.test(src))
  assert.ok(!/var\(--warn\)/.test(src), 'plus de texte orange sur l’écran Export')
})
