// Outils communs du test de bout en bout : navigateur, connexion Clerk de développement, garde des requêtes, contrôles.
import { existsSync, readFileSync, mkdirSync } from 'node:fs'
import path from 'node:path'
import { chromium } from 'playwright-core'

export const EMAIL = process.env.E2E_EMAIL
if (!EMAIL) throw new Error('E2E_EMAIL attendu : le compte Clerk de développement. Sans compte : npm run e2e:simule')

/** Le Chrome installé sur le poste, ou le navigateur désigné par E2E_CHROMIUM. `playwright-core` n'en télécharge aucun. */
export function ouvrirNavigateur() {
  const executablePath = process.env.E2E_CHROMIUM
  return chromium.launch({ headless: true, ...(executablePath ? { executablePath } : { channel: 'chrome' }) })
}

const secrets = []
export function masquer(texte) {
  let t = String(texte)
  for (const s of secrets) if (s) t = t.split(s).join('***')
  return t
    .replace(/eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}/g, '***')
    .replace(/Bearer\s+[\w.~+/=-]+/gi, 'Bearer ***')
    .replace(/(__clerk\w*|__session\w*|__client\w*|token|ticket)=[^&;\s"']+/gi, '$1=***')
    .replace(/(sk|pk)_(test|live)_[\w$-]+/g, '$1_$2_***')
}

function lireEnv(fichier, cle) {
  if (!existsSync(fichier)) return ''
  const ligne = readFileSync(fichier, 'utf8').split('\n').find((l) => l.startsWith(cle + '='))
  return ligne ? ligne.slice(cle.length + 1).trim().replace(/^["']|["']$/g, '') : ''
}

async function clerk(racine, methode, url, corps) {
  const sk = lireEnv(path.join(racine, 'backend/.env'), 'CLERK_SECRET_KEY')
  const pk = lireEnv(path.join(racine, 'frontend/.env'), 'VITE_CLERK_PUBLISHABLE_KEY')
  secrets.push(sk, pk)
  if (!sk.startsWith('sk_test_') || !pk.startsWith('pk_test_')) throw new Error('clés Clerk hors instance de développement : connexion refusée')
  const r = await fetch('https://api.clerk.com/v1' + url, {
    method: methode,
    headers: { Authorization: `Bearer ${sk}`, 'Content-Type': 'application/json', 'User-Agent': 'synorix-e2e/1.0' },
    body: corps ? JSON.stringify(corps) : undefined,
  })
  if (!r.ok) throw new Error(`API Clerk ${methode} ${url.split('?')[0]} : HTTP ${r.status}`)
  return r.json()
}

/** Banc simulé (e2e/simule.mjs) : la vraie page de connexion, puis le bouton de la doublure de Clerk. */
async function seConnecterSimule(page, base) {
  await page.goto(base + '/login', { waitUntil: 'domcontentloaded', timeout: 60000 })
  await page.getByRole('button', { name: 'Connexion d’essai' }).click()
  await page.waitForURL(/\/dashboard/, { timeout: 30000 })
}

/** Connexion par jeton Clerk à usage unique (instance de développement seulement), trois essais. */
export async function seConnecter(page, base, racine, email) {
  if (process.env.E2E_SESSION === 'simulee') return seConnecterSimule(page, base)
  let derniere
  for (let essai = 1; essai <= 3; essai++) {
    try {
      const [u] = await clerk(racine, 'GET', `/users?email_address=${encodeURIComponent(email)}`)
      if (!u) throw new Error(`compte Clerk introuvable : ${email}`)
      const { token } = await clerk(racine, 'POST', '/sign_in_tokens', { user_id: u.id, expires_in_seconds: 120 })
      secrets.push(token)
      await page.goto(base + '/login', { waitUntil: 'domcontentloaded', timeout: 60000 })
      await page.waitForFunction(() => window.Clerk && window.Clerk.loaded, null, { timeout: 60000 })
      const erreur = await page.evaluate(async (t) => {
        try {
          if (window.Clerk.session) return null
          const si = await window.Clerk.client.signIn.create({ strategy: 'ticket', ticket: t })
          if (si.status !== 'complete') return `connexion incomplète (${si.status})`
          await window.Clerk.setActive({ session: si.createdSessionId })
          return null
        } catch (e) {
          return (e && e.errors && e.errors[0] && e.errors[0].code) || 'erreur de connexion'
        }
      }, token)
      if (!erreur) return
      derniere = new Error(masquer(erreur))
    } catch (e) { derniere = e }
    await page.waitForTimeout(2000)
  }
  throw derniere
}

/**
 * Garde des requêtes /api : chaque réponse est notée (événement « response » : il voit aussi les dépôts multipart et les
 * flux), les 5xx et les 401 sont comptées. Aucune interception : route.fetch() bloquait les requêtes derrière le
 * mandataire de Vite. La tolérance d'horloge du jeton de Clerk est dans le serveur ; la reprise de connexion est dans
 * seConnecter (trois essais) et dans le parcours (une 401 relance la connexion puis l'étape).
 */
export function garderRequetes(page, journal) {
  page.on('response', (rep) => {
    const req = rep.request()
    const u = new URL(req.url())
    if (!u.pathname.startsWith('/api/')) return
    journal.requetes.push({ m: req.method(), p: u.pathname, s: rep.status(), t: Date.now() })
    if (rep.status() >= 500) journal.erreurs5xx.push(`${req.method()} ${u.pathname} → ${rep.status()}`)
    if (rep.status() === 401) journal.reprises401 += 1
  })
}

/**
 * Le message d'un échec : celui de Playwright, puis les dernières lignes de son attente. Un clic qui n'aboutit pas y dit ce
 * qui le reçoit à sa place (« <html> intercepts pointer events »), ce que « Timeout 30000ms exceeded » ne dit pas.
 */
export function motifEchec(e) {
  const [message, attente = ''] = e.message.split('\nCall log')
  const lignes = [...new Set(attente.replace(/\x1b\[\d+m/g, '').split('\n').slice(1).map((l) => l.replace(/^[\s-]+|\s+$/g, '').replace(/^\d+ × /, '')))]
  return [message, ...lignes.filter(Boolean).slice(-6).map((l) => `  · ${l.slice(0, 240)}`)].join('\n')
}

/** Vrai quand plus rien de la page ne se clique alors qu'aucun menu ni aucune fenêtre n'est ouvert (constaté le 26/12 : `<body>` gardait `pointer-events: none`). */
export const pageFigee = (page) => page.evaluate(() => getComputedStyle(document.body).pointerEvents === 'none' && !document.querySelector('[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"]'))

export function dossier(d) { mkdirSync(d, { recursive: true }); return d }
