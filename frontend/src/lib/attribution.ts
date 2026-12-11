/**
 * Where did this visitor come from?
 *
 * As of 2026-07-30 we had sent 109 outreach emails and could not answer that
 * question for a single one of them. The only known conversion was identified
 * by hand, and could not have been identified any other way: they signed up
 * with a personal gmail address, so matching signups to outreach by email
 * domain — the only method available — missed them entirely.
 *
 * This captures the referral token on the first page of the session and holds
 * it until signup, where it is written to the user row. That makes attribution
 * a property of the account rather than a guess made later.
 *
 * Deliberately not an analytics vendor: this is ~40 lines, adds no third-party
 * script, sends nothing to anyone, and answers the specific question we have.
 * A vendor is still worth adding for the "did anyone land and bounce" half,
 * which this cannot see because it only reports on people who sign up.
 *
 * ── 2026-09-06: organic traffic was invisible ────────────────────────────────
 *
 * `readFromUrl` used to `return null` when the URL carried no `r`, `utm_source`
 * or `ref`. Organic search carries none of those, so a visitor who found a
 * guide on Google and signed up recorded NOTHING — not even `landing`, whose
 * own comment says it exists "so we know which page converts". It could only
 * ever say that about traffic which already identified itself.
 *
 * That was the wrong half to be blind to. Cold outreach had converted 1 signup
 * from 224 emails (0.4%) by 2026-09-06, while 68 guide pages ranked organically
 * and could not be credited with anything. The channel with compounding returns
 * was the unmeasured one.
 *
 * Now: a landing page is always recorded. `ref` is empty for organic, which the
 * API stores as NULL — so `attribution IS NULL AND attribution_landing IS NOT
 * NULL` reads as "organic, page known", distinct both from outreach
 * (`attribution IS NOT NULL`) and from rows written before this change (both
 * NULL).
 *
 * First-touch still wins between two refs, but a real token UPGRADES an
 * organic-only record: landing on `/` from Google and then clicking an outreach
 * link in the same session should still credit the outreach, because a token is
 * strictly more informative than a bare path.
 */

const KEY = 'pp_attribution'

export interface Attribution {
  /**
   * Short ref token from outreach (`?r=fu-q3sj`) or a utm_source.
   * Empty for organic arrivals — the API turns that into NULL.
   */
  ref: string
  /** First path the visitor hit, so we know which page converts. */
  landing: string
}

/** Cap lengths client-side so the API never has to reject a signup over this. */
const MAX_REF = 120
const MAX_LANDING = 255

function readFromUrl(search: string, pathname: string): Attribution | null {
  const params = new URLSearchParams(search)

  // `r` is our own short token, used in outreach because the full UTM quartet
  // renders as ~140 characters of visible link text and makes a hand-written
  // email look like a marketing blast. utm_* is still read so paid traffic or
  // a future analytics vendor works without touching this file.
  const ref =
    params.get('r') ||
    params.get('utm_source') ||
    params.get('ref') ||
    ''

  // No early return on a missing ref. An organic visitor has no token and is
  // exactly the visitor we could not previously see; the path they landed on is
  // the whole signal, and it is available here.
  const campaign = params.get('utm_campaign')
  const medium = params.get('utm_medium')
  const parts = [ref, medium, campaign].filter(Boolean)

  return {
    ref: parts.join('/').slice(0, MAX_REF),
    landing: `${pathname}`.slice(0, MAX_LANDING),
  }
}

/**
 * Record attribution if this visit carries one and we have not already stored
 * one this session.
 *
 * First-touch wins. If someone arrives from the follow-up email, wanders to a
 * guide, and signs up three pages later, the follow-up gets the credit — which
 * is the thing we actually want to evaluate. Overwriting on each navigation
 * would credit whatever page happened to be last, which is nearly always the
 * signup page itself and therefore useless.
 *
 * The one permitted overwrite is an organic record gaining a real token. Now
 * that every landing is recorded, an organic first page would otherwise claim
 * first-touch and lock out an outreach link clicked later in the same session —
 * silently making outreach attribution worse in the course of fixing organic.
 * A token beats a bare path, so it replaces one; a token never replaces another
 * token.
 */
export function captureAttribution(search: string, pathname: string): void {
  try {
    const found = readFromUrl(search, pathname)
    if (!found) return

    const raw = sessionStorage.getItem(KEY)
    if (raw) {
      const stored = JSON.parse(raw) as Attribution
      // Already identified, or this visit adds nothing: leave it alone.
      if (stored.ref || !found.ref) return
    }
    sessionStorage.setItem(KEY, JSON.stringify(found))
  } catch {
    // Safari private mode throws on sessionStorage. Attribution is a nice-to-
    // have; never let it break page load.
  }
}

export function getAttribution(): Attribution | null {
  try {
    const raw = sessionStorage.getItem(KEY)
    return raw ? (JSON.parse(raw) as Attribution) : null
  } catch {
    return null
  }
}

export function clearAttribution(): void {
  try {
    sessionStorage.removeItem(KEY)
  } catch {
    /* ignore */
  }
}
