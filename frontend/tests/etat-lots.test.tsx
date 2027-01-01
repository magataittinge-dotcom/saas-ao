// L'écran des lots dit ce que le serveur répond, et rien d'autre. Avant, la fin de la lecture d'une archive passait pour la fin de la
// recherche des lots : « Ce dossier n'a pas de lots », et plus aucune recherche ensuite. Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { ClerkProvider } from '@clerk/clerk-react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import StepLotSelection from '@/routes/project/StepLotSelection'
import { cartesDepot, faitsDepot } from '@/lib/depotDossier'
import { resteUnLot } from '@/lib/lotsSuivis'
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
function ecran(etat: EtatLots, plus: object = {}): string {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  client.setQueryData(['project-documents', 'ao-1'], [{ file_name: 'RC.pdf', related_lots: null }])
  client.setQueryData(['projects', 'ao-1', 'lots'], etat)
  const projet = { id: 'ao-1', name: 'AO inventé', status: 'en_cours', current_step: 2, lots_detectes: ANCIENS, ...plus } as unknown as Project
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

const OPERATION = [1, 2, 3, 4, 5].map((n) => ({ id: `lot${n}`, nom: `Lot ${n} — Ouvrage inventé ${n}`, sources: ['rc_table'], ...(n === 2 || n === 4 ? {} : { hors_consultation: true }) }))
const DIT = { hors_liste: 0, sans_intitule: 0, autre_consultation: { phrase: 'Seuls les lots 2 et 4 font l’objet de la présente consultation' } }

test('le règlement n’attribue que deux des cinq lots de l’opération : eux seuls sont proposés, les autres repliés avec sa phrase', () => {
  const html = ecran({ etat: 'trouves', lots: OPERATION, ecartes: DIT })
  assert.match(html, /2 lots dans cette consultation · cochez au moins un lot/)
  assert.match(html, /Ouvrage inventé 2/)
  assert.match(html, /Ouvrage inventé 4/)
  assert.doesNotMatch(html, /Ouvrage inventé [135]|Ou tout le dossier|dans le dossier de l’acheteur/)
  assert.match(html, />Lots hors de cette consultation<\/h2>/)
  assert.match(html, /Le règlement écrit\u00a0: «\u00a0Seuls les lots 2 et 4 font l’objet de la présente consultation\u00a0»/)
  assert.match(html, /aria-expanded="false"[^>]*>Afficher ces 3 lots</)
})

test('la relance d’un seul lot : il est déjà coché, lui et pas tout le dossier', () => {
  const html = ecran({ etat: 'trouves', lots: OPERATION.slice(0, 2), ecartes: DIT })
  assert.match(html, /Cette consultation ne porte que sur un lot\u00a0: il est déjà coché\./)
  assert.match(html, /data-lot="lot2"[^]*?aria-pressed="true"/)
  assert.match(html, />Analyser 1 lot</)
  assert.match(html, />Lot hors de cette consultation<[^]*>Afficher ce lot</)
})

test('un lot d’une autre consultation déjà suivi reste visible, et tout le dossier aussi s’il a été analysé', () => {
  const suivi = (id: string, nom: string | null) => ({ id, nom, etape: 4, activite: null })
  const html = ecran({ etat: 'trouves', lots: OPERATION, ecartes: null }, { selected_lot: 'lot5', mes_lots: [suivi('lot5', 'Lot 5 — Ouvrage inventé 5'), suivi('all', null)] })
  assert.match(html, /Ouvrage inventé 1/)
  assert.match(html, />Replier</)
  assert.match(html, /Ou tout le dossier/)
  assert.match(html, /Le règlement ne les attribue pas dans cette consultation\./)
})

test('le dépôt, l’accueil et la carte de l’AO ne comptent et ne nomment que les lots de cette consultation', () => {
  const ao = { lots_detectes: OPERATION }
  assert.match(faitsDepot([{ type: 'rc', file_size: 0 }], ao), /2 lots repérés, à choisir/)
  assert.equal(cartesDepot([{ type: 'rc', file_size: 0 }], ao).at(-1)?.valeur, '2')
  assert.equal(resteUnLot({ ...ao, mes_lots: [{ id: 'lot2' }, { id: 'lot4' }] } as unknown as Project), false)
  assert.equal(resteUnLot({ ...ao, mes_lots: [{ id: 'lot2' }] } as unknown as Project), true)
  assert.match(sansCommentaires(lire('src/lib/carteAO.ts')), /lotsConsultes\(projet\.lots_detectes\)/)
  assert.match(sansCommentaires(lire('src/lib/intelligence/bulles.ts')), /lotsConsultes\(aLots\[0\]\.lots_detectes\)\.length/)
})
