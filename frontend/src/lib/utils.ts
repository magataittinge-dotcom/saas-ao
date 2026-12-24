import { type ClassValue, clsx } from 'clsx'
import { twMerge } from 'tailwind-merge'

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

/** « 7,5 % » : la virgule française, et un signe qui ne passe jamais seul à la ligne. */
export const pourcent = (n: number): string => `${String(n).replace('.', ',')}\u00a0%`

export function formatMontant(amount: number): string {
  return new Intl.NumberFormat('fr-FR', {
    style: 'currency',
    currency: 'EUR',
    maximumFractionDigits: 0,
  }).format(amount)
}
