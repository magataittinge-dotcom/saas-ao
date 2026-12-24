import type { ReactNode } from 'react'
import { useCallback, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useDropzone } from 'react-dropzone'
import { useCreateProject } from '@/hooks/useProject'
import { setPendingUpload } from '@/lib/pendingUpload'
import { dossierGlisse } from '@/lib/dossierGlisse'
import { fichiersEcartes, FORMATS_ACCEPTES, FORMATS_DEPOT, POIDS_MAX, TOUT_EST_PARTI, type NonEnvoyes } from '@/lib/formatsDepot'
import { nomAODepuisFichier } from '@/lib/nomAO'
import { messageErreur } from '@/lib/erreurs'
import { Bouton } from '@/components/ui/bouton'
import { Message } from '@/components/ui/message'
import EntreeFichier from '@/components/depot/EntreeFichier'
import FichiersNonEnvoyes from '@/components/depot/FichiersNonEnvoyes'
import { ZoneDepot, SUITE_DEPOT } from '@/components/depot/ZoneDepot'

interface Props {
  titre: ReactNode
  precision: ReactNode
  /** Le seul geste de l'écran : la zone porte alors le bouton principal « Choisir des fichiers » (écran « Nouvel AO »). */
  geste?: boolean
  /** Dit, à côté du geste, ce que Synorix fera du dossier (écran « Nouvel appel d'offres »). */
  suite?: boolean
  /** Le texte et le bouton au bord gauche, comme le reste du produit (Mes AO sans AO ; jury, tour 3 : « l'état vide centré des kits »). */
  aGauche?: boolean
  className?: string
}

/**
 * Zone de dépôt qui crée l'AO : le nom est tiré du dossier ou du fichier (renommable ensuite), puis on passe à l'étape de
 * dépôt avec le fichier déjà prêt. Partagée par l'écran « Bienvenue », l'écran vide de « Mes AO » et /projects/new.
 * La création peut échouer : on le dit, et on garde le fichier pour réessayer (1.16).
 */
export default function ZoneDepotAO({ titre, precision, geste, suite, aGauche, className }: Props) {
  const navigate = useNavigate()
  const { mutate: createProject, isPending: isCreating } = useCreateProject()
  const [echec, setEchec] = useState<{ message: string; reessayer: () => void } | null>(null)
  const [nonEnvoyes, setNonEnvoyes] = useState<NonEnvoyes>(TOUT_EST_PARTI)

  // Un dossier glissé, un ZIP, un PDF, ou plusieurs fichiers à la fois : l'AO prend le nom du dossier, sinon celui du premier fichier
  // (un ZIP s'il y en a un). Tous partent à l'étape de dépôt, qui les envoie et dit ceux que le navigateur a écartés.
  const creerAvec = useCallback((fichiers: File[], laisses: NonEnvoyes) => {
    setEchec(null)
    const premier = fichiers.find((f) => f.name.toLowerCase().endsWith('.zip')) ?? fichiers[0]
    const name = nomAODepuisFichier(dossierGlisse(fichiers) ?? premier.name)
    createProject({ name }, {
      onSuccess: (project) => {
        setPendingUpload(fichiers, laisses)
        navigate(`/projects/${project.id}/upload`)
      },
      onError: async (err) => {
        setEchec({
          message: await messageErreur(err, "La création de l’AO n’a pas abouti. Vos fichiers sont conservés : réessayez."),
          reessayer: () => creerAvec(fichiers, laisses),
        })
      },
    })
  }, [createProject, navigate])

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop: (fichiers, refus) => {
      if (isCreating) return
      const laisses = fichiersEcartes(refus, fichiers.length === 0)
      if (fichiers.length > 0) creerAvec(fichiers, laisses)
      else setNonEnvoyes(laisses)
    },
    multiple: true,
    accept: FORMATS_ACCEPTES,
    maxSize: POIDS_MAX,
  })

  return (
    <>
      {echec && (
        <Message ton="erreur" className="mb-4 w-full text-left"
          action={<Bouton variante="secondaire" onClick={echec.reessayer}>Réessayer</Bouton>}>
          {echec.message}
        </Message>
      )}
      <FichiersNonEnvoyes fichiers={nonEnvoyes} onFermer={() => setNonEnvoyes(TOUT_EST_PARTI)} className="mb-4 w-full text-left" />
      <ZoneDepot
        racine={{ ...getRootProps(), 'aria-busy': isCreating || undefined }}
        entree={<EntreeFichier {...getInputProps()} />}
        survol={isDragActive}
        titre={isDragActive ? 'Lâchez le dossier ici' : titre}
        phrase={precision}
        bouton={geste ? (
          <Bouton variante="principal" enCours={isCreating} libelleEnCours="Création de l’AO…">Choisir des fichiers</Bouton>
        ) : isCreating ? <p role="status" className="text-sm font-medium text-fg">Création de l’AO…</p> : undefined}
        formats={FORMATS_DEPOT}
        suite={suite ? SUITE_DEPOT : undefined}
        centree={!suite && !aGauche}
        className={`cursor-pointer ${className ?? ''}`}
      />
    </>
  )
}
