import { apiClient } from './client'
import type { AuthTokens, User } from '../types'
import { getAttribution } from '../lib/attribution'

export const authApi = {
  async signUp(email: string, password: string, name: string): Promise<AuthTokens> {
    // Attached here rather than at the call site so every signup path carries
    // it and none can forget. The backend treats it as diagnostic and
    // truncates, so a junk value cannot fail the request.
    const attr = getAttribution()
    const { data } = await apiClient.post<AuthTokens>('/auth/signup', {
      email,
      password,
      name,
      attribution: attr?.ref,
      attribution_landing: attr?.landing,
    })
    return data
  },

  async signIn(email: string, password: string): Promise<AuthTokens> {
    const { data } = await apiClient.post<AuthTokens>('/auth/signin', { email, password })
    return data
  },

  async signOut(refreshToken: string): Promise<void> {
    await apiClient.post('/auth/signout', { refresh_token: refreshToken })
  },

  async getMe(): Promise<User> {
    const { data } = await apiClient.get<User>('/auth/me')
    return data
  },

  getGoogleAuthUrl(): string {
    const base = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000'
    return `${base}/api/v1/auth/google`
  },

  async updateProfile(
    fields: { name?: string; defaultJurisdiction?: string },
  ): Promise<User> {
    // Partial update — omitted keys are left untouched by the backend. Pass
    // defaultJurisdiction: '' to clear the saved preference.
    const body: Record<string, string> = {}
    if (fields.name !== undefined) body.name = fields.name
    if (fields.defaultJurisdiction !== undefined) {
      body.default_jurisdiction = fields.defaultJurisdiction
    }
    const { data } = await apiClient.patch<User>('/auth/me', body)
    return data
  },

  async changePassword(currentPassword: string, newPassword: string): Promise<void> {
    await apiClient.post('/auth/change-password', {
      current_password: currentPassword,
      new_password: newPassword,
    })
  },

  async deleteAccount(): Promise<void> {
    await apiClient.delete('/auth/me')
  },

  async verifyEmail(token: string): Promise<void> {
    await apiClient.get('/auth/verify-email', { params: { token } })
  },

  async resendVerification(): Promise<void> {
    await apiClient.post('/auth/resend-verification')
  },

  async forgotPassword(email: string): Promise<void> {
    await apiClient.post('/auth/forgot-password', { email })
  },

  async resetPassword(token: string, password: string): Promise<void> {
    await apiClient.post('/auth/reset-password', { token, password })
  },
}
