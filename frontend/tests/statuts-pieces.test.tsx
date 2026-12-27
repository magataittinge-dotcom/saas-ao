// Bloc 9, tranche 1 — statuts positifs des pièces : fonction pure, compteur,
// classes sémantiques regroupées dans styles/pieces.css, aucun mot négatif à l'écran.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import { dateFr, noteValidite, signatureAConfirmer, statutDocument, statutPiece } from '@/lib/statutPiece'
import { comptesDetailles, comptesDuDossier, etatDeStatut, phraseComptesUtiles, phrasePiecesAutres, phraseResumePieces, premierReste } from '@/lib/resumePieces'
import CandidatureSectionVault from '@/components/project/CandidatureSectionVault'
import { FileCard } from '@/components/common/FileCard'
import type { ChecklistItem, Document } from '@/types'
import { lire } from './outils/sources'
import { textesAffiches } from './outils/textes'
import { ecran } from './outils/ecran'

test('les six statuts de la mission, avec leurs mots exacts', () => {
  assert.deepEqual(
    (({ code, texte }) => ({ code, texte }))(statutPiece({ status: 'manquant' })),
    { code: 'a-joindre', texte: 'À joindre' })
  assert.equal(statutPiece({ status: 'present', jointe: true, valable_jusqu_au: '2027-01-31' }).texte,
    'Prêt — valable jusqu’au 31/01/2027')
  assert.equal(statutPiece({ status: 'expire', valable_jusqu_au: '2026-09-30' }).texte,
    'À renouveler — fin de validité le 30/09/2026')
  assert.equal(statutPiece({ status: 'manquant', obligation: 'si_concerne' }).texte, 'Si concerné')
  assert.equal(statutPiece({ status: 'manquant', obligation: 'facultatif' }).texte, 'Facultatif')
  assert.equal(statutPiece({ status: 'manquant', phase: 'attribution' }).texte, 'Pour l’attribution — à préparer')
})

test('l’ambre est réservé à ce qui demande une action', () => {
  const attendu: [Parameters<typeof statutPiece>[0], boolean][] = [
    [{ status: 'manquant' }, true],
    [{ status: 'expire' }, true],
    [{ status: 'warning', jointe: true }, true],
    [{ status: 'warning', jointe: true, a_relire: true }, true],
    [{ status: 'present', jointe: true, signature_required: true }, true],
    [{ status: 'present', jointe: true, valable_jusqu_au: '2027-01-31' }, false],
    [{ status: 'manquant', obligation: 'si_concerne' }, false],
    [{ status: 'manquant', obligation: 'facultatif' }, false],
    [{ status: 'manquant', phase: 'attribution' }, false],
    [{ status: 'non_applicable' }, false],
  ]
  for (const [entree, action] of attendu) assert.equal(statutPiece(entree).action, action, JSON.stringify(entree))
})

test('une pièce prête qui cesse d’être valable avant la remise est « À renouveler avant le dépôt »', () => {
  const p = { status: 'present', jointe: true, valable_jusqu_au: '2026-11-10' }
  assert.equal(statutPiece(p, '2026-11-20').texte, 'À renouveler avant le dépôt — valable jusqu’au 10/11/2026')
  assert.equal(statutPiece(p, '2026-11-20').code, 'a-renouveler')
  assert.equal(statutPiece(p, '2026-11-10').code, 'pret')   // valable le jour même de la remise
  assert.equal(statutPiece(p, null).code, 'pret')           // échéance inconnue : on ne devine pas
})

test('« Prêt » exige un fait : le fichier dans le dossier ; sans lui, la pièce reste « À joindre », quel que soit son statut', () => {
  assert.equal(statutPiece({ status: 'present', jointe: false }).code, 'a-joindre')
  assert.equal(statutPiece({ status: 'warning', jointe: false }).code, 'a-joindre')
  assert.equal(statutPiece({ status: 'warning', jointe: true }).texte, 'Date de validité à confirmer')
})

