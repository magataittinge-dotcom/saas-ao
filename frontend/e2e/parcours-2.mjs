// Le second test de bout en bout : les parcours que le premier (e2e/parcours.mjs) ne joue pas, sur la même API à IA SIMULÉE.
// A (ordinateur) : une pièce choisie au coffre-fort → ZIP ; « Préparer les questions » ; IA en panne pendant la rédaction ;
//                  « Je l'ai déposé », « Gagné », correction « Perdu » (D16) → le bilan de l'Accueil suit.
// B (ordinateur) : deux lots lus d'un coup → chaque lot a sa ligne pour son acte d'engagement et pour sa DPGF, avec SA trame, dans
//                  le format de l'acheteur ; la DPGF remplie se glisse sur la ligne du lot 1 et ne va dans aucun autre dossier ;
//                  une pièce que le coffre-fort n'a pas encore se dépose depuis « Choisir ».
// C (ordinateur, puis téléphone) : quota du mois épuisé (organisation de test, base jetable) → mur d'abonnement, rien décompté.
// D (ordinateur) : « Supprimer mon compte » sans abonnement (même organisation de test) : dialogue et message, NON confirmé
//                  (la suppression appelle Clerk : services/resiliation_compte.py, executer_suppression).
// E (ordinateur) : treize pièces déposées d'un coup, sans archive ; le serveur fait patienter au milieu (429) → toutes
//                  reçues, et les deux lots repérés une fois le règlement lu ; puis trois pièces redéposées, dont une que
//                  l'acheteur a modifiée → elle seule entre, et remplace l'ancienne au clic. Un lot analysé, l'acheteur reporte
//                  sa remise dans un règlement corrigé → l'écran le dit, une nouvelle analyse donne la nouvelle date, et les
//                  exigences confirmées le restent.
// F (ordinateur, puis un écran au téléphone) : le dossier décompressé se glisse tel quel, chaque pièce garde le lot de son
//                  sous-dossier ; puis deux lots menés ensemble. On travaille sur l'un pendant que Synorix analyse ou
//                  rédige l'autre ; chacun garde son plan et son mémoire, même quand un collègue ouvre l'autre lot.
// Mode d'emploi : e2e/LISEZMOI.md. Lancement : `npm run e2e:2` (dans frontend/).
import { spawn, spawnSync } from 'node:child_process'
import { copyFileSync, existsSync, mkdirSync, readdirSync, readFileSync, statSync, writeFileSync, unlinkSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { EMAIL, ouvrirNavigateur, seConnecter, garderRequetes, masquer, motifEchec, pageFigee } from './outils.mjs'
import { FIL, NOM_FIL, TITRES, VERBES, DEPOSE, CHAMPS_MEMOIRE, SUITE, PARCOURS_2 as M, REMISE, TITRES_2 } from './contrat.mjs'

const RACINE = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const BACKEND = path.join(RACINE, 'backend')
const PY = process.env.E2E_PYTHON || 'python3'
const BASE = process.env.E2E_BASE || 'http://localhost:3127'
const PORT_API = process.env.E2E_API_PORT || '8127'
const TRAVAIL = process.env.E2E_TRAVAIL || path.join(os.tmpdir(), 'synorix-e2e-2')
const CAPTURES = process.env.E2E_CAPTURES || path.join(TRAVAIL, 'captures')
const APPELS = path.join(TRAVAIL, 'appels.jsonl')
const PANNE = path.join(TRAVAIL, 'panne')
const ATTENTE = path.join(TRAVAIL, 'attente')
/** La marque des AO de ce test (le ménage du premier test, « E2E Ecole des Grebes », ne les touche pas, et inversement). */
const MARQUE = 'E2E2 Grebes'
const ORDI = { nom: 'ordinateur', width: 1440, height: 900, tel: false }
const TEL = { nom: 'telephone', width: 390, height: 844, tel: true }
const ATTENTE_IA = 120_000
const STRICT = process.env.E2E_STRICT === '1'
/** E2E2_SEUL=A,C : seulement ces parcours (mise au point). */
const SEUL = (process.env.E2E2_SEUL || 'A,B,C,D,E,F').split(',').map((s) => s.trim().toUpperCase())

/** Constats CONNUS (bugs portés au rapport, pas encore corrigés) : tolérés et listés en fin de passage ; E2E_STRICT=1 les rend bloquants. */
function constat(ctx, texte) {
  if (STRICT) throw new Echec(`constat (E2E_STRICT) : ${texte}`)
  ctx.j.connues.add(texte)
}
/**
 * Messages de console ATTENDUS d'un parcours (pas des bugs) : le refus du serveur que le parcours provoque exprès est
 * noté par Chromium (« Failed to load resource … 402 ») ; il n'est accepté que dans le parcours qui le provoque.
 */
const CONSOLE_ATTENDUES = {
  quota: /Failed to load resource: the server responded with a status of 402/,
  patience: /Failed to load resource: the server responded with a status of 429/,
  coutChange: /Failed to load resource: the server responded with a status of 412/,
}

const t0 = Date.now()
const sec = () => ((Date.now() - t0) / 1000).toFixed(1).padStart(6)
const dire = (m) => console.log(`[${sec()} s] ${m}`)
class Echec extends Error {}

// ── Le dossier inventé, l'API simulée, la base jetable ─────────────────────
mkdirSync(TRAVAIL, { recursive: true })
mkdirSync(CAPTURES, { recursive: true })
// Les captures d'un passage précédent de CE test (« <largeur>-<A|B|C|D|E|F>-… ») sont retirées : la galerie montre le dernier passage.
for (const f of readdirSync(CAPTURES)) if (/^(ordinateur|telephone)-[ABCDEF]-\d\d-.+\.png$/.test(f)) unlinkSync(path.join(CAPTURES, f))
for (const f of [PANNE, ATTENTE]) if (existsSync(f)) unlinkSync(f)
writeFileSync(APPELS, '')

function fabriquerDossiers() {
  const r = spawnSync(PY, ['-m', 'tests.e2e.dce_invente', path.join(TRAVAIL, 'dce'), '--parcours-2'], { cwd: BACKEND, encoding: 'utf8' })
  if (r.status !== 0) throw new Echec('dossier inventé : ' + (r.stderr || r.stdout).slice(-400))
  const f = r.stdout.trim().split('\n')
  // Le dossier du premier test, sous le nom de ce test (le nom de l'AO vient du nom de l'archive).
  const copie = (nom) => { const d = path.join(TRAVAIL, 'dce', `${MARQUE} ${nom}.zip`); copyFileSync(f[0], d); return d }
  return {
    coffre: copie('coffre'), quota: copie('quota'), quotaTel: copie('quota tel'),
    deuxLots: f.find((x) => x.endsWith('deux lots.zip')), lotsEnsemble: path.join(TRAVAIL, 'dce', `${MARQUE} lots ensemble`), attestation: f.find((x) => x.includes('Attestation')), dpgfRemplie: f.find((x) => x.includes('chiffrage')),
    // L'AO prend le nom du premier fichier ; le règlement, qui nomme les lots, part en dernier.
    separees: readdirSync(path.join(TRAVAIL, 'dce', 'pieces-separees'))
      .sort((a, b) => (b.startsWith(MARQUE) - a.startsWith(MARQUE)) || (a.startsWith('RC') - b.startsWith('RC')) || a.localeCompare(b))
      .map((nom) => path.join(TRAVAIL, 'dce', 'pieces-separees', nom)),
    modifiees: fabriquerModifiees(path.join(TRAVAIL, 'dce')),
    reglementCorrige: path.join(TRAVAIL, 'dce', 'reglement-corrige', 'RC - Reglement de la consultation.pdf'),
    additif: path.join(TRAVAIL, 'dce', 'Additif n°1.pdf'),
  }
}

/** Trois des treize pièces, telles que l'acheteur les republie : le CCAP est modifié, les deux autres sont les mêmes octets. */
function fabriquerModifiees(dce) {
  mkdirSync(path.join(dce, 'modifiees'), { recursive: true })
  return ['CCAP.pdf', 'CCTP.pdf', 'Annexe 01 - Notice de chantier.pdf'].map((nom) => {
    const contenu = readFileSync(path.join(dce, 'pieces-separees', nom))
    const fichier = path.join(dce, 'modifiees', nom)
    writeFileSync(fichier, nom === 'CCAP.pdf' ? Buffer.concat([contenu, Buffer.from('\n% seconde version\n')]) : contenu)
    return fichier
  })
}

/** Préparations dans la base jetable (backend/tests/e2e/base_jetable.py : refus si la base n'est pas synorix_fin_*). */
function baseJetable(action) {
  const r = spawnSync(PY, ['-m', 'tests.e2e.base_jetable', action, EMAIL, TRAVAIL], { cwd: BACKEND, encoding: 'utf8' })
  if (r.status !== 0) throw new Echec(`base jetable (${action}) : ` + masquer((r.stderr || r.stdout).slice(-400)))
  return JSON.parse(r.stdout.trim().split('\n').pop())
}

const sante = async (url) => { try { return (await fetch(url, { signal: AbortSignal.timeout(3000) })).ok } catch { return false } }

let api = null
async function lancerApi() {
  if (await sante(`http://127.0.0.1:${PORT_API}/api/health`)) {
    throw new Echec(`le port ${PORT_API} sert déjà une API : arrêtez celle du banc (le parcours lance la sienne, à IA simulée)`)
  }
  api = spawn(PY, ['-m', 'tests.e2e.api_simulee'], {
    cwd: BACKEND, detached: true, stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, E2E_PORT: PORT_API, E2E_APPELS: APPELS, E2E_PANNE: PANNE, E2E_ATTENTE: ATTENTE, ANTHROPIC_API_KEY: '', VOYAGE_API_KEY: '' },
  })
  const journal = []
  const noter = (d) => { journal.push(String(d)); if (journal.length > 200) journal.shift() }
  api.stdout.on('data', noter); api.stderr.on('data', noter)
  api.journal = journal
  for (let i = 0; i < 90; i++) {
    if (api.exitCode !== null) throw new Echec('API simulée arrêtée au démarrage :\n' + masquer(journal.join('').slice(-800)))
    if (await sante(`http://127.0.0.1:${PORT_API}/api/health`)) return
    await new Promise((r) => setTimeout(r, 1000))
  }
  throw new Echec('API simulée : pas de réponse en 90 s')
}
function arreterApi() {
  if (api && api.exitCode === null) { try { process.kill(-api.pid, 'SIGKILL') } catch { /* déjà arrêtée */ } }
}
for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => { arreterApi(); try { baseJetable('restaurer') } catch { /* rien */ } process.exit(130) })

function appelsDepuis(debut) {
  const lignes = readFileSync(APPELS, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l))
  const compte = {}
  for (const a of lignes) if (a.t * 1000 >= debut) compte[a.genre] = (compte[a.genre] ?? 0) + 1
  return compte
}

// ── Le navigateur ───────────────────────────────────────────────────────────
async function ouvrir(nav, largeur) {
  const ctx = await nav.newContext({
    viewport: { width: largeur.width, height: largeur.height }, isMobile: largeur.tel, hasTouch: largeur.tel,
    deviceScaleFactor: 1, locale: 'fr-FR', timezoneId: 'Europe/Paris', acceptDownloads: true,
  })
  await ctx.addInitScript(() => { try { localStorage.setItem('synorix.theme', 'light') } catch { /* rien */ } })
  const page = await ctx.newPage()
  const j = { requetes: [], erreurs5xx: [], reprises401: 0, console: [], telechargements: [], connues: new Set() }
  page.on('console', (m) => { if (m.type() === 'error') j.console.push(masquer(m.text()).slice(0, 1200)) })
  page.on('pageerror', (e) => j.console.push('pageerror: ' + masquer(e.message).slice(0, 300)))
  page.on('download', (d) => j.telechargements.push(d))
  garderRequetes(page, j)
  await seConnecter(page, BASE, RACINE, EMAIL)
  return { bctx: ctx, ctx: { page, j, largeur, n: 0, id: null, faits: [], appels: {} } }
}

