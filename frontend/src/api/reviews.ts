import { apiClient } from './client'
import type { Review, ReportResponse, CreateReviewResponse, ScanHistoryEntry, ScanHistoryEntryWithReport } from '../types'

export const reviewsApi = {
  async createReview(
    files: File[],
    jurisdiction: string,
    permitType?: string,
    address?: string,
    scanType: 'light' | 'deep' = 'light',
  ): Promise<CreateReviewResponse> {
    const formData = new FormData()
    files.forEach((file) => formData.append('files', file))
    // Required. The backend 422s without it rather than defaulting, because
    // San José and Austin are reviewed against different code stacks — a
    // guessed jurisdiction produces confident findings against the wrong code.
    formData.append('jurisdiction', jurisdiction)
    if (permitType) formData.append('permit_type', permitType)
    if (address) formData.append('address', address)
    formData.append('scan_type', scanType)

    const { data } = await apiClient.post<CreateReviewResponse>('/reviews', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
    return data
  },

  async getReview(id: string): Promise<Review> {
    const { data } = await apiClient.get<Review>(`/reviews/${id}`)
    return data
  },

  async listReviews(): Promise<Review[]> {
    const { data } = await apiClient.get<Review[]>('/reviews')
    return data
  },

  async getReport(id: string): Promise<ReportResponse> {
    const { data } = await apiClient.get<ReportResponse>(`/reports/${id}`)
    return data
  },

  async downloadReport(id: string): Promise<void> {
    const response = await apiClient.get(`/reports/${id}/pdf`, { responseType: 'blob' })
    const url = URL.createObjectURL(new Blob([response.data], { type: 'application/pdf' }))
    const a = document.createElement('a')
    a.href = url
    a.download = `permitpilot-report-${id.slice(0, 8)}.pdf`
    a.click()
    URL.revokeObjectURL(url)
  },

  async getHistory(id: string): Promise<ScanHistoryEntry[]> {
    const { data } = await apiClient.get<ScanHistoryEntry[]>(`/reports/${id}/history`)
    return data
  },

  async getHistoricalReport(id: string, scanNumber: number): Promise<ScanHistoryEntryWithReport> {
    const { data } = await apiClient.get<ScanHistoryEntryWithReport>(
      `/reports/${id}/history/${scanNumber}`,
    )
    return data
  },

  async rescanReview(id: string, files: File[]): Promise<CreateReviewResponse> {
    const formData = new FormData()
    files.forEach((file) => formData.append('files', file))
    const { data } = await apiClient.post<CreateReviewResponse>(`/reviews/${id}/rescan`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
    return data
  },
}
