/**
 * Un fichier lâché à côté d'une zone de dépôt : le navigateur quittait Synorix pour l'ouvrir, et ce qui n'était pas enregistré
 * était perdu. Hors d'une zone, la page le refuse et le curseur le montre. Une zone (ligne d'une pièce, case de Mon entreprise)
 * a déjà pris l'événement quand il arrive ici ; un texte déplacé dans un champ n'est pas concerné.
 */
export function retenirFichiersLaches(page: EventTarget = window): void {
  const retenir = (evenement: Event) => {
    const { dataTransfer } = evenement as DragEvent
    if (evenement.defaultPrevented || !dataTransfer?.types.includes('Files')) return
    evenement.preventDefault()
    dataTransfer.dropEffect = 'none'
  }
  page.addEventListener('dragover', retenir)
  page.addEventListener('drop', retenir)
}