/** Un appel direct à l'API avec le jeton de la session (ménage, mesures). */
async function api_(page, methode, chemin, corps) {
  return page.evaluate(async ({ methode, chemin, corps }) => {
    const t = await window.Clerk.session.getToken()
    const r = await fetch(chemin, {
      method: methode, headers: { Authorization: `Bearer ${t}`, ...(corps ? { 'Content-Type': 'application/json' } : {}) },
      body: corps ? JSON.stringify(corps) : undefined,
    })
    return { s: r.status, corps: r.status === 204 ? null : await r.json().catch(() => null) }
  }, { methode, chemin, corps })
}

/** Ménage : les AO de ce test laissés par un passage précédent (nom marqué) sont supprimés. */
async function menage(page, prefixe = MARQUE) {
  const r = await api_(page, 'GET', '/api/projects')
  const liste = Array.isArray(r.corps) ? r.corps : (r.corps?.items ?? r.corps?.projects ?? [])
  const anciens = liste.filter((p) => String(p.name || '').startsWith(prefixe))
  for (const p of anciens) await api_(page, 'DELETE', `/api/projects/${p.id}`)
  return anciens.length
}

/** Unités décomptées ce mois (GET /api/billing/quota, la source de la jauge). */
async function unites(page) {
  const r = await api_(page, 'GET', '/api/billing/quota')
  return { analyses: Number(r.corps?.analyses?.used ?? NaN), memoires: Number(r.corps?.memoires?.used ?? NaN) }
}

// ── Les contrôles de chaque écran (les mêmes que le premier test) ───────────
const echapper = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
const nomCommence = (s) => new RegExp('^' + echapper(s))
const bouton = (page, nom, exact = false) => page.getByRole('button', { name: exact ? nom : nomCommence(nom), exact })
const suivant = (ctx, etiquette) => ctx.page.getByRole('button', { name: SUITE[ctx.largeur.nom] + etiquette, exact: true }).click()

async function inventaire(page) {
  return page.evaluate(() => {
    const vis = (e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 }
    const nom = (e) => (e.getAttribute('aria-label') || e.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 90)
    return [...document.querySelectorAll('h1,h2,h3,button,[role=button],[role=dialog],[role=alert],[role=status],a')].filter(vis)
      .map((e) => `${e.tagName.toLowerCase()}${e.getAttribute('data-variante') ? '/' + e.getAttribute('data-variante') : ''}${e.disabled ? '(off)' : ''} ${nom(e)}`)
      .filter((l) => !/Mentions|CGU|CGV|Cookies|Confidentialit/.test(l)).join('\n')
  })
}

async function capturer(ctx, nom) {
  ctx.n += 1
  const f = path.join(CAPTURES, `${ctx.largeur.nom}-${ctx.parcours}-${String(ctx.n).padStart(2, '0')}-${nom}.png`)
  await ctx.page.screenshot({ path: f, fullPage: false, animations: 'disabled' }).catch(() => {})     // un dialogue qui s'ouvre est pris ouvert
  return f
}

/** Titre h1 (si donné), étape active du fil, un seul bouton principal visible, console, 5xx, débordement à 390 ; capture. */
async function controler(ctx, nom, { titre, fil, principal = true, attendues = null } = {}) {
  const { page, j, largeur } = ctx
  if (titre) await page.getByRole('heading', { level: 1, name: titre instanceof RegExp ? titre : titre, exact: !(titre instanceof RegExp) }).first().waitFor({ timeout: 30_000 })
  if (fil) {
    const actif = page.getByRole('navigation', { name: NOM_FIL }).locator('[aria-current="step"]')
    const nomActif = (await actif.getAttribute('aria-label', { timeout: 10_000 })) || ''
    if (!nomActif.startsWith(fil)) throw new Echec(`${nom} : étape active du fil « ${nomActif} », attendu « ${fil} »`)
  }
  await page.waitForTimeout(400)
  if (await pageFigee(page)) throw new Echec(`${nom} : la page est figée, plus rien ne s’y clique`)
  const principaux = page.locator('[data-variante="principal"]:visible')
  const nb = await principaux.count()
  if (principal && nb !== 1) throw new Echec(`${nom} : ${nb} bouton(s) principal(aux) visible(s), attendu 1\n${await inventaire(page)}`)
  if (largeur.tel) {
    const sw = await page.evaluate(() => document.documentElement.scrollWidth)
    if (sw > largeur.width) throw new Echec(`${nom} : la page déborde à ${largeur.width} px (scrollWidth ${sw})`)
    if (principal && nb === 1) {
      const b = await principaux.first().boundingBox()
      if (b && (b.height < 44 || b.width < 44)) throw new Echec(`${nom} : action principale de ${Math.round(b.width)} × ${Math.round(b.height)} px, sous 44 px`)
    }
  }
  controlerConsole(ctx, nom, attendues)
  if (j.erreurs5xx.length) throw new Echec(`${nom} : requête(s) en 5xx : ${j.erreurs5xx.join(' ; ')}`)
  await capturer(ctx, nom)
}

function controlerConsole(ctx, nom, attendues = null) {
  const inconnues = ctx.j.console.splice(0).filter((m) => !(attendues && attendues.test(m)))
  if (inconnues.length) throw new Echec(`${nom} : erreur(s) dans la console :\n${inconnues.join('\n')}`)
  if (ctx.j.erreurs5xx.length) throw new Echec(`${nom} : requête(s) en 5xx : ${ctx.j.erreurs5xx.join(' ; ')}`)
}

function lireZip(fichier, temoin) {
  // La liste des pièces, et celle dont le contenu est EXACTEMENT celui du fichier témoin (la pièce du coffre-fort).
  const r = spawnSync('python3', ['-I', '-c',
    'import json,sys,zipfile;z=zipfile.ZipFile(sys.argv[1]);t=open(sys.argv[2],"rb").read() if sys.argv[2] else None;'
    + 'print(json.dumps({"noms":z.namelist(),"temoin":[n for n in z.namelist() if t is not None and z.read(n)==t]}))', fichier, temoin || ''], { encoding: 'utf8' })
  if (r.status !== 0) throw new Echec('export : le ZIP ne s’ouvre pas : ' + r.stderr.slice(-300))
  return JSON.parse(r.stdout)
}

// ── Les gestes communs ──────────────────────────────────────────────────────
async function deposer(ctx, source) {
  const { page } = ctx
  const estUnDossier = statSync(source).isDirectory()
  let envois = 0
  page.on('request', (r) => { if (r.method() === 'POST' && r.url().endsWith('/documents')) envois++ })
  await page.goto(BASE + '/projects/new', { waitUntil: 'domcontentloaded' })
  await controler(ctx, 'nouveau', { titre: TITRES.nouveau, principal: false })
  if (estUnDossier) await lacher(page, page.locator('[data-zone-depot]'), source)
  else {
    const [choix] = await Promise.all([page.waitForEvent('filechooser'), bouton(page, VERBES.zoneDepot).click()])
    await choix.setFiles(source)
  }
  await page.waitForURL(/\/projects\/[0-9a-f-]{36}\/upload/, { timeout: 60_000 })
  ctx.id = page.url().match(/projects\/([0-9a-f-]{36})/)[1]
  if (estUnDossier) {
    await dossierRange(ctx)
    if (envois !== 1) throw new Echec(`dossier glissé : ${envois} envois, attendu un seul`)
  }
  await controler(ctx, 'depot', { titre: TITRES.depot, fil: FIL[0] })
  await suivant(ctx, FIL[1])
  await page.waitForURL(/\/lots$/, { timeout: 30_000 })
  await premierLot(page).waitFor({ timeout: 30_000 })
  await controler(ctx, 'lots', { titre: TITRES.lots, fil: FIL[1] })
}

/** La liste des lots est là. Tant que le serveur les cherche, l'écran le dit, sans bouton pour analyser, et relit toutes les 2 s. */
/** Un dossier de l'ordinateur, lâché sur la zone de dépôt : le navigateur le parcourt lui-même, comme sous la souris. */
async function lacher(page, zone, dossier) {
  const { x, y, width, height } = await zone.boundingBox()
  const cdp = await page.context().newCDPSession(page)
  for (const type of ['dragEnter', 'dragOver', 'drop']) {
    await cdp.send('Input.dispatchDragEvent', { type, x: x + width / 2, y: y + height / 2, data: { items: [], files: [dossier], dragOperationsMask: 1 } })
  }
  await cdp.detach()
}

/** Chaque pièce garde le lot de son sous-dossier et prend le type que dit son nom, ou son texte ; ce qui n'est pas lu est dit. */
async function dossierRange(ctx) {
  const { page } = ctx
  await page.getByText(M.formatNonLu).waitFor({ timeout: 15_000 })
  const attendues = [
    "Acte d'engagement - Lot 1.docx : acte_engagement_template, 1", "Acte d'engagement - Lot 2.docx : acte_engagement_template, 2",
    'CCAP.pdf : ccap, all', 'DPGF - Lot 1.xlsx : dpgf_template, 1', 'DPGF - Lot 2.xlsx : dpgf_template, 2',
    'Document1.pdf : cctp, all', 'RC - Reglement de la consultation.pdf : rc, all',
  ].join('\n')
  let vues = ''
  await jusqua(`les pièces du dossier glissé sont rangées, attendu :\n${attendues}\n`, async () => {
    const pieces = (await api_(page, 'GET', `/api/projects/${ctx.id}/documents`)).corps ?? []
    vues = pieces.map((p) => `${p.file_name} : ${p.type}, ${(p.related_lots ?? []).join(' ')}`).sort().join('\n')
    return vues === attendues
  }, 45).catch((e) => { throw new Echec(`${e.message}\nvu :\n${vues}`) })
  ctx.faits.push('un dossier décompressé glissé tel quel : un seul envoi, chaque pièce avec son lot et son type, le plan DWG dit non lu')
}

const premierLot = (page) => page.getByRole('button', { name: /^Lot 0/ }).first()

/** L'analyse finie, l'écran Décider propose « On y va ». */
async function attendreDecider(ctx) {
  const { page } = ctx
  await page.waitForURL(/\/analysis$/, { timeout: 30_000 })
  const action = bouton(page, VERBES.yAller, true).first()
  try { await action.waitFor({ timeout: 30_000 }) } catch {
    const p = await api_(page, 'GET', `/api/projects/${ctx.id}`)
    if (p.corps?.processing_status !== 'analyzing') throw new Echec('décider : analyse finie côté serveur, l’écran reste sur l’attente')
    await action.waitFor({ timeout: ATTENTE_IA })
  }
  await controler(ctx, 'decider', { titre: TITRES.decider, fil: FIL[2] })
  return action
}

/** Les pièces du coffre-fort de ce nom. */
async function auCoffre(page, fichier) {
  const docs = (await api_(page, 'GET', '/api/documents')).corps
  return (Array.isArray(docs) ? docs : docs?.items ?? []).filter((d) => d.file_name === path.basename(fichier))
}

async function sortirDuCoffre(page, fichier) {
  for (const d of await auCoffre(page, fichier)) await api_(page, 'DELETE', `/api/documents/${d.id}`)
}

const ligneDecennale = (page) => page.locator('[data-piece]').filter({ hasText: M.pieceDuCoffre })

/** Le choix du coffre-fort, ouvert depuis la ligne « Décennale » : « Choisir » si rien n'y est lié ; si le coffre-fort y a déjà
 *  rattaché une pièce (à la création de la liste), « Remplacer », ou le menu « … » tant que sa date reste à indiquer. */
async function ouvrirLeCoffre(page) {
  const ligne = ligneDecennale(page)
  await ligne.waitFor({ timeout: 15_000 })
  if (await bouton(ligne, M.indiquerDate).count()) {
    await bouton(ligne, M.autresActions).click()
    await page.getByRole('menuitem', { name: M.remplacerLaPiece, exact: true }).click()
  } else await ligne.getByRole('button', { name: new RegExp(`^(${M.choisirPiece}|${M.remplacerPiece})\\s:`) }).click()
  const dialogue = page.getByRole('dialog', { name: M.dialogueCoffre })
  await dialogue.waitFor({ timeout: 15_000 })
  return dialogue
}

