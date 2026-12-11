/**
 * Turn any API error into a string that is safe to render.
 *
 * Eleven call sites did this instead:
 *
 *     (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
 *
 * The cast is a lie, and TypeScript cannot catch it because the shape is only
 * known at runtime. FastAPI returns `detail` as a STRING for HTTPException
 * (409 "An account with this email already exists.") but as an ARRAY OF
 * OBJECTS for a 422 validation failure:
 *
 *     [{ type, loc, msg, input, ctx }]
 *
 * Assigned into a field typed `string` and rendered as `<p>{error}</p>`, that
 * array throws "Objects are not valid as a React child". The app has no error
 * boundary, so React unmounts the whole tree and the user gets a blank page —
 * no message, no form, no way back except reloading.
 *
 * Hit on 2026-09-06 walking signup as a new user: an email on a reserved TLD
 * passed the client-side regex, failed Pydantic's EmailStr, and white-screened
 * the signup form. Any 422 from any of those eleven endpoints does the same.
 *
 * So: one function, always returns a string, never throws.
 */

interface ValidationItem {
  msg?: unknown
  loc?: unknown
}

function fieldName(loc: unknown): string {
  // Pydantic's loc is ["body", "password"] — the last element is the field.
  if (!Array.isArray(loc) || loc.length === 0) return ''
  const last = loc[loc.length - 1]
  return typeof last === 'string' && last !== 'body' ? last : ''
}

function fromValidationItem(item: ValidationItem): string {
  const msg = typeof item.msg === 'string' ? item.msg : 'is invalid'
  const field = fieldName(item.loc)
  if (!field) return msg
  // "password: String should have at least 10 characters"
  return `${field}: ${msg}`
}

/**
 * @param err     whatever was caught
 * @param fallback shown when the error carries nothing renderable
 */
export function apiErrorMessage(err: unknown, fallback = 'Something went wrong. Please try again.'): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail

  if (typeof detail === 'string' && detail.trim()) return detail

  // 422: an array of validation items. Join them so a user who got two things
  // wrong is told about both rather than the first only.
  if (Array.isArray(detail)) {
    const parts = detail
      .map((d) => (d && typeof d === 'object' ? fromValidationItem(d as ValidationItem) : String(d)))
      .filter(Boolean)
    if (parts.length) return parts.join('. ')
  }

  // A lone object — same shape, not wrapped in a list.
  if (detail && typeof detail === 'object') {
    const one = fromValidationItem(detail as ValidationItem)
    if (one) return one
  }

  // Axios puts a readable string here for network failures and timeouts.
  const message = (err as { message?: unknown })?.message
  if (typeof message === 'string' && message.trim()) return message

  return fallback
}
