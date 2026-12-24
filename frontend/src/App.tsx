import React, { lazy, Suspense, useEffect } from 'react'
import { BrowserRouter, Routes, Route, Navigate, useLocation, useNavigate } from 'react-router-dom'
import { useAuth, useClerk } from '@clerk/clerk-react'
import { useSyncUser } from '@/hooks/useAuth'
import EcranEnChargement from '@/components/common/EcranEnChargement'
import { REDIRECTIONS_ENTREPRISE } from '@/lib/entreprise/redirections'
import { garderRetour, retourApresConnexion } from '@/lib/sessionExpiree'
import { AdresseInconnue } from '@/components/public/EcransEtat'
import { AttenteEcran, AttenteSession } from '@/components/public/AttenteSession'
import { ConnexionInterrompue, ErreurAppli, MorceauIntrouvable } from '@/components/public/EcransHorsRouteur'
import { estMorceauIntrouvable } from '@/lib/rechargementDeploiement'
import { signalerErreur } from '@/lib/signalerErreur'

// Un écran = un morceau chargé à la demande (bloc 6) : l'accueil public ne télécharge ni la
// coquille connectée, ni le Markdown, ni les étapes de l'AO.
const Layout = lazy(() => import('@/components/layout/Layout'))
const Landing = lazy(() => import('@/routes/Landing'))
const Login = lazy(() => import('@/routes/Login'))
const Register = lazy(() => import('@/routes/Register'))
const Pricing = lazy(() => import('@/routes/Pricing'))
const Legal = lazy(() => import('@/routes/Legal'))
const VerifierDocument = lazy(() => import('@/routes/VerifierDocument'))
const Dashboard = lazy(() => import('@/routes/Dashboard'))
const Projects = lazy(() => import('@/routes/Projects'))
const NewProject = lazy(() => import('@/routes/NewProject'))
const Project = lazy(() => import('@/routes/Project'))
const Vault = lazy(() => import('@/routes/Vault'))
const Company = lazy(() => import('@/routes/Company'))
const FicheEntreprise = lazy(() => import('@/routes/FicheEntreprise'))
const Settings = lazy(() => import('@/routes/Settings'))
const Billing = lazy(() => import('@/routes/Billing'))
const Tools = lazy(() => import('@/routes/Tools'))
const Design = lazy(() => import('@/routes/Design'))
const CoquillePublique = lazy(() => import('@/components/public/CoquillePublique'))
const NavSite = lazy(() => import('@/components/public/CoquillePublique').then((m) => ({ default: m.NavSite })))

/**
 * Au démarrage sur une adresse connectée, la coquille et le morceau de l'écran partent tout de suite, en même temps que
 * Clerk. Avant, ils attendaient Clerk (PrivateRoute ne rend pas l'écran avant), puis l'un l'autre (l'écran est dans la coquille) :
 * trois allers-retours à la suite, cache vide. Mêmes `import()` que les `lazy()` ci-dessus : rien de plus n'est téléchargé
 * pour un compte connecté ; l'accueil public, la connexion et les pages juridiques ne sont pas concernés.
 */
export function morceauxDeDemarrage(chemin: string): (() => Promise<unknown>)[] {
  const ecran = chemin === '/dashboard' ? () => import('@/routes/Dashboard')
    : chemin === '/projects' ? () => import('@/routes/Projects')
    : chemin === '/projects/new' ? () => import('@/routes/NewProject')
    : chemin.startsWith('/projects/') ? () => import('@/routes/Project')
    : chemin === '/vault' ? () => import('@/routes/Vault')
    : chemin === '/company' ? () => import('@/routes/Company')
    : chemin === '/settings' ? () => import('@/routes/Settings')
    : chemin === '/settings/billing' ? () => import('@/routes/Billing')
    : chemin === '/outils' ? () => import('@/routes/Tools')
    : null
  return ecran ? [() => import('@/components/layout/Layout'), ecran] : []
}
const cheminDeDemarrage = typeof window !== 'undefined' ? window.location?.pathname : undefined
if (cheminDeDemarrage) for (const charger of morceauxDeDemarrage(cheminDeDemarrage)) charger().catch(() => {})

