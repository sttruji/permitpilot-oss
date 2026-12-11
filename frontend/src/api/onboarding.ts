import { apiClient } from './client'
import type { OnboardingAnswers, OnboardingStatus } from '../types'

export const onboardingApi = {
  async getStatus(): Promise<OnboardingStatus> {
    const { data } = await apiClient.get<OnboardingStatus>('/onboarding/status')
    return data
  },

  async complete(answers: OnboardingAnswers): Promise<OnboardingStatus> {
    const { data } = await apiClient.post<OnboardingStatus>('/onboarding/complete', answers)
    return data
  },

  async skip(): Promise<OnboardingStatus> {
    const { data } = await apiClient.post<OnboardingStatus>('/onboarding/skip')
    return data
  },
}
