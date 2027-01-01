// Un dossier décompressé, glissé tel quel : ses pièces partaient une à une, sans leur sous-dossier. « Lot 1/CCTP.pdf » et
// « Lot 2/CCTP.pdf » arrivaient sous le même nom, sans leur lot, et le navigateur taisait ce qu'il avait écarté.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { crc32 } from 'node:zlib'
import { fromEvent } from 'file-selector'
import { renderToStaticMarkup } from 'react-dom/server'
import FichiersNonEnvoyes from '@/components/depot/FichiersNonEnvoyes'
import { dossierGlisse, preparerEnvois } from '@/lib/dossierGlisse'
import { FORMATS_ACCEPTES, FORMATS_DEPOT, fichiersEcartes, nonOuverts, restesDehors, reunirNonEnvoyes, TOUT_EST_PARTI } from '@/lib/formatsDepot'
import { setPendingUpload, takePendingUpload } from '@/lib/pendingUpload'
import { lire, sansCommentaires } from './outils/sources'

type Contenu = string | Blob | { [nom: string]: Contenu }

/** Ce que le navigateur donne d'un élément lâché : un fichier, ou un dossier à parcourir. */
function entree(nom: string, contenu: Contenu, dans = ''): object {
  const fullPath = `${dans}/${nom}`
  if (typeof contenu === 'string' || contenu instanceof Blob) {
    return { isFile: true, isDirectory: false, fullPath, file: (ok: (f: File) => void) => ok(contenu instanceof File ? contenu : new File([contenu], nom)) }
  }
  let restent = Object.entries(contenu).map(([n, c]) => entree(n, c, fullPath))
  return { isFile: false, isDirectory: true, fullPath, createReader: () => ({ readEntries: (ok: (e: object[]) => void) => { const lot = restent; restent = []; ok(lot) } }) }
}

/** Les fichiers que react-dropzone donne à l'écran quand ces dossiers et ces fichiers y sont lâchés. */
async function lacher(contenu: { [nom: string]: Contenu }): Promise<File[]> {
  const items = Object.entries(contenu).map(([nom, c]) => ({
    kind: 'file', webkitGetAsEntry: () => entree(nom, c), getAsFile: () => new File([c as string], nom),
  }))
  return await fromEvent({ type: 'drop', dataTransfer: { items, files: [] } } as unknown as Event) as File[]
}

/** Les fichiers d'une archive, lus par son sommaire ; ce qu'un lecteur strict vérifie l'est ici. */
async function ouvrir(archive: File): Promise<Record<string, string>> {
  const octets = Buffer.from(await archive.arrayBuffer())
  const fin = octets.length - 22
  assert.equal(octets.readUInt32LE(fin), 0x06054b50)
  const nombre = octets.readUInt16LE(fin + 10)
  assert.equal(octets.readUInt32LE(fin + 12) + octets.readUInt32LE(fin + 16), fin, 'le sommaire touche la fin')
  const lus: Record<string, string> = {}
  let p = octets.readUInt32LE(fin + 16)
  for (let i = 0; i < nombre; i++) {
    assert.equal(octets.readUInt32LE(p), 0x02014b50)
    const [somme, serre, poids] = [16, 20, 24].map((d) => octets.readUInt32LE(p + d))
    const long = octets.readUInt16LE(p + 28), place = octets.readUInt32LE(p + 42)
    assert.equal(octets.readUInt16LE(p + 8), 0x0800, 'noms en UTF-8')
    assert.equal(octets.readUInt16LE(p + 10), 0, 'sans compression')
    assert.equal(serre, poids)
    // l'en-tête posé devant le fichier dit la même chose que le sommaire
    assert.equal(octets.readUInt32LE(place), 0x04034b50)
    assert.deepEqual(octets.subarray(place + 4, place + 30), octets.subarray(p + 6, p + 32))
    assert.deepEqual(octets.subarray(place + 30, place + 30 + long), octets.subarray(p + 46, p + 46 + long))
    const corps = octets.subarray(place + 30 + long, place + 30 + long + poids)
    assert.equal(crc32(corps), somme)
    lus[octets.toString('utf8', p + 46, p + 46 + long)] = corps.toString()
    p += 46 + long
  }
  assert.equal(p, fin)
  return lus
}

const DOSSIER = {
  'École des Grèbes': {
    'Règlement.pdf': 'le règlement',
    'Lot 1': { 'CCTP.pdf': 'gros œuvre', 'Plans': { 'Façade.pdf': '' } },
    'Lot 2': { 'CCTP.pdf': 'charpente' },
  },
}
const rien = () => {}

