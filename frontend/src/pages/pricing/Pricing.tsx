import { useEffect, useState } from 'react' // live price IDs
import { Link, useNavigate } from 'react-router-dom'
import { Check } from 'lucide-react'
import { useAuthStore } from '../../store/auth'
import { subscriptionsApi } from '../../api/subscriptions'
import { jurisdictionsApi, formatPrice } from '../../api/jurisdictions'
import type { Jurisdiction } from '../../types'
import PageWrapper from '../../components/layout/PageWrapper'
import Button from '../../components/ui/Button'
import { cn } from '../../lib/utils'

const PLANS = [
  {
    name: 'Starter',
    monthlyPrice: 24,
    annualTotal: 240,
    annualMonthly: 20,
    monthlyPriceId: 'price_1U5BQu1Jevz5ZpiHtBZ2mplC',
    annualPriceId: 'price_1U5BUd1Jevz5ZpiHobqwHwJB',
    scans: 5,
    features: [
      'Light & deep scans',
      '1-month rollover',
      'PDF export',
      'Scan history',
    ],
    popular: false,
  },
  {
    name: 'Pro',
    monthlyPrice: 49,
    annualTotal: 490,
    annualMonthly: 41,
    monthlyPriceId: 'price_1U5BVK1Jevz5ZpiHBfZOsGNg',
    annualPriceId: 'price_1U5BXT1Jevz5ZpiH89J4O9NE',
    scans: 12,
    features: [
      'Light & deep scans',
      '1-month rollover',
      'PDF export',
      'Scan history',
      'Priority processing',
    ],
    popular: true,
  },
  {
    name: 'Studio',
    monthlyPrice: 99,
    annualTotal: 990,
    annualMonthly: 83,
    monthlyPriceId: 'price_1U5BZq1Jevz5ZpiHpVhWRCID',
    annualPriceId: 'price_1U5BjM1Jevz5ZpiHmXUzYC2F',
    scans: 30,
    features: [
      'Light & deep scans',
      '1-month rollover',
      'PDF export',
      'Scan history',
      'Priority processing',
      'Team access (coming soon)',
    ],
    popular: false,
  },
]

