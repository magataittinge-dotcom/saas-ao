// La marque « rédigé avec une IA » (règlement UE 2024/1689, article 50) : lue dans un Word et dans un PDF, sur l'appareil. Ce que le
// serveur écrit vraiment passe dans la même expression : backend/tests/test_marque_ia.py.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { deflateRawSync, deflateSync } from 'node:zlib'
import { lireMarque } from '@/lib/marqueIA'
import VerifierDocument from '@/routes/VerifierDocument'
import { NoteMarqueIA } from '@/routes/project/StepExport'
import { lire, sansCommentaires } from './outils/sources'

const rendre = (noeud: ReactNode) => renderToStaticMarkup(<MemoryRouter>{noeud}</MemoryRouter>)

const IPTC = 'http://cv.iptc.org/newscodes/digitalsourcetype/'
const proprietes = (nom: string, valeur: string) =>
  `<Properties><property fmtid="{D5CDD505-2E9C-101B-9397-08002B2CF9AE}" pid="2" name="${nom}"><vt:lpwstr>${valeur}</vt:lpwstr></property></Properties>`

/** Une archive ZIP : ses fichiers, puis son sommaire, comme l'écrit Word. */
function archive(fichiers: Record<string, string>, comprimer = true): Blob {
  const corps: Buffer[] = [], sommaire: Buffer[] = []
  let place = 0
  for (const [nom, texte] of Object.entries(fichiers)) {
    const n = Buffer.from(nom), clair = Buffer.from(texte), donnees = comprimer ? deflateRawSync(clair) : clair
    const commun = Buffer.alloc(26)
    commun.writeUInt16LE(20, 0); commun.writeUInt16LE(comprimer ? 8 : 0, 4)
    commun.writeUInt32LE(donnees.length, 14); commun.writeUInt32LE(clair.length, 18); commun.writeUInt16LE(n.length, 22)
    const ligne = Buffer.alloc(14); ligne.writeUInt32LE(place, 10)
    corps.push(Buffer.from('PK\x03\x04'), commun, n, donnees)
    sommaire.push(Buffer.from('PK\x01\x02'), Buffer.from([20, 0]), commun, ligne, n)
    place += 30 + n.length + donnees.length
  }
  const lignes = Buffer.concat(sommaire), fin = Buffer.alloc(18)
  fin.writeUInt16LE(Object.keys(fichiers).length, 6); fin.writeUInt32LE(lignes.length, 8); fin.writeUInt32LE(place, 12)
  return new Blob([Buffer.concat([...corps, lignes, Buffer.from('PK\x05\x06'), fin])])
}
const word = (custom?: string, comprimer = true) =>
  archive({ 'word/document.xml': '<w:document>DigitalSourceType</w:document>', ...(custom ? { 'docProps/custom.xml': custom } : {}) }, comprimer)

function pdf(xmp: string | null, { comprimer = false, avant = '', fin = '\n', protege = false } = {}): Blob {
  const flux = xmp === null ? Buffer.alloc(0) : comprimer ? deflateSync(Buffer.from(xmp)) : Buffer.from(xmp)
  const dico = `<< /Type /Metadata ${comprimer ? '/Filter /FlateDecode ' : ''}/Subtype /XML /Length ${flux.length} >>`
  return new Blob([`${avant}%PDF-1.7\n%\xe2\xe3\n1 0 obj\n<< /Type /Catalog /Metadata 2 0 R >>\nendobj\n`,
    ...(xmp === null ? [] : [`2 0 obj\n${dico}\nstream\r\n`, flux, `${fin}endstream\nendobj\n`]),
    `trailer\n<< /Root 1 0 R${protege ? ' /Encrypt 3 0 R' : ''} >>\n%%EOF`])
}
const xmp = (valeur: string) => `<x:xmpmeta><rdf:Description><Iptc4xmpExt:DigitalSourceType>${valeur}</Iptc4xmpExt:DigitalSourceType></rdf:Description></x:xmpmeta>`

