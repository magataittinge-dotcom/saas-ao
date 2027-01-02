import { useState } from 'react'
import { Link } from 'react-router-dom'
import { ChevronDown } from 'lucide-react'
import MemoirePreflight, { QuotaMemoire, usePhasesAcheteur, type PreflightSelection } from '@/components/project/MemoirePreflight'
import PlanningAcheteur from '@/components/project/PlanningAcheteur'
import PlanningTravaux from '@/components/memoire/PlanningTravaux'
import type { VariablesMemoire } from '@/lib/memoireGeneration'
import { useDonneesEntreprise } from '@/components/entreprise/useDonneesEntreprise'
import { avancementTotal, libelleAvancement, type DonneesEntreprise } from '@/lib/entreprise/avancement'
import { Bouton } from '@/components/ui/bouton'
import { Carte } from '@/components/ui/carte'
import { Champ, ChampDate, ChampNombre, GroupeChamp, ZoneTexte } from '@/components/ui/champ'
import { Message } from '@/components/ui/message'
import { espacesFr } from '@/lib/espacesFr'
import { joursDeVisite, statutVisite } from '@/lib/carteAO'
import type { SourceFait, VisiteLue } from '@/types'

interface Props {
  projectId: string
  variables: VariablesMemoire
  onVariables: (v: VariablesMemoire) => void
  onPreflight: (sel: PreflightSelection) => void
  /** Ancien compte du serveur (18 champs) : plus lu, le profil se compte comme dans Mon entreprise (R23). */
  stats?: { filled: number; total: number; nom_entreprise: string | null } | null
  hasMemoire: boolean
  /** Une génération est en cours (ou en reprise après rechargement). */
  enCours: boolean
  /** Synorix travaille sur un autre lot : la phrase qui dit lequel, et la rédaction attend. */
  attente?: string | null
  erreur: string | null
  /** La dernière rédaction s'est arrêtée avant la fin (pas un refus au lancement) : le geste devient « Relancer la rédaction ». */
  echec?: boolean
  onGenerer: () => void
  onVoirSource: (source: SourceFait) => void
  /** Le délai du lot que l'analyse a lu : rappelé sous le champ à remplir. */
  delaiDuDossier?: string | null
  /** Un accord-cadre à bons de commande : le délai est celui d'une commande, facultatif, et il n'y a pas de planning d'ensemble. */
  parCommandes?: boolean
  /** Les délais de commande que le règlement note, dans ses mots ; vide : aucun. */
  delaisNotes?: string
  /** Le dossier demande ou note un planning : ses phases se donnent, même pour un accord-cadre. */
  planningDemande?: boolean
  /** Ce que le dossier dit de la visite du site : demandée ou possible, sa date se donne avec l'essentiel ; sinon, dans les options. */
  visite?: VisiteLue | null
}

/** Le profil en une ligne : le compte de Mon entreprise (informations indispensables), ou rien tant que les données ne sont pas là. */
export function LigneProfil({ donnees }: { donnees: DonneesEntreprise | null }) {
  if (!donnees) return null
  return (
    <p className="text-sm text-fg-2">
      Profil de l’entreprise : <span className="chiffres">{libelleAvancement(avancementTotal(donnees))}</span>
      {' · '}
      <Link to="/company" className="font-medium text-fg underline underline-offset-2">Compléter</Link>
    </p>
  )
}

/**
 * S5 — préparation du mémoire. En haut : les 2 champs demandés et le bouton, le profil en une ligne.
 * En dessous, repliés : annexes, références, équipe et matériel. Le repli est un <details> :
 * son contenu reste monté, donc la sélection du pré-contrôle part au serveur même repliée.
 * Champs, bouton, carte et message sont ceux du système ; les deux champs du haut sont les seuls demandés, le premier seul pour un
 * accord-cadre, où chaque commande a son délai (la date de la
 * visite les suit quand le dossier en parle ; vide, le mémoire ne dit rien), tout ce qui
 * est dans le repli est facultatif (le titre du repli le dit une fois).
 */