// Quelqu'un a été connecté depuis l'ouverture de cette page : en sortir est alors une déconnexion, pas un lien suivi.
let dejaConnecte = false

/** Page connectée ouverte sans l'être (le lien d'un e-mail, un favori) : la connexion y ramènera. */
function VersLaConnexion() {
  const { pathname, search } = useLocation()
  const navigate = useNavigate()
  useEffect(() => {
    if (!dejaConnecte) garderRetour(() => window.sessionStorage, pathname + search)
    navigate('/login', { replace: true })
  }, [navigate, pathname, search])
  return <AttenteEcran />
}

function PrivateRoute({ children }: { children: React.ReactNode }) {
  const { isSignedIn, isLoaded } = useAuth()
  useEffect(() => { if (isSignedIn) dejaConnecte = true }, [isSignedIn])
  // Tant que Clerk ne sait pas qui est là : un squelette, puis l'écran qui le dit s'il n'arrive pas. Jamais rien.
  if (!isLoaded) return <AttenteSession />
  return isSignedIn ? <>{children}</> : <VersLaConnexion />
}

// Après une session expirée (F-01) ou un lien suivi sans être connecté, la connexion ramène à la page demandée ; sinon, à l'accueil.
function apresConnexion(): string {
  try {
    return retourApresConnexion(window.sessionStorage) ?? '/dashboard'
  } catch {
    return '/dashboard'
  }
}

function PublicRoute({ children }: { children: React.ReactNode }) {
  const { isSignedIn, isLoaded } = useAuth()
  // La connexion et l'inscription affichent leur coquille tout de suite ; la carte Clerk arrive quand Clerk est prêt.
  return isLoaded && isSignedIn ? <Navigate to={apresConnexion()} replace /> : <>{children}</>
}

export type CoquilleInconnue = 'attente' | 'appli' | 'site'

// La coquille d'une adresse inconnue. Clerk en panne (`error`) : personne n'est reconnu et l'adresse n'existe pas de toute
// façon, on le dit sur le site plutôt que d'attendre sans fin.
export function coquillePourInconnue(charge: boolean, connecte: boolean | undefined, statut: string | undefined): CoquilleInconnue {
  if (!charge) return statut === 'error' ? 'site' : 'attente'
  return connecte ? 'appli' : 'site'
}

/**
 * Adresse inconnue : un vrai écran (404), dans la coquille de l'appli si l'on est connecté, sur le site sinon. Seule cette
 * route attend Clerk pour choisir sa coquille, sur un squelette.
 */
function CoquilleSelonSession() {
  const { isSignedIn, isLoaded } = useAuth()
  const { status } = useClerk()
  const coquille = coquillePourInconnue(isLoaded, isSignedIn, status)
  if (coquille === 'attente') return <AttenteEcran />
  return coquille === 'appli' ? <Layout /> : <CoquillePublique nav={<NavSite />}><AdresseInconnue connecte={false} /></CoquillePublique>
}

/**
 * La table des routes. Les pages publiques (site, tarifs, pages juridiques) ne lisent pas Clerk : elles s'affichent tout de
 * suite, même si le script tiers est lent ou bloqué (F-04). Seules les routes connectées, la connexion et l'inscription
 * l'attendent (PrivateRoute, PublicRoute).
 */