test('un dossier part en un seul envoi, rangé comme lui et sous son nom', async () => {
  const deposes = await lacher(DOSSIER)
  assert.equal(dossierGlisse(deposes), 'École des Grèbes')
  const { envois, illisibles } = await preparerEnvois(deposes, rien)
  assert.deepEqual(envois.map((e) => [e.nom, e.fichier.name, e.nombre]), [['École des Grèbes', 'École des Grèbes.zip', 4]])
  assert.deepEqual(illisibles, [])
  assert.deepEqual(await ouvrir(envois[0].fichier), {
    'Règlement.pdf': 'le règlement', 'Lot 1/CCTP.pdf': 'gros œuvre', 'Lot 1/Plans/Façade.pdf': '', 'Lot 2/CCTP.pdf': 'charpente',
  })
})

test('des fichiers seuls partent comme avant, un par un', async () => {
  const deposes = await lacher({ 'RC.pdf': 'r', 'DCE.zip': 'z' })
  assert.equal(dossierGlisse(deposes), null)
  const { envois } = await preparerEnvois(deposes, rien)
  assert.deepEqual(envois.map((e) => [e.nom, e.nombre]), [['RC.pdf', 1], ['DCE.zip', 1]])
  assert.ok(envois.every((e, i) => e.fichier === deposes[i]))
  // choisis par le bouton : sans chemin
  assert.equal((await preparerEnvois([new File(['r'], 'RC.pdf')], rien)).envois[0].nom, 'RC.pdf')
})

test('plusieurs dossiers, ou un dossier et des fichiers : un seul envoi, qui garde le nom de chaque dossier', async () => {
  for (const [contenu, attendu] of [
    [{ 'Lot 1': { 'CCTP.pdf': 'a' }, 'Lot 2': { 'CCTP.pdf': 'b' } }, ['Lot 1/CCTP.pdf', 'Lot 2/CCTP.pdf']],
    [{ 'RC.pdf': 'r', 'Lot 1': { 'CCTP.pdf': 'a' } }, ['RC.pdf', 'Lot 1/CCTP.pdf']],
  ] as const) {
    const deposes = await lacher(contenu)
    assert.equal(dossierGlisse(deposes), null)
    const { envois } = await preparerEnvois(deposes, rien)
    assert.equal(envois.length, 1)
    assert.equal(envois[0].fichier.name, 'Dossier.zip')
    assert.deepEqual(Object.keys(await ouvrir(envois[0].fichier)), attendu)
  }
})

test('un très gros dossier part en plusieurs envois, sans en perdre une pièce', async () => {
  const deposes = await lacher({ DCE: { 'a.pdf': 'aaaa', 'b.pdf': 'bbbb', 'c.pdf': 'cc', 'd.pdf': 'dddddddddddd', 'e.pdf': 'e' } })
  for (const [limites, attendu] of [
    [{ fichiers: 2, octets: 100 }, ['a.pdf b.pdf', 'c.pdf d.pdf', 'e.pdf']],
    [{ fichiers: 9, octets: 10 }, ['a.pdf b.pdf c.pdf', 'd.pdf', 'e.pdf']],
  ] as const) {
    const { envois } = await preparerEnvois(deposes, rien, limites)
    assert.deepEqual(await Promise.all(envois.map(async (e) => Object.keys(await ouvrir(e.fichier)).join(' '))), attendu)
    assert.ok(envois.every((e) => e.fichier.name === 'DCE.zip'))
  }
})

test('un fichier que l’appareil ne donne plus est dit, les autres partent ; la préparation avance jusqu’au bout', async () => {
  const parti = new File(['x'], 'Parti.pdf')
  parti.slice = () => ({ arrayBuffer: () => Promise.reject(new DOMException('déplacé', 'NotFoundError')) }) as unknown as Blob
  const lourd = Buffer.alloc(9 * 1024 * 1024, 'Synorix ').toString()       // lu en trois fois
  const parts: number[] = []
  const { envois, illisibles } = await preparerEnvois(await lacher({ DCE: { 'Parti.pdf': parti, 'Lourd.pdf': lourd } }), (part) => parts.push(part))
  assert.deepEqual(illisibles, ['Parti.pdf'])
  assert.deepEqual(await ouvrir(envois[0].fichier), { 'Lourd.pdf': lourd })
  assert.equal(parts.length, 3)
  assert.ok(parts.every((p, i) => p <= 1 && p > (parts[i - 1] ?? 0)))
  assert.deepEqual((await preparerEnvois(await lacher({ DCE: { 'Parti.pdf': parti } }), rien)).envois, [])
})

// ── Ce qui n'est pas parti ──

const refuse = (nom: string, code = 'file-invalid-type') => ({ file: new File([], nom), errors: [{ code, message: '' }] })

