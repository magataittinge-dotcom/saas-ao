// Bloc 9, tranche 4 — la signature lue dans le RC cite sa source (document, article, page)
// et renvoie au passage d'origine ; sans exigence du RC, la règle générale est citée à la place.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import { demandeCommune, demandeDeSignature, passageLu } from '@/lib/passageLu'
import SignatureLigne, { DemandeDejaDite, SignatureCommune, libelleSourceRc, phraseSourceSignature, regleSignature } from '@/components/project/SignatureLigne'
import LigneARemplir from '@/components/project/LigneARemplir'
import { LigneDuCoffre } from '@/components/project/CandidatureSectionVault'
import { ecran } from './outils/ecran'
import { lire } from './outils/sources'
import type { ChecklistItem } from '@/types'

const ligne = (over: Partial<ChecklistItem>): ChecklistItem => ({
  id: 'l', project_id: 'p', document_type_required: 'dc1_template', source_kind: 'dce_template',
  status: 'manquant', document_group: 'completer', details: 'DC1', ...over,
})
const rendre = (item: ChecklistItem) => renderToStaticMarkup(
  <SignatureLigne item={item} onToggleSignature={async () => {}} onOpenSource={() => {}} />)

test('la source dit le document, l’article et la page', () => {
  assert.equal(
    libelleSourceRc({ source_document: 'RC.pdf', source_article: 'Article 5.2 — Présentation des candidatures', source_page: 7 }),
    'RC.pdf — Article 5.2 — Présentation des candidatures, page 7')
  assert.equal(libelleSourceRc({ source_document: 'RC.pdf', source_article: null, source_page: 7 }), 'RC.pdf, page 7')
  assert.equal(libelleSourceRc({ source_document: null, source_article: null, source_page: null }), null)
})

test('signature demandée par le RC : case, source citée, lien « Voir dans le dossier » renvoyant à l’exigence', () => {
  const html = rendre(ligne({
    signature_required: true, source_document: 'RC.pdf', source_page: 7,
    source_article: 'Article 5.2 — Présentation des candidatures', source_exigence_id: 'ex-1',
  }))
  assert.ok(html.includes('Je confirme avoir signé ce document'))
  assert.ok(html.includes('Source : RC.pdf — Article 5.2 — Présentation des candidatures, page 7'))
  assert.ok(html.includes('data-piece-source=""') && html.includes('Voir dans le dossier'))
  // la case du système (Radix : un bouton role=checkbox) ; plus de case native écrite dans le composant
  assert.ok(html.includes('role="checkbox"'), 'la case du système')
  assert.ok(!/<input\b/.test(lire('src/components/project/SignatureLigne.tsx')), 'plus de case native')
})

test('la source se dit une fois : dans la phrase de la signature, sinon sur la ligne', () => {
  const source = { source_document: 'RC.pdf', source_page: 7 }
  const fois = (html: string) => html.split('RC.pdf').length - 1
  for (const signature_demandee of [true, false]) {
    const formulaire = ligne({ ...source, signature_required: signature_demandee })
    assert.equal(fois(ecran(<LigneARemplir item={formulaire} />)), 1, `formulaire, ${signature_demandee}`)
    const pouvoir = ligne({ ...source, document_type_required: 'pouvoir', source_kind: 'vault', document_group: 'fournir', details: 'Pouvoir', signature_demandee })
    assert.equal(fois(ecran(<LigneDuCoffre item={pouvoir} onPick={() => {}} />)), 1, `coffre, ${signature_demandee}`)
  }
})

test('une phrase qui veut signées plusieurs pièces se dit une fois, au-dessus d’elles', () => {
  const passage = (piece: string) => `${piece} (« les pièces énumérées aux articles 5.1 et 5.2, datées et signées », signature : oui)`
  const pieces = ['DC1', 'DC2'].map((details) => ligne({
    id: details, details, signature_required: true, source_document: 'RC.pdf', source_page: 8, source_in_rc: passage(details) }))
  const commune = demandeCommune(pieces)
  assert.equal(commune, 'les pièces énumérées aux articles 5.1 et 5.2, datées et signées')
  const html = renderToStaticMarkup(
    <DemandeDejaDite.Provider value={commune}>
      <SignatureCommune items={pieces} />
      {pieces.map((p) => <SignatureLigne key={p.id} item={p} onToggleSignature={async () => {}} />)}
    </DemandeDejaDite.Provider>)
  assert.equal(html.split('datées et signées').length - 1, 1)
  assert.match(html, /Le règlement de la consultation demande une signature\s: «\sles pièces énumérées/)
  assert.equal((html.match(/Signature demandée\. Source\s: RC\.pdf, page 8/g) ?? []).length, 2)
  // une pièce seule garde la phrase sur sa ligne
  assert.equal(demandeCommune(pieces.slice(0, 1)), null)
  assert.ok(phraseSourceSignature(pieces[0])!.includes('datées et signées') && renderToStaticMarkup(<SignatureCommune items={pieces} />) === '')
})

test('sans exigence d’origine retrouvable, la source est citée mais sans lien', () => {
  const html = rendre(ligne({ signature_required: true, source_document: 'RC.pdf', source_page: 7 }))
  assert.ok(html.includes('Source : RC.pdf, page 7'))
  assert.ok(!html.includes('data-piece-source') && !html.includes('Voir dans le dossier'))
})

test('signature non demandée : la règle générale est citée', () => {
  for (const type of ['dc1_template', 'dc2_template', 'dume']) {
    const html = rendre(ligne({ document_type_required: type, signature_required: false }))
    assert.ok(html.includes('Signature non demandée pour ce formulaire'), type)
    assert.ok(html.includes('service-public F32144, F32106'), type)
    assert.ok(!html.includes('Je confirme'), type)
  }
})

