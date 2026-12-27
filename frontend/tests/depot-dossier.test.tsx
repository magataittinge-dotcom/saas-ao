// Étape « Dépôt du dossier » dans le gabarit : cartes du résumé, lecture visible dans la page (plus de fenêtre qui bloque), pièces
// reconnues au fur et à mesure, phrase « vous pouvez quitter cette page ». Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ClerkProvider } from '@clerk/clerk-react'
import { renderToStaticMarkup } from 'react-dom/server'
import { BandeResume } from '@/components/etape'
import { avisSansReglement, cartesDepot, estAClasser, questionsEnAttente, reconnueComme, sansReglement, ETATS_LECTURE_SERVEUR } from '@/lib/depotDossier'
import StepLotSelection from '@/routes/project/StepLotSelection'
import StepUpload from '@/routes/project/StepUpload'
import type { ProjectDocument } from '@/types'
import { ecran } from './outils/ecran'
import { projet } from './outils/projetsFactices'
import { lire, sansCommentaires } from './outils/sources'

const DOCS = [
  { type: 'rc' as const, file_size: 2_000_000 }, { type: 'ccap' as const, file_size: 1_000_000 }, { type: 'cctp' as const, file_size: 3_000_000 },
  { type: 'autre' as const, file_size: 500_000 },
]

test('sans fichier : aucune carte ; avec fichiers : déposés, pièces clés avec jauge, à classer, lots détectés', () => {
  assert.deepEqual(cartesDepot([]), [])
  const cartes = cartesDepot(DOCS, { lots_detectes: [{ id: 'lot1', nom: 'Lot 1' }, { id: 'lot2', nom: 'Lot 2' }] })
  assert.deepEqual(cartes.map((c) => [c.libelle, c.valeur]), [['Fichiers déposés', '4'], ['Pièces clés reconnues', '3 sur 5'], ['À classer', '1'], ['Lots détectés', '2']])
  assert.deepEqual(cartes[1].jauge, { rempli: 3, total: 5 })
  assert.equal(cartes[2].etat, 'a-verifier')
  assert.equal(cartes[3].detail, 'À choisir à l’étape suivante.')
  assert.doesNotMatch(renderToStaticMarkup(<BandeResume cartes={cartes} />), /manquant|incomplet|absent|!/i)
  assert.equal(cartesDepot(DOCS.slice(0, 3))[2].valeur, '0')
})

test('l’écran : dans le gabarit, la lecture est une section de la page, les pièces apparaissent pendant la lecture, on peut partir', () => {
  const code = sansCommentaires(lire('src/routes/project/StepUpload.tsx'))
  assert.match(code, /<GabaritEtape\s+titre="Dépôt du dossier"/)
  assert.ok(!code.includes('createPortal') && !code.includes('fixed inset-0'), 'plus de fenêtre qui recouvre la page')
  assert.match(code, /<SectionEtape titre="Analyse du dossier">/)
  assert.match(code, /refetchInterval: \(q\) => \(phase === 'processing' \|\| lectureServeur \|\| q\.state\.data\?\.some\(\(d\) => d\.en_lecture\) \? 3000 : false\)/)
  assert.match(code, /Vous pouvez fermer cette page : l’analyse continue/)
  assert.match(code, /Gardez cette page ouverte pendant l’envoi/)
  assert.equal((code.match(/actionPrincipale=/g) ?? []).length, 1)
  assert.match(code, /<ActionsBarreTel>[\s\S]*<BoutonSuite\s+etape="Lots"/)      // plusieurs lots : l'écran Lots reste l'étape suivante
  assert.ok(ETATS_LECTURE_SERVEUR.includes('extracting_text') && ETATS_LECTURE_SERVEUR.includes('detecting_lots'))
})

// ── Mission finale (10/11) : l'écran refait avec les composants du système ──