export default function Pricing() {
  const [annual, setAnnual] = useState(false)
  const [loadingId, setLoadingId] = useState<string | null>(null)
  const [error, setError] = useState('')
  const token = useAuthStore((s) => s.accessToken)
  const navigate = useNavigate()

  // Per-scan prices differ by city, so they come from /jurisdictions rather than
  // being hardcoded here — pricing.py is the single source of truth and the
  // Austin rate is an active experiment.
  const [payg, setPayg] = useState<Jurisdiction[]>([])
  useEffect(() => {
    let cancelled = false
    jurisdictionsApi
      .list()
      .then((list) => !cancelled && setPayg(list))
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [])

  async function handleSubscribe(priceId: string) {
    if (!token) {
      navigate('/auth/signup?from=pricing')
      return
    }
    setError('')
    setLoadingId(priceId)
    try {
      const { checkout_url } = await subscriptionsApi.createCheckout(priceId)
      window.location.href = checkout_url
    } catch {
      setError('Failed to start checkout. Please try again.')
      setLoadingId(null)
    }
  }

  return (
    <PageWrapper>
      <div className="max-w-5xl mx-auto px-4 sm:px-6 py-12">
        <div className="text-center mb-10">
          <h1 className="text-3xl font-semibold text-gray-900 dark:text-gray-50 mb-3">
            Simple, transparent pricing
          </h1>
          <p className="text-base text-gray-500 dark:text-zinc-400 max-w-xl mx-auto">
            Contractors save hundreds per month compared to pay-as-you-go. Pick a plan and start catching issues before submission.
          </p>

          <div className="inline-flex items-center gap-2 mt-6 bg-gray-100 dark:bg-zinc-800 rounded-lg p-1">
            <button
              onClick={() => setAnnual(false)}
              className={cn(
                'px-4 py-1.5 rounded-md text-sm font-medium transition-all duration-100',
                !annual
                  ? 'bg-white dark:bg-zinc-900 text-gray-900 dark:text-gray-50 shadow-sm'
                  : 'text-gray-500 dark:text-zinc-400 hover:text-gray-700 dark:hover:text-zinc-200',
              )}
            >
              Monthly
            </button>
            <button
              onClick={() => setAnnual(true)}
              className={cn(
                'flex items-center gap-2 px-4 py-1.5 rounded-md text-sm font-medium transition-all duration-100',
                annual
                  ? 'bg-white dark:bg-zinc-900 text-gray-900 dark:text-gray-50 shadow-sm'
                  : 'text-gray-500 dark:text-zinc-400 hover:text-gray-700 dark:hover:text-zinc-200',
              )}
            >
              Annual
              <span className="text-xs font-semibold px-1.5 py-0.5 rounded-full bg-green-100 dark:bg-green-900/40 text-green-700 dark:text-green-400">
                Save 17%
              </span>
            </button>
          </div>
        </div>

        {error && (
          <div className="mb-6 text-center">
            <p className="text-sm text-red-600 dark:text-red-400">{error}</p>
          </div>
        )}

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
          {PLANS.map((plan) => {
            const priceId = annual ? plan.annualPriceId : plan.monthlyPriceId
            const displayPrice = annual ? plan.annualMonthly : plan.monthlyPrice

            return (
              <div
                key={plan.name}
                className={cn(
                  'relative flex flex-col rounded-xl border bg-white dark:bg-zinc-900 p-6',
                  plan.popular
                    ? 'border-blue-500 dark:border-blue-500 shadow-md'
                    : 'border-gray-200 dark:border-zinc-800',
                )}
              >
                {plan.popular && (
                  <div className="absolute -top-3 left-1/2 -translate-x-1/2">
                    <span className="text-xs font-semibold px-2.5 py-1 rounded-full bg-blue-600 text-white">
                      Most Popular
                    </span>
                  </div>
                )}

                <div className="mb-5">
                  <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-1">
                    {plan.name}
                  </h2>
                  <div className="flex items-end gap-1">
                    <span className="text-3xl font-bold text-gray-900 dark:text-gray-50">
                      ${displayPrice}
                    </span>
                    <span className="text-sm text-gray-500 dark:text-zinc-400 mb-1">/mo</span>
                  </div>
                  {annual && (
                    <p className="text-xs text-gray-400 dark:text-zinc-500 mt-0.5">
                      ${plan.annualTotal}/yr billed annually
                    </p>
                  )}
                </div>

                <div className="mb-5">
                  <p className="text-sm font-medium text-gray-700 dark:text-gray-300 mb-3">
                    {plan.scans} scans/month
                  </p>
                  <ul className="space-y-2">
                    {plan.features.map((feature) => (
                      <li key={feature} className="flex items-center gap-2 text-sm text-gray-600 dark:text-zinc-400">
                        <Check size={14} className="text-green-500 shrink-0" />
                        {feature}
                      </li>
                    ))}
                  </ul>
                </div>

                <div className="mt-auto">
                  <Button
                    variant={plan.popular ? 'primary' : 'secondary'}
                    size="md"
                    className="w-full"
                    loading={loadingId === priceId}
                    disabled={loadingId !== null && loadingId !== priceId}
                    onClick={() => handleSubscribe(priceId)}
                  >
                    Subscribe
                  </Button>
                </div>
              </div>
            )
          })}
        </div>

        <div className="mt-12 rounded-xl border border-gray-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-6">
          <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-1">
            Pay as you go
          </h2>
          <p className="text-sm text-gray-500 dark:text-zinc-400 mb-4">
            No commitment. Pay per scan when you need it. Per-scan pricing is set
            per city.
          </p>
          <div className="space-y-4 mb-5">
            {payg.map((j) => (
              <div key={j.slug}>
                <p className="text-xs font-medium text-gray-500 dark:text-zinc-400 mb-1.5">
                  {j.display_name}, {j.state}
                </p>
                <div className="flex flex-col sm:flex-row gap-4">
                  <div className="flex-1 rounded-lg border border-gray-100 dark:border-zinc-800 bg-gray-50 dark:bg-zinc-800/60 px-4 py-3">
                    <p className="text-xs text-gray-500 dark:text-zinc-400 mb-0.5">Light scan</p>
                    <p className="text-xl font-bold text-gray-900 dark:text-gray-50">
                      {formatPrice(j.light_scan_cents)}
                    </p>
                    <p className="text-xs text-gray-400 dark:text-zinc-500">per scan</p>
                  </div>
                  <div className="flex-1 rounded-lg border border-gray-100 dark:border-zinc-800 bg-gray-50 dark:bg-zinc-800/60 px-4 py-3">
                    <p className="text-xs text-gray-500 dark:text-zinc-400 mb-0.5">Deep scan</p>
                    <p className="text-xl font-bold text-gray-900 dark:text-gray-50">
                      {formatPrice(j.deep_scan_cents)}
                    </p>
                    <p className="text-xs text-gray-400 dark:text-zinc-500">per scan</p>
                  </div>
                </div>
              </div>
            ))}
          </div>
          <Link to="/review/new">
            <Button variant="secondary" size="sm">
              Start a scan
            </Button>
          </Link>
        </div>
      </div>
    </PageWrapper>
  )
}
