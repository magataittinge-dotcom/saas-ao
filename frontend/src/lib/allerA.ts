/** Amène ce bloc de la page en haut de l'écran (sans animation si le mouvement est réduit). */
export function allerA(id: string): void {
  const reduit = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  document.getElementById(id)?.scrollIntoView({ behavior: reduit ? 'auto' : 'smooth', block: 'start' })
}
