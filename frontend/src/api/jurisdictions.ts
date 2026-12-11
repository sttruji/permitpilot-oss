import { apiClient } from './client'
import type { Jurisdiction } from '../types'

/**
 * Jurisdiction catalogue — the markets we review, what each costs, and which
 * permit types each supports.
 *
 * Public endpoint (no auth) so the landing and pricing pages can advertise
 * coverage before sign-up.
 */
export const jurisdictionsApi = {
  async list(): Promise<Jurisdiction[]> {
    const { data } = await apiClient.get<Jurisdiction[]>('/jurisdictions')
    return data
  },
}

/** Render cents as a clean USD string: 500 → "$5", 750 → "$7.50". */
export function formatPrice(cents: number): string {
  const dollars = cents / 100
  return Number.isInteger(dollars) ? `$${dollars}` : `$${dollars.toFixed(2)}`
}
