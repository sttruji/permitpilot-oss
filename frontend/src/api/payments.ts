import { apiClient } from './client'

interface CheckoutResponse {
  checkout_url: string
  session_id: string
}

export const paymentsApi = {
  async createCheckoutSession(reviewId: string): Promise<CheckoutResponse> {
    const { data } = await apiClient.post<CheckoutResponse>('/payments/checkout', {
      review_id: reviewId,
    })
    return data
  },

  async confirmPayment(reviewId: string): Promise<{ status: string; message: string }> {
    const { data } = await apiClient.post(`/payments/confirm/${reviewId}`)
    return data
  },
}