test('le serveur, qui compte les pièces pour Mes AO, suit la même règle : les mêmes cas éprouvent les deux', () => {
  // backend/tests/test_mes_ao_compte_les_pieces.py lit ce fichier : de la ligne enregistrée à ce que la route en dit, puis à l'état
  const cas: { cas: string; code: string; fin?: string; remise?: string; ligne: Record<string, unknown>; lue: Record<string, unknown> }[] = JSON.parse(lire('tests/statuts-pieces.json'))
  assert.ok(cas.length >= 17)
  for (const c of cas) {
    const lue = { status: 'manquant', valable_jusqu_au: c.fin, ...c.ligne, ...c.lue }
    assert.equal(statutPiece(lue as Parameters<typeof statutPiece>[0], c.remise).code, c.code, c.cas)
  }
})

test('les comptes d’un dossier : sa liste entière, les tableaux de prix à part, et le premier reste dit par son nom', () => {
  const { pieces, tableaux } = comptesDuDossier([
    { status: 'present', jointe: true }, { status: 'expire', document_group: 'fournir' }, { status: 'warning', jointe: true, a_relire: true, document_group: 'completer' },
    { status: 'manquant', document_group: 'workflow' }, { status: 'non_applicable', document_group: 'synorix' },
  ], null)
  assert.deepEqual([pieces.total, pieces.pretes, pieces.aRenouveler, pieces.aRelire, tableaux.aRemplir], [3, 1, 1, 1, 1])
  assert.equal(premierReste(pieces, tableaux), '1 à renouveler')
  const rien = { pretes: 4, aJoindre: 0, aRenouveler: 0, aConfirmer: 0, aRelire: 0 }
  assert.equal(premierReste({ ...rien, aJoindre: 14, aRenouveler: 2, aConfirmer: 3 }, { aRemplir: 1, aRelire: 0 }), '14 à joindre')
  assert.equal(premierReste({ ...rien, aRenouveler: 2, aConfirmer: 3 }, { aRemplir: 1, aRelire: 0 }), '2 à renouveler')
  assert.equal(premierReste({ ...rien, aConfirmer: 2 }, { aRemplir: 1, aRelire: 0 }), '2 à confirmer')
  assert.equal(premierReste(rien, { aRemplir: 1, aRelire: 1 }), '1 à remplir')
  assert.equal(premierReste({ ...rien, aRelire: 1 }, { aRemplir: 0, aRelire: 1 }), '2 à relire')
  assert.equal(premierReste(rien, { aRemplir: 0, aRelire: 0 }), null)
})

test('prête sans être demandée au dépôt : elle le dit, et ne compte pas parmi les pièces du dépôt', () => {
  // Sur un vrai règlement qui ne demande qu'une déclaration, l'écran disait « 6 pièces prêtes sur 7 pièces demandées au dépôt ».
  const prete = { status: 'present', jointe: true, valable_jusqu_au: '2027-01-31' }
  assert.equal(statutPiece({ ...prete, phase: 'attribution' }).texte, 'Prêt pour l’attribution — valable jusqu’au 31/01/2027')
  assert.equal(statutPiece({ ...prete, obligation: 'facultatif' }).texte, 'Prêt — valable jusqu’au 31/01/2027')
  assert.equal(etatDeStatut(statutPiece({ ...prete, phase: 'attribution' })).etat, 'pret', 'le même signe que les autres pièces prêtes')
  const pieces = [{ status: 'manquant' }, { ...prete, phase: 'attribution' }, { ...prete, phase: 'attribution' }, { ...prete, obligation: 'facultatif' }, { status: 'manquant', phase: 'attribution' }]
  const c = comptesDetailles(pieces, null)
  assert.deepEqual([c.total, c.pretes, c.aJoindre, c.autres, c.autresPretes], [1, 0, 1, 4, 3])
  assert.equal(phraseResumePieces(c), '1 pièce demandée au dépôt, à joindre · 4 facultatives ou pour l’attribution, dont 3 déjà prêtes.')
  assert.equal(phrasePiecesAutres({ autres: 1, autresPretes: 1 }), '1 facultative ou pour l’attribution, déjà prête')
  assert.equal(phrasePiecesAutres({ autres: 2, autresPretes: 1 }), '2 facultatives ou pour l’attribution, dont 1 déjà prête')
})

