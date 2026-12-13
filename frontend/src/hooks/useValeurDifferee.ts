import { useEffect, useState } from 'react'

/** La valeur, mais seulement `delaiMs` après son dernier changement (pas d'appel serveur à chaque clic). */
export function useValeurDifferee<T>(valeur: T, delaiMs: number): T {
  const [differee, setDifferee] = useState(valeur)
  useEffect(() => {
    const t = setTimeout(() => setDifferee(valeur), delaiMs)
    return () => clearTimeout(t)
  }, [valeur, delaiMs])
  return differee
}
