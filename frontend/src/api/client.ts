import axios, { type AxiosRequestConfig } from 'axios'
import { useAuthStore } from '../store/auth'

// In dev the Vite proxy rewrites /api → localhost:8000, so BASE_URL stays relative.
// In prod (Vercel) set VITE_API_BASE_URL=https://your-backend.railway.app.
const BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? '') + '/api/v1'

export const apiClient = axios.create({
  baseURL: BASE_URL,
  headers: {
    'Content-Type': 'application/json',
  },
})

// Track if we're currently refreshing to avoid infinite loops
let isRefreshing = false
let refreshSubscribers: Array<(token: string) => void> = []

function onRefreshed(token: string) {
  refreshSubscribers.forEach((cb) => cb(token))
  refreshSubscribers = []
}

function addRefreshSubscriber(cb: (token: string) => void) {
  refreshSubscribers.push(cb)
}

// Request interceptor — inject auth token
apiClient.interceptors.request.use((config) => {
  const token = useAuthStore.getState().accessToken
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

// Response interceptor — handle 401 with token refresh
apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config as AxiosRequestConfig & { _retry?: boolean }

    if (error.response?.status !== 401 || originalRequest._retry) {
      return Promise.reject(error)
    }

    const { refreshToken, setTokens, signOut } = useAuthStore.getState()

    if (!refreshToken) {
      signOut()
      window.location.href = '/auth/signin'
      return Promise.reject(error)
    }

    if (isRefreshing) {
      return new Promise((resolve, reject) => {
        addRefreshSubscriber((newToken: string) => {
          if (originalRequest.headers) {
            originalRequest.headers.Authorization = `Bearer ${newToken}`
          }
          resolve(apiClient(originalRequest))
        })
        void reject
      })
    }

    originalRequest._retry = true
    isRefreshing = true

    try {
      const response = await axios.post(`${BASE_URL}/auth/refresh`, {
        refresh_token: refreshToken,
      })
      const { access_token, refresh_token, expires_in } = response.data
      setTokens(access_token, refresh_token, expires_in)
      apiClient.defaults.headers.common.Authorization = `Bearer ${access_token}`
      onRefreshed(access_token)
      isRefreshing = false
      if (originalRequest.headers) {
        originalRequest.headers.Authorization = `Bearer ${access_token}`
      }
      return apiClient(originalRequest)
    } catch {
      isRefreshing = false
      signOut()
      window.location.href = '/auth/signin'
      return Promise.reject(error)
    }
  },
)
