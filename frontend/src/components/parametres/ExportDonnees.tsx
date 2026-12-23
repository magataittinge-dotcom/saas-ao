import { useState } from 'react'
import { Download } from 'lucide-react'
import { useAuthStore } from '@/stores/authStore'
import { Bouton } from '@/components/ui/bouton'
import { RangeeCarte } from '@/components/ui/carte'
import { PHRASE_MEMBRE_EXPORT, exporterMesDonnees, messageRefusExport } from '@/lib/exportDonnees'

/**
 * La rangée « Exporter mes données » de la carte « Compte », juste avant la suppression du compte. Un clic : le serveur
 * prépare l'adresse de l'archive, le navigateur la télécharge, la page reste utilisable. Ouverte à toutes les offres.
 */
export default function ExportDonnees() {
  const membre = useAuthStore((s) => s.user?.role === 'member')
  const [enCours, setEnCours] = useState(false)
  const [resultat, setResultat] = useState<{ erreur: boolean; phrase: string } | null>(null)

  const exporter = async () => {
    setResultat(null)
    setEnCours(true)
    try {
      setResultat({ erreur: false, phrase: await exporterMesDonnees() })
    } catch (err) {
      setResultat({ erreur: true, phrase: await messageRefusExport(err) })
    } finally {
      setEnCours(false)
    }
  }

  return (
    <RangeeCarte className="flex-wrap justify-between gap-x-6 gap-y-2" data-export-donnees="">
      <span className="min-w-0 flex-1 basis-64 text-sm text-fg-2">
        Garder une copie de tout : vos fichiers, vos mémoires en Word et vos données
      </span>
      {membre ? (
        <span className="min-w-0 basis-full text-sm text-fg-2">{PHRASE_MEMBRE_EXPORT}</span>
      ) : (
        <Bouton onClick={() => { void exporter() }} enCours={enCours} libelleEnCours="Un instant…">
          <Download aria-hidden />Exporter mes données
        </Bouton>
      )}
      {resultat && (
        <p role={resultat.erreur ? 'alert' : 'status'}
          className={resultat.erreur ? 'w-full text-sm font-medium text-rouge-ink' : 'w-full text-sm text-fg-2'}>
          {resultat.phrase}
        </p>
      )}
    </RangeeCarte>
  )
}