// ── A : coffre-fort, questions, panne pendant la rédaction, statut ─────────
async function parcoursA(nav, dossiers) {
  const { bctx, ctx } = await ouvrir(nav, ORDI)
  ctx.parcours = 'A'
  const { page } = ctx
  const debut = Date.now()
  try {
    await menage(page)
    // La pièce est au coffre-fort AVANT le parcours (rangée là par l'entreprise) ; le parcours la CHOISIT, il ne la dépose pas.
    await sortirDuCoffre(page, dossiers.attestation)
    const range = await page.evaluate(async ({ b64, nom }) => {
      const t = await window.Clerk.session.getToken()
      const fd = new FormData()
      fd.append('file', new Blob([Uint8Array.from(atob(b64), (c) => c.charCodeAt(0))], { type: 'application/pdf' }), nom)
      fd.append('type', 'decennale')
      const r = await fetch('/api/documents', { method: 'POST', headers: { Authorization: `Bearer ${t}` }, body: fd })
      return { s: r.status, id: (await r.json().catch(() => ({}))).id }
    }, { b64: readFileSync(dossiers.attestation).toString('base64'), nom: path.basename(dossiers.attestation) })
    if (range.s >= 300 || !range.id) throw new Echec(`coffre-fort : la pièce de départ n'a pas pu y être rangée (${range.s})`)

    await deposer(ctx, dossiers.coffre)
    await page.getByRole('button', { name: /^Lot 01/ }).first().click()
    await bouton(page, VERBES.analyserLot).click()
    const yAller = await attendreDecider(ctx)

    // 2. « Préparer les questions » : les questions simulées s'affichent, chacune avec sa source dans le dossier.
    const avantQuestions = await unites(page)
    await bouton(page, M.preparerQuestions, true).click()
    // La question (texte de l'IA simulée, backend/tests/e2e/api_simulee.py) et, dans la même carte, sa source.
    const question = page.getByText(/^Le planning détaillé attendu sous quinze jours/)
    await question.waitFor({ timeout: 30_000 })
    // La carte de la question : le plus proche parent qui porte aussi une ligne « Source : … ».
    const source = await question.evaluate((el, debut) => {
      for (let n = el.parentElement; n; n = n.parentElement) {
        const l = (n.innerText || '').split('\n').map((x) => x.replace(/\s+/g, ' ').trim()).find((x) => x.startsWith(debut))
        if (l) return l
      }
      return ''
    }, M.sourcePoint.trim())
    if (!/CCTP/.test(source)) throw new Echec(`questions : la source de la question ne cite pas le CCTP (« ${source} »)`)
    await question.scrollIntoViewIfNeeded()
    await controler(ctx, 'questions', { titre: TITRES.decider, fil: FIL[2] })
    const apresQuestions = await unites(page)
    if (apresQuestions.analyses !== avantQuestions.analyses) throw new Echec('questions : la préparation a décompté une unité')
    ctx.faits.push(`« ${M.preparerQuestions} » : la question simulée s'affiche, « ${source.trim()} », rien décompté`)
    await yAller.click()

    // 1. Pièces : l'attestation déjà au coffre-fort est CHOISIE pour la ligne « Décennale ».
    await page.waitForURL(/\/verification$/, { timeout: 30_000 })
    await controler(ctx, 'pieces', { titre: TITRES.pieces, fil: FIL[3] })
    const dialogue = await ouvrirLeCoffre(page)
    await capturer(ctx, 'coffre-fort-ouvert')
    const lien = page.waitForResponse((r) => r.request().method() === 'PUT' && /\/checklist\/[^/]+\/link$/.test(new URL(r.url()).pathname), { timeout: 30_000 })
    await dialogue.getByRole('button', { name: `${M.choisirPiece} ${path.basename(dossiers.attestation)}`, exact: true }).click()
    const rep = await lien
    if (rep.status() >= 300) throw new Echec(`pièces : le rattachement a répondu ${rep.status()}`)
    await dialogue.waitFor({ state: 'hidden', timeout: 15_000 })
    // La ligne est rattachée à CETTE pièce du coffre-fort (lu côté serveur : l'écran dit « Lié au coffre-fort », sans le nom).
    const liste = (await api_(page, 'GET', `/api/projects/${ctx.id}/checklist`)).corps ?? []
    if (!liste.some((i) => i.linked_document_id === range.id)) throw new Echec('pièces : la ligne n’est pas rattachée à la pièce choisie au coffre-fort')
    await controler(ctx, 'piece-choisie', { titre: TITRES.pieces, fil: FIL[3] })
    await suivant(ctx, FIL[4])

    // Plan validé, puis 3. la rédaction en panne : message du produit, unité rendue, relance.
    await page.waitForURL(/\/plan$/, { timeout: 30_000 })
    await controler(ctx, 'plan', { titre: TITRES.plan, fil: FIL[4] })
    await bouton(page, VERBES.validerPlan, true).click()
    await bouton(page, VERBES.rediger, true).click()
    await page.waitForURL(/\/memoire$/, { timeout: 30_000 })
    await controler(ctx, 'rediger', { titre: TITRES.rediger, fil: FIL[5] })
    await page.getByLabel(CHAMPS_MEMOIRE.ouvriers).fill('4')
    await page.getByLabel(CHAMPS_MEMOIRE.delai).fill('6 mois')
    const avant = await unites(page)
    const appelsAvant = Object.values(appelsDepuis(0)).reduce((a, b) => a + b, 0)
    writeFileSync(PANNE, 'redaction')
    await bouton(page, VERBES.rediger, true).click()
    const message = page.getByRole('alert').filter({ hasText: /\S/ }).first()
    try { await message.waitFor({ timeout: 60_000 }) } catch {
      throw new Echec('panne rédaction : aucun message d’échec à l’écran')
    }
    await page.waitForTimeout(1500)
    const texte = (await message.innerText()).trim()
    await capturer(ctx, 'panne-redaction-message')
    if (/\[[\w-]+\]|tentatives|Connection error|Exception|Traceback|APIConnection|anthropic|Error/i.test(texte)) {
      constat(ctx, `panne rédaction : le message montre l’erreur technique (« ${texte.split('\n')[0].slice(0, 120)} »)`)
    }
    const appelsPanne = Object.values(appelsDepuis(0)).reduce((a, b) => a + b, 0) - appelsAvant
    if (appelsPanne < 1) throw new Echec('panne rédaction : aucun appel de rédaction n’est parti (la panne n’a pas été jouée)')
    let apres = await unites(page)
    for (let i = 0; i < 10 && apres.memoires !== avant.memoires; i++) { await page.waitForTimeout(1000); apres = await unites(page) }
    if (apres.memoires !== avant.memoires) throw new Echec(`panne rédaction : l'unité n'est pas rendue (mémoires ${avant.memoires} → ${apres.memoires})`)
    controlerConsole(ctx, 'panne rédaction')
    unlinkSync(PANNE)
    // La relance : après l'échec, l'écran dit que rien n'est décompté et propose « Relancer la rédaction » (comme l'analyse).
    if (!texte.includes(M.rienDecompte)) throw new Echec(`panne rédaction : le message ne dit pas « ${M.rienDecompte} » (« ${texte.split('\n')[0].slice(0, 120)} »)`)
    const relancer = bouton(page, M.relancerRedaction, true)
    if (!(await relancer.count())) throw new Echec(`panne rédaction : pas de « ${M.relancerRedaction} » après l’échec`)
    await relancer.click()
    const versExport = bouton(page, VERBES.passerExport, true)
    try { await versExport.waitFor({ timeout: 30_000 }) } catch {
      const p = await api_(page, 'GET', `/api/projects/${ctx.id}`)
      if (p.corps?.processing_status !== 'generating') throw new Echec('panne rédaction : relance finie côté serveur, l’écran reste sur l’attente')
      await versExport.waitFor({ timeout: ATTENTE_IA })
    }
    await controler(ctx, 'redige-apres-relance', { titre: TITRES.rediger, fil: FIL[5] })
    const relance = await unites(page)
    if (relance.memoires !== avant.memoires + 1) throw new Echec(`relance : mémoires ${avant.memoires} → ${relance.memoires}, attendu +1`)
    ctx.faits.push(`IA en panne pendant la rédaction : « ${texte.split('\n')[0].slice(0, 80)} », unité rendue (${avant.memoires} → ${apres.memoires}), « ${M.relancerRedaction} » rédige (→ ${relance.memoires})`)
    await versExport.click()

    // Export : la remise reportée, puis la pièce choisie au coffre-fort, dans le ZIP octet pour octet.
    await page.waitForURL(/\/export$/, { timeout: 30_000 })
    await controler(ctx, 'export', { titre: TITRES.export, fil: FIL[6] })
    await remiseReportee(ctx)
    const avantZip = ctx.j.telechargements.length
    await bouton(page, VERBES.telecharger, true).click()
    await page.getByRole('button', { name: VERBES.depose, exact: true }).waitFor({ timeout: 60_000 })
    for (let i = 0; i < 20 && ctx.j.telechargements.length === avantZip; i++) await page.waitForTimeout(500)
    const recu = ctx.j.telechargements[avantZip]
    if (!recu) throw new Echec('export : aucun dossier téléchargé')
    const zip = path.join(TRAVAIL, 'dossier-A.zip')
    await recu.saveAs(zip)
    const contenu = lireZip(zip, dossiers.attestation)
    if (!contenu.temoin.length) throw new Echec(`export : la pièce choisie au coffre-fort n'est pas dans le ZIP :\n${contenu.noms.join('\n')}`)
    ctx.faits.push(`pièce choisie au coffre-fort, dans le ZIP : « ${contenu.temoin[0]} » (même contenu, octet pour octet)`)

    // 6. Statut : « Je l'ai déposé », « Gagné », puis la correction « Perdu » (D16) ; le bilan de l'Accueil suit.
    const stats = async () => (await api_(page, 'GET', '/api/dashboard/stats')).corps
    const s0 = await stats()
    await page.getByRole('button', { name: VERBES.depose, exact: true }).click()
    await choisirStatut(ctx, VERBES.depose, 'statut-depose')
    await page.getByText(DEPOSE, { exact: true }).first().waitFor({ timeout: 15_000 })
    // Après le dépôt, l'Export ne garde que « Indiquer le résultat » (le bandeau) : plus « Je l'ai déposé ».
    try { await page.getByRole('button', { name: VERBES.depose, exact: true }).waitFor({ state: 'hidden', timeout: 10_000 }) } catch {
      throw new Echec(`export après le dépôt : « ${VERBES.depose} » reste affiché à côté de « ${M.statut} »`)
    }
    await capturer(ctx, 'export-apres-depot')
    await ouvrirStatut(ctx)
    await choisirStatut(ctx, M.gagne, 'statut-gagne')
    // La page d'un AO gagné propose « Corriger le résultat » (D16), qui ouvre le dialogue de statut.
    const corriger = page.getByRole('button', { name: M.corrigerResultat, exact: true })
    try { await corriger.waitFor({ timeout: 15_000 }) } catch { throw new Echec(`AO gagné : sa page ne propose pas « ${M.corrigerResultat} »`) }
    await capturer(ctx, 'ao-gagne')
    await corriger.click()
    await page.getByRole('dialog', { name: VERBES.dialogueStatut }).waitFor({ timeout: 10_000 })
    await page.keyboard.press('Escape')
    await page.getByRole('dialog', { name: VERBES.dialogueStatut }).waitFor({ state: 'hidden', timeout: 10_000 })
    const s1 = await stats()
    if (s1.projects_gagnes !== s0.projects_gagnes + 1) throw new Echec(`statut : gagnés ${s0.projects_gagnes} → ${s1.projects_gagnes} après « Gagné », attendu +1`)
    const bilan1 = await bilanAccueil(ctx, 'accueil-gagne')
    if (!dit(bilan1, s1)) throw new Echec(`bilan après « Gagné » : l'Accueil dit « ${bilan1} », le serveur ${JSON.stringify(s1)}`)
    // La correction (D16) depuis Mes AO, menu « … » de sa rangée.
    await page.goto(BASE + '/projects', { waitUntil: 'domcontentloaded' })
    const recherche = page.getByRole('search', { name: M.rechercheMesAO })
    await recherche.getByRole('searchbox').or(recherche.getByRole('textbox')).first().fill(`${MARQUE} coffre`)
    // Les terminés sont repliés : « Afficher » les déplie.
    const afficher = page.getByRole('button', { name: M.afficherTermines, exact: true })
    await afficher.waitFor({ timeout: 15_000 })
    if ((await afficher.getAttribute('aria-expanded')) !== 'true') await afficher.click()
    await page.getByRole('button', { name: `${M.menuAO}${MARQUE} coffre »`, exact: true }).first().click()
    await page.getByRole('menuitem', { name: VERBES.dialogueStatut, exact: true }).click()
    await choisirStatut(ctx, M.corrigerPerdu, 'statut-perdu')
    const s2 = await stats()
    if (s2.projects_gagnes !== s0.projects_gagnes) throw new Echec(`statut : gagnés ${s1.projects_gagnes} → ${s2.projects_gagnes} après la correction « Perdu », attendu ${s0.projects_gagnes}`)
    const bilan2 = await bilanAccueil(ctx, 'accueil-perdu')
    if (!dit(bilan2, s2)) throw new Echec(`bilan après « Perdu » : l'Accueil dit « ${bilan2} », le serveur ${JSON.stringify(s2)}`)
    ctx.faits.push(`statut : déposé → gagné (gagnés ${s0.projects_gagnes} → ${s1.projects_gagnes}, taux ${s0.taux_succes} → ${s1.taux_succes} %) → corrigé « Perdu » (gagnés ${s2.projects_gagnes}, taux ${s2.taux_succes} %) ; l'Accueil suit`)
  } catch (e) {
    throw await echec(ctx, 'A', e)
  } finally {
    if (existsSync(PANNE)) unlinkSync(PANNE)
    ctx.appels = appelsDepuis(debut)
    await bctx.close()
  }
  return ctx
}

