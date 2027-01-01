import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { AlertCircle, ArrowLeft, Check, CircleHelp, ListChecks } from 'lucide-react'
import { api } from '@/services/api'
import { Bouton, classesBouton } from '@/components/ui/bouton'
import { EtatErreur } from '@/components/ui/etats'
import { Message } from '@/components/ui/message'
import { PastilleEtat } from '@/components/ui/pastille'
import { Sheet, SheetContent, SheetDescription, SheetTitle } from '@/components/ui/sheet'
import { SqueletteLignes } from '@/components/ui/squelette'
import PanneauSource, { type SelectionSource } from '@/components/project/source/PanneauSource'
import { voirLeFait } from '@/components/project/source/voirLeFait'
import EngagementsMemoire from '@/components/memoire/EngagementsMemoire'
import ExigencesMemoire from '@/components/memoire/ExigencesMemoire'
import InformationsACompleter, { type SaisieInformations } from '@/components/memoire/InformationsACompleter'
import PropositionParagraphe, { type EtatProposition } from '@/components/memoire/PropositionParagraphe'
import { annoncer } from '@/components/ui/toast'
import { detailErreur, useFonctionsIA } from '@/lib/fonctionsIA'
import { estDemandee, phraseReport, reponsesDonnees, type Reponses } from '@/lib/informationsMemoire'
import { depassements, nbPages, phraseLongueur, phraseNotes } from '@/lib/longueurMemoire'
import { PASSAGE_INTROUVABLE } from '@/lib/pieceCitee'
import { allerALAncre, pointsAReprendre, resumeRelecture, suiteRelecture, type LigneRelecture, type ReponseRelecture, type SourceLigne, type TypeLigne } from '@/lib/relectureMemoire'
import { cn } from '@/lib/utils'
import type { ProjectDocument } from '@/types'

/**
 * La couleur d'un groupe dit son poids (COULEURS.md), toujours avec son mot et son icône : rouge = hors de la limite du
 * règlement (la longueur) ; ambre = à renseigner ou à vérifier (un passage resté à compléter, un critère à couvrir).
 */
const BLOQUANT: ReadonlySet<TypeLigne> = new Set<TypeLigne>(['longueur'])

/** « 6 passages : nom ; nom ; nom … » : une précision répétée ne se dit qu'une fois, et ne finit pas sur des points de suspension. */
export function detailLisible(detail: string): string {
  const [tete, ...reste] = detail.split(/\s:\s/)
  if (reste.length === 0) return detail
  const coupe = /…\s*$/.test(detail)
  const uniques = [...new Set(reste.join(' : ').replace(/\s*…\s*$/, '').split(/\s*;\s*/).map((m) => m.trim()).filter(Boolean))]
  // une liste coupée par le serveur le dit en mots, pas par des points de suspension au milieu d'une phrase
  return `${tete} : ${uniques.join(' ; ')}${coupe && uniques.length > 1 ? ', entre autres' : ''}`
}

/** Les points à reprendre, rangés sous leur mot (« À compléter », « À couvrir »…), dans l'ordre où ces mots apparaissent. */
export function groupesRelecture(lignes: readonly LigneRelecture[]): { libelle: string; bloquant: boolean; lignes: LigneRelecture[] }[] {
  const groupes: { libelle: string; bloquant: boolean; lignes: LigneRelecture[] }[] = []
  for (const l of lignes) {
    const groupe = groupes.find((g) => g.libelle === l.libelle)
    if (groupe) groupe.lignes.push(l)
    else groupes.push({ libelle: l.libelle, bloquant: BLOQUANT.has(l.type), lignes: [l] })
  }
  return groupes
}

/**
 * La liste courte : les points à reprendre, rangés sous leur mot, dit UNE fois en tête de groupe avec son compte (jury,
 * tour 1 : trente pastilles rouges identiques ne triaient rien) ; ou « Rien à reprendre » et une phrase sobre. Jamais
 * « Conforme » : le contrôle se fait sur les mots, l'entreprise reste juge.
 */