test('une pièce trouvée au coffre-fort pour l’attribution dit pourquoi elle n’est pas prête, et sa date se donne d’ici', () => {
  const p = { phase: 'attribution', jointe: true }
  assert.deepEqual((({ code, texte, action }) => ({ code, texte, action }))(statutPiece({ ...p, status: 'warning' })),
    { code: 'attribution', texte: 'Pour l’attribution — date de validité à confirmer', action: false })
  assert.equal(statutPiece({ ...p, status: 'expire', jointe: false }).texte, 'Pour l’attribution — à renouveler')
  assert.equal(statutPiece({ ...p, status: 'present', valable_jusqu_au: '2026-11-10' }, '2026-11-20').texte, 'Pour l’attribution — à renouveler avant le dépôt')
})

test('une signature demandée se confirme : la pièce est dans le dossier, elle n’est pas « Prête » pour autant', () => {
  const p = { status: 'present', jointe: true, signature_required: true, signature_confirmed: false }
  assert.deepEqual((({ code, texte, action }) => ({ code, texte, action }))(statutPiece(p)), { code: 'a-signer', texte: 'Signature à confirmer', action: true })
  assert.equal(statutPiece({ ...p, signature_confirmed: true }).code, 'pret')
  assert.equal(statutPiece({ ...p, jointe: false }).code, 'a-joindre', 'rien à signer tant que rien n’est déposé')
  assert.equal(signatureAConfirmer({ signature_required: false, signature_confirmed: false }), false)
  // une date à revoir passe avant : la pièce sera remplacée, puis signée
  assert.equal(statutPiece({ ...p, valable_jusqu_au: '2026-11-10' }, '2026-11-20').code, 'a-renouveler')
})

test('l’état et la date se lisent ensemble ou séparément ; seule la validité passée est dite périmée', () => {
  const lire_ = ({ mot, validite, texte, perimee }: ReturnType<typeof statutPiece>) => ({ mot, validite, texte, perimee })
  assert.deepEqual(lire_(statutPiece({ status: 'present', jointe: true, valable_jusqu_au: '2027-01-31' })),
    { mot: 'Prêt', validite: 'valable jusqu’au 31/01/2027', texte: 'Prêt — valable jusqu’au 31/01/2027', perimee: false })
  assert.deepEqual(lire_(statutPiece({ status: 'expire', valable_jusqu_au: '2026-09-30' })),
    { mot: 'À renouveler', validite: 'fin de validité le 30/09/2026', texte: 'À renouveler — fin de validité le 30/09/2026', perimee: true })
  assert.equal(statutPiece({ status: 'present', jointe: true, valable_jusqu_au: '2026-11-10' }, '2026-11-20').perimee, false)
  assert.deepEqual(lire_(statutPiece({ status: 'manquant' })), { mot: 'À joindre', validite: null, texte: 'À joindre', perimee: false })
})

test('le compte : chaque pièce demandée dans une seule case, ce qui se compte en mots, sans fraction', () => {
  const pieces = [
    { status: 'present', jointe: true, valable_jusqu_au: '2027-01-31' },
    { status: 'present', jointe: true },
    { status: 'warning', jointe: true },
    { status: 'present', jointe: true, signature_required: true },
    { status: 'manquant' },
    { status: 'expire' },
    { status: 'manquant', obligation: 'facultatif' },
    { status: 'manquant', obligation: 'si_concerne' },
    { status: 'manquant', phase: 'attribution' },
    { status: 'non_applicable' },
  ]
  const c = comptesDetailles(pieces, null)
  assert.deepEqual(c, { pretes: 2, aJoindre: 1, aRenouveler: 1, perimees: 1, aConfirmer: 2, aRelire: 0, total: 6, autres: 3, autresPretes: 0 })
  assert.equal(phraseComptesUtiles(c), '2 prêtes · 1 à joindre · 1 à renouveler · 2 à confirmer')
})

