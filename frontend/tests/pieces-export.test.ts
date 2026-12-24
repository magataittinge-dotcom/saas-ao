// Pièces du dossier — décision de Mohamed du 25/10 (point 3) : « Jointe » est
// un fait vérifiable (le fichier part dans le ZIP, valable et daté), affiché
// avec son nom et sa date de validité. L'écran Export ne liste que ce que le
// ZIP contient (pieces_zip) et n'affiche plus aucune fraction « x/y ».
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { etatPiece, ligneEtatDossier, phrasePiecesAJoindre } from '@/lib/exportDossier'
import { lire, sansCommentaires } from './outils/sources'
import { textesAffiches } from './outils/textes'

test('« Prêt — valable jusqu’au … » seulement si c’est un fait, sinon « À joindre »', () => {
  assert.equal(
    etatPiece({ status: 'present', jointe: true, piece_nom: 'kbis.pdf', valable_jusqu_au: '2027-03-01' }).texte,
    'Prêt — valable jusqu’au 01/03/2027')
  assert.equal(etatPiece({ status: 'present', jointe: true, piece_nom: 'DC1.pdf', valable_jusqu_au: null }).texte, 'Prêt')
  assert.equal(etatPiece({ status: 'present', jointe: true }).ton, 'ok')
  // « present » sans fait vérifiable (fichier parti du serveur…) : jamais « Prêt »
  assert.equal(etatPiece({ status: 'present', jointe: false }).texte, 'À joindre')
  assert.equal(etatPiece({ status: 'expire', jointe: false }).texte, 'À renouveler')
  assert.equal(etatPiece({ status: 'warning', jointe: false }).texte, 'Date de validité à confirmer')
  assert.equal(etatPiece({ status: 'manquant', jointe: false }).texte, 'À joindre')
  assert.equal(etatPiece({ status: 'non_applicable', jointe: false }).texte, 'Non concerné')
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

test('la ligne dit combien de pièces sont à joindre et qu\'elles ne seront pas dans le dossier', () => {
  assert.equal(phrasePiecesAJoindre(6), '6 pièces à joindre ou à confirmer. Elles ne seront pas dans le dossier.')
  assert.equal(phrasePiecesAJoindre(1), '1 pièce à joindre ou à confirmer. Elle ne sera pas dans le dossier.')
  assert.equal(phrasePiecesAJoindre(0), null)
  for (const n of [1, 2, 12]) assert.doesNotMatch(phrasePiecesAJoindre(n)!, /manquant|incomplet|absent|erreur|attention/i)
  // un tableau de prix encore à remplir reste dehors lui aussi : il se nomme ; à relire, il part (phrasePiecesARelire)
  assert.equal(phrasePiecesAJoindre(0, { total: 1, aRemplir: 1, aRelire: 0 }), '1 tableau de prix à remplir. Il ne sera pas dans le dossier.')
  assert.equal(phrasePiecesAJoindre(2, { total: 3, aRemplir: 1, aRelire: 2 }), '2 pièces à joindre ou à confirmer et 1 tableau de prix à remplir. Ils ne seront pas dans le dossier.')
  assert.equal(phrasePiecesAJoindre(0, { total: 2, aRemplir: 0, aRelire: 2 }), null)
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
  const rien = { aFaire: 0, aRelire: 0, tableaux: { total: 1, aRemplir: 0, aRelire: 0 }, memoire: null }
  assert.equal(ligneEtatDossier(rien), 'Dossier prêt pour le dépôt')
  assert.equal(ligneEtatDossier({ ...rien, aFaire: 3 }), 'Avant le dépôt\u00a0: 3 pièces à joindre ou à confirmer')
  assert.equal(ligneEtatDossier({ ...rien, aFaire: 1, aRelire: 2 }), 'Avant le dépôt\u00a0: 1 pièce à joindre ou à confirmer · 2 formulaires à relire')
  // chaque reste est nommé : plus de « 2 points de contrôle à vérifier » qui ne disait pas lesquels
  assert.equal(ligneEtatDossier({ ...rien, tableaux: { total: 3, aRemplir: 1, aRelire: 2 } }), 'Avant le dépôt\u00a0: 1 tableau de prix à remplir · 2 tableaux de prix à relire')
  assert.equal(ligneEtatDossier({ ...rien, memoire: 'à rédiger' }), 'Avant le dépôt\u00a0: mémoire technique à rédiger')
  assert.equal(ligneEtatDossier({ ...rien, aRelire: 1, memoire: 'à compléter' }), 'Avant le dépôt\u00a0: 1 formulaire à relire · mémoire technique à compléter')
  const src = sansCommentaires(lire('src/routes/project/StepExport.tsx'))
  assert.ok(!/finaliser avant le dépôt/.test(src))
  assert.ok(!/var\(--warn\)/.test(src), 'plus de texte orange sur l’écran Export')
})
