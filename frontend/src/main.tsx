import React, { useMemo } from 'react'
import ReactDOM from 'react-dom/client'
import { ClerkProvider } from '@clerk/clerk-react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import App from './App'
import { apparenceDepuisPage, localisationFr } from './lib/clerkApparence'
import { useTheme } from './lib/theme'
// Polices : latin et latin-ext seulement (français), rien d'inutilisé (bloc 6, DESIGN.md).
// Manrope (interface) et Newsreader (h1 + mémoire) : styles/polices.css.
// Geist Sans : landing, connexion, inscription, tarifs, mentions légales (pas de latin-ext publié).
import '@fontsource/geist-sans/latin-400.css'
import '@fontsource/geist-sans/latin-500.css'
import '@fontsource/geist-sans/latin-600.css'
import '@fontsource/geist-sans/latin-700.css'
import './styles/polices.css'
import './styles/pieces.css'
import '@fontsource/geist-mono/latin-400.css'
import '@fontsource/geist-mono/latin-ext-400.css'
import '@fontsource/geist-mono/latin-500.css'
import '@fontsource/geist-mono/latin-ext-500.css'
import '@fontsource/geist-mono/latin-600.css'
import '@fontsource/geist-mono/latin-ext-600.css'
import './styles/theme.css'
import './styles/tokens.css'
import './index.css'
import { annoncer } from './components/ui/toast'
import { suivreLesAO } from './lib/analyseEnCours'
import { retenirFichiersLaches } from './lib/fichierLache'
import { installerRechargementDeploiement } from './lib/rechargementDeploiement'
import { installerSignalementErreurs } from './lib/signalerErreur'

retenirFichiersLaches()
installerRechargementDeploiement()
// Avant tout le reste : une erreur du démarrage (clé de connexion absente du build) remonte aussi au serveur.
installerSignalementErreurs()

const CLERK_KEY = import.meta.env.VITE_CLERK_PUBLISHABLE_KEY

if (!CLERK_KEY) {
  throw new Error('VITE_CLERK_PUBLISHABLE_KEY à renseigner dans .env')
}

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 1000 * 60 * 5,
      retry: 1,
    },
  },
})
suivreLesAO(queryClient, annoncer)

// Clerk suit le thème clair / nuit : l'apparence est recalculée à chaque bascule (lib/clerkApparence.ts).
function Racine() {
  const [theme] = useTheme()
  // eslint-disable-next-line react-hooks/exhaustive-deps -- le thème est la seule entrée : les jetons sont lus sur <html>
  const appearance = useMemo(() => apparenceDepuisPage(), [theme])
  return (
    <ClerkProvider publishableKey={CLERK_KEY} signInFallbackRedirectUrl="/dashboard" signUpFallbackRedirectUrl="/dashboard" appearance={appearance} localization={localisationFr}>
      <QueryClientProvider client={queryClient}>
        <App />
      </QueryClientProvider>
    </ClerkProvider>
  )
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <Racine />
  </React.StrictMode>,
)