test('acte d’engagement : à signer à l’attribution, avec sa règle', () => {
  const html = rendre(ligne({ document_type_required: 'acte_engagement_template', signature_required: false }))
  assert.ok(html.includes('Acte d’engagement : à signer à l’attribution') || html.includes('à signer à l'))
  assert.ok(html.includes('R17445'))
  assert.equal(regleSignature(ligne({ document_type_required: 'urssaf' })), null)
})

test('déclaration sur l’honneur : la case, sans source inventée', () => {
  const html = rendre(ligne({ document_type_required: 'declaration_honneur', signature_required: true }))
  assert.ok(html.includes('Je confirme avoir signé') && !html.includes('Source :'))
})

test('aucune couleur écrite dans SignatureLigne, cible tactile de 44 px', () => {
  assert.ok(!/#[0-9a-fA-F]{3,8}\b|rgba?\(|style=/.test(lire('src/components/project/SignatureLigne.tsx')))
  // la case et le lien sont ceux du système (44 px de cible : ui/case.tsx « min-h-11 », ui/bouton.tsx variante lien au toucher)
  const ligne_ = lire('src/components/project/SignatureLigne.tsx')
  assert.ok(ligne_.includes('<CaseACocher') && ligne_.includes('<Bouton variante="lien"'))
  assert.ok(lire('src/components/ui/case.tsx').includes('min-h-11'))
})

test('StepVerification ouvre le panneau « Voir dans le DCE » sur l’exigence d’origine', () => {
  const code = lire('src/routes/project/StepVerification.tsx')
  assert.ok(code.includes("type: 'exigence', id: item.source_exigence_id"))
  assert.ok(code.includes('<PanneauSource'))
})

test('l’écran Export cite la même phrase de source et le même « Déposé le … par … » que l’écran des pièces', () => {
  const item = ligne({
    signature_required: true, source_document: 'RC.pdf', source_page: 7,
    source_article: 'Article 5.2 — Présentation des candidatures',
  })
  assert.equal(phraseSourceSignature(item),
    'Le règlement de la consultation demande une signature. Source : RC.pdf — Article 5.2 — Présentation des candidatures, page 7')
  assert.equal(phraseSourceSignature({ ...item, signature_required: false }), null)
  assert.equal(phraseSourceSignature({ ...item, document_type_required: 'declaration_honneur' }), null)
  const code = lire('src/routes/project/StepExport.tsx')
  assert.ok(code.includes('noteDepot(item)') && code.includes('phraseSourceSignature(item, signature)'))
})

// Le règlement veut signées toutes les pièces d'une liste : la ligne de la pièce n'en dit rien, ce sont ses mots à lui qui se citent.
test('la phrase qui veut toute la liste signée est citée, et le passage de la pièce reste le sien', () => {
  const passage = 'Imprimé DC1 (« les pièces énumérées aux articles 5.1 et 5.2, datées et signées », signature : oui)'
  const item = ligne({ signature_required: true, source_document: 'RC.pdf', source_page: 8, source_in_rc: passage })
  assert.equal(phraseSourceSignature(item),
    'Le règlement de la consultation demande une signature\u00a0: «\u00a0les pièces énumérées aux articles 5.1 et 5.2, datées et signées\u00a0». Source\u00a0: RC.pdf, page 8')
  assert.equal(passageLu(passage), 'Imprimé DC1')
  assert.equal(passageLu('Le DPGF (signature : oui)'), 'Le DPGF (colonne «\u00a0Signature\u00a0»\u00a0: oui)')          // le mot d'un tableau, pas de sa phrase
  assert.equal(passageLu('Le mémoire (signature : non)'), 'Le mémoire')
  assert.equal(demandeDeSignature(undefined), null)
})

// R19 — la phrase cite le document réellement lu : « le règlement de la consultation » seulement si la source est le RC.
test('phraseSourceSignature : le document cité n’est pas toujours le RC', () => {
  const item = ligne({ document_type_required: 'dume', signature_required: true, source_document: '2829 – Acte d’engagement.pdf', source_page: 18, source_article: 'Article 3 — Mode de règlement' })
  assert.equal(phraseSourceSignature(item),
    'Le dossier de consultation demande une signature. Source : 2829 – Acte d’engagement.pdf — Article 3 — Mode de règlement, page 18')
  const rc = ligne({ document_type_required: 'dume', signature_required: true, source_document: 'Règlement de consultation.pdf', source_page: 4 })
  assert.match(phraseSourceSignature(rc) ?? '', /^Le règlement de la consultation demande une signature\./)
})

test('tableau de prix, mémoire ou pouvoir à rendre signé : la phrase et son lien, sans case à cocher', () => {
  const demande = { signature_required: false, signature_demandee: true, source_document: 'RC.pdf', source_page: 8, source_exigence_id: 'ex-2' }
  for (const type of ['dpgf_template', 'memoire_technique', 'pouvoir']) {
    const html = rendre(ligne({ document_type_required: type, ...demande }))
    assert.match(html, /Le règlement de la consultation demande une signature\. Source\s: RC\.pdf, page 8/)
    assert.ok(html.includes('Voir dans le dossier') && !html.includes('role="checkbox"'), type)
    assert.equal(rendre(ligne({ document_type_required: type, ...demande, signature_demandee: false })), '', type)
  }
  // une case sans geste possible ne se montre pas : l'écran Déposer cite la source ailleurs
  assert.equal(renderToStaticMarkup(<SignatureLigne item={ligne({ ...demande, signature_required: true })} />), '')
})