export function TableRoutes() {
  return (
    <Suspense fallback={<EcranEnChargement />}>
    <Routes>
      {/* Public routes */}
      <Route path="/" element={<Landing />} />
      <Route path="/pricing" element={<Pricing />} />
      <Route path="/legal" element={<Legal />} />
      <Route path="/legal/:slug" element={<Legal />} />
      <Route path="/verifier-un-document" element={<VerifierDocument />} />
      <Route
        path="/login/*"
        element={
          <PublicRoute>
            <Login />
          </PublicRoute>
        }
      />
      <Route
        path="/register/*"
        element={
          <PublicRoute>
            <Register />
          </PublicRoute>
        }
      />

      {/* Private routes — with layout */}
      <Route
        element={
          <PrivateRoute>
            <Layout />
          </PrivateRoute>
        }
      >
        <Route path="/dashboard" element={<Dashboard />} />
        <Route path="/projects" element={<Projects />} />
        <Route path="/projects/new" element={<NewProject />} />
        <Route path="/projects/:id/*" element={<Project />} />
        <Route path="/vault" element={<Vault />} />
        <Route path="/outils" element={<Tools />} />
        {/* Page de référence du système de design : interne, absente du menu, servie en développement seulement */}
        {import.meta.env.DEV && <Route path="/design" element={<Design />} />}
        {/* B6 — le profil mémoire vit dans Mon entreprise ; redirect propre */}
        <Route path="/memoire-config" element={<Navigate to="/company" replace />} />
        <Route path="/company" element={<Company />} />
        <Route path="/entreprise/fiche/:rubrique" element={<FicheEntreprise />} />
        {/* Équipe et Mes références sont des accès de Mon entreprise : mêmes adresses, rubrique correspondante */}
        {Object.entries(REDIRECTIONS_ENTREPRISE).map(([de, vers]) => <Route key={de} path={de} element={<Navigate to={vers} replace />} />)}
        <Route path="/settings" element={<Settings />} />
        {/* B4 — billing = sous-onglet de Paramètres ; /billing conservé en redirect */}
        <Route path="/settings/billing" element={<Billing />} />
        <Route path="/billing" element={<Navigate to="/settings/billing" replace />} />
      </Route>

      {/* Adresse inconnue : un écran, jamais un renvoi muet vers le site */}
      <Route element={<CoquilleSelonSession />}>
        <Route path="*" element={<AdresseInconnue connecte />} />
      </Route>
    </Routes>
    </Suspense>
  )
}

function AppRoutes() {
  // Pose le fournisseur de jeton et la réaction « session expirée » ; ne retient plus l'affichage des pages publiques.
  useSyncUser()
  return <TableRoutes />
}

export { estMorceauIntrouvable }

export type EcranErreur = 'hors-ligne' | 'morceau' | 'erreur'

// L'écran à montrer pour une erreur de rendu : connexion interrompue, morceau à recharger, ou erreur de l'appli.
export function ecranPourErreur(erreur: unknown, enLigne: boolean): EcranErreur {
  if (!enLigne) return 'hors-ligne'
  return estMorceauIntrouvable(erreur) ? 'morceau' : 'erreur'
}

// Le dernier filet : une erreur de rendu n'affiche plus rien de technique (F-02). Le détail va à la console et au
// serveur (lib/signalerErreur.ts) ; l'écran reste calme, en français, avec le geste pour repartir.
export class ErrorBoundary extends React.Component<
  { children: React.ReactNode },
  { error: Error | null }
> {
  state = { error: null as Error | null }
  static getDerivedStateFromError(error: Error) {
    return { error }
  }
  componentDidCatch(error: Error, info: React.ErrorInfo) {
    console.error('[Synorix] erreur de rendu', error, info.componentStack)
    signalerErreur(error, 'ecran', info.componentStack ?? '')   // ne lève jamais : l'écran d'erreur s'affiche toujours
  }
  render() {
    if (this.state.error) {
      const ecran = ecranPourErreur(this.state.error, typeof navigator === 'undefined' ? true : navigator.onLine)
      return ecran === 'hors-ligne' ? <ConnexionInterrompue /> : ecran === 'morceau' ? <MorceauIntrouvable /> : <ErreurAppli />
    }
    return this.props.children
  }
}

export default function App() {
  return (
    <ErrorBoundary>
      {/* Sans transition React : un clic montre tout de suite l'écran d'attente, au lieu de garder l'ancien écran sans rien dire */}
      <BrowserRouter useTransitions={false}>
        <AppRoutes />
      </BrowserRouter>
    </ErrorBoundary>
  )
}
