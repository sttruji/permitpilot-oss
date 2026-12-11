import { apiClient } from './client'
import type { SubscriptionStatus } from '../types'

export const subscriptionsApi = {
  async createCheckout(priceId: string): Promise<{ checkout_url: string; session_id: string }> {
    const { data } = await apiClient.post<{ checkout_url: string; session_id: string }>(
      '/subscriptions/checkout',
      { price_id: priceId },
    )
    return data
  },

  async getStatus(): Promise<SubscriptionStatus> {
    const { data } = await apiClient.get<SubscriptionStatus>('/subscriptions/status')
    return data
  },

  async openPortal(): Promise<{ url: string }> {
    const { data } = await apiClient.post<{ url: string }>('/subscriptions/portal')
    return data
  },
}
