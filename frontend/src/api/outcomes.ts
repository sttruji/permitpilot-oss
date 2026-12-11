import { apiClient } from './client'
import type { Outcome, OutcomeRequest } from '../types'

export const outcomesApi = {
  async getOutcome(reviewId: string): Promise<Outcome> {
    const res = await apiClient.get(`/reviews/${reviewId}/outcome`)
    return res.data
  },
  async submitOutcome(reviewId: string, data: OutcomeRequest): Promise<Outcome> {
    const res = await apiClient.post(`/reviews/${reviewId}/outcome`, data)
    return res.data
  },
  async uploadCorrectionLetter(
    reviewId: string,
    file: File,
  ): Promise<{ message: string; correction_letter_saved: boolean; rescan_available: boolean }> {
    const form = new FormData()
    form.append('file', file)
    const res = await apiClient.post(`/reviews/${reviewId}/outcome/correction-letter`, form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
    return res.data
  },
}
