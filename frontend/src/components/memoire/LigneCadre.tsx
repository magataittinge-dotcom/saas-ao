import type { UseQueryResult } from '@tanstack/react-query'
import { EtatElement } from '@/components/etape'
import { Bouton } from '@/components/ui/bouton'
import { phraseCadre, type CadreAcheteur } from '@/lib/cadreAcheteur'

/**
 * Sous le mémoire à télécharger : est-il écrit dans le fichier que l'acheteur donne à remplir, et le geste pour changer.
 * Aucun cadre dans le dossier : rien. Un cadre que Synorix n'a pas pu remplir est un point à vérifier, pas un détail.
 */
export function LigneCadre({ requete, onChoisir, enCours }: {
  requete: Pick<UseQueryResult<CadreAcheteur | null>, 'data' | 'isError' | 'isFetching' | 'refetch'>
  onChoisir: (cadre: boolean) => void
  enCours: boolean
}) {
  const cadre = requete.data
  if (requete.isError) {
    return (
      <p className="mt-1.5 max-w-prose text-sm text-fg-2">
        Synorix n’a pas pu vérifier si l’acheteur donne un cadre à remplir.{' '}
        <Bouton variante="lien" className="px-0" onClick={() => { void requete.refetch() }} enCours={requete.isFetching}>Réessayer</Bouton>
      </p>
    )
  }
  if (!cadre) return null
  const aVerifier = !cadre.rempli && cadre.raison !== 'choix'
  return (
    <div className="mt-1.5 max-w-prose">
      {aVerifier && <EtatElement etat="a-verifier" texte="Cadre de l’acheteur à vérifier" />}
      <p className="break-words text-sm text-fg-2">{phraseCadre(cadre)}</p>
      {!aVerifier && (
        <Bouton variante="lien" className="px-0" onClick={() => onChoisir(!cadre.rempli)} enCours={enCours} libelleEnCours="Enregistrement…">
          {cadre.rempli ? 'Reprendre la mise en page habituelle' : 'L’écrire dans ce cadre'}
        </Bouton>
      )}
    </div>
  )
}