test('un fichier écarté dit pourquoi ; au-delà de trois, une phrase pour tous', () => {
  assert.deepEqual(fichiersEcartes([], true), TOUT_EST_PARTI)
  assert.deepEqual(fichiersEcartes([refuse('Plan.dwg'), refuse('Maquette.7z', 'file-too-large')], false), {
    nombre: 2, aReprendre: true,
    phrases: [
      'Maquette.7z\u00a0: ce fichier dépasse 2 Go.',
      `Plan.dwg\u00a0: ce format n’est pas lu. ${FORMATS_DEPOT}.`,
    ],
  })
  const photos = [...Array.from({ length: 12 }, (_, i) => `Plan ${i}.DWG`), 'Vue 1.jpg', 'Vue 2.jpg', 'LISEZ-MOI']
  assert.deepEqual(fichiersEcartes(photos.map((nom) => refuse(nom)), false), {
    nombre: 15, aReprendre: false, phrases: [`15 fichiers d’un format qui n’est pas lu\u00a0: 12 .dwg, 2 .jpg et 1 sans extension. ${FORMATS_DEPOT}.`],
  })
  assert.match(fichiersEcartes('a.a b.b c.c d.d e.e f.f'.split(' ').map((nom) => refuse(nom)), false).phrases[0], /\u00a0: 1 \.a, 1 \.b, 1 \.c, 1 \.d et 2 d’un autre\./)
})

test('les réglages que Windows et macOS posent dans un dossier ne se disent pas', () => {
  assert.deepEqual(fichiersEcartes(['desktop.ini', 'Thumbs.db', '.DS_Store', '~$Notice.pptx'].map((nom) => refuse(nom)), true), TOUT_EST_PARTI)
  assert.equal(fichiersEcartes(['desktop.ini', 'Plan.dwg'].map((nom) => refuse(nom)), false).nombre, 1)
})

test('ce que le serveur a laissé dans l’archive se dit, avec le geste qui reste', () => {
  assert.deepEqual(restesDehors([]), TOUT_EST_PARTI)
  // un plan DWG au milieu d'un dossier reçu est un fait : rien à refaire
  assert.deepEqual(restesDehors([{ nom: 'Façade.dwg', raison: 'format' }]), {
    nombre: 1, aReprendre: false, phrases: [`Façade.dwg\u00a0: ce format n’est pas lu. ${FORMATS_DEPOT}.`] })
  assert.deepEqual(restesDehors([
    { nom: 'Façade.dwg', raison: 'format' }, { nom: 'Annexes.rar', raison: 'format' }, { nom: 'RC.pdf', raison: 'vide' }, { nom: 'Lots.zip', raison: 'illisible' },
    { nom: 'CCAP.pdf', raison: 'illisible' },
  ]), {
    nombre: 5, aReprendre: true,
    phrases: [
      'CCAP.pdf\u00a0: ce fichier n’a pas pu être ouvert. Déposez-le à part.',
      'RC.pdf\u00a0: ce fichier est vide. Téléchargez-le à nouveau, puis déposez-le.',
      'Lots.zip\u00a0: cette archive n’a pas pu être ouverte. Décompressez-la sur votre appareil, puis déposez le dossier obtenu.',
      'Annexes.rar\u00a0: cette archive n’a pas pu être ouverte. Décompressez-la sur votre appareil, puis déposez le dossier obtenu.',
      `Façade.dwg\u00a0: ce format n’est pas lu. ${FORMATS_DEPOT}.`,
    ],
  })
  // une archive par raison suffit à demander un geste ; mille fichiers font une phrase
  for (const raison of ['vide', 'illisible'] as const) assert.equal(restesDehors([{ nom: 'a.pdf', raison }]).aReprendre, true)
  assert.equal(restesDehors([{ nom: 'a.7Z', raison: 'format' }]).aReprendre, true)
  assert.deepEqual(restesDehors('a.rar b.7z c.ZIP d.rar'.split(' ').map((nom) => ({ nom, raison: 'illisible' as const }))).phrases, [
    'a.rar, b.7z, c.ZIP et un autre sont des archives qui n’ont pas pu être ouvertes. Décompressez-les sur votre appareil, puis déposez les dossiers obtenus.'])
  const mille = Array.from({ length: 1000 }, (_, i) => ({ nom: `${i}.pdf`, raison: 'illisible' as const }))
  assert.equal(restesDehors(mille.slice(0, 3)).phrases.length, 3)
  assert.deepEqual(restesDehors(mille).phrases, ['0.pdf, 1.pdf, 2.pdf et 997 autres n’ont pas pu être ouverts. Déposez-les à part.'])
  assert.deepEqual(restesDehors(mille.slice(0, 4).map((e) => ({ ...e, raison: 'vide' }))).phrases, [
    '0.pdf, 1.pdf, 2.pdf et un autre sont vides. Téléchargez-les à nouveau, puis déposez-les.'])
})

