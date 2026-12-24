// Les deux parcours de bout en bout sans compte Clerk ni clé d'IA : `npm run e2e:simule` (mode d'emploi : LISEZMOI.md).
// Prépare la base jetable, fabrique le paquet du produit avec la doublure de Clerk, le sert, puis joue parcours.mjs et
// parcours-2.mjs dans un vrai navigateur, sur la vraie API (seules l'IA et la connexion sont simulées).
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { randomBytes } from 'node:crypto'
import { mkdirSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { ouvrirSessions } from './session-simulee.mjs'

const FRONT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const BACKEND = path.resolve(FRONT, '../backend')
const VITE = path.join(FRONT, 'node_modules/.bin/vite')
const CONFIG = ['--config', 'e2e/vite.simule.config.ts']
const PORT = { front: 3127, api: 8127, session: 8129 }
const BASE = `http://localhost:${PORT.front}`
const PY = process.env.E2E_PYTHON || 'python3'
const TRAVAIL = process.env.E2E_TRAVAIL || path.join(os.tmpdir(), 'synorix-e2e-simule')
const DIST = path.join(TRAVAIL, 'dist')
const EMAIL = 'camille@exemple.fr'
const secret = () => randomBytes(32).toString('hex')   // tirés à chaque passage, jamais écrits

const env = {
  ...process.env,
  E2E_SESSION: 'simulee', E2E_BASE: BASE, E2E_API_PORT: String(PORT.api), E2E_PYTHON: PY, E2E_EMAIL: EMAIL,
  VITE_CLERK_PUBLISHABLE_KEY: 'simulee', VITE_E2E_SESSION: `http://127.0.0.1:${PORT.session}`,
  VITE_API_URL: '', VITE_PROXY_API: `http://127.0.0.1:${PORT.api}`,
  DEBUG: 'true', FRONTEND_URL: BASE, SECRET_KEY: secret(), ESSAI_REGISTRE_CLE: secret(),
  CLERK_SECRET_KEY: 'simulee', CLERK_JWKS_URL: `http://127.0.0.1:${PORT.session}/jwks.json`,
  ANTHROPIC_API_KEY: '', VOYAGE_API_KEY: '', STRIPE_SECRET_KEY: '', SMTP_HOST: '', ALERTES_EMAIL: '', SENTRY_DSN: '',
}

/** Attend la fin de la commande sans bloquer ce processus : il sert les jetons pendant les parcours. */
async function lancer(nom, commande, args, dossier = FRONT, autres = {}) {
  console.log(`\n— ${nom} —`)
  const [statut, signal] = await once(spawn(commande, args, { cwd: dossier, env: { ...env, ...autres }, stdio: 'inherit' }), 'exit')
  if (statut !== 0) throw new Error(`${nom} : ${signal ?? `code ${statut}`}`)
}

async function attendre(url) {
  for (let i = 0; i < 60; i++) {
    if (await fetch(url).then((r) => r.ok, () => false)) return
    await new Promise((r) => setTimeout(r, 500))
  }
  throw new Error(`rien ne répond sur ${url}`)
}

let sessions, front, code = 0
try {
  mkdirSync(TRAVAIL, { recursive: true })
  // Avant les migrations : refus de toute base qui ne s'appelle pas synorix_fin_*.
  await lancer('base jetable', PY, ['-m', 'tests.e2e.base_jetable', 'verifier', EMAIL, TRAVAIL], BACKEND)
  await lancer('migrations', PY, ['-m', 'alembic', 'upgrade', 'head'], BACKEND)
  await lancer('compte de test', PY, ['-m', 'tests.e2e.base_jetable', 'compte-de-test', EMAIL, TRAVAIL], BACKEND)
  await lancer('paquet du produit', VITE, ['build', ...CONFIG, '--outDir', DIST, '--emptyOutDir', '--logLevel', 'warn'])
  sessions = await ouvrirSessions({ port: PORT.session, origine: BASE })
  front = spawn(VITE, ['preview', ...CONFIG, '--outDir', DIST, '--port', String(PORT.front), '--strictPort'], { cwd: FRONT, env, stdio: ['ignore', 'ignore', 'inherit'] })
  await attendre(BASE)
  for (const parcours of ['parcours', 'parcours-2']) await lancer(parcours, process.execPath, [`e2e/${parcours}.mjs`], FRONT, { E2E_TRAVAIL: path.join(TRAVAIL, parcours) })
} catch (erreur) {
  code = 1
  console.error(`\nÉCHEC ${erreur.message}`)
} finally {
  front?.kill()
  sessions?.close()
}
process.exit(code)
