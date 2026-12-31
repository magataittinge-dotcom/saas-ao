// L'écran des lots dit ce que le serveur répond, et rien d'autre. Avant, la fin de la lecture d'une archive passait pour la fin de la
// recherche des lots : « Ce dossier n'a pas de lots », et plus aucune recherche ensuite. Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { ClerkProvider } from '@clerk/clerk-react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import StepLotSelection from '@/routes/project/StepLotSelection'
import { delaiRelecture, etatDesLots, rechercheFinie, type EtatLots } from '@/lib/etatLots'
import type { Project } from '@/types'
import { lire, sansCommentaires } from './outils/sources'

const ANCIENS = [{ id: 'lot1', nom: 'Lot 1 — Ancien intitulé inventé' }]
const LOTS = [{ id: 'lot1', nom: 'Lot 1 — Gros œuvre inventé', sources: ['rc_table'] }, { id: 'lot2', nom: 'Lot 2 — Charpente inventée', sources: ['rc_table'] }]
const EN_COURS: EtatLots = { etat: 'en-cours', activite: 'extracting_text', avancement: 25, phrase: 'Synorix lit les pièces du dossier (3 sur 12)…' }

test('la réponse du serveur : une liste (même vide), un échec, le filet de l’IA à passer, ou un travail en cours', () => {
  assert.deepEqual(etatDesLots({ lots: LOTS, ecartes: null }), { etat: 'trouves', lots: LOTS, ecartes: null })
  assert.deepEqual(etatDesLots({ lots: [] }), { etat: 'trouves', lots: [], ecartes: null })
  assert.deepEqual(etatDesLots({ status: 'error', detail: 'x' }), { etat: 'echec' })
  assert.deepEqual(etatDesLots({ lots: [], ia_necessaire: true, ecartes: null }), { etat: 'ia-necessaire' })
  assert.deepEqual(etatDesLots({ status: 'extracting_text', progress: 25, detail: EN_COURS.phrase }), EN_COURS)
  for (const status of ['detecting_lots', 'analyzing', 'generating', 'ready', undefined]) assert.equal(etatDesLots({ status }).etat, 'en-cours', String(status))
})

test('l’écran relit la route tant que le serveur travaille, et s’arrête là', () => {
  assert.equal(delaiRelecture(EN_COURS), 2000)
  for (const e of [undefined, etatDesLots({ lots: [] }), etatDesLots({ status: 'error' }), etatDesLots({ ia_necessaire: true })]) assert.equal(delaiRelecture(e), false)
  for (const f of ['src/routes/project/StepLotSelection.tsx', 'src/hooks/useLotsDuDepot.ts']) {
    assert.match(sansCommentaires(lire(f)), /refetchInterval: \(q\) => delaiRelecture\(q\.state\.data\)/, f)
  }
})

const CLE = `pk_test_${Buffer.from('exemple.clerk.accounts.dev$').toString('base64')}`
function ecran(etat: EtatLots): string {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  client.setQueryData(['project-documents', 'ao-1'], [{ file_name: 'RC.pdf', related_lots: null }])
  client.setQueryData(['projects', 'ao-1', 'lots'], etat)
  const projet = { id: 'ao-1', name: 'AO inventé', status: 'en_cours', current_step: 2, lots_detectes: ANCIENS } as unknown as Project
  return renderToStaticMarkup(
    <ClerkProvider publishableKey={CLE}><QueryClientProvider client={client}><MemoryRouter><StepLotSelection project={projet} /></MemoryRouter></QueryClientProvider></ClerkProvider>)
}

test('pièces encore en lecture : l’écran le dit avec sa barre, dans la page, sans rien proposer ni affirmer sur les lots', () => {
  const html = ecran(EN_COURS)
  assert.match(html, />Synorix repère les lots du dossier<\/p>/)
  assert.match(html, /Synorix lit les pièces du dossier \(3 sur 12\)…/)
  assert.match(html, /role="progressbar"[^>]*aria-valuenow="25"/)
  assert.match(html, /Vous pouvez quitter cette page/)
  assert.doesNotMatch(html, /role="dialog"|Ancien intitulé|pas de lots|Analyser|Ajouter un lot|Temps habituel/)
})