test('ce que l’appareil n’a pas ouvert, puis tout ce qui n’est pas parti en un seul message', () => {
  assert.deepEqual(nonOuverts([]), TOUT_EST_PARTI)
  const deux = nonOuverts(['a.pdf', 'b.pdf'])
  assert.deepEqual([deux.nombre, deux.phrases.length], [2, 2])
  assert.match(deux.phrases[0], /^a\.pdf\u00a0: ce fichier n’a pas pu être ouvert sur votre appareil\./)
  assert.deepEqual(nonOuverts(Array.from({ length: 40 }, (_, i) => `${i}.pdf`)).phrases, [
    '0.pdf, 1.pdf, 2.pdf et 37 autres n’ont pas pu être ouverts sur votre appareil. Vérifiez qu’ils s’ouvrent, puis déposez-les.'])
  const rendu = (fichiers: typeof deux) => renderToStaticMarkup(<FichiersNonEnvoyes fichiers={fichiers} onFermer={rien} />)
  assert.equal(rendu(TOUT_EST_PARTI), '')
  assert.match(rendu(nonOuverts(['a.pdf'])), /data-message="erreur"[\s\S]*Ce fichier n’a pas été ajouté/)
  // un plan DWG au milieu d'un dossier parti est un fait ; seul, le geste est à refaire
  assert.match(rendu(fichiersEcartes([refuse('Plan.dwg')], false)), /data-message="info"/)
  assert.match(rendu(fichiersEcartes([refuse('Plan.dwg')], true)), /data-message="erreur"/)
  const html = rendu(reunirNonEnvoyes(fichiersEcartes([refuse('Plan.dwg')], false), deux))
  assert.match(html, /data-message="erreur"[\s\S]*Ces fichiers n’ont pas été ajoutés/)
  assert.equal((html.match(/<li[ >]/g) ?? []).length, 3)
})

test('un dossier lâché à l’accueil arrive à l’étape de dépôt avec ce que le navigateur en a écarté, une seule fois', () => {
  const a = new File(['a'], 'a.pdf'), b = new File(['b'], 'b.pdf')
  setPendingUpload([a, b], fichiersEcartes([refuse('Plan.dwg')], false))
  const depot = takePendingUpload()
  assert.deepEqual([depot?.fichiers, depot?.ecartes.nombre], [[a, b], 1])
  assert.equal(takePendingUpload(), null)
})

test('les écrans de dépôt : les mêmes formats, ceux que le serveur ouvre ; rien n’est écarté en silence', () => {
  const python = lire('../backend/routers/projects.py')
  const duServeur = (nom: string) => [...python.match(new RegExp(`^${nom} = \\{([^}]*)\\}`, 'm'))![1].matchAll(/"(\.\w+)"/g)].map((m) => m[1])
  const proposes = new Set(Object.values(FORMATS_ACCEPTES).flat())
  assert.deepEqual([...proposes].sort(), [...duServeur('_ZIP_ALLOWED'), '.zip', '.7z', '.rar'].sort())
  assert.ok([...proposes].every((f) => duServeur('_ALLOWED_EXTENSIONS').includes(f)))
  for (const ecran of ['src/routes/project/StepUpload.tsx', 'src/components/onboarding/ZoneDepotAO.tsx']) {
    const code = sansCommentaires(lire(ecran))
    assert.match(code, /accept: FORMATS_ACCEPTES,\s+maxSize: POIDS_MAX/, ecran)
    assert.match(code, /formats=\{FORMATS_DEPOT\}/, ecran)
    assert.match(code, /<FichiersNonEnvoyes fichiers=\{nonEnvoyes\}/, ecran)
    assert.match(code, /fichiersEcartes\(refus, \w+\.length === 0\)/, ecran)
  }
  // les raisons du serveur, et l'écran qui les lit toutes
  const raisons = lire('../backend/schemas/document.py').match(/raison: Literal\[([^\]]*)\]/)![1].match(/\w+/g)!
  assert.deepEqual(raisons.map((raison) => restesDehors([{ nom: 'a.pdf', raison: raison as 'vide' }]).phrases.length), raisons.map(() => 1))
  assert.match(sansCommentaires(lire('src/routes/project/StepUpload.tsx')), /restesDehors\(reponses\.flatMap\(\(r\) => r\.ecartes \?\? \[\]\)\)/)
})