/**
 * La remise est passée, mais l'acheteur l'a reportée : « Mettre à jour le statut » (la seule action du bandeau) prend la
 * nouvelle date, et l'AO revient parmi ceux à suivre. Une date déjà passée est refusée à l'écran, rien ne part.
 */
async function remiseReportee(ctx) {
  const { page } = ctx
  const jour = (n) => new Date(Date.now() + n * 86_400_000).toLocaleDateString('fr-FR', { timeZone: 'Europe/Paris' })
  const passee = await api_(page, 'PATCH', `/api/projects/${ctx.id}`, { deadline: jour(-3).split('/').reverse().join('-'), deadline_heure: '12h00' })
  if (passee.s >= 300) throw new Echec(`remise passée : le serveur a répondu ${passee.s}`)
  await page.reload({ waitUntil: 'domcontentloaded' })
  const bandeau = page.getByText(M.remisePassee, { exact: true })
  await bandeau.waitFor({ timeout: 15_000 })
  await page.getByRole('button', { name: VERBES.dialogueStatut, exact: true }).first().click()
  const dialogue = page.getByRole('dialog', { name: VERBES.dialogueStatut })
  await dialogue.getByRole('radio', { name: nomCommence(M.reportee) }).dispatchEvent('click')
  const date = dialogue.getByLabel(M.nouvelleDate, { exact: true })
  await date.pressSequentially(jour(-1).replaceAll('/', ''))
  await date.press('Tab')
  await dialogue.getByRole('alert').waitFor({ timeout: 5_000 })      // dite à la sortie du champ
  await dialogue.getByRole('button', { name: VERBES.enregistrer, exact: true }).click()
  await page.waitForTimeout(400)
  await capturer(ctx, 'remise-reportee-date-passee')
  await date.fill('')
  await date.pressSequentially(jour(30).replaceAll('/', ''))
  await choisirStatut(ctx, M.reportee, 'remise-reportee')
  await bandeau.waitFor({ state: 'hidden', timeout: 15_000 })
  await page.getByText(nomCommence(`${REMISE.pastille}30 jours`)).first().waitFor({ timeout: 15_000 })
  await capturer(ctx, 'remise-reportee-apres')
  ctx.faits.push(`remise passée puis reportée (« ${M.reportee} ») : une date passée est refusée, la nouvelle remet l'AO parmi ceux à suivre`)
}

/** « Indiquer le résultat » (bandeau « Le dossier est déposé » de la page de l’AO) ouvre « Mettre à jour le statut ». */
async function ouvrirStatut(ctx) {
  await ctx.page.getByRole('button', { name: M.statut, exact: true }).first().click()
}
async function choisirStatut(ctx, libelle, capture) {
  const { page } = ctx
  const dialogue = page.getByRole('dialog', { name: VERBES.dialogueStatut })
  await dialogue.waitFor({ timeout: 10_000 })
  await dialogue.getByRole('radio', { name: nomCommence(libelle) }).dispatchEvent('click')
  await capturer(ctx, capture)
  const ecrit = page.waitForResponse((r) => r.request().method() === 'PATCH' && new URL(r.url()).pathname === `/api/projects/${ctx.id}`, { timeout: 15_000 })
  await dialogue.getByRole('button', { name: VERBES.enregistrer, exact: true }).click()
  if ((await ecrit).status() >= 300) throw new Echec(`statut « ${libelle} » : le serveur a refusé`)
  await dialogue.waitFor({ state: 'hidden', timeout: 15_000 })
  controlerConsole(ctx, `statut ${libelle}`)
}
/** Le bilan de l'Accueil dit ce que dit le serveur : le taux et les marchés gagnés (ligne absente quand rien n'est décidé). */
function dit(ligne, s) {
  const l = ligne.replace(/\s/g, '')
  if (!(s.projects_gagnes > 0 || s.taux_succes > 0)) return ligne === ''
  return l.includes(`${s.taux_succes}%`) && (s.projects_gagnes === 0 || l.includes(`${s.projects_gagnes}march`))
}
/** Le bilan de l'Accueil (« Taux de réussite ») : la ligne lue à l'écran, '' si elle n'y est pas. */
async function bilanAccueil(ctx, capture) {
  const { page } = ctx
  const stats = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/dashboard/stats' && r.status() === 200, { timeout: 30_000 })
  await page.goto(BASE + '/dashboard', { waitUntil: 'domcontentloaded' })
  await stats
  await page.getByRole('heading', { level: 1, name: nomCommence(TITRES_2.accueil) }).waitFor({ timeout: 30_000 })
  const coffre = page.getByRole('term').filter({ hasText: 'Coffre-fort' })
  await coffre.waitFor({ timeout: 15_000 })
  const ligne = page.getByRole('term').filter({ hasText: M.bilan }).locator('xpath=..')
  const presente = await ligne.count()
  await (presente ? ligne : coffre).scrollIntoViewIfNeeded()
  await controler(ctx, capture, { principal: false })
  if (!presente) return ''
  return (await ligne.innerText()).replace(/\s+/g, ' ')
}

/** Un fichier de l'ordinateur glissé sur une ligne (Playwright ne sait pas le faire à la souris). */
async function glisser(ligne, fichier) {
  await ligne.evaluate((el, { b64, nom }) => {
    const donnees = new DataTransfer()
    donnees.items.add(new File([Uint8Array.from(atob(b64), (c) => c.charCodeAt(0))], nom))
    for (const type of ['dragover', 'drop']) el.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: donnees }))
  }, { b64: readFileSync(fichier).toString('base64'), nom: path.basename(fichier) })
}

/** Le fichier qu'un bouton télécharge : son nom, et où il est rangé. */
async function telecharger(page, geste) {
  const [dl] = await Promise.all([page.waitForEvent('download', { timeout: 30_000 }), geste.click()])
  const f = path.join(TRAVAIL, `telecharge-${Date.now()}`)
  await dl.saveAs(f)
  return { nom: dl.suggestedFilename(), f }
}

// ── B : deux lots, chacun ses documents à remplir ───────────────────────────
async function parcoursB(nav, dossiers) {
  const { bctx, ctx } = await ouvrir(nav, ORDI)
  ctx.parcours = 'B'
  const { page } = ctx
  const debut = Date.now()
  try {
    await menage(page, `${MARQUE} deux lots`)
    await sortirDuCoffre(page, dossiers.attestation)
    await deposer(ctx, dossiers.deuxLots)
    const avant = await unites(page)
    await page.getByRole('button', { name: /^Lot 01/ }).first().click()
    await page.getByRole('button', { name: /^Lot 02/ }).first().click()
    // 1a-3 — deux petits lots lus ensemble comptent pour 1 analyse : pas de fenêtre de confirmation (elle ne s'ouvre qu'au-delà de 1).
    await capturer(ctx, 'cout-deux-lots')
    await bouton(page, M.analyserLots).click()
    const yAller = await attendreDecider(ctx)
    const apres = await unites(page)
    if (apres.analyses !== avant.analyses + 1) throw new Echec(`deux lots : analyses ${avant.analyses} → ${apres.analyses}, attendu +1`)
    await yAller.click()
    await page.waitForURL(/\/verification$/, { timeout: 30_000 })
    // L'Export du premier lot : la DPGF du lot 01.
    const lots = (await api_(page, 'GET', `/api/projects/${ctx.id}`)).corps?.lots_detectes ?? []
    const vus = []
    for (const [i, lot] of lots.slice(0, 2).entries()) {
      if (i > 0) {
        // Passer au second lot, déjà lu : sur l'écran Lots, ce lot seul coché, « Ouvrir ce lot » le rend lot en cours sans
        // le relire (aucune unité décomptée, aucun appel d'IA), puis l'Export propose sa DPGF.
        await page.goto(`${BASE}/projects/${ctx.id}/lots`, { waitUntil: 'domcontentloaded' })
        await page.getByRole('heading', { level: 1, name: TITRES.lots, exact: true }).waitFor({ timeout: 30_000 })
        const lot1 = page.getByRole('button', { name: /^Lot 01/ }).first()
        await lot1.waitFor({ timeout: 15_000 })
        if ((await lot1.getAttribute('aria-pressed')) === 'true') await lot1.click()
        const lot2 = page.getByRole('button', { name: /^Lot 02/ }).first()
        if ((await lot2.getAttribute('aria-pressed')) !== 'true') await lot2.click()
        await page.waitForTimeout(400)
        const geste = (await page.locator('[data-variante="principal"]:visible').first().innerText()).trim()
        await capturer(ctx, 'lots-second-lot')
        if (geste !== M.ouvrirLot) throw new Echec(`deux lots : le second lot, déjà lu, propose « ${geste} » au lieu de « ${M.ouvrirLot} »`)
        const unitesAvant = await unites(page)
        const appelsAvant = JSON.stringify(appelsDepuis(debut))
        await bouton(page, M.ouvrirLot, true).click()
        await page.waitForURL(/\/analysis$/, { timeout: 30_000 })
        const choisi = (await api_(page, 'GET', `/api/projects/${ctx.id}`)).corps
        if (choisi?.selected_lot !== lot.id) throw new Echec(`deux lots : « ${M.ouvrirLot} » laisse le lot en cours à ${choisi?.selected_lot}`)
        const unitesApres = await unites(page)
        if (unitesApres.analyses !== unitesAvant.analyses) throw new Echec(`deux lots : rouvrir le ${lot.nom} a décompté (${unitesAvant.analyses} → ${unitesApres.analyses})`)
        if (JSON.stringify(appelsDepuis(debut)) !== appelsAvant) throw new Echec('deux lots : rouvrir un lot a appelé l’IA')
        ctx.faits.push(`${lot.nom}, déjà lu : « ${M.ouvrirLot} » en fait le lot en cours (analyses ${unitesAvant.analyses} → ${unitesApres.analyses}, 0 appel d'IA)`)
      }
      const numero = lot.nom.match(/Lot (\d+)/)?.[1]
      vus.push(await documentsDuLot(ctx, lot, numero, i === 0 ? dossiers.dpgfRemplie : null))
    }
    if (vus.length !== 2) throw new Echec(`deux lots : ${lots.length} lot(s) repéré(s) dans le dossier, attendu 2`)
    // Une pièce que le coffre-fort n'a pas encore se dépose depuis « Choisir » : elle y entre, et la ligne la porte.
    await page.goto(`${BASE}/projects/${ctx.id}/verification`, { waitUntil: 'domcontentloaded' })
    const dialogue = await ouvrirLeCoffre(page)
    const [choix] = await Promise.all([page.waitForEvent('filechooser'), dialogue.getByRole('button', { name: M.deposerAuCoffre, exact: true }).click()])
    await choix.setFiles(dossiers.attestation)
    try { await dialogue.waitFor({ state: 'hidden', timeout: 20_000 }) } catch {
      throw new Echec(`coffre-fort : « ${M.deposerAuCoffre} » n’a pas rangé la pièce : ${(await dialogue.innerText()).slice(0, 300)}`)
    }
    const [rangee] = await auCoffre(page, dossiers.attestation)
    const liste = (await api_(page, 'GET', `/api/projects/${ctx.id}/checklist`)).corps ?? []
    if (!rangee || !liste.some((i) => i.linked_document_id === rangee.id)) throw new Echec('coffre-fort : la pièce déposée depuis « Choisir » n’est pas sur sa ligne')
    await controler(ctx, 'piece-ajoutee-au-coffre', { titre: TITRES.pieces, fil: FIL[3] })
    ctx.faits.push(`« ${M.deposerAuCoffre} » depuis « ${M.choisirPiece} » : « ${rangee.file_name} » entre au coffre-fort et rejoint sa ligne`)
    // … et sa date se donne de là : mal écrite, elle est signalée et rien ne part ; juste, la pièce est prête.
    await bouton(ligneDecennale(page), M.indiquerDate).click()
    const dates = page.getByRole('dialog', { name: M.indiquerDate, exact: true })
    const fin = dates.getByLabel(M.dateDeFin, { exact: true })
    await fin.fill('31/02/2099')
    await bouton(dates, M.enregistrer).click()
    await dates.getByText(M.dateIllisible).waitFor({ timeout: 5_000 })
    if (await fin.getAttribute('aria-invalid') !== 'true') throw new Echec('dates : le 31 février n’est pas marqué dans son champ')
    await capturer(ctx, 'date-mal-ecrite')
    await fin.fill('31/12/2099')
    await bouton(dates, M.enregistrer).click()
    await dates.waitFor({ state: 'hidden', timeout: 15_000 })
    await ligneDecennale(page).getByText(`${M.pretJusquAu}31/12/2099`).waitFor({ timeout: 15_000 })
    await controler(ctx, 'piece-datee', { titre: TITRES.pieces, fil: FIL[3] })
    ctx.faits.push(`« ${M.indiquerDate} » : le 31/02/2099 est refusé, le 31/12/2099 rend la pièce prête`)
    ctx.faits.push(`deux lots lus d'un coup (analyses ${avant.analyses} → ${apres.analyses}) ; ${vus.join(' ; ')}`)
  } catch (e) {
    throw await echec(ctx, 'B', e)
  } finally {
    ctx.appels = appelsDepuis(debut)
    await bctx.close()
  }
  return ctx
}

