// À la place de `@clerk/clerk-react` dans le seul paquet du test de bout en bout (e2e/vite.simule.config.ts) : une personne
// connectée sans Clerk. Ses jetons viennent du serveur de session du test (e2e/session-simulee.mjs) et l'API les vérifie
// comme ceux de Clerk (signature RS256, clé publique lue à CLERK_JWKS_URL). Aucun fichier du produit ne connaît ce module.
import { useSyncExternalStore, type ReactNode } from 'react'

const SESSION = import.meta.env.VITE_E2E_SESSION as string
const CLE = 'e2e.connecte'
const connecte = () => localStorage.getItem(CLE) === '1'
const abonnes = new Set<() => void>()
const useConnecte = () => useSyncExternalStore((f) => { abonnes.add(f); return () => { abonnes.delete(f) } }, connecte)

async function getToken(): Promise<string | null> {
  if (!connecte()) return null
  const reponse = await fetch(`${SESSION}/jeton`)
  return reponse.ok ? reponse.text() : null
}

async function signOut(options?: { redirectUrl?: string }) {
  localStorage.removeItem(CLE)
  abonnes.forEach((prevenir) => prevenir())   // l'écran affiché l'apprend avant de changer de page
  window.location.assign(options?.redirectUrl ?? '/')
}

// Le parcours appelle l'API avec le jeton de la page (`window.Clerk.session`), comme avec le vrai Clerk.
Object.assign(window, { Clerk: { loaded: true, signOut, get session() { return connecte() ? { getToken } : null } } })

export const ClerkProvider = ({ children }: { children: ReactNode }) => <>{children}</>
export const ClerkLoading = () => null
export const ClerkFailed = () => null
export const useAuth = () => {
  const isSignedIn = useConnecte()
  return { isLoaded: true, isSignedIn, userId: isSignedIn ? 'user_e2e' : null, getToken, signOut }
}
export const useClerk = () => ({ status: 'ready' as const, signOut })
export const useUser = () => ({ isLoaded: true, isSignedIn: connecte(), user: null })

function Carte({ suite }: { suite?: string }) {
  const entrer = () => { localStorage.setItem(CLE, '1'); window.location.assign(suite ?? '/dashboard') }
  return <button type="button" onClick={entrer}>Connexion d’essai</button>
}
export const SignIn = ({ forceRedirectUrl }: { forceRedirectUrl?: string }) => <Carte suite={forceRedirectUrl} />
export const SignUp = () => <Carte />
