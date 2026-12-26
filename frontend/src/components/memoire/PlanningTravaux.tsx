import { useState } from 'react'
import { Plus } from 'lucide-react'
import { Bouton } from '@/components/ui/bouton'
import { Champ, ChampNombre } from '@/components/ui/champ'
import { Dialogue } from '@/components/ui/dialogue'
import { Message } from '@/components/ui/message'
import { messageErreur } from '@/lib/erreurs'
import { aCompleterDansLePlanning, dureeTotale, phasesDatees, resumePlanning, DUREE_MAX, PHASES_MAX, TOTAL_MAX, type PhaseTravaux } from '@/lib/planningTravaux'

interface Props {
  phases: readonly PhaseTravaux[]
  /** Les travaux du lot lus dans le planning de l'acheteur : proposés tant que le mémoire n'a pas de planning. */
  acheteur: readonly PhaseTravaux[]
  /** Où il se dessine : « dans le mémoire », « ici, dans le Word et le PDF ». */
  ou: string
  onEnregistrer: (phases: PhaseTravaux[]) => Promise<void> | void
  desactive?: boolean
}

/** Le planning des travaux, en une ligne : ce que le mémoire dessine, et le geste qui le pose ou le change. Le même avant et après la rédaction. */
export default function PlanningTravaux({ phases, acheteur, ou, onEnregistrer, desactive }: Props) {
  const [depart, setDepart] = useState<readonly PhaseTravaux[] | null>(null)
  return (
    <div data-planning-travaux="" className="flex flex-wrap items-center gap-x-4 text-sm text-fg-2">
      <span className="min-w-0 break-words">
        Planning des travaux&nbsp;: {phases.length > 0 ? `${resumePlanning(phases)}, dessiné ${ou}.` : `dessiné ${ou} dès que vous donnez vos phases.`}
      </span>
      {phases.length > 0
        ? <Bouton variante="lien" disabled={desactive} onClick={() => setDepart(phases)}>Modifier le planning</Bouton>
        : <>
          {acheteur.length > 0 && (
            <Bouton variante="lien" disabled={desactive} onClick={() => setDepart(acheteur)}>
              {acheteur.length > 1 ? `Reprendre les ${acheteur.length} phases de l’acheteur` : 'Reprendre la phase de l’acheteur'}
            </Bouton>
          )}
          <Bouton variante="lien" disabled={desactive} onClick={() => setDepart([])}>Saisir mes phases</Bouton>
        </>}
      {depart && (
        <EditeurPlanning depart={depart} deja={phases.length > 0} onFermer={() => setDepart(null)} onEnregistrer={onEnregistrer} />
      )}
    </div>
  )
}

const VIDE: PhaseTravaux = { nom: '', duree_semaines: 0 }