/** Les documents à remplir d'un lot : une ligne chacun, la trame de CE lot, telle que l'acheteur l'a remise ; ce qui y est déposé n'est que là. */
async function documentsDuLot(ctx, lot, numero, remplie) {
  const { page } = ctx
  const lignes = async () => ((await api_(page, 'GET', `/api/projects/${ctx.id}/checklist`)).corps ?? []).filter((l) => l.template_project_doc_id)
  const ligne = (id) => page.locator(`[data-piece="${id}"]`)
  await page.goto(`${BASE}/projects/${ctx.id}/verification`, { waitUntil: 'domcontentloaded' })
  await controler(ctx, `pieces-${lot.id}`, { titre: TITRES.pieces, fil: FIL[3] })
  const aRemplir = await lignes()
  const types = aRemplir.map((l) => l.document_type_required).sort().join(', ')
  if (types !== 'acte_engagement_template, dpgf_template') throw new Echec(`${lot.nom} : documents à remplir « ${types} », attendu un acte d’engagement et une DPGF`)
  const trames = []
  for (const l of aRemplir) {
    await ligne(l.id).getByText(`Lot ${Number(numero)}`, { exact: true }).waitFor({ timeout: 10_000 })
    const { nom, f } = await telecharger(page, ligne(l.id).getByRole('button', { name: nomCommence(M.trame) }))
    if (!nom.includes(`Lot ${numero}`) || !/\.(docx|xlsx)$/.test(nom)) throw new Echec(`${lot.nom} : la trame téléchargée est « ${nom} »`)
    // Le fichier est celui de l'acheteur (un Word, un tableur), pas sa copie en PDF : son contenu nomme le lot.
    const contenu = spawnSync('python3', ['-I', '-c', 'import sys,zipfile;z=zipfile.ZipFile(sys.argv[1]);print("".join(z.read(n).decode("utf8","ignore") for n in z.namelist() if n.endswith(("document.xml","workbook.xml"))))', f], { encoding: 'utf8' }).stdout
    if (!contenu.includes(`Lot ${numero}`)) throw new Echec(`${lot.nom} : la trame « ${nom} » n’est pas celle de ce lot`)
    trames.push(nom)
  }
  const prix = aRemplir.find((l) => l.document_type_required === 'dpgf_template')
  if (remplie) {
    await glisser(ligne(prix.id), remplie)
    await ligne(prix.id).getByText(M.tableauVerifie, { exact: true }).waitFor({ timeout: 20_000 })
    await ligne(prix.id).getByText(path.basename(remplie), { exact: true }).waitFor({ timeout: 5_000 })
    await ligne(prix.id).scrollIntoViewIfNeeded()
    await capturer(ctx, `tableau-depose-${lot.id}`)
  }
  // Déposer : la même ligne, le même état ; le dossier à télécharger contient ce qui est déposé sur les lignes de CE lot, rien d'autre.
  const detail = page.waitForResponse((r) => new URL(r.url()).pathname.endsWith('/export/detail') && r.status() === 200, { timeout: 30_000 })
  await page.goto(`${BASE}/projects/${ctx.id}/export`, { waitUntil: 'domcontentloaded' })
  const contenu = (await (await detail).json()).pieces_zip.map((p) => p.nom)
  await controler(ctx, `export-${lot.id}`, { titre: TITRES.export, fil: FIL[6] })
  await ligne(prix.id).getByText(remplie ? M.tableauVerifie : M.tableauARemplir, { exact: true }).waitFor({ timeout: 10_000 })
  await ligne(prix.id).scrollIntoViewIfNeeded()
  await capturer(ctx, `dpgf-${lot.id}`)
  if (contenu.length !== (remplie ? 1 : 0)) throw new Echec(`${lot.nom} : le dossier contiendrait « ${contenu.join(' ; ')} »`)
  if (!remplie) return `${lot.nom} : ses trames « ${trames.join(' », « ')} », rien du premier lot dans son dossier`
  // Retiré, le tableau est de nouveau à remplir, et le dossier est vide.
  await ligne(prix.id).getByRole('button', { name: nomCommence(M.autresActions) }).click()
  await page.getByRole('menuitem', { name: M.retirerDepot, exact: true }).click()
  const question = page.getByRole('alertdialog').or(page.getByRole('dialog'))
  await question.getByText(path.basename(remplie), { exact: false }).first().waitFor({ timeout: 5_000 })
  await capturer(ctx, `retirer-${lot.id}`)
  await question.getByRole('button', { name: M.retirer, exact: true }).click()
  await ligne(prix.id).getByText(M.tableauARemplir, { exact: true }).waitFor({ timeout: 15_000 })
  // Déposé de nouveau, par le bouton cette fois : le lot suivant ne doit rien en montrer.
  const [choix] = await Promise.all([page.waitForEvent('filechooser'), ligne(prix.id).getByRole('button', { name: nomCommence(M.deposerTableau) }).click()])
  await choix.setFiles(remplie)
  await ligne(prix.id).getByText(M.tableauVerifie, { exact: true }).waitFor({ timeout: 20_000 })
  controlerConsole(ctx, `documents ${lot.id}`)
  return `${lot.nom} : ses trames « ${trames.join(' », « ')} » ; tableau rempli glissé sur sa ligne, vérifié, seul dans le dossier, retiré puis redéposé`
}

// ── C : quota du mois épuisé → mur d'abonnement, rien décompté, rien envoyé à l'IA ──
async function parcoursC(nav, dossiers, largeur) {
  const { bctx, ctx } = await ouvrir(nav, largeur)
  ctx.parcours = 'C'
  const { page } = ctx
  const debut = Date.now()
  try {
    await menage(page)
    const avant = await unites(page)
    if (!(avant.analyses >= 5)) throw new Echec(`quota : l'organisation de test n'est pas épuisée (${avant.analyses} analyses)`)
    await deposer(ctx, largeur.tel ? dossiers.quotaTel : dossiers.quota)
    await page.getByRole('button', { name: /^Lot 01/ }).first().click()
    const appelsAvant = appelsDepuis(debut)
    await bouton(page, VERBES.analyserLot).click()
    const mur = page.getByRole('dialog', { name: M.murAbonnement })
    await mur.waitFor({ timeout: 30_000 })
    await page.waitForTimeout(1500)
    await controler(ctx, 'mur-abonnement', { principal: false, attendues: CONSOLE_ATTENDUES.quota })
    const apres = await unites(page)
    if (apres.analyses !== avant.analyses) throw new Echec(`quota : analyses ${avant.analyses} → ${apres.analyses} : une unité a été décomptée`)
    const appels = appelsDepuis(debut)
    if (JSON.stringify(appels) !== JSON.stringify(appelsAvant)) throw new Echec(`quota : des appels sont partis à l'IA : ${JSON.stringify(appels)}`)
    const p = (await api_(page, 'GET', `/api/projects/${ctx.id}`)).corps
    if (['analyzing', 'analyzed'].includes(p?.processing_status) || p?.status === 'analyzed') throw new Echec(`quota : l'AO est parti en lecture (${p?.processing_status})`)
    ctx.faits.push(`quota épuisé (${avant.analyses} analyses sur 5, Essentiel) : « ${M.murAbonnement} » s'ouvre, analyses ${avant.analyses} → ${apres.analyses}, 0 appel d'IA`)
    // L'organisation est déjà en Essentiel : son offre est marquée « Votre offre », sans bouton ; les autres passent par le
    // portail de paiement (le serveur refuse une seconde souscription à une offre payante). Rien n'est cliqué (Stripe).
    const choisir = await mur.getByRole('button', { name: /^Choisir / }).count()
    if (choisir) throw new Echec(`mur d’abonnement d’une organisation en Essentiel : ${choisir} bouton(s) « Choisir … » (paiement refusé par le serveur)`)
    if ((await mur.getByText(M.votreOffre, { exact: true }).count()) !== 1) throw new Echec(`mur d’abonnement : « ${M.votreOffre} » n’est pas marqué une fois`)
    const passer = await mur.getByRole('button', { name: new RegExp(`^${M.passerA}`) }).count()
    if (passer !== 2) throw new Echec(`mur d’abonnement : ${passer} bouton(s) « ${M.passerA}… », attendu 2 (Pro, Business)`)
    ctx.faits.push(`mur d'une organisation en Essentiel : « ${M.votreOffre} » sans bouton, 2 « ${M.passerA}… » (portail de paiement)`)
    await page.keyboard.press('Escape')
    await mur.waitFor({ state: 'hidden', timeout: 10_000 })
    controlerConsole(ctx, 'mur fermé', CONSOLE_ATTENDUES.quota)
  } catch (e) {
    throw await echec(ctx, 'C', e)
  } finally {
    ctx.appels = appelsDepuis(debut)
    await bctx.close()
  }
  return ctx
}

