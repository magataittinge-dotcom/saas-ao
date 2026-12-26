import { useId, useRef } from 'react'
import { ArrowDown, ArrowUp, Check, ChevronDown, Pencil, Trash2 } from 'lucide-react'
import { EtatElement } from '@/components/etape'
import { Bouton } from '@/components/ui/bouton'
import { ChampTitre } from '@/components/ui/champ'
import { MenuElement, MenuPoints, MenuSeparateur } from '@/components/ui/menu'
import { PastilleEtat } from '@/components/ui/pastille'
import { cn } from '@/lib/utils'
import { MAX_TITRE, ajoutDeLEntreprise, ficheRemplie, libellePoids, type FichePlan, type PartiePlan, type SourcePlan } from '@/lib/planMemoire'
import FichePartie from './FichePartie'
import { ligneDemande } from './demandePar'
import MentionRecoupe from './MentionRecoupe'

/**
 * Une partie du plan : une rangée à filet dans la carte de son groupe (jamais une carte par partie). Son titre se modifie en
 * place, dessous ce qui la justifie (les sous-critères du règlement qu'elle sert avec leur poids, la source quand le dossier
 * l'annonce). Deux gestes à droite : « Fiche » (déplie) et le menu « … » de la rangée, dont chaque geste est écrit en mots
 * (Renommer, Monter, Descendre, Retirer du plan ou Supprimer). Monter et descendre laissent le menu ouvert : on déplace d'un
 * cran à la fois sans le rouvrir ; passée dans un autre chapitre, la partie garde le focus sur son menu.
 * Une partie retirée passe plus bas dans l'écran (DemandesEcartees, PartiesHabituelles), d'où on la remet. Celle que l'entreprise
 * a ajoutée d'elle-même se supprime.
 */
