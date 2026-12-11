import { useEffect, useRef } from 'react'
import { useNavigate, useLocation, useSearchParams } from 'react-router-dom'
import { authApi } from '../../api/auth'
import { useAuthStore } from '../../store/auth'
import Spinner from '../../components/ui/Spinner'

export default function Callback() {
  const navigate = useNavigate()
  const location = useLocation()
  const [searchParams] = useSearchParams()
  const setTokens = useAuthStore((s) => s.setTokens)
  const ranRef = useRef(false)

  useEffect(() => {
    if (ranRef.current) return
    ranRef.current = true

    // Backend error redirect: /auth/callback?error=...
    const oauthError = searchParams.get('error')
    if (oauthError) {
      navigate(`/auth/signin?error=${oauthError}`, { replace: true })
      return
    }

    // Success redirect: /auth/callback#access_token=...
    const hash = location.hash.startsWith('#') ? location.hash.slice(1) : location.hash
    const params = new URLSearchParams(hash)
    const accessToken = params.get('access_token')
    const refreshToken = params.get('refresh_token')
    const expiresIn = params.get('expires_in')

    if (accessToken && refreshToken && expiresIn) {
      setTokens(accessToken, refreshToken, parseInt(expiresIn, 10))
      authApi.getMe().then((u) => useAuthStore.getState().setUser(u)).catch(() => {})
      const destination = sessionStorage.getItem('post_auth_destination')
      sessionStorage.removeItem('post_auth_destination')
      navigate(destination === '/dashboard' ? '/dashboard' : '/onboarding', { replace: true })
    } else {
      navigate('/auth/signin?error=oauth_failed', { replace: true })
    }
  }, [location.hash, navigate, searchParams, setTokens])

  return (
    <div className="min-h-screen bg-gray-50 dark:bg-zinc-950 flex items-center justify-center">
      <div className="flex flex-col items-center gap-4">
        <Spinner size={32} className="text-blue-600" />
        <p className="text-sm text-gray-500 dark:text-zinc-400">Completing sign in...</p>
      </div>
    </div>
  )
}