// ── D : « Supprimer mon compte » sans abonnement : le dialogue et son message (non confirmé : la suppression appelle Clerk) ──
async function parcoursD(nav) {
  const { bctx, ctx } = await ouvrir(nav, ORDI)
  ctx.parcours = 'D'
  const { page } = ctx
  try {
    const moi = (await api_(page, 'GET', '/api/auth/me')).corps
    if (!String(moi?.organization?.name || '').startsWith('E2E2')) throw new Echec(`suppression : le compte n'est pas sur l'organisation de test (${moi?.organization?.name})`)
    const apercu = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/users/me/suppression', { timeout: 15_000 })
    await page.goto(BASE + '/settings', { waitUntil: 'domcontentloaded' })
    await controler(ctx, 'parametres', { titre: TITRES_2.parametres, principal: false })
    const supprimer = bouton(page, M.supprimerCompte, true)
    await supprimer.scrollIntoViewIfNeeded()
    let suppressions = 0
    page.on('request', (r) => { if (r.method() === 'DELETE' && new URL(r.url()).pathname === '/api/users/me') suppressions += 1 })
    await supprimer.click()
    const lu = await apercu
    const corps = await lu.json()
    if (lu.status() !== 200 || corps.immediate !== true) throw new Echec(`suppression : l'aperçu dit ${lu.status()} ${JSON.stringify(corps)}, attendu une suppression immédiate (aucun abonnement)`)
    const dialogue = page.getByRole('alertdialog', { name: M.dialogueSuppression }).or(page.getByRole('dialog', { name: M.dialogueSuppression }))
    await dialogue.waitFor({ timeout: 10_000 })
    await dialogue.getByText(M.suppressionImmediate, { exact: false }).waitFor({ timeout: 5_000 })
    await dialogue.getByRole('button', { name: M.confirmerSuppression, exact: true }).waitFor({ timeout: 5_000 })
    await controler(ctx, 'suppression-dialogue', { principal: false })
    await dialogue.getByRole('button', { name: M.annuler, exact: true }).click()
    await dialogue.waitFor({ state: 'hidden', timeout: 10_000 })
    const encore = await api_(page, 'GET', '/api/auth/me')
    if (encore.s !== 200 || suppressions) throw new Echec('suppression : le compte a été touché alors que le dialogue a été annulé')
    ctx.faits.push(`« ${M.supprimerCompte} » (organisation de test, sans abonnement) : « ${M.dialogueSuppression} », suppression immédiate annoncée, « ${M.confirmerSuppression} » proposé, NON confirmé (la suppression appelle Clerk), annulé : compte intact`)
  } catch (e) {
    throw await echec(ctx, 'D', e)
  } finally {
    await bctx.close()
  }
  return ctx
}

// ── E : treize pièces séparées, un serveur qui fait patienter → toutes reçues, les lots repérés après leur lecture ──
async function parcoursE(nav, dossiers) {
  const { bctx, ctx } = await ouvrir(nav, ORDI)
  ctx.parcours = 'E'
  const { page } = ctx
  const debut = Date.now()
  try {
    await menage(page, `${MARQUE} pieces separees`)
    // Au 7e envoi, la réponse d'une limite atteinte, avec l'attente demandée par le serveur.
    let envois = 0
    await page.route(/\/api\/projects\/[0-9a-f-]{36}\/documents$/, async (route) => {
      if (route.request().method() !== 'POST' || ++envois !== 7) return route.continue()
      return route.fulfill({ status: 429, headers: { 'retry-after': '4' }, json: { detail: M.patienter } })
    })
    await page.goto(BASE + '/projects/new', { waitUntil: 'domcontentloaded' })
    await controler(ctx, 'nouveau', { titre: TITRES.nouveau, principal: false })
    const [choix] = await Promise.all([page.waitForEvent('filechooser'), bouton(page, VERBES.zoneDepot).click()])
    await choix.setFiles(dossiers.separees)
    await page.waitForURL(/\/projects\/[0-9a-f-]{36}\/upload/, { timeout: 60_000 })
    ctx.id = page.url().match(/projects\/([0-9a-f-]{36})/)[1]
    await page.getByText(M.repriseEnvoi).first().waitFor({ timeout: 30_000 })
    await capturer(ctx, 'patience')
    // Sans quitter l'écran de dépôt : les lots n'y sont dits qu'une fois le règlement lu.
    await page.getByText(M.deuxLotsReperes).first().waitFor({ timeout: 60_000 })
    const pieces = (await api_(page, 'GET', `/api/projects/${ctx.id}/documents`)).corps ?? []
    if (pieces.length !== dossiers.separees.length) throw new Echec(`pièces séparées : ${pieces.length} reçues sur ${dossiers.separees.length}`)
    await controler(ctx, 'depot', { titre: TITRES.depot, fil: FIL[0], attendues: CONSOLE_ATTENDUES.patience })
    await dossierModifie(ctx, dossiers.modifiees, pieces)
    await suivant(ctx, FIL[1])
    await page.waitForURL(/\/lots$/, { timeout: 30_000 })
    await premierLot(page).waitFor({ timeout: 30_000 })
    await controler(ctx, 'lots', { titre: TITRES.lots, fil: FIL[1], attendues: CONSOLE_ATTENDUES.patience })
    ctx.faits.push(`${pieces.length} pièces déposées d'un coup en ${envois} envois (un refus « patientez », repris seul) ; deux lots repérés après la lecture du règlement`)
    await reglementCorrige(ctx, dossiers.reglementCorrige)
    await additifRecu(ctx, dossiers.additif)
  } catch (e) {
    throw await echec(ctx, 'E', e)
  } finally {
    ctx.appels = appelsDepuis(debut)
    await bctx.close()
  }
  return ctx
}

/** L'acheteur modifie une pièce : on redépose le tout. Ce qui n'a pas changé n'entre pas deux fois, et l'écran propose de remplacer l'ancienne. */
async function dossierModifie(ctx, fichiers, avant) {
  const { page } = ctx
  const [choix] = await Promise.all([page.waitForEvent('filechooser'), bouton(page, M.ajouterFichiers).click()])
  await choix.setFiles(fichiers)
  await page.getByText(M.dejaAuDossier).first().waitFor({ timeout: 30_000 })
  await page.getByRole('heading', { name: M.questionRemplacer, exact: true }).waitFor({ timeout: 30_000 })
  await controler(ctx, 'dossier-modifie', { titre: TITRES.depot, fil: FIL[0], attendues: CONSOLE_ATTENDUES.patience })
  await page.getByRole('button', { name: nomCommence(M.remplacerAncienne) }).click()
  await page.getByRole('heading', { name: M.questionRemplacer, exact: true }).waitFor({ state: 'hidden', timeout: 15_000 })
  const apres = (await api_(page, 'GET', `/api/projects/${ctx.id}/documents`)).corps ?? []
  const noms = (pieces) => pieces.map((p) => p.file_name).sort().join('\n')
  const changees = apres.filter((p) => !avant.some((a) => a.id === p.id))
  if (noms(apres) !== noms(avant) || changees.length !== 1) throw new Echec(`dossier modifié : ${changees.length} pièce(s) changée(s), attendu une\n${noms(apres)}`)
  await capturer(ctx, 'piece-remplacee')
  ctx.faits.push(`dossier redéposé : ${fichiers.length - 1} pièces déjà là n'entrent pas deux fois, « ${changees[0].file_name} » modifiée remplace l'ancienne`)
}

const joursRestants = async (page) => Number((await page.getByText(nomCommence(REMISE.pastille)).first().innerText()).match(/\d+/)[0])
const confirmees = async ({ page, id }) => (await api_(page, 'GET', `/api/projects/${id}/compliance`)).corps
  .filter((e) => e.status === 'couvert').map((e) => e.exigence_text).sort().join(' ; ')

/** Le lot 1 analysé, l'acheteur reporte sa remise d'une semaine : l'écran nomme la pièce, une nouvelle analyse relit le règlement. */
async function reglementCorrige(ctx, reglement) {
  const { page } = ctx
  await premierLot(page).click()
  await bouton(page, VERBES.analyserLot).click()
  await attendreDecider(ctx)
  await api_(page, 'POST', `/api/projects/${ctx.id}/compliance/confirmer-groupe`, { groupe: 'candidature' })
  const [remise, avant] = [await joursRestants(page), await confirmees(ctx)]
  if (!avant) throw new Echec('règlement corrigé : aucune exigence de candidature confirmée')

  await etape(page, FIL[0]).click()
  const [choix] = await Promise.all([page.waitForEvent('filechooser'), bouton(page, M.ajouterFichiers).click()])
  await choix.setFiles(reglement)
  await page.getByRole('button', { name: nomCommence(M.remplacerAncienne) }).click({ timeout: 30_000 })
  const message = page.locator('[data-dossier-modifie]')
  await message.getByText(M.dossierChange, { exact: true }).waitFor({ timeout: 30_000 })
  await message.getByText(`${M.nouvelleVersion}${path.basename(reglement)}.`, { exact: true }).waitFor({ timeout: 5_000 })
  await etape(page, FIL[2]).click()
  await controler(ctx, 'decider-dossier-modifie', { titre: TITRES.decider, fil: FIL[2], attendues: CONSOLE_ATTENDUES.patience })

  await message.getByRole('link', { name: M.analyserDeNouveau, exact: true }).click()
  await page.waitForURL(/\/lots$/, { timeout: 15_000 })
  await page.getByText(M.dossierModifie, { exact: true }).first().waitFor({ timeout: 10_000 })
  await controler(ctx, 'lots-dossier-modifie', { titre: TITRES.lots, fil: FIL[1] })
  await bouton(page, M.analyserDeNouveau, true).click()
  await attendreDecider(ctx)
  await message.waitFor({ state: 'hidden', timeout: 10_000 })
  const [apres, gardees] = [await joursRestants(page), await confirmees(ctx)]
  if (apres !== remise + 7) throw new Echec(`règlement corrigé : « ${REMISE.pastille}${apres} jours » après la nouvelle analyse, attendu ${remise + 7}`)
  if (gardees !== avant) throw new Echec(`règlement corrigé : exigences confirmées « ${gardees} », attendu « ${avant} »`)
  ctx.faits.push(`règlement corrigé : l'écran le nomme à chaque étape, la nouvelle analyse passe la remise de ${remise} à ${remise + 7} jours et garde ${avant.split(' ; ').length} exigences confirmées`)
}