test('statut d’une pièce du coffre : mêmes mots, jamais « Valide » ni « Expire »', () => {
  assert.equal(statutDocument({ status: 'valid', valable_jusqu_au: '2027-03-01' }).texte, 'Prêt — valable jusqu’au 01/03/2027')
  assert.equal(statutDocument({ status: 'expired', valable_jusqu_au: '2026-03-01' }).texte, 'À renouveler — fin de validité le 01/03/2026')
  assert.equal(statutDocument({ status: 'unverified' }).texte, 'Date de validité à confirmer')
  // un RIB n'a pas de date de fin : le serveur le dit prêt, l'écran aussi
  assert.equal(statutDocument({ status: 'valid' }).texte, 'Prêt')
  assert.equal(dateFr('2026-02-05T10:00:00'), '05/02/2026')
})

test('durées de validité sourcées : URSSAF = règle, Kbis = usage', () => {
  assert.equal(noteValidite('urssaf'), 'Attestation URSSAF : valable 6 mois (Code du travail, art. D8222-5)')
  assert.equal(noteValidite('kbis'), 'Kbis : 3 mois, usage courant des acheteurs')
  assert.match(noteValidite('chiffre_affaires') ?? '', /chaque année \(arrêté du 22 mars 2019, art\. 2\)$/)
  assert.match(noteValidite('effectifs') ?? '', /chaque année \(arrêté du 22 mars 2019, art\. 3\)$/)
  assert.equal(noteValidite('decennale'), null)   // aucune durée inventée
})

const ligne = (over: Partial<ChecklistItem>): ChecklistItem => ({
  id: 'l', project_id: 'p', document_type_required: 'urssaf', source_kind: 'vault',
  status: 'manquant', document_group: 'fournir', details: 'Attestation de vigilance', ...over,
})

