import { useEffect, useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { Check, FileCheck2, Gift, MailCheck, ShieldCheck } from 'lucide-react'
import { authApi } from '../../api/auth'
import { onboardingApi } from '../../api/onboarding'
import { useAuthStore } from '../../store/auth'
import Button from '../../components/ui/Button'
import Input from '../../components/ui/Input'
import Spinner from '../../components/ui/Spinner'
import { apiErrorMessage } from '../../lib/apiError'

const permitTypes = [
  ['adu', 'ADU / JADU'],
  ['solar_storage', 'Solar / storage'],
  ['kitchen_bath', 'Kitchen / bath'],
  ['decks', 'Deck'],
  ['garage_conversion', 'Garage conversion'],
  ['electrical_panel_upgrade', 'Electrical panel upgrade'],
  ['addition', 'Addition'],
] as const

export default function Onboarding() {
  const navigate = useNavigate()
  const user = useAuthStore((s) => s.user)
  const setUser = useAuthStore((s) => s.setUser)
  const [loading, setLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)
  const [resending, setResending] = useState(false)
  const [sent, setSent] = useState(false)
  const [error, setError] = useState('')
  const [role, setRole] = useState('')
  const [volume, setVolume] = useState('')
  const [selectedTypes, setSelectedTypes] = useState<string[]>([])
  const [pain, setPain] = useState('')
  const [companyName, setCompanyName] = useState('')
  const [website, setWebsite] = useState('')

  useEffect(() => {
    let mounted = true
    async function load() {
      try {
        const profile = user ?? await authApi.getMe()
        if (!user) setUser(profile)
        const status = await onboardingApi.getStatus()
        if (!mounted) return
        if (status.status !== 'pending') {
          navigate(status.has_complimentary_credit ? '/review/new' : '/dashboard', { replace: true })
          return
        }
      } catch {
        if (mounted) setError('We could not load the onboarding step. Please try again.')
      } finally {
        if (mounted) setLoading(false)
      }
    }
    void load()
    return () => { mounted = false }
  }, [navigate, setUser, user])

  function togglePermitType(value: string) {
    setSelectedTypes((current) => {
      if (current.includes(value)) return current.filter((item) => item !== value)
      if (current.length >= 3) return current
      return [...current, value]
    })
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault()
    if (!role || !volume || !pain || selectedTypes.length === 0) {
      setError('Choose an answer for each required question and at least one permit type.')
      return
    }
    setError('')
    setSubmitting(true)
    try {
      const status = await onboardingApi.complete({
        role,
        packets_per_month: volume,
        permit_types: selectedTypes,
        biggest_pain: pain,
        company_name: companyName || undefined,
        website: website || undefined,
      })
      navigate(status.has_complimentary_credit ? '/review/new' : '/dashboard', { replace: true })
    } catch (err: unknown) {
      const message = apiErrorMessage(err)
      setError(message ?? 'We could not save your answers. Please try again.')
    } finally {
      setSubmitting(false)
    }
  }

  async function handleSkip() {
    setError('')
    setSubmitting(true)
    try {
      await onboardingApi.skip()
      navigate('/dashboard', { replace: true })
    } catch {
      setError('We could not save that choice. Please try again.')
      setSubmitting(false)
    }
  }

  async function handleResend() {
    setResending(true)
    try {
      await authApi.resendVerification()
      setSent(true)
    } finally {
      setResending(false)
    }
  }

  if (loading) {
    return <div className="min-h-screen bg-gray-50 dark:bg-zinc-950 flex items-center justify-center"><Spinner size={28} className="text-blue-600" /></div>
  }

  if (user && !user.is_verified) {
    return (
      <div className="min-h-screen bg-gray-50 dark:bg-zinc-950 flex items-center justify-center px-4">
        <div className="w-full max-w-md rounded-2xl border border-gray-200 bg-white p-8 text-center shadow-sm dark:border-zinc-800 dark:bg-zinc-900">
          <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl bg-amber-100 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300"><MailCheck size={22} /></div>
          {/* This screen said "Verify your email to unlock the bonus", then
              "sign back in and we'll take you straight to the questions".
              Three problems, on the first screen a new account ever sees:
              "the bonus" is named nowhere they have been, they are already
              signed in so being told to sign in again is a dead end, and the
              only forward link was styled as the weakest thing on the page
              while Resend — useless before the first email arrives — was the
              button. Watched a test persona stall here after clicking a CTA
              that said "Get your pre-check — $5".

              Now: name the reward, say what to do, and let them past. */}
          <h1 className="mt-5 text-xl font-semibold">Confirm your email to claim your free scan</h1>
          <p className="mt-3 text-sm leading-relaxed text-gray-500 dark:text-zinc-400">
            We sent a link to <span className="font-medium text-gray-700 dark:text-zinc-200">{user.email}</span>.
            Click it and your first scan — Light or Deep, your choice — is on us. No card needed.
          </p>
          <p className="mt-2 text-xs text-gray-400 dark:text-zinc-500">
            You are already signed in here. This tab will be ready when you get back.
          </p>
          <Button className="mt-6 w-full" onClick={() => navigate('/dashboard')}>
            Look around first
          </Button>
          <button
            onClick={handleResend}
            disabled={resending}
            className="mt-4 block w-full text-sm font-medium text-gray-500 hover:text-gray-800 disabled:opacity-60 dark:text-zinc-400 dark:hover:text-zinc-100"
          >
            {sent ? 'Verification email sent' : 'Didn’t get it? Resend the link'}
          </button>
        </div>
      </div>
    )
  }

  return (
    <div className="min-h-screen bg-gray-50 px-4 py-10 dark:bg-zinc-950 sm:py-14">
      <main className="mx-auto w-full max-w-2xl">
        <div className="rounded-2xl border border-gray-200 bg-white p-6 shadow-sm dark:border-zinc-800 dark:bg-zinc-900 sm:p-9">
          <div className="flex items-start gap-4">
            <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-blue-600 text-white shadow-lg shadow-blue-500/20"><Gift size={21} /></div>
            {/* The scan is no longer payment for answering — verifying the email
                grants it, so promising it here would be selling something the
                reader already owns. Asking plainly is the honest version, and
                it costs nothing if they decline. */}
            <div><p className="text-xs font-bold uppercase tracking-[0.14em] text-blue-700 dark:text-blue-400">Your free scan is ready</p><h1 className="mt-1 text-2xl font-semibold tracking-tight">Four quick questions, if you have a minute.</h1><p className="mt-2 text-sm leading-relaxed text-gray-500 dark:text-zinc-400">Your credit is already on the account — use it on a Light or Deep Scan whenever you like. These answers just help us prioritise which permit work to build next. Skip them and nothing is lost.</p></div>
          </div>

          <form className="mt-8 space-y-7" onSubmit={handleSubmit}>
            <Question label="1. What best describes you?">
              <select value={role} onChange={(e) => setRole(e.target.value)} className="select-control"><option value="">Choose one</option><option value="designer_drafter">Designer / drafter</option><option value="general_contractor">General contractor</option><option value="permit_expediter">Permit expediter</option><option value="architect">Architect</option><option value="solar_electrical_contractor">Solar / electrical contractor</option><option value="homeowner">Homeowner</option><option value="other">Other</option></select>
            </Question>

            <Question label="2. About how many permit packets do you process each month?">
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">{[['0', '0'], ['1_2', '1–2'], ['3_5', '3–5'], ['6_10', '6–10'], ['11_plus', '11+']].map(([value, label]) => <ChoiceButton key={value} selected={volume === value} onClick={() => setVolume(value)}>{label}</ChoiceButton>)}</div>
            </Question>

            <Question label="3. Which permit types are most valuable to you?" hint="Choose up to three.">
              <div className="grid gap-2 sm:grid-cols-2">{permitTypes.map(([value, label]) => <ChoiceButton key={value} selected={selectedTypes.includes(value)} disabled={!selectedTypes.includes(value) && selectedTypes.length >= 3} onClick={() => togglePermitType(value)}><span className="flex-1 text-left">{label}</span>{selectedTypes.includes(value) && <Check size={15} />}</ChoiceButton>)}</div>
            </Question>

            <Question label="4. What is your biggest pre-submittal pain?">
              <select value={pain} onChange={(e) => setPain(e.target.value)} className="select-control"><option value="">Choose one</option><option value="missing_forms">Missing forms or requirements</option><option value="plan_coordination">Plan coordination across sheets</option><option value="zoning_code">Zoning or code uncertainty</option><option value="corrections_resubmittals">Corrections and resubmittals</option><option value="client_handoff">Client handoff / approvals</option><option value="other">Other</option></select>
            </Question>

            <div className="grid gap-4 border-t border-gray-100 pt-6 dark:border-zinc-800 sm:grid-cols-2"><Input label="Company name" value={companyName} onChange={(e) => setCompanyName(e.target.value)} placeholder="Optional" /><Input label="Website" value={website} onChange={(e) => setWebsite(e.target.value)} placeholder="Optional" /></div>

            {error && <p className="text-sm text-red-600 dark:text-red-400">{error}</p>}

            <div className="flex flex-col-reverse gap-3 border-t border-gray-100 pt-6 dark:border-zinc-800 sm:flex-row sm:items-center sm:justify-between"><button type="button" onClick={handleSkip} disabled={submitting} className="text-sm font-medium text-gray-500 hover:text-gray-800 disabled:opacity-50 dark:text-zinc-400 dark:hover:text-zinc-100">Skip for now — no bonus credit</button><Button type="submit" loading={submitting}><FileCheck2 size={15} /> Unlock complimentary scan</Button></div>
          </form>

          <p className="mt-6 flex items-start gap-2 text-xs leading-relaxed text-gray-400 dark:text-zinc-500"><ShieldCheck size={14} className="mt-0.5 shrink-0" /> We use these answers to improve PermitPilot and personalize what we build next. One complimentary credit per verified email.</p>
        </div>
      </main>
    </div>
  )
}

function Question({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return <fieldset><legend className="text-sm font-semibold text-gray-900 dark:text-gray-50">{label}</legend>{hint && <p className="mt-1 text-xs text-gray-500 dark:text-zinc-400">{hint}</p>}<div className="mt-3">{children}</div></fieldset>
}

function ChoiceButton({ selected, children, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement> & { selected: boolean }) {
  return <button type="button" className={`flex min-h-10 items-center gap-2 rounded-lg border px-3 py-2 text-sm font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${selected ? 'border-blue-500 bg-blue-50 text-blue-700 dark:border-blue-500 dark:bg-blue-950/40 dark:text-blue-300' : 'border-gray-200 bg-white text-gray-600 hover:border-gray-300 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:border-zinc-600'}`} {...props}>{children}</button>
}