/** L'acheteur publie un additif : lui seul est lu, il l'emporte sur le règlement, et l'écran dit ce qu'il change. */
async function additifRecu(ctx, additif) {
  const { page } = ctx
  const [remise, avant] = [await joursRestants(page), await confirmees(ctx)]
  await etape(page, FIL[0]).click()
  const [choix] = await Promise.all([page.waitForEvent('filechooser'), bouton(page, M.ajouterFichiers).click()])
  // Par son contenu : Chromium ne lit pas « n° » dans un chemin quand la machine n'est pas en UTF-8, et le fichier se perdrait sans un mot.
  await choix.setFiles({ name: path.basename(additif), mimeType: 'application/pdf', buffer: readFileSync(additif) })
  const message = page.locator('[data-dossier-modifie]')
  await message.getByText(`${M.pieceAjoutee}${path.basename(additif)}.`, { exact: true }).waitFor({ timeout: 30_000 })
  await controler(ctx, 'additif-depose', { titre: TITRES.depot, fil: FIL[0], attendues: CONSOLE_ATTENDUES.patience })
  await message.getByRole('link', { name: M.analyserDeNouveau, exact: true }).click()
  await page.waitForURL(/\/lots$/, { timeout: 15_000 })
  const debut = Date.now()
  await bouton(page, M.analyserDeNouveau, true).click()
  await attendreDecider(ctx)
  const appels = appelsDepuis(debut)
  if (appels['analyse-passe1'] !== 1 || appels['analyse-passe2'] !== 1) throw new Echec(`additif : ${JSON.stringify(appels)}, attendu un appel par passe : le reste du dossier a été relu`)

  const [apres, gardees] = [await joursRestants(page), await confirmees(ctx)]
  if (apres !== remise + 7) throw new Echec(`additif : « ${REMISE.pastille}${apres} jours » après la nouvelle analyse, attendu ${remise + 7}`)
  if (gardees !== avant) throw new Echec(`additif : exigences confirmées « ${gardees} », attendu « ${avant} »`)
  const changements = page.locator('section', { has: page.getByRole('heading', { name: M.changementsAcheteur, exact: true }) })
  await changements.locator('[data-fait="exigences"]').waitFor({ timeout: 10_000 })
  const dits = (await changements.locator('[data-fait]').allInnerTexts()).map((t) => t.replace(/\s+/g, ' '))
  const attendus = [/^Remise des offres .* · 17 h Avant : /, /^Pénalités de retard 1\/1000 .*Avant : 1\/3000 /, /^Exigences 1 exigence ajoutée par « Additif n°1\.pdf »/]
  if (dits.length !== attendus.length || !attendus.every((a, i) => a.test(dits[i]))) throw new Echec(`additif : l'écran dit\n${dits.join('\n')}`)
  await changements.scrollIntoViewIfNeeded()
  await controler(ctx, 'changements-acheteur', { titre: TITRES.decider, fil: FIL[2] })

  // Le passage d'un fait se cherche au clic, dans la pièce qui le dit.
  await changements.locator('[data-fait="penalites_retard"]').getByRole('button', { name: M.voirDansLeDossier, exact: true }).click()
  const extrait = page.getByRole('dialog', { name: path.basename(additif), exact: true })
  await extrait.getByText(`${M.texteExact}${path.basename(additif)}`, { exact: true }).waitFor({ timeout: 30_000 })
  const surligne = (await extrait.locator('mark').innerText()).replace(/\s+/g, ' ')
  if (!surligne.includes('pénalités de retard sont portées à 1/1000 du montant du marché')) throw new Echec(`additif : passage surligné « ${surligne} »`)
  await controler(ctx, 'passage-de-l-additif', { titre: TITRES.decider, fil: FIL[2] })
  await extrait.getByRole('button', { name: M.fermerExtrait, exact: true }).click()
  ctx.faits.push(`additif : lui seul est lu (un appel par passe), la remise passe de ${remise} à ${apres} jours, l'écran dit les pénalités d'avant et l'exigence ajoutée, et surligne la clause dans la pièce`)
}

// ── F : deux lots menés ensemble ─────────────────────────────────────────────
async function parcoursF(nav, dossiers) {
  const { bctx, ctx } = await ouvrir(nav, ORDI)
  ctx.parcours = 'F'
  const { page } = ctx
  const debut = Date.now()
  try {
    await menage(page, `${MARQUE} lots ensemble`)
    await deposer(ctx, dossiers.lotsEnsemble)
    const avant = await unites(page)
    await page.getByRole('button', { name: /^Lot 01/ }).first().click()
    await bouton(page, VERBES.analyserLot).click()
    await (await attendreDecider(ctx)).click()
    await page.waitForURL(/\/verification$/, { timeout: 30_000 })
    await suivant(ctx, FIL[4])
    const [lot1, lot2] = (await api_(page, 'GET', `/api/projects/${ctx.id}`)).corps.lots_detectes

    // Une partie du plan renommée, l'écran quitté aussitôt : le nom est gardé.
    const titre = page.getByRole('textbox', { name: nomCommence(M.titreDePartie) }).first()
    await titre.waitFor({ timeout: 30_000 })
    const TITRE_DU_LOT_1 = 'Nos moyens sur le gros œuvre'
    await titre.fill(TITRE_DU_LOT_1)
    await etape(page, FIL[1]).click()
    await page.waitForURL(/\/lots$/, { timeout: 30_000 })
    await jusqua('le nouveau nom de la partie est enregistré', async () => (await plan(ctx, lot1)).includes(TITRE_DU_LOT_1))

    await second(ctx, lot2)
    await pendantLAnalyse(ctx, lot1, lot2, titre, TITRE_DU_LOT_1)
    await pendantLaRedaction(ctx, lot1, lot2, titre, TITRE_DU_LOT_1)
    const phrase = await unCollegueOuvreLAutreLot(ctx, lot1, lot2)
    await redigerLeLot(ctx)
    const apres = await unites(page)
    if (apres.analyses !== avant.analyses + 2 || apres.memoires !== avant.memoires + 2) {
      throw new Echec(`deux lots : analyses ${avant.analyses} → ${apres.analyses}, mémoires ${avant.memoires} → ${apres.memoires}, attendu +2 et +2`)
    }
    if ((await texteDuMemoire(ctx, lot2)).includes(phrase)) throw new Echec('deux lots : la phrase tapée dans le mémoire du lot 1 est dans celui du lot 2')
    await deuxFichiersWord(ctx, lot1, lot2, phrase)
    await citesPartout(ctx, lot1, lot2)
    await menuAuTelephone(nav, ctx, lot1, lot2)
    ctx.faits.push(`deux lots, deux analyses, deux mémoires (analyses ${avant.analyses} → ${apres.analyses}, mémoires ${avant.memoires} → ${apres.memoires})`)
  } catch (e) {
    throw await echec(ctx, 'F', e)
  } finally {
    if (existsSync(ATTENTE)) unlinkSync(ATTENTE)
    ctx.appels = appelsDepuis(debut)
    await bctx.close()
  }
  return ctx
}

/** Un rond du fil des étapes. */
const etape = (page, nom) => page.getByRole('navigation', { name: NOM_FIL }).getByRole('button', { name: nomCommence(nom) })
const plan = async (ctx, lot) => (await api_(ctx.page, 'GET', `/api/projects/${ctx.id}/plan-memoire?lot=${lot.id}`)).corps.parties.map((p) => p.titre)
const texteDuMemoire = async (ctx, lot) => JSON.stringify((await api_(ctx.page, 'GET', `/api/projects/${ctx.id}/memoire?lot=${lot.id}`)).corps)
/** Le nom du lot ouvert, dans la ligne de contexte : il ouvre la liste des lots. */
const nomDuLot = (page, lot) => page.getByRole('button', { name: new RegExp(`^${lot ? echapper(lot.nom) : ''}.*${M.changerDeLot}$`) })

async function jusqua(quoi, vrai, secondes = 10) {
  for (let i = 0; i < secondes * 4; i++) { if (await vrai()) return; await new Promise((r) => setTimeout(r, 250)) }
  throw new Echec(`deux lots : ${quoi} (attendu ${secondes} s)`)
}

/** Passe à un lot par le menu ouvert depuis le nom du lot affiché, qui dit où en est chacun. */
async function passerAuLot(ctx, lot, etat, capture) {
  const { page } = ctx
  await nomDuLot(page).click()
  const rangee = page.getByRole('menuitem', { name: nomCommence(lot.nom) })
  await rangee.getByText(etat, { exact: true }).waitFor({ timeout: 10_000 })
  if (capture) await capturer(ctx, capture)
  await rangee.click()
  await nomDuLot(page, lot).waitFor({ timeout: 15_000 })
}

/** Le second lot se coche seul (le lot ouvert lui laisse la place), son coût s'annonce et se confirme sans quitter l'écran. */
async function second(ctx, lot2) {
  const { page } = ctx
  // Deux analyses annoncées pour ce lot (réponse posée par le test) : le serveur, lui, en compte une, et le dit au lancement.
  const estimation = /\/analyze\/estimation$/
  await page.route(estimation, (route) => route.fulfill({
    json: { unites: 2, solde: 25, limite: 30, offre: 'pro', confirmation_requise: true, suffisant: true, depasse_plafond_dur: false },
  }))
  await page.getByRole('button', { name: nomCommence(lot2.nom.slice(0, 6)) }).first().click()
  await bouton(page, VERBES.analyserLot).click()
  const cout = page.getByRole('alertdialog', { name: M.dialogueCout }).or(page.getByRole('dialog', { name: M.dialogueCout }))
  await cout.waitFor({ timeout: 15_000 })
  await page.waitForTimeout(1000)
  if (!page.url().endsWith('/lots')) throw new Echec('deux lots : l’écran des lots se quitte avant que le coût du second soit confirmé')
  await controler(ctx, 'cout-du-second-lot', { principal: false })
  await page.unroute(estimation)
  writeFileSync(ATTENTE, 'analyse')
  await bouton(cout, M.lancerDeux, true).click()
  await bouton(cout, M.lancerUne, true).click({ timeout: 15_000 })
  await page.waitForURL(/\/analysis$/, { timeout: 30_000 })
  await nomDuLot(page, lot2).waitFor({ timeout: 15_000 })
  await controler(ctx, 'second-lot-en-analyse', { titre: TITRES.decider, fil: FIL[2], principal: false, attendues: CONSOLE_ATTENDUES.coutChange })
  ctx.faits.push('second lot : son coût s’annonce et se confirme sur l’écran des lots ; le serveur en compte moins que confirmé, l’écran redemande')
}

/** Synorix analyse le lot 2 : le lot 1 reste ouvert à tout, sauf à une rédaction, et l'écran dit pourquoi. */
async function pendantLAnalyse(ctx, lot1, lot2, titre, titreDuLot1) {
  const { page } = ctx
  await passerAuLot(ctx, lot1, M.lotAnalyse, 'menu-pendant-l-analyse')
  const pastille = page.getByText(new RegExp(`\\s:\\s${M.analyseEnCours}$`))
  await pastille.waitFor({ timeout: 10_000 })
  await etape(page, FIL[4]).click()
  await titre.waitFor({ timeout: 30_000 })
  if (await titre.inputValue() !== titreDuLot1) throw new Echec(`deux lots : le plan du lot 1 affiche « ${await titre.inputValue()} », attendu « ${titreDuLot1} »`)
  await versRediger(ctx)
  await page.getByText(nomCommence(M.synorixAnalyse.trim())).waitFor({ timeout: 10_000 })
  if (await bouton(page, VERBES.rediger, true).isEnabled()) throw new Echec('deux lots : « Rédiger le mémoire » reste cliquable pendant l’analyse de l’autre lot')
  await controler(ctx, 'rediger-attend-l-analyse', { titre: TITRES.rediger, fil: FIL[5] })
  unlinkSync(ATTENTE)
  await page.getByText(`${M.finAnalyse}« ${lot2.nom} ».`).waitFor({ timeout: ATTENTE_IA })
  await pastille.waitFor({ state: 'hidden', timeout: 10_000 })
  await capturer(ctx, 'analyse-finie-ailleurs')
  ctx.faits.push('pendant l’analyse du lot 2 : le plan du lot 1 se valide, « Rédiger » dit qu’il attend ; la fin est annoncée sur l’écran du lot 1')
}

/** Synorix rédige le lot 1 : on passe au lot 2, on prépare le sien, et la fin s'annonce là où l'on est. */
async function pendantLaRedaction(ctx, lot1, lot2, titre, titreDuLot1) {
  const { page } = ctx
  writeFileSync(ATTENTE, 'redaction')
  await bouton(page, VERBES.rediger, true).click()
  const attente = page.getByRole('dialog', { name: M.attenteRedaction })
  await attente.waitFor({ timeout: 30_000 })
  await capturer(ctx, 'redaction-en-attente')
  await bouton(attente, M.passerAutreLot, true).click()
  await page.waitForURL(/\/lots$/, { timeout: 15_000 })
  await page.getByText(nomCommence(M.synorixRedige.trim())).waitFor({ timeout: 10_000 })
  await page.getByRole('button', { name: nomCommence(lot2.nom.slice(0, 6)) }).first().click()
  await controler(ctx, 'lots-pendant-la-redaction', { titre: TITRES.lots, fil: FIL[1] })
  await bouton(page, M.ouvrirLot, true).click()
  await (await attendreDecider(ctx)).click()
  const pastille = page.getByText(new RegExp(`\\s:\\s${M.redactionEnCours}$`))
  await pastille.waitFor({ timeout: 10_000 })
  await page.waitForURL(/\/verification$/, { timeout: 30_000 })
  await suivant(ctx, FIL[4])
  await titre.waitFor({ timeout: 30_000 })
  if ((await plan(ctx, lot2)).includes(titreDuLot1) || await titre.inputValue() === titreDuLot1) throw new Echec('deux lots : le plan du lot 2 a pris le titre du lot 1')
  await versRediger(ctx)
  await controler(ctx, 'rediger-attend-la-redaction', { titre: TITRES.rediger, fil: FIL[5] })
  unlinkSync(ATTENTE)
  await page.getByText(`${M.finRedaction}« ${lot1.nom} ».`).waitFor({ timeout: ATTENTE_IA })
  await pastille.waitFor({ state: 'hidden', timeout: 10_000 })
  await capturer(ctx, 'redaction-finie-ailleurs')
  ctx.faits.push('pendant la rédaction du lot 1 : « Passer à un autre lot », le lot 2 s’ouvre sans être relu et son plan se valide ; la fin est annoncée')
}