export default function PartiePlanCarte({
  partie, numero, chapitreOuvert, citee, ouverte, peutMonter, peutDescendre, seulementGardee,
  recoupe, onBasculerFiche, onRenommer, onRetirer, onSupprimer, onMonter, onDescendre, onFiche, onVoirSource,
  proposition, onIgnorerProposition,
}: {
  partie: PartiePlan
  /** Son numéro dans le mémoire : « 3 » dans une partie A, B ou C, « 2.1 » dans un chapitre. */
  numero: string
  /** Le numéro du chapitre qu'elle ouvre : elle porte le même titre que lui, et n'a ni titre ni numéro à elle. */
  chapitreOuvert?: string | null
  /** La pièce qui donne le plan, déjà nommée en tête de l'écran. */
  citee?: string | null
  ouverte: boolean
  peutMonter: boolean
  peutDescendre: boolean
  /** C'est la dernière partie gardée : elle ne se retire pas. */
  seulementGardee: boolean
  /** Une partie plus haut sert le même sous-critère avec un titre proche. */
  recoupe?: { cle: string; titre: string } | null
  onBasculerFiche: () => void
  onRenommer: (titre: string) => void
  onRetirer: () => void
  onSupprimer: () => void
  onMonter: () => void
  onDescendre: () => void
  onFiche: (fiche: Partial<FichePlan>) => void
  onVoirSource: (source: SourcePlan) => void
  /** C3 (FICHE_PROPOSEE) : la proposition reçue pour cette fiche, transmise telle quelle. */
  proposition?: string | null
  onIgnorerProposition?: () => void
}) {
  const idFiche = useId()
  const champ = useRef<HTMLTextAreaElement>(null)
  const ajout = ajoutDeLEntreprise(partie)
  const nom = partie.titre || partie.titre_modele || 'cette partie'
  const chapitre = partie.chapitre
  // Ce que le chapitre demande, ou le sous-critère auquel il répond, se lit sous son titre.
  const annoncee = partie.attendues.find((a) => a.id !== chapitre?.id)
  const servis = partie.sous_criteres.filter((s) => !s.id || s.id !== chapitre?.id)

  // Ordinateur : « Fiche » à droite du titre. Téléphone : sous la justification, pour laisser sa largeur au titre.
  const boutonFiche = (classe: string) => (
    // discret (jury, tour 3) : treize boutons bordés, un par rangée, pesaient plus que les titres des parties
    <Bouton variante="discret" onClick={onBasculerFiche} aria-expanded={ouverte} aria-controls={idFiche} className={classe}>
      Fiche
      {ficheRemplie(partie.fiche) && <PastilleEtat sens="vert">Remplie</PastilleEtat>}
      <ChevronDown aria-hidden className={cn('transition-transform duration-survol ease-survol motion-reduce:transition-none', ouverte && 'rotate-180')} />
    </Bouton>
  )

  return (
    <li data-partie={partie.cle} className="min-w-0 border-t border-bord px-4 py-3 first:border-t-0 sm:px-5">
      <div className="flex items-start gap-x-1 sm:gap-x-2">
        <span className={cn('chiffres shrink-0 py-2.5 text-sm font-medium leading-6 text-fg-3', chapitre ? 'w-10' : 'w-6')} aria-hidden>{numero}</span>
        <ChampTitre
          ref={champ}
          valeur={chapitreOuvert ? '' : partie.titre}
          placeholder={chapitreOuvert ? 'Texte du chapitre' : undefined}
          onChange={(titre) => onRenommer(titre || chapitre?.titre || '')}      // sans titre à elle, elle ouvre le chapitre
          maxLength={MAX_TITRE}
          aria-label={chapitreOuvert ? `Titre de la partie qui ouvre le chapitre ${chapitreOuvert}` : `Titre de la partie ${numero}`}
          className="-ml-2 text-base"
        />
        {boutonFiche('px-3 max-sm:hidden')}
        <MenuPoints libelle={`Actions : ${nom}`}>
          <MenuElement onSelect={() => { setTimeout(() => { champ.current?.focus(); champ.current?.select() }, 0) }}>
            <Pencil aria-hidden size={16} strokeWidth={1.5} /> Renommer
          </MenuElement>
          <MenuElement disabled={!peutMonter} onSelect={(e) => { e.preventDefault(); onMonter() }}>
            <ArrowUp aria-hidden size={16} strokeWidth={1.5} /> Monter
          </MenuElement>
          <MenuElement disabled={!peutDescendre} onSelect={(e) => { e.preventDefault(); onDescendre() }}>
            <ArrowDown aria-hidden size={16} strokeWidth={1.5} /> Descendre
          </MenuElement>
          <MenuSeparateur />
          <MenuElement danger disabled={seulementGardee} onSelect={ajout ? onSupprimer : onRetirer}>
            <Trash2 aria-hidden size={16} strokeWidth={1.5} /> {ajout ? 'Supprimer' : 'Retirer du plan'}
          </MenuElement>
        </MenuPoints>
      </div>

      <div className={cn('space-y-1 pb-1', chapitre ? 'pl-12' : 'pl-8')} data-justification="">
        {chapitreOuvert && <p className="text-sm text-fg-2">Il vient juste sous son titre.</p>}
        {servis.length > 0 && (
          <ul className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-fg-2" aria-label="Sous-critères servis">
            {servis.map((s) => (
              <li key={s.nom} className="inline-flex min-w-0 items-center gap-1.5">
                <Check size={14} strokeWidth={2} aria-hidden className="shrink-0 text-vert-ink" />
                <span className="min-w-0 break-words">{libellePoids(s.nom, s.poids)}</span>
              </li>
            ))}
          </ul>
        )}
        {annoncee ? (
          <EtatElement etat="pret" {...ligneDemande(annoncee, onVoirSource, citee)} />
        ) : (
          !chapitre && servis.length === 0 && !ajout && <p className="text-sm text-fg-2">Partie habituelle du mémoire.</p>
        )}
        {recoupe && <MentionRecoupe titre={recoupe.titre} onRetirer={ajout ? onSupprimer : onRetirer} />}
        {boutonFiche('px-3 sm:hidden')}
      </div>

      {ouverte && (
        <div id={idFiche} className={cn(chapitre && 'sm:pl-4')}>
          <FichePartie partie={partie} onChange={onFiche} onVoirSource={onVoirSource} proposition={proposition} onIgnorerProposition={onIgnorerProposition} />
        </div>
      )}
    </li>
  )
}