test('une erreur de chargement n’est jamais un dépôt vide : la requête passe par EtatRequete, l’erreur dit son erreur, la barre ne dit pas « Aucun fichier »', () => {
  const code = sansCommentaires(lire('src/routes/project/StepUpload.tsx'))
  assert.match(code, /<EtatRequete\s+requete=\{requeteDocuments\}/)
  assert.match(code, /<EtatErreur\s+titre="Le dossier n’a pas pu se charger"[\s\S]*?onReessayer=/)
  // la grande zone « Déposez le DCE complet » et le résumé ne sortent que du rendu « contenu » de la requête
  const avantContenu = code.slice(0, code.indexOf('<EtatRequete'))
  assert.ok(!avantContenu.includes('<ZoneDepot'), 'la zone de dépôt est dans le contenu de la requête')
  // FIN-B1 — l’échec se dit une fois, dans la page : sans dossier lu, il n’y a pas de barre du bas du tout
  assert.match(code, /barre=\{!hasDocuments \? undefined : \(/)
  assert.doesNotMatch(code, /'Aucun fichier'|ne sont pas touchés|libelle="Retour"/)
})

test('la liste des pièces : tableau du système (pages de 50), groupée par type, type en liste déroulante, suppression dans le menu de ligne', () => {
  const code = sansCommentaires(lire('src/routes/project/StepUpload.tsx'))
  assert.match(code, /<Tableau\s+libelle="Pièces du dossier"/)
  assert.match(code, /rang\(a\) - rang\(b\) \|\| a\.file_name\.localeCompare/)
  assert.match(code, /<MenuElement danger onSelect=\{\(\) => setASupprimer\(\{ doc \}\)\}>/)
  assert.match(code, /<DialogueConfirmation[\s\S]*?danger[\s\S]*?libelleConfirmer="Supprimer"/)
  assert.doesNotMatch(code, /<select|<button\b|<input\b|DeleteConfirmModal|style=\{\{|err\.message|AiTipsBlock/)
  assert.doesNotMatch(code, /Astuce/)
})

test('« Tout supprimer » part en une demande, avec les pièces affichées ; une seule pièce se supprime par son adresse', () => {
  const code = sansCommentaires(lire('src/routes/project/StepUpload.tsx'))
  assert.match(code, /if \('tous' in aSupprimer\) await api\.post\(`\$\{chemin\}\/supprimer`, \{ pieces: documents\.map\(\(d\) => d\.id\) \}\)/)
  assert.match(code, /else await api\.delete\(`\$\{chemin\}\/\$\{aSupprimer\.doc\.id\}`\)/)
  assert.equal((code.match(/api\.delete\(/g) ?? []).length, 1)
})

// ── Le type d'une pièce que son nom ne dit pas (« Document1.pdf ») se lit dans son texte, une fois ouverte ──

const CLE = `pk_test_${btoa('exemple.clerk.accounts.dev$')}`
const piece = (file_name: string, type: ProjectDocument['type'], en_lecture = false): ProjectDocument => ({
  id: file_name, project_id: 'ao1', type, en_lecture, file_name, file_url: '', uploaded_at: '2026-12-01T09:00:00',
})
const depot = (...documents: ProjectDocument[]) => ecran(<ClerkProvider publishableKey={CLE}><StepUpload project={projet('ao1')} /></ClerkProvider>, [[['project-documents', 'ao1'], documents]])

test('« Remplacer l’ancienne pièce ? », quittée sans réponse, attend le retour sur l’écran', () => {
  const pieces = [piece('RC.pdf', 'rc'), piece('RC modifié.pdf', 'rc')]
  const question = /Remplacer l’ancienne pièce\s\?/
  assert.doesNotMatch(depot(...pieces), question)
  questionsEnAttente.set('ao1', [{ ancienne: 'RC.pdf', nouvelle: 'RC modifié.pdf' }])
  try {
    assert.match(depot(...pieces), question)
    assert.doesNotMatch(depot(pieces[1]), question)     // l'ancienne a été supprimée entre-temps
  } finally {
    questionsEnAttente.delete('ao1')
  }
})

test('une pièce que Synorix ouvre encore n’est pas à classer, sauf si le client veut dire lui-même ce qu’elle est', () => {
  assert.deepEqual([piece('a', 'autre', true), piece('b', 'autre'), piece('c', 'cctp', true)].map((d) => [estAClasser(d), reconnueComme(d)]),
    [[false, 'Synorix ouvre ce fichier…'], [true, 'Autre'], [false, 'Clauses techniques (CCTP)']])
  const html = depot(piece('Document1.pdf', 'autre', true), piece('CCTP.pdf', 'cctp', true))
  assert.match(html, /Synorix ouvre ce fichier…/)
  assert.match(html, /Clauses techniques \(CCTP\)/)
  assert.doesNotMatch(html, /à classer|Type de Document1\.pdf/)
})

test('un avis de publicité sans règlement : l’écran propose de le prendre pour tel, une fois toutes les pièces ouvertes', () => {
  const avis = piece('AAPC.pdf', 'avis'), cctp = piece('CCTP.pdf', 'cctp')
  assert.equal(avisSansReglement([cctp, avis]), avis)
  assert.equal(avisSansReglement([cctp]), null)
  assert.equal(avisSansReglement([avis, piece('Document1.pdf', 'autre', true)]), null, 'le règlement est peut-être celle qui s’ouvre')
  for (const type of ['rc', 'pieces_reunies'] as const) assert.equal(avisSansReglement([avis, piece('Dossier.pdf', type)]), null)
  const html = depot(cctp, avis)
  assert.match(html, /Ce dossier n’a pas de règlement/)
  assert.match(html, /«\sAAPC\.pdf\s» peut en tenir lieu/)
  assert.match(html, /<button[^>]*>(?:<[^>]+>)*Prendre l’avis comme règlement/)
  assert.doesNotMatch(html, /à classer/)
  assert.doesNotMatch(depot(cctp, avis, piece('RC.pdf', 'rc')), /n’a pas de règlement/)
  assert.match(sansCommentaires(lire('src/routes/project/StepUpload.tsx')), /changerType\(avis, 'rc'\)/)
})

test('sans règlement ni avis : l’écran le demande avant l’analyse, au dépôt puis aux lots, une fois toutes les pièces ouvertes', () => {
  const cctp = piece('CCTP.pdf', 'cctp'), demande = /Ajoutez le règlement de la consultation/
  assert.match(depot(cctp), demande)
  assert.match(depot(cctp), /il se télécharge souvent à part du dossier/)
  assert.doesNotMatch(depot(cctp, piece('AAPC.pdf', 'avis')), demande, 'l’avis peut en tenir lieu : une seule question')
  for (const autre of [piece('RC.pdf', 'rc'), piece('DCE.pdf', 'pieces_reunies'), piece('Document1.pdf', 'autre', true)]) assert.doesNotMatch(depot(cctp, autre), demande)
  assert.equal(sansReglement([]), false, 'l’écran des lots attend encore la liste des pièces')
  const lots = (...documents: ProjectDocument[]) => ecran(<ClerkProvider publishableKey={CLE}><StepLotSelection project={projet('ao1')} /></ClerkProvider>, [
    [['project-documents', 'ao1'], documents], [['projects', 'ao1', 'lots'], { etat: 'trouves', lots: [{ id: 'lot1', nom: 'Lot 1 — Voirie' }, { id: 'lot2', nom: 'Lot 2 — Peinture' }], ecartes: null }]])
  assert.match(lots(cctp), /Ajoutez le règlement de la consultation[\s\S]*<a[^>]*href="\/projects\/ao1\/upload"[^>]*>(?:<[^>]+>)*Ajouter le règlement/)
  assert.doesNotMatch(lots(cctp, piece('RC.pdf', 'rc')), demande)
})

test('l’écran des lots dit avant le choix que les pièces ne s’accordent pas sur les lots', () => {
  const lots = (ecartes: unknown) => ecran(<ClerkProvider publishableKey={CLE}><StepLotSelection project={projet('ao1')} /></ClerkProvider>, [
    [['project-documents', 'ao1'], [piece('RC.pdf', 'rc')]], [['projects', 'ao1', 'lots'], { etat: 'trouves', lots: [{ id: 'lot1', nom: 'Lot 1 — Voirie' }, { id: 'lot2', nom: 'Lot 2 — Peinture' }], ecartes }]])
  assert.match(lots({ hors_liste: 0, sans_intitule: 0, non_alloti: { selon: 'le règlement', lots_selon: 'le CCAP' } }), /Les pièces ne s’accordent pas sur les lots[\s\S]*Le règlement écrit que ce marché n’est pas alloti/)
  assert.doesNotMatch(lots({ hors_liste: 0, sans_intitule: 0 }), /ne s’accordent pas/)
})

test('les pièces que le règlement annonce et que Synorix ne reconnaît pas se disent dès le dépôt, une fois tout ouvert', () => {
  const ouvrir = (pieces: string[], ...documents: ProjectDocument[]) => ecran(<ClerkProvider publishableKey={CLE}><StepUpload project={projet('ao1')} /></ClerkProvider>,
    [[['project-documents', 'ao1'], documents], [['pieces-annoncees', 'ao1'], { document: 'RC.pdf', page: 6, pieces, question: null }]])
  const rc = piece('RC.pdf', 'rc'), deux = ['le plan général de coordination (PGC)', 'le diagnostic plomb']
  const html = ouvrir(deux, rc)
  assert.match(html, /2 pièces annoncées par le règlement à retrouver/)
  assert.match(html, /le plan général de coordination \(PGC\) et le diagnostic plomb \(liste du règlement, page\s6\)\. Cherchez ces pièces sur/)
  assert.match(ouvrir(deux.slice(1), rc), /1 pièce annoncée par le règlement à retrouver[\s\S]*Cherchez cette pièce sur/)
  for (const muet of [ouvrir([], rc), ouvrir(deux, rc, piece('Document1.pdf', 'autre', true))]) assert.doesNotMatch(muet, /à retrouver/)
})

test('ouverte et toujours inconnue, elle est à classer : l’écran dit ce qu’il en coûte de la laisser', () => {
  const html = depot(piece('Document1.pdf', 'autre'), piece('Document2.pdf', 'autre', true))
  assert.match(html, /1 fichier à classer/)
  assert.match(html, /L’analyse ne lit pas ce qui reste sous «\u00a0Autre\u00a0»\./)
  assert.match(html, /aria-label="Type de Document1\.pdf"/)
  assert.doesNotMatch(html, /Type de Document2\.pdf/)
})

test('la dernière pièce ouverte, ce qui dépend du dossier se relit : son texte a pu changer son type', () => {
  const code = sansCommentaires(lire('src/routes/project/StepUpload.tsx'))
  assert.match(code, /if \(attendait\.current && !aOuvrir\) dossierModifie\(\)\s+attendait\.current = aOuvrir\s+\}, \[aOuvrir, dossierModifie\]\)/)
})