export default function FormulaireMemoire({
  projectId, variables, onVariables, onPreflight, hasMemoire, enCours, attente = null, erreur, echec = false, onGenerer, onVoirSource, delaiDuDossier, parCommandes = false, delaisNotes = '',
  planningDemande = false, visite,
}: Props) {
  // R23 — un seul compte : les informations indispensables de Mon entreprise (identité, moyens, certifications).
  const donnees = useDonneesEntreprise()
  const { phases: phasesAcheteur } = usePhasesAcheteur(projectId)
  const maj = (cle: Exclude<keyof VariablesMemoire, 'gantt_phases'>) => (e: { target: { value: string } }) =>
    onVariables({ ...variables, [cle]: e.target.value })
  const [visiteFausse, setVisiteFausse] = useState(false)      // une date mal écrite : le mémoire partirait sans la visite
  const manque = !variables.nb_ouvriers || (!parCommandes && !variables.delai)
  const notes = parCommandes && delaisNotes && `Le règlement note\u00a0: ${delaisNotes}. Ce que vous ne dites pas ici reste à compléter dans le mémoire.`
  const ouvriers = variables.nb_ouvriers === '' ? null : Number(variables.nb_ouvriers)
  const visitePrevue = visite?.statut === 'obligatoire' || visite?.statut === 'facultative'
  const champVisite = (
    <GroupeChamp
      libelle="Visite du site, si vous l’avez faite"
      aide={`${visite && visitePrevue ? `Dans le dossier\u00a0: ${[statutVisite(visite).toLowerCase(), joursDeVisite(visite)].filter(Boolean).join(', ')}. ` : ''}Sans date, le mémoire ne dit pas qu’elle a eu lieu.`}
    >
      <ChampDate valeur={variables.visite_le || null} onFausse={setVisiteFausse} onChange={(jour) => onVariables({ ...variables, visite_le: jour ?? '' })} />
    </GroupeChamp>
  )

  return (
    <div className="space-y-4">
      {/* ── L'essentiel : 2 champs, un bouton ── */}
      <Carte className="space-y-4">
        <div className="grid gap-4 sm:grid-cols-2">
          <GroupeChamp libelle="Nombre d’ouvriers dédiés" aide="Chefs d’équipe compris, chef de chantier et conducteur de travaux en plus. Exemple : 4">
            <ChampNombre
              valeur={Number.isFinite(ouvriers) ? ouvriers : null} min={0}
              onChange={(n) => onVariables({ ...variables, nb_ouvriers: n == null ? '' : String(Math.round(n)) })}
            />
          </GroupeChamp>
          <GroupeChamp libelle={notes ? 'Vos délais (facultatif)' : parCommandes ? 'Délai d’une commande courante (facultatif)' : 'Délai estimé'}
            aide={notes || (delaiDuDossier ? `Dans le dossier\u00a0: ${espacesFr(delaiDuDossier)}` : parCommandes ? 'Exemple\u00a0: travaux commencés 10 jours après la commande' : 'Exemple\u00a0: 3 mois')}>
            <Champ value={variables.delai} onChange={maj('delai')} />
          </GroupeChamp>
          {visitePrevue && champVisite}
        </div>
        <PlanningAcheteur projectId={projectId} delai={variables.delai} onDelai={(delai) => onVariables({ ...variables, delai })} onVoirSource={onVoirSource} />
        {(!parCommandes || planningDemande || variables.gantt_phases.length > 0) && (
          <PlanningTravaux phases={variables.gantt_phases} acheteur={phasesAcheteur} ou="dans le mémoire"
            onEnregistrer={(gantt_phases) => onVariables({ ...variables, gantt_phases })} />
        )}

        {erreur && <Message ton="erreur">{erreur}</Message>}

        <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
          <Bouton variante="principal" onClick={onGenerer} disabled={enCours || attente !== null || manque || visiteFausse}>
            {echec ? 'Relancer la rédaction' : hasMemoire ? 'Régénérer le mémoire' : 'Rédiger le mémoire'}
          </Bouton>
          <QuotaMemoire projectId={projectId} />
          {/* le bouton attend ces champs : l'écran dit lesquels (jury, tour 3 : un aplat grisé sans explication) */}
          {!enCours && (attente || manque) && (
            <p className="basis-full text-sm text-fg-2">
              {attente ?? `Indiquez le nombre d’ouvriers dédiés${parCommandes ? '' : ' et le délai estimé'}\u00a0: la rédaction se lance ensuite.`}
            </p>
          )}
        </div>
      </Carte>

      {/* ── Le profil, en une ligne ── */}
      <LigneProfil donnees={donnees.profil ? donnees : null} />

      {/* ── Options, repliées ── */}
      <details className="group rounded-carte border border-bord">
        <summary className="flex min-h-11 cursor-pointer list-none flex-wrap items-center justify-between gap-x-3 gap-y-1 px-4 py-3 text-sm font-semibold text-fg [&::-webkit-details-marker]:hidden">
          Options (facultatif)
          <span className="flex items-center gap-2 text-xs font-normal text-fg-3">
            profil local, références, annexes, équipe, matériel
            <ChevronDown aria-hidden size={18} strokeWidth={1.5} className="shrink-0 transition-transform duration-survol ease-survol group-open:rotate-180 motion-reduce:transition-none" />
          </span>
        </summary>
        <div className="space-y-4 px-4 pb-4">
          <MemoirePreflight projectId={projectId} onChange={onPreflight} />

          <div className="space-y-4">
            <div>
              <h3 className="text-sm font-semibold text-fg">Informations spécifiques à ce chantier</h3>
              <p className="mt-1 text-xs text-fg-3">Ces informations seront intégrées dans le mémoire de cet appel d’offres.</p>
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <GroupeChamp libelle="Chef de chantier — nom" aide="Exemple : Jean Dupont">
                <Champ value={variables.chef_chantier_nom} onChange={maj('chef_chantier_nom')} />
              </GroupeChamp>
              <GroupeChamp libelle="Qualification du chef de chantier" aide="Exemple : 15 ans d’expérience, CACES R482">
                <Champ value={variables.chef_chantier_qualification} onChange={maj('chef_chantier_qualification')} />
              </GroupeChamp>
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <GroupeChamp libelle="Conducteur de travaux — nom" aide="Exemple : Marie Martin">
                <Champ value={variables.conducteur_travaux_nom} onChange={maj('conducteur_travaux_nom')} />
              </GroupeChamp>
              <GroupeChamp libelle="Qualification du conducteur de travaux" aide="Exemple : ingénieur BTP, 10 ans ITE/ravalement">
                <Champ value={variables.conducteur_travaux_qualification} onChange={maj('conducteur_travaux_qualification')} />
              </GroupeChamp>
            </div>

            <GroupeChamp libelle="Matériel spécifique au chantier" aide="Exemple : échafaudage tubulaire R200, nacelle articulée 20 m…">
              <ZoneTexte value={variables.materiel_specifique} onChange={maj('materiel_specifique')} rows={2} />
            </GroupeChamp>

            {!visitePrevue && champVisite}

            <GroupeChamp libelle="Contraintes particulières" aide="Exemple : site occupé, horaires restreints 8 h-17 h…">
              <ZoneTexte value={variables.particularites} onChange={maj('particularites')} rows={2} />
            </GroupeChamp>
          </div>
        </div>
      </details>
    </div>
  )
}
