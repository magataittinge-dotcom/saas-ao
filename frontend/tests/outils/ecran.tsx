// Rendre un écran ou un composant qui lit des requêtes : ce que le serveur aurait répondu est posé d'avance dans le cache.
import type { ReactElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'

export function ecran(element: ReactElement, reponses: readonly (readonly [cle: readonly unknown[], valeur: unknown])[] = [], chemin = '/'): string {
  const client = new QueryClient()
  for (const [cle, valeur] of reponses) client.setQueryData(cle, valeur)
  return renderToStaticMarkup(<QueryClientProvider client={client}><MemoryRouter initialEntries={[chemin]}>{element}</MemoryRouter></QueryClientProvider>)
}