function EditeurPlanning({ depart, deja, onFermer, onEnregistrer }: {
  depart: readonly PhaseTravaux[]
  deja: boolean
  onFermer: () => void
  onEnregistrer: Props['onEnregistrer']
}) {
  const [phases, setPhases] = useState<PhaseTravaux[]>(depart.length > 0 ? phasesDatees(depart).map(({ nom, duree_semaines, debut_semaine }) => ({ nom, duree_semaines, debut_semaine })) : [VIDE])
  const [enCours, setEnCours] = useState(false)
  const [erreur, setErreur] = useState<string | null>(null)
  const saisies = phases.filter((p) => p.nom.trim() || p.duree_semaines)
  const reste = aCompleterDansLePlanning(saisies)

  const enregistrer = async () => {
    setEnCours(true)
    setErreur(null)
    try {
      await onEnregistrer(saisies.map((p) => ({ nom: p.nom.trim(), duree_semaines: p.duree_semaines, debut_semaine: p.debut_semaine || undefined })))
      onFermer()
    } catch (err) {
      setErreur(await messageErreur(err, 'Le planning n’a pas pu être enregistré. Réessayez dans un instant.'))
      setEnCours(false)
    }
  }
  return (
    <Dialogue ouvert onOuvert={(o) => { if (!o && !enCours) onFermer() }} taille="grand" titre="Planning des travaux"
      description="Vos phases, en semaines depuis le début du chantier. Deux phases peuvent se chevaucher."
      actions={<>
        <Bouton variante="secondaire" disabled={enCours} onClick={onFermer}>Annuler</Bouton>
        <Bouton variante="principal" enCours={enCours} libelleEnCours="Enregistrement…" disabled={reste !== null || (saisies.length === 0 && !deja)}
          onClick={() => { void enregistrer() }}>{saisies.length === 0 && deja ? 'Retirer le planning' : 'Enregistrer'}</Bouton>
      </>}>
      <SaisiePhases phases={phases} onPhases={setPhases} />
      <p className="text-sm text-fg-2" role="status">{reste ?? (saisies.length > 0 ? `${resumePlanning(saisies)}.` : 'Sans phase, le mémoire ne porte pas de planning.')}</p>
      {erreur && <Message ton="erreur">{erreur}</Message>}
    </Dialogue>
  )
}

/** Une ligne par phase : son nom, sa première semaine, sa durée, et sa place dans le chantier dessinée dessous. */
export function SaisiePhases({ phases, onPhases }: { phases: readonly PhaseTravaux[]; onPhases: (phases: PhaseTravaux[]) => void }) {
  const datees = phasesDatees(phases)
  const total = Math.max(1, dureeTotale(phases))
  const changer = (i: number, change: Partial<PhaseTravaux>) => onPhases(phases.map((p, j) => (j === i ? { ...p, ...change } : p)))
  return (
    <div className="grid grid-cols-1 gap-3">
      {phases.length > 0 && (
        <ul aria-label="Phases du planning" className="grid grid-cols-1 gap-3 min-[769px]:-m-1 min-[769px]:max-h-[55vh] min-[769px]:overflow-y-auto min-[769px]:p-1">
          {datees.map((p, i) => (
            <li key={i} className="grid grid-cols-[1fr_1fr_auto] items-center gap-2 sm:grid-cols-[minmax(0,1fr)_8rem_8rem_auto]">
              <Champ className="max-sm:col-span-3" aria-label={`Nom de la phase ${i + 1}`} placeholder="Nom de la phase" maxLength={200}
                value={p.nom} onChange={(e) => changer(i, { nom: e.target.value })} />
              <ChampNombre aria-label={`Semaine de début de la phase ${i + 1}`} avant="Début S" min={1} max={TOTAL_MAX}
                valeur={phases[i].debut_semaine === 0 ? null : p.debut_semaine} onChange={(n) => changer(i, { debut_semaine: n == null ? 0 : Math.round(n) })} />
              <ChampNombre aria-label={`Durée de la phase ${i + 1}, en semaines`} unite="sem." min={1} max={DUREE_MAX}
                valeur={p.duree_semaines || null} onChange={(n) => changer(i, { duree_semaines: n == null ? 0 : Math.round(n) })} />
              <Bouton variante="discret" aria-label={`Retirer la phase ${i + 1}`} onClick={() => onPhases(phases.filter((_, j) => j !== i))}>Retirer</Bouton>
              <span aria-hidden className="relative col-span-full block h-1.5 overflow-hidden rounded-pilule bg-surface-1">
                {p.duree_semaines > 0 && (
                  <span className="absolute inset-y-0 rounded-pilule bg-accent-ui" style={{ left: `${((p.debut_semaine - 1) / total) * 100}%`, width: `${(p.duree_semaines / total) * 100}%` }} />
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
      {phases.length < PHASES_MAX && (
        <Bouton className="justify-self-start" onClick={() => onPhases([...phases, VIDE])}><Plus aria-hidden /> Ajouter une phase</Bouton>
      )}
    </div>
  )
}
