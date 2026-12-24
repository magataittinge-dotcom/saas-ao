import { useEffect, useId, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '@/services/api'
import { messageErreur } from '@/lib/erreurs'
import { choixStatut } from '@/lib/etatAO'
import { echeanceAO } from '@/lib/echeance'
import { peutReporter, type ProjetRemise } from '@/lib/dateDeRemise'
import { useChangerRemise } from '@/hooks/useProject'
import type { ProjectStatus } from '@/types'
import { FormulaireRemise } from '@/components/common/DateDeRemise'
import { Bouton } from '@/components/ui/bouton'
import { GroupeRadio } from '@/components/ui/case'
import { Dialogue } from '@/components/ui/dialogue'
import { Message } from '@/components/ui/message'
import { annoncer } from '@/components/ui/toast'

/** Pas un statut du serveur : la date change, l'appel d'offres reste à suivre. */
const REPORT = { valeur: 'reporte' as const, libelle: 'L’acheteur a reporté la date', aide: 'Il reste parmi ceux à suivre, jusqu’à la nouvelle date.' }

/**
 * « Mettre à jour le statut » : le dialogue du système où l'utilisateur dit ce qu'il est advenu d'un appel d'offres.
 *  - remise passée (ou AO en cours) : « Je l'ai déposé », « Je n'ai pas répondu », ou « L'acheteur a reporté la date » : la
 *    nouvelle date s'écrit ici, le statut ne change pas ;
 *  - AO déposé : « Gagné », « Perdu », ou revenir sur le dépôt ;
 *  - AO gagné ou perdu : corriger le résultat, ou revenir à « Déposé » (D16) ;
 *  - AO sans suite : le reprendre.
 * Rien n'est enregistré avant « Enregistrer ». Chaque choix se défait en rouvrant ce dialogue. Les choix sont ceux de `choixStatut`
 * (lib/etatAO.ts), alignés sur ce que le serveur accepte (PATCH /projects/{id}).
 * Composant partagé : Mes AO, l'Accueil, la page d'un AO et l'étape « Télécharger le dossier » le posent tel quel.
 */
export function MettreAJourStatut({ projet, ouvert, onOuvert }: {
  projet: ProjetRemise
  ouvert: boolean
  onOuvert: (ouvert: boolean) => void
}) {
  const choix = choixStatut(projet.status)
  const [status, setStatus] = useState<ProjectStatus | 'reporte' | undefined>(undefined)
  const [erreur, setErreur] = useState<string | null>(null)
  const queryClient = useQueryClient()
  const idReport = useId()
  const report = useChangerRemise(projet.id)
  useEffect(() => { if (ouvert) { setStatus(undefined); setErreur(null) } }, [ouvert, projet.status])

  const { mutate: enregistrer, isPending } = useMutation({
    mutationFn: async (status: ProjectStatus) => { await api.patch(`/projects/${projet.id}`, { status }) },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['projects'] })
      void queryClient.invalidateQueries({ queryKey: ['dashboard-stats'] })
      annoncer('Le statut est mis à jour.', 'succes')
      onOuvert(false)
    },
    onError: async (err) => setErreur(await messageErreur(err, 'Le statut n’a pas pu être enregistré. Réessayez dans un instant.')),
  })
  const enCours = isPending || report.isPending

  return (
    <Dialogue ouvert={ouvert} onOuvert={(o) => { if (!enCours) onOuvert(o) }} taille="petit"
      titre="Mettre à jour le statut" description={projet.name}
      actions={<>
        <Bouton onClick={() => onOuvert(false)} disabled={enCours}>Annuler</Bouton>
        {choix.length > 0 && (
          <Bouton variante="principal" disabled={!status} enCours={enCours} libelleEnCours="Enregistrement…"
            {...(status === 'reporte' ? { type: 'submit', form: idReport } : { onClick: () => { if (status) enregistrer(status) } })}>Enregistrer</Bouton>
        )}
      </>}>
      {choix.length > 0
        ? <GroupeRadio libelle="Statut de l’appel d’offres" valeur={status} onChange={setStatus} disabled={enCours}
            options={[
              ...choix.map((c) => ({ valeur: c.statut as ProjectStatus | 'reporte', libelle: c.libelle, aide: c.aide })),
              ...(peutReporter(projet) ? [REPORT] : []),
            ]} />
        : <p className="text-sm text-fg-2">Le statut de cet appel d’offres ne peut pas changer d’ici.</p>}
      {/* l'heure limite change rarement avec le jour : elle est reprise, la date est à écrire */}
      {status === 'reporte' && (
        <FormulaireRemise id={idReport} libelle="Nouvelle date de remise" depart={{ date: '', heure: echeanceAO(projet)?.heure ?? '' }}
          envoi={report} onFait={() => onOuvert(false)} />
      )}
      {status && status !== 'reporte' && <p className="text-xs text-fg-3">Vous pourrez revenir sur ce choix en rouvrant ce dialogue.</p>}
      {erreur && <Message ton="erreur">{erreur}</Message>}
    </Dialogue>
  )
}

export default MettreAJourStatut
