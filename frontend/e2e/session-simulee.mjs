// Le serveur de session du test de bout en bout : une paire de clés RSA tirée à chaque passage (rien n'est écrit, rien n'est
// dans le dépôt), sa clé publique au format de Clerk, un jeton neuf à chaque demande. N'écoute que sur 127.0.0.1.
import { createServer } from 'node:http'
import { createSign, generateKeyPairSync, randomUUID } from 'node:crypto'

const UTILISATEUR = 'user_e2e'   // = `useAuth().userId` (clerk-simule.tsx) et `users.clerk_id` (tests/e2e/base_jetable.py)
const b64 = (objet) => Buffer.from(JSON.stringify(objet)).toString('base64url')

export async function ouvrirSessions({ port, origine }) {
  const { publicKey, privateKey } = generateKeyPairSync('rsa', { modulusLength: 2048 })
  const kid = randomUUID()
  const cles = JSON.stringify({ keys: [{ ...publicKey.export({ format: 'jwk' }), kid, alg: 'RS256', use: 'sig' }] })
  const jeton = () => {
    const t = Math.floor(Date.now() / 1000)   // une minute, comme les jetons de session de Clerk
    const corps = `${b64({ alg: 'RS256', typ: 'JWT', kid })}.${b64({ sub: UTILISATEUR, azp: origine, iat: t, nbf: t, exp: t + 60 })}`
    return `${corps}.${createSign('RSA-SHA256').update(corps).sign(privateKey, 'base64url')}`
  }
  const serveur = createServer((requete, reponse) => {
    reponse.setHeader('Access-Control-Allow-Origin', origine)
    if (requete.url === '/jwks.json') reponse.setHeader('Content-Type', 'application/json').end(cles)
    else if (requete.url === '/jeton') reponse.end(jeton())
    else reponse.writeHead(404).end()
  })
  await new Promise((pret, rate) => serveur.once('error', rate).listen(port, '127.0.0.1', pret))
  return serveur
}