test('Word : la marque se lit dans les propriétés du fichier, jamais dans son texte', async () => {
  assert.equal(await lireMarque(word(proprietes('DigitalSourceType', `${IPTC}compositeSynthetic`))), 'marque')
  assert.equal(await lireMarque(word(proprietes('DigitalSourceType', `${IPTC}compositeSynthetic`), false)), 'marque', 'archive sans compression')
  assert.equal(await lireMarque(word()), 'aucune')
  assert.equal(await lireMarque(word(proprietes('Service', 'Travaux'))), 'aucune')
})

test('PDF : la marque se lit en clair ou comprimée, quel que soit l’outil qui l’a écrite', async () => {
  assert.equal(await lireMarque(pdf(xmp(`${IPTC}compositeSynthetic`))), 'marque')
  for (const fin of ['\n', '\r\n', '']) assert.equal(await lireMarque(pdf(xmp(`${IPTC}compositeSynthetic`), { comprimer: true, fin })), 'marque', JSON.stringify(fin))
  assert.equal(await lireMarque(pdf(`<rdf:Description Iptc4xmpExt:DigitalSourceType="${IPTC}trainedAlgorithmicMedia"/>`)), 'marque', 'en attribut')
  assert.equal(await lireMarque(pdf(xmp(`${IPTC}compositeWithTrainedAlgorithmicMedia`), { avant: '\n\n' })), 'marque', 'des octets avant l’en-tête')
  assert.equal(await lireMarque(pdf(null)), 'aucune')
})

test('un terme de l’IPTC qui ne parle pas d’IA n’est pas la marque', async () => {
  for (const terme of ['digitalCreation', 'humanEdits', 'compositeCapture', 'compositeSyntheticAutre']) {
    assert.equal(await lireMarque(pdf(xmp(IPTC + terme))), 'aucune', terme)
  }
})

test('un fichier que l’on ne sait pas lire n’est jamais dit « sans marque »', async () => {
  assert.equal(await lireMarque(new Blob(['Bonjour'])), 'illisible')
  assert.equal(await lireMarque(new Blob([])), 'illisible')
  assert.equal(await lireMarque(new Blob(['PK\x03\x04 tronqué'])), 'illisible')
  assert.equal(await lireMarque(pdf(xmp('x'), { protege: true })), 'illisible', 'protégé par un mot de passe')
  assert.equal(await lireMarque(word('x'.repeat(5_000_000))), 'illisible', 'des propriétés qui se déplient sans fin')
})

test('la page qui la lit : ouverte à tous, sans compte, et le fichier reste sur l’appareil', () => {
  const app = sansCommentaires(lire('src/App.tsx'))
  const route = app.indexOf('<Route path="/verifier-un-document" element={<VerifierDocument />} />')
  assert.ok(route > 0 && route < app.indexOf('<PrivateRoute>', app.indexOf('<Routes>')), 'rangée avec les pages publiques')
  for (const f of ['src/routes/VerifierDocument.tsx', 'src/lib/marqueIA.ts']) {
    assert.doesNotMatch(sansCommentaires(lire(f)), /\bfetch\b|services\/api|sendBeacon|XMLHttpRequest|WebSocket|Storage\b/, f)
  }
  const html = rendre(<VerifierDocument />)
  assert.match(html, /<input[^>]*type="file"/)
  assert.ok(html.includes('Il n’est envoyé nulle part.') && html.includes('article 50'))
})

test('le client le sait avant de télécharger son mémoire, et ses conditions d’utilisation le disent', () => {
  assert.ok(sansCommentaires(lire('src/routes/project/StepExport.tsx')).includes('{mem && <NoteMarqueIA />}'), 'avec un mémoire seulement')
  const html = rendre(<NoteMarqueIA />)
  assert.ok(html.includes('la marque des textes rédigés par une IA') && html.includes('ne nomme pas Synorix'), html)
  assert.ok(html.includes('href="/verifier-un-document"') && html.includes('target="_blank"'), 'l’étape reste ouverte')
  const cgu = lire('public/legal/cgu.md').replace(/\s+/g, ' ')
  assert.ok(cgu.includes("L'Utilisateur s'interdit de retirer ou de falsifier ces marques") && cgu.includes('(/verifier-un-document)'))
})