test('recherche arrêtée : l’écran le dit, propose de la relancer, et ne ferme pas le parcours', () => {
  const html = ecran({ etat: 'echec' })
  assert.match(html, /Les lots n’ont pas pu être repérés/)
  assert.match(html, />Réessayer</)
  assert.match(html, /Ajouter un lot à la main/)
  assert.match(html, /<button[^>]*data-variante="principal"[^>]*>Analyser le dossier<\/button>/)
  assert.doesNotMatch(html, /n’a pas de lots|mono-lot|Ancien intitulé/)
  const code = sansCommentaires(lire('src/routes/project/StepLotSelection.tsx'))
  assert.match(code, /const chercherDeNouveau = \(\) => \{ essaiDemande\.current = true; void requeteLots\.refetch\(\) \}/)
  assert.match(code, /params = essaiDemande\.current \? \{ reessayer: 1 \} : undefined/, 'sans ce mot, le serveur redit l’échec')
  assert.match(code, /onReessayer=\{chercherDeNouveau\}/)
})

test('lots trouvés : la liste du serveur ; « pas de lots » seulement quand il répond une liste vide', () => {
  const html = ecran({ etat: 'trouves', lots: LOTS, ecartes: null })
  assert.match(html, /Gros œuvre inventé/)
  assert.match(html, /Charpente inventée/)
  assert.doesNotMatch(html, /Ancien intitulé|pas de lots/)
  assert.match(ecran({ etat: 'trouves', lots: [], ecartes: null }), /Ce dossier n’a pas de lots/)
})

test('un dossier modifié au dépôt (pièce ajoutée, retirée, retypée) fait oublier la liste d’avant ; une recherche repartie aussi', () => {
  const depot = sansCommentaires(lire('src/routes/project/StepUpload.tsx'))
  assert.match(depot, /const dossierModifie = useCallback\(\(\) => \{\s*queryClient\.removeQueries\(\{ queryKey: \['projects', project\.id, 'lots'\] \}\)\s*void relireAO\(queryClient, project\.id\)/)
  assert.match(depot, /constat\.remplacements\]\)\s*dossierModifie\(\)/, 'après un dépôt')
  assert.match(depot, /setSuppression\(false\)\s*dossierModifie\(\)/, 'après une suppression, même partielle')
  assert.match(depot, /\{ type \}\)\s*dossierModifie\(\)/, 'après un changement de type')
  assert.match(depot, /dossierModifie\(\)\s*\} catch \(err\) \{\s*setErreurType\(/, 'un type qui n’a pas changé se dit')
  assert.match(depot, /\{erreurType && <Message ton="erreur" titre="Le type de ce fichier n’a pas changé"/)
  const lots = sansCommentaires(lire('src/routes/project/StepLotSelection.tsx'))
  assert.match(lots, /if \(lotsInitialized && recherche\) \{\s*setLots\(\[\]\)\s*setChoix\(null\)\s*setLotsInitialized\(false\)\s*\}/)
})

test('la recherche finie, les pièces sont relues : elle vient de les ranger dans leur lot', () => {
  const trouves = etatDesLots({ lots: LOTS })
  assert.equal(rechercheFinie(EN_COURS, trouves), true)
  assert.equal(rechercheFinie(EN_COURS, EN_COURS), false)
  assert.equal(rechercheFinie(undefined, trouves), false, 'les lots étaient déjà connus : rien à relire')
  assert.equal(rechercheFinie(trouves, trouves), false)
  const lots = sansCommentaires(lire('src/routes/project/StepLotSelection.tsx'))
  assert.match(lots, /if \(rechercheFinie\([^\n]*etat\)\) \{\s*queryClient\.invalidateQueries\(\{ queryKey: \['project-documents', project\.id\] \}\)/)
})