/** Le plan se valide, puis l'écran Rédiger avec ses deux champs remplis. */
async function versRediger(ctx) {
  const { page } = ctx
  await bouton(page, VERBES.validerPlan, true).click()
  await bouton(page, VERBES.rediger, true).click()
  await page.waitForURL(/\/memoire$/, { timeout: 30_000 })
  await page.getByLabel(CHAMPS_MEMOIRE.ouvriers).fill('4')
  await page.getByLabel(CHAMPS_MEMOIRE.delai).fill('6 mois')
}

async function redigerLeLot(ctx) {
  const { page } = ctx
  await page.getByLabel(CHAMPS_MEMOIRE.ouvriers).fill('4')
  await page.getByLabel(CHAMPS_MEMOIRE.delai).fill('6 mois')
  await bouton(page, VERBES.rediger, true).click()
  await bouton(page, VERBES.passerExport, true).waitFor({ timeout: ATTENTE_IA })
}

/** On écrit dans le mémoire du lot 1 ; un collègue ouvre le lot 2 : l'écran le suit, la phrase va dans le lot 1. */
async function unCollegueOuvreLAutreLot(ctx, lot1, lot2) {
  const { page } = ctx
  await passerAuLot(ctx, lot1, M.memoireRedige, 'menu-memoire-redige')
  await bouton(page, VERBES.modifierTexte).click()
  const editeur = page.getByRole('dialog', { name: VERBES.editeur })
  const bloc = editeur.getByRole('textbox').nth(1)
  await bloc.click()
  await page.keyboard.press('End')
  const phrase = `Phrase du lot 1 ${Date.now()}.`
  await page.keyboard.insertText(` ${phrase}`)
  await page.evaluate(async ({ id, lot }) => {
    const jeton = await window.Clerk.session.getToken()
    await fetch(`/api/projects/${id}/lots/select`, {
      method: 'POST', headers: { Authorization: `Bearer ${jeton}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ lot_id: lot }),
    })
    window.dispatchEvent(new Event('visibilitychange'))     // on revient sur l'onglet : l'AO se relit
  }, { id: ctx.id, lot: lot2.id })
  await page.getByText(`${M.autreLotOuvert}« ${lot2.nom} ».`).waitFor({ timeout: 15_000 })
  await page.getByText(M.modificationsGardees).waitFor({ timeout: 15_000 })
  await editeur.waitFor({ state: 'hidden', timeout: 10_000 })
  await nomDuLot(page, lot2).waitFor({ timeout: 10_000 })
  await controler(ctx, 'un-collegue-ouvre-l-autre-lot', { titre: TITRES.rediger, fil: FIL[5] })
  if (!(await texteDuMemoire(ctx, lot1)).includes(phrase)) throw new Echec('deux lots : la phrase tapée quand un collègue a ouvert l’autre lot n’est pas dans le mémoire du lot 1')
  ctx.faits.push('un collègue ouvre le lot 2 pendant qu’on écrit dans le mémoire du lot 1 : l’écran le dit, la phrase est gardée dans le lot 1')
  return phrase
}

/** Le Word de chaque lot porte son nom, et le texte de son mémoire. */
async function deuxFichiersWord(ctx, lot1, lot2, phrase) {
  const { page } = ctx
  await bouton(page, VERBES.passerExport, true).click()
  await page.waitForURL(/\/export$/, { timeout: 30_000 })
  await controler(ctx, 'export-du-lot-2', { titre: TITRES.export, fil: FIL[6] })
  const second = await telecharger(page, bouton(page, VERBES.memoireWord, true))
  await passerAuLot(ctx, lot1, M.memoireRedige)
  await controler(ctx, 'export-du-lot-1', { titre: TITRES.export, fil: FIL[6] })
  const premier = await telecharger(page, bouton(page, VERBES.memoireWord, true))
  const porte = ({ nom, f }, lot) => {
    const xml = spawnSync('python3', ['-I', '-c', 'import sys,zipfile,re;print(re.sub(r"<[^>]+>","",zipfile.ZipFile(sys.argv[1]).read("word/document.xml").decode()))', f], { encoding: 'utf8' }).stdout
    if (!nom.includes(lot.nom.slice(0, 6).replace(' ', '_'))) throw new Echec(`deux lots : le Word du ${lot.nom} s’appelle « ${nom} »`)
    return xml.includes(phrase)
  }
  if (!porte(premier, lot1) || porte(second, lot2)) throw new Echec('deux lots : la phrase du lot 1 n’est pas dans son Word, ou elle est dans celui du lot 2')
  ctx.faits.push(`deux fichiers Word : « ${premier.nom} » et « ${second.nom} »`)
}

/** Mes AO dit le lot ouvert et compte l'autre ; la recherche trouve l'AO par le nom de l'un comme de l'autre. */
async function citesPartout(ctx, lot1, lot2) {
  const { page } = ctx
  await page.goto(BASE + '/projects', { waitUntil: 'domcontentloaded' })
  const rangee = page.locator(`[data-ligne-ao="${ctx.id}"]`)
  await rangee.first().waitFor({ timeout: 30_000 })
  const recherche = page.getByRole('search', { name: M.rechercheMesAO }).getByRole('searchbox').or(page.getByRole('search', { name: M.rechercheMesAO }).getByRole('textbox')).first()
  for (const lot of [lot2, lot1]) {
    await recherche.fill(lot.nom.split(/[—–-]/).pop().trim())
    await page.waitForTimeout(400)
    const texte = (await rangee.first().innerText({ timeout: 5_000 })).replace(/\s+/g, ' ')
    if (!texte.includes(`${lot1.nom.slice(0, 6)} ${M.autreLot}`)) throw new Echec(`deux lots : Mes AO dit « ${texte} »`)
  }
  await controler(ctx, 'mes-ao', { principal: false })
  ctx.faits.push(`Mes AO : « ${lot1.nom.slice(0, 6)} ${M.autreLot} », trouvé par le nom de chacun des deux lots`)
}

/** Au téléphone : le nom du lot et son menu tiennent dans l'écran. */
async function menuAuTelephone(nav, ctx, lot1, lot2) {
  const { bctx, ctx: tel } = await ouvrir(nav, TEL)
  Object.assign(tel, { parcours: 'F', id: ctx.id })
  try {
    await tel.page.goto(`${BASE}/projects/${ctx.id}/memoire`, { waitUntil: 'domcontentloaded' })
    await controler(tel, 'lot-ouvert', { titre: TITRES.rediger, fil: FIL[5] })
    await nomDuLot(tel.page, lot1).click()
    await tel.page.getByRole('menuitem', { name: nomCommence(lot2.nom) }).waitFor({ timeout: 10_000 })
    await controler(tel, 'menu-des-lots', { principal: false })
    ctx.faits.push('au téléphone : le menu des lots tient dans l’écran')
  } catch (e) {
    throw await echec(tel, 'F', e)
  } finally {
    await bctx.close()
  }
}

async function echec(ctx, nom, e) {
  const f = await capturer(ctx, 'echec')
  const ou = e instanceof Echec ? '' : '\n' + String(e.stack || '').split('\n').filter((l) => l.includes('parcours-2.mjs')).slice(0, 2).join('\n')
  return new Echec(`[${nom} · ${ctx.largeur.nom}] ${motifEchec(e)}${ou}\nURL ${ctx.page.url()}\ncapture ${f}\n${await inventaire(ctx.page).catch(() => '')}`)
}

// ── Programme ───────────────────────────────────────────────────────────────
let code = 0
const bilan = []
let nav
try {
  if (!(await sante(BASE + '/'))) throw new Echec(`le front ne répond pas sur ${BASE} (banc.sh lancer <copie>)`)
  const reparee = baseJetable('restaurer')
  if (reparee.restaure) dire('base jetable : le compte du test est rendu à son organisation (passage précédent interrompu)')
  const zero = baseJetable('remise-a-zero')
  dire(`base jetable : compteurs du mois de l'organisation du compte remis à zéro (${zero.unites_effacees} unité(s) effacée(s))`)
  const dossiers = fabriquerDossiers()
  dire(`dossiers inventés : ${path.basename(dossiers.coffre)}, ${path.basename(dossiers.deuxLots)}`)
  await lancerApi()
  dire(`API à IA simulée prête sur :${PORT_API}`)
  nav = await ouvrirNavigateur()
  if (SEUL.includes('A')) { dire('A · coffre-fort, questions, panne pendant la rédaction, statut (ordinateur)'); bilan.push(await parcoursA(nav, dossiers)) }
  if (SEUL.includes('B')) { dire('B · deux lots (ordinateur)'); bilan.push(await parcoursB(nav, dossiers)) }
  if (SEUL.includes('E')) { dire('E · pièces séparées (ordinateur)'); bilan.push(await parcoursE(nav, dossiers)) }
  if (SEUL.includes('F')) { dire('F · deux lots menés ensemble (ordinateur, puis un écran au téléphone)'); bilan.push(await parcoursF(nav, dossiers)) }
  if (SEUL.includes('C') || SEUL.includes('D')) {
    // L'organisation de test (base jetable) : offre Essentiel sans abonnement, 5 analyses décomptées sur 5.
    const org = baseJetable('organisation-de-test')
    dire(`base jetable : compte rattaché à l'organisation de test ${org.organisation.slice(0, 8)}… (quota épuisé)`)
    try {
      if (SEUL.includes('C')) {
        dire('C · quota épuisé (ordinateur)'); bilan.push(await parcoursC(nav, dossiers, ORDI))
        dire('C · quota épuisé (téléphone)'); bilan.push(await parcoursC(nav, dossiers, TEL))
      }
      if (SEUL.includes('D')) { dire('D · supprimer mon compte (ordinateur)'); bilan.push(await parcoursD(nav)) }
    } finally {
      baseJetable('restaurer')
      dire('base jetable : compte rendu à son organisation')
    }
  }
} catch (e) {
  code = 1
  console.error(`\nÉCHEC ${masquer(e.stack && !(e instanceof Echec) ? e.stack : e.message)}`)
  if (api?.journal) console.error('\n— fin du journal de l’API —\n' + masquer(api.journal.join('').split('\n').slice(-15).join('\n')))
} finally {
  if (nav) await nav.close().catch(() => {})
  arreterApi()
}
for (const b of bilan) {
  dire(`${b.parcours} (${b.largeur.nom}) · appels simulés : ${JSON.stringify(b.appels ?? {})}`)
  for (const f of b.faits) dire(`  ✓ ${f}`)
  for (const c of b.j.connues) dire(`  CONSTAT (${b.parcours}, ${b.largeur.nom}) : ${c}`)
}
console.log(code === 0
  ? `\nE2E-2 VERT : ${bilan.length} parcours (${bilan.map((b) => `${b.parcours} ${b.largeur.nom}`).join(', ')}), ${sec().trim()} s, captures dans ${CAPTURES}`
  : `\nE2E-2 ROUGE (${sec().trim()} s)`)
process.exit(code)