test('le rendu pose les classes sémantiques, sans mot négatif', () => {
  const html = ecran(
    <CandidatureSectionVault
      items={[
        ligne({ id: 'a' }),
        ligne({ id: 'b', details: 'Extrait Kbis', document_type_required: 'kbis', jointe: true, piece_nom: 'kbis.pdf', valable_jusqu_au: '2027-03-01', status: 'present' }),
        ligne({ id: 'c', details: 'Attestation du sous-traitant', document_type_required: 'dc4_template', obligation: 'si_concerne', source_in_rc: 'Le cas échéant, une attestation par sous-traitant.' }),
      ]}
      onPickFromVault={() => {}} onOpenVault={() => {}}
    />,
  )
  // FIN-B1 — seule l'exception est marquée (« Prêt » : une icône, un mot, sa couleur) ; « À joindre » et « Si concerné »,
  // répétés de ligne en ligne, sont un texte neutre
  for (const c of ['data-etat="a-joindre"', 'data-etat="pret"', 'data-etat="si-concerne"']) assert.ok(html.includes(c), c)
  assert.ok(!html.includes('data-etat="a-couvrir"'), '« À joindre » n’est plus écrit en bleu d’action')
  for (const mot of ['À joindre', 'Prêt — valable jusqu’au 01/03/2027', 'Si concerné']) assert.ok(html.includes(mot), mot)
  assert.ok(html.includes('Attestation URSSAF : valable 6 mois (Code du travail, art. D8222-5)'))
  assert.match(html.replace(/<[^>]+>/g, ''), /Lu dans le dossier\s: «\sLe cas échéant/)
  assert.ok(!/À fournir|Expiré|manquant|incomplet|absent/i.test(html.replace(/class="[^"]*"/g, '')))
})

test('les références disent toujours lesquelles l’acheteur attend, même prêtes', () => {
  const rendu = (plus: Partial<ChecklistItem>) => ecran(
    <CandidatureSectionVault items={[ligne({ id: 'r', jointe: true, status: 'present', piece_nom: 'references.pdf', ...plus })]} onPickFromVault={() => {}} onOpenVault={() => {}} />,
  ).replace(/<[^>]+>/g, '')
  const phrase = 'Au moins trois références hospitalières de moins de 3 ans.'
  const references = rendu({ document_type_required: 'attestation_travaux', details: 'Références de travaux', source_in_rc: phrase })
  assert.match(references, /Lu dans le dossier\s: «\sAu moins trois références hospitalières/)
  assert.match(references, /Prêt/)
  assert.doesNotMatch(rendu({ document_type_required: 'kbis', details: 'Extrait Kbis', source_in_rc: phrase }), /Lu dans le dossier/)
})

test('le coffre-fort : statut positif, note de durée, jamais « Expire le »', () => {
  const doc = { id: 'd', organization_id: 'o', type: 'urssaf', category: 'attestations_sociales_fiscales',
    file_url: '/x', file_name: 'urssaf.pdf', status: 'expired', issued_date: '2025-09-01', valable_jusqu_au: '2026-03-01', uploaded_at: '2026-01-01' } as Document
  const html = renderToStaticMarkup(<FileCard document={doc} />)
  assert.ok(html.includes('statut-piece--a-renouveler'))
  assert.ok(html.includes('À renouveler — fin de validité le 01/03/2026'))
  assert.ok(!/Expire|Expiré/.test(html))
})

// ── Garde : aucun mot négatif dans les textes affichés des écrans de pièces ──
const FICHIERS_PIECES = [
  'src/routes/project/StepVerification.tsx', 'src/routes/project/StepExport.tsx',
  'src/routes/project/StepAnalysis.tsx', 'src/routes/Vault.tsx',
  'src/components/project/CandidatureSectionVault.tsx', 'src/components/project/CandidatureSectionTemplates.tsx',
  'src/components/project/LigneARemplir.tsx', 'src/components/project/TableauxDePrix.tsx',
  'src/components/project/VaultPickerModal.tsx', 'src/components/common/FileCard.tsx',
  'src/components/common/ExpiryAlert.tsx', 'src/components/common/StatusBadge.tsx',
  'src/lib/statutPiece.ts', 'src/lib/vault.ts', 'src/lib/exportDossier.ts',
]
const NEGATIFS: [RegExp, string][] = [
  [/À fournir/i, '« À fournir »'],
  [/\bExpir[ée]/i, '« Expiré »'],
  [/Expire (bientôt|le)\b/i, '« Expire … »'],
  [/manquant/i, '« manquant »'],
  [/incompl[eè]t/i, '« incomplet »'],
  [/\babsente?s?\b/i, '« absent »'],
  [/Présente — à vérifier/i, '« Présente — à vérifier »'],
]

test('aucun statut négatif dans les textes affichés des écrans de pièces', () => {
  const fautes: string[] = []
  for (const f of FICHIERS_PIECES) {
    for (const t of textesAffiches(f)) {
      for (const [re, nom] of NEGATIFS) {
        if (re.test(t.texte)) fautes.push(`${t.fichier}:${t.ligne} ${nom} — « ${t.texte.trim().slice(0, 80)} »`)
      }
    }
  }
  assert.deepEqual(fautes, [])
})

test('les classes sémantiques sont définies dans un seul fichier CSS et aucun JSX n’écrit de couleur pour les statuts', () => {
  const css = lire('src/styles/pieces.css')
  for (const c of ['.statut-piece', '.statut-piece--a-joindre', '.statut-piece--pret', '.statut-piece--a-renouveler',
    '.statut-piece--a-confirmer', '.statut-piece--a-signer', '.statut-piece--a-relire', '.statut-piece--si-concerne', '.statut-piece--facultatif',
    '.statut-piece--attribution', '.statut-piece--non-concerne']) {
    assert.ok(css.includes(c), c)
  }
  assert.ok(lire('src/main.tsx').includes("'./styles/pieces.css'"))
  const statuts = lire('src/lib/statutPiece.ts')
  assert.ok(!/#[0-9a-fA-F]{3,8}\b|rgba?\(/.test(statuts), 'statutPiece.ts ne porte aucune couleur')
})