export function ListeRelecture({ donnees, saisie, onAller, onSource, onProposer }: {
  donnees: ReponseRelecture
  saisie: SaisieInformations
  onAller: (ligne: Pick<LigneRelecture, 'ancre'>) => void
  onSource: (source: SourceLigne) => void
  /** C1 (RELECTURE_PROPOSER) : donné seulement quand le serveur dit la fonction allumée ; sinon, aucun bouton. */
  onProposer?: (ligne: LigneRelecture) => void
}) {
  if (donnees.lignes.length === 0) {
    return (
      <div className="space-y-2">
        {pointsAReprendre(donnees) === 0 && <PastilleEtat sens="vert" icone={Check}>Rien à reprendre</PastilleEtat>}
        <p className="text-sm text-fg-2">{donnees.message}</p>
      </div>
    )
  }
  return (
    <div className="space-y-6">
      {groupesRelecture(donnees.lignes).map((g) => (
        <section key={g.libelle} data-groupe-relecture="">
          <h3 className="flex items-center gap-2 text-sm font-semibold text-fg">
            <PastilleEtat sens={g.bloquant ? 'rouge' : 'ambre'} icone={g.bloquant ? AlertCircle : CircleHelp}>{g.libelle}</PastilleEtat>
            <span className="font-medium text-fg-3">{g.lignes.length} {g.lignes.length > 1 ? 'points' : 'point'}</span>
          </h3>
          {g.lignes.some(estDemandee) && (
            <InformationsACompleter informations={g.lignes.filter(estDemandee)} saisie={saisie} onAller={(ancre) => onAller({ ancre })} />
          )}
          <ul className="mt-2">
            {g.lignes.filter((l) => !estDemandee(l)).map((l, i) => (
              <li key={`${l.type}-${i}`} className="border-t border-bord py-3" data-ligne={l.type} data-poids={g.bloquant ? 'bloquant' : 'a-verifier'}>
                <p className="min-w-0 break-words text-sm font-medium text-fg">{detailLisible(l.texte)}</p>
                {l.detail && <p className="mt-0.5 break-words text-xs text-fg-3">{detailLisible(l.detail)}</p>}
                <p className="mt-1 flex flex-wrap items-center gap-x-4 text-sm">
                  {l.ancre && l.section && (
                    <Bouton variante="lien" onClick={() => onAller(l)} className="h-auto min-h-9 min-w-0 shrink whitespace-normal text-left">Aller à : {l.section}</Bouton>
                  )}
                  {l.lien && <Link to={l.lien} className={classesBouton('lien', 'min-h-9')}>Renseigner dans Mon entreprise</Link>}
                  {l.source && <Bouton variante="lien" onClick={() => onSource(l.source as SourceLigne)} className="min-h-9">Voir dans le dossier</Bouton>}
                  {onProposer && l.type === 'sous_critere' && <Bouton variante="lien" onClick={() => onProposer(l)} className="min-h-9">Proposer un paragraphe</Bouton>}
                </p>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  )
}

/**
 * Le bouton « Relire mon mémoire » et son tiroir (la feuille du système : piège de focus, Échap, retour du focus, voile).
 * Le contrôle est fait par le serveur, sans IA ni coût : sous-critères du règlement, pièces de l'offre technique, passages
 * à compléter, DTU hors liste, longueur.
 */
export default function RelectureMemoire({ projectId, lot, onRempli }: {
  projectId: string
  lot: string
  /** Le serveur vient d'écrire dans le mémoire : l'écran relit son texte. */
  onRempli: () => void
}) {
  const [ouvert, setOuvert] = useState(false)
  const [selection, setSelection] = useState<SelectionSource | null>(null)
  const [avis, setAvis] = useState<string | null>(null)
  const [proposition, setProposition] = useState<(EtatProposition & { ligne: LigneRelecture }) | null>(null)
  const [reponses, setReponses] = useState<Reponses>({})      // gardées quand le tiroir se ferme : « Aller à » ne les perd pas
  const fonctions = useFonctionsIA()
  const changer = (o: boolean) => { setOuvert(o); if (!o) { setSelection(null); setAvis(null); setProposition(null) } }

  const { data, isFetching, isError, refetch } = useQuery({
    queryKey: ['relecture-memoire', projectId],
    queryFn: async () => (await api.get<ReponseRelecture>(`/projects/${projectId}/memoire/relecture`)).data,
    enabled: ouvert,
    staleTime: 0,
    refetchOnMount: 'always',
  })
  const { data: docs } = useQuery({
    queryKey: ['project-documents', projectId],
    queryFn: async () => (await api.get<ProjectDocument[]>(`/projects/${projectId}/documents`)).data,
    enabled: ouvert,
  })

  const report = useMutation({
    scope: { id: `memoire-${projectId}` },      // jamais pendant un enregistrement de l'éditeur
    mutationFn: async () => (await api.post<{ informations: number; passages: number }>(`/projects/${projectId}/memoire/informations`, {
      reponses: reponsesDonnees((data?.lignes ?? []).filter(estDemandee), reponses),
    }, { params: { lot } })).data,
    onSuccess: (fait) => {
      setReponses({})
      annoncer(phraseReport(fait), fait.passages ? 'succes' : 'attention')
      onRempli()
      void refetch()
    },
  })

  const aller = (l: Pick<LigneRelecture, 'ancre'>) => {
    if (!l.ancre) return
    changer(false)
    // le tiroir se ferme (le focus revient au bouton), puis la page remonte au passage
    window.setTimeout(() => { allerALAncre(l.ancre) }, 120)
  }

  // C1 — un paragraphe proposé pour un sous-critère « À couvrir » ; rien n'est écrit dans le mémoire.
  const proposer = async (ligne: LigneRelecture) => {
    setProposition({ etat: 'enCours', sousCritere: ligne.texte, ligne })
    try {
      const { data } = await api.post<{ paragraphe: string }>(`/projects/${projectId}/memoire/proposer-paragraphe`, {
        sous_critere: ligne.texte, critere: ligne.detail, ancre: ligne.ancre,
      }, { params: { lot }, timeout: 120_000 })
      setProposition({ etat: 'pret', sousCritere: ligne.texte, texte: data.paragraphe, section: ligne.ancre ? ligne.section : null, ligne })
    } catch (err) {
      setProposition({ etat: 'erreur', sousCritere: ligne.texte, message: detailErreur(err, 'La proposition n’a pas pu se faire. Rien n’a été décompté ; réessayez dans un instant.'), ligne })
    }
  }

  const copier = async (texte: string, ligne: LigneRelecture) => {
    try {
      await navigator.clipboard.writeText(texte)
      annoncer('Paragraphe copié. Collez-le dans la partie.', 'succes')
    } catch {
      annoncer('La copie n’a pas pu se faire. Sélectionnez le texte pour le copier.', 'attention')
      return
    }
    if (ligne.ancre) aller(ligne)
  }

  const ouvrirSource = (source: SourceLigne) => {
    setAvis(null)
    if (source.type === 'exigence') setSelection({ type: 'exigence', id: source.id })
    else if (!voirLeFait(projectId, source, docs, setSelection)) setAvis(PASSAGE_INTROUVABLE)
  }

  return (
    <>
      <Bouton variante="secondaire" onClick={() => changer(true)}>
        <ListChecks aria-hidden="true" /> {resumeRelecture(data && ouvert ? data : null)}
      </Bouton>
      <Sheet open={ouvert} onOpenChange={changer}>
        <SheetContent
          side="right" data-relecture=""
          className={cn('flex w-full flex-col gap-0 bg-surface-0 p-0 sm:max-w-none', selection ? 'sm:w-[min(46rem,100vw)]' : 'sm:w-[min(30rem,100vw)]')}
        >
          <header className="shrink-0 border-b border-bord px-5 py-4 pr-14">
            <SheetTitle className="text-lg font-semibold text-fg">Relire mon mémoire</SheetTitle>
            <SheetDescription className="mt-1 text-sm text-fg-2">
              Synorix compare votre texte au règlement, sans le réécrire : critères, pièces citées, passages à compléter, normes citées, longueur.
            </SheetDescription>
          </header>
          <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
            {proposition ? (
              <PropositionParagraphe
                proposition={proposition}
                onRetour={() => setProposition(null)}
                onCopier={(texte) => { void copier(texte, proposition.ligne) }}
                onReessayer={() => { void proposer(proposition.ligne) }}
              />
            ) : selection ? (
              <div className="space-y-3">
                <Bouton variante="lien" onClick={() => setSelection(null)} className="min-h-9">
                  <ArrowLeft aria-hidden="true" /> Retour à la relecture
                </Bouton>
                <PanneauSource selection={selection} onFermer={() => setSelection(null)} />
              </div>
            ) : isFetching && !data ? (
              <div role="status" aria-busy="true">
                <span className="sr-only">Relecture du mémoire…</span>
                <SqueletteLignes lignes={6} />
              </div>
            ) : isError || !data ? (
              <EtatErreur
                titre="La relecture n’a pas pu se faire"
                detail="La connexion au serveur a échoué. Votre mémoire n’est pas touché."
                onReessayer={() => { void refetch() }} enCours={isFetching}
                className="border-0 px-0 shadow-none"
              />
            ) : (
              <div className="space-y-4">
                {pointsAReprendre(data) > 0 && (
                  <p className="text-sm text-fg-2"><span className="font-semibold text-fg">{resumeRelecture(data)}</span> {suiteRelecture(data)}</p>
                )}
                <ListeRelecture
                  donnees={data} saisie={{
                    reponses, onChange: setReponses, onReporter: () => report.mutate(), enCours: report.isPending,
                    erreur: report.isError ? detailErreur(report.error, 'Vos réponses n’ont pas pu être reportées. Elles sont gardées ici\u00a0: réessayez dans un instant.') : null,
                  }}
                  onAller={aller} onSource={ouvrirSource}
                  onProposer={fonctions.relecture_proposer ? (l) => { void proposer(l) } : undefined}
                />
                <EngagementsMemoire engagements={data.engagements} onAller={(ancre) => aller({ ancre })} />
                <ExigencesMemoire exigences={data.exigences} onAller={(ancre) => aller({ ancre })} onSource={ouvrirSource} />
                {/* trop long : la liste le dit déjà, avec sa source */}
                {depassements(data).length === 0 && <p className="border-t border-bord pt-3 text-xs text-fg-3">Longueur&nbsp;: {nbPages(data.pages)}. {phraseLongueur(data)} {phraseNotes(data)}</p>}
                {avis && <Message ton="attention">{avis}</Message>}
              </div>
            )}
          </div>
        </SheetContent>
      </Sheet>
    </>
  )
}
