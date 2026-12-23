import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'

/** Un autre onglet : l'offre que l'on regarde reste à l'écran. */
function Texte({ vers, children }: { vers: string; children: ReactNode }) {
  return (
    <Link to={vers} target="_blank" rel="noopener noreferrer" className="text-fg-2 underline underline-offset-4 hover:text-fg">
      {children}<span className="sr-only"> (nouvel onglet)</span>
    </Link>
  )
}

/**
 * Ce que l'on accepte en s'abonnant (CGV, article 3), sous toute grille dont les boutons ouvrent le paiement. La version
 * acceptée part avec le paiement (`VERSION_CONDITIONS`, backend/routers/stripe_billing.py).
 */
export default function AccordConditions() {
  return (
    <p className="text-xs text-fg-3">
      En vous abonnant, vous acceptez les <Texte vers="/legal/cgv">conditions de vente</Texte>, les{' '}
      <Texte vers="/legal/cgu">conditions d’utilisation</Texte> et l’<Texte vers="/legal/traitement-des-donnees">accord de traitement des données</Texte>.
    </p>
  )
}
