"""
Auth endpoints — email/password and Google OAuth.

POST /auth/signup               — create account + return tokens
POST /auth/signin               — authenticate + return tokens
POST /auth/refresh              — exchange refresh token for new access token
POST /auth/signout              — revoke refresh token
GET  /auth/me                   — return current user profile
GET  /auth/verify-email         — consume email verification token
POST /auth/resend-verification  — resend verification email
POST /auth/forgot-password      — send password-reset email
POST /auth/reset-password       — consume reset token + set new password
GET  /auth/google               — redirect to Google OAuth consent screen
GET  /auth/google/callback      — handle Google OAuth redirect

Rate limits (per IP):
  signup: 5/minute
  signin: 10/minute
  refresh/signout: 20/minute
  google flow: 10/minute
  forgot-password: 5/minute
"""

import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy import delete as sa_delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.config import settings
from ...core.deps import get_current_user
from ...core.email import send_password_reset_email, send_verification_email
from ...core.rate_limit import limiter
from ...core.security import (
    create_access_token,
    generate_oauth_state,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_oauth_state,
    verify_password,
)
from ...db.session import get_db
from ...core.storage import delete_review_uploads
from ...models.onboarding import OnboardingResponse, ScanCredit
from ...models.refresh_token import RefreshToken
from ...models.review import Review
from ...models.user import User
from ...schemas import (
    ForgotPasswordRequest,
    RefreshRequest,
    ResetPasswordRequest,
    SigninRequest,
    SignupRequest,
    TokenResponse,
    UpdateProfileRequest,
    UserResponse,
)
from ...agents.jurisdictions import (
    iter_jurisdictions,
    normalize as normalize_jurisdiction,
)
from ...services.scan_credit_service import grant_complimentary_scan

log = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])

_VERIFY_TOKEN_EXPIRE_HOURS = 24
_RESET_TOKEN_EXPIRE_HOURS = 1
_RESEND_COOLDOWN_SECONDS = 60  # prevent spam-clicking "resend"


def _make_token() -> tuple[str, str]:
    """Return (raw_token, sha256_hex). Store the hash; send the raw token."""
    raw = secrets.token_urlsafe(32)
    hashed = hashlib.sha256(raw.encode()).hexdigest()
    return raw, hashed

_GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
_GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"

# Brute-force lockout: lock the account for LOCKOUT_MINUTES after
# MAX_FAILED_ATTEMPTS consecutive failed signins. Reset on success.
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 15

# A valid-format bcrypt hash used only to spend equivalent CPU on the
# user-not-found branch of /signin so timing cannot reveal which emails
# are registered. Never matches any password.
_DUMMY_BCRYPT_HASH = "$2b$12$46.l5OrCLKgpU0X26ri.c.LvZf8DsQ0uQEHKOCGDterx98GsWMzlm"


# ── helpers ───────────────────────────────────────────────────────────────────

def _token_response(user: User, db_session: AsyncSession) -> Dict[str, Any]:
    """Build token payload — caller must persist the RefreshToken to DB."""
    raw_refresh = generate_refresh_token()
    expires_at = datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_expire_days)
    rt = RefreshToken(
        user_id=user.id,
        token_hash=hash_refresh_token(raw_refresh),
        expires_at=expires_at,
    )
    # Caller adds rt to session
    return {
        "rt_model": rt,
        "access_token": create_access_token(user.id, user.email),
        "refresh_token": raw_refresh,
        "expires_in": settings.access_token_expire_minutes * 60,
    }


def _build_token_response(user: User) -> tuple[RefreshToken, TokenResponse]:
    raw_refresh = generate_refresh_token()
    expires_at = datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_expire_days)
    rt = RefreshToken(
        user_id=user.id,
        token_hash=hash_refresh_token(raw_refresh),
        expires_at=expires_at,
    )
    response = TokenResponse(
        access_token=create_access_token(user.id, user.email),
        refresh_token=raw_refresh,
        expires_in=settings.access_token_expire_minutes * 60,
    )
    return rt, response


# ── endpoints ──────────────────────────────────────────────────────────────────

@router.post("/signup", response_model=TokenResponse, status_code=201)
@limiter.limit("5/minute")
async def signup(
    request: Request,
    body: SignupRequest,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    """Create a new email/password account and return tokens."""
    existing = await db.execute(select(User).where(User.email == body.email))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")

    raw_verify, hashed_verify = _make_token()
    user = User(
        email=body.email,
        hashed_password=hash_password(body.password),
        name=body.name,
        is_verified=False,
        email_verify_token=hashed_verify,
        email_verify_sent_at=datetime.now(timezone.utc),
        # Truncated rather than rejected. These arrive from a query string the
        # visitor can edit, and a signup must never fail over a diagnostic
        # field — losing an account to a malformed tracking param would cost
        # far more than the attribution is worth.
        attribution=(body.attribution or "").strip()[:120] or None,
        attribution_landing=(body.attribution_landing or "").strip()[:255] or None,
    )
    db.add(user)
    await db.flush()  # populate user.id before creating the refresh token

    rt, token_resp = _build_token_response(user)
    db.add(rt)
    await db.commit()

    await send_verification_email(to=user.email, name=user.name, token=raw_verify)
    log.info("[auth] new account created: %s", user.email)
    return token_resp


@router.post("/signin", response_model=TokenResponse)
@limiter.limit("5/minute")
async def signin(
    request: Request,
    body: SigninRequest,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    """Authenticate with email and password."""
    result = await db.execute(select(User).where(User.email == body.email))
    user = result.scalar_one_or_none()

    # Constant-time failure to prevent user enumeration
    if user is None or not user.hashed_password:
        verify_password("dummy", _DUMMY_BCRYPT_HASH)
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    # Lockout gate — checked before password verify so we don't burn bcrypt
    # cycles on an attacker hammering a locked account.
    now = datetime.now(timezone.utc)
    if user.locked_until is not None:
        locked_until_utc = user.locked_until.replace(tzinfo=timezone.utc) if user.locked_until.tzinfo is None else user.locked_until
        if locked_until_utc > now:
            mins_left = max(1, int((locked_until_utc - now).total_seconds() // 60) + 1)
            log.warning("[auth] signin blocked — account locked: %s (%d min remaining)", user.email, mins_left)
            raise HTTPException(
                status_code=429,
                detail=f"Too many failed attempts. Try again in {mins_left} minute(s) or reset your password.",
            )

    if not verify_password(body.password, user.hashed_password):
        user.failed_login_count = (user.failed_login_count or 0) + 1
        if user.failed_login_count >= MAX_FAILED_ATTEMPTS:
            user.locked_until = now + timedelta(minutes=LOCKOUT_MINUTES)
            user.failed_login_count = 0
            db.add(user)
            await db.commit()
            log.warning("[auth] account locked after %d failures: %s", MAX_FAILED_ATTEMPTS, user.email)
            raise HTTPException(
                status_code=429,
                detail=f"Too many failed attempts. Account locked for {LOCKOUT_MINUTES} minutes.",
            )
        db.add(user)
        await db.commit()
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is disabled.")

    # Success — clear any lockout state.
    if user.failed_login_count or user.locked_until:
        user.failed_login_count = 0
        user.locked_until = None
        db.add(user)

    rt, token_resp = _build_token_response(user)
    db.add(rt)
    await db.commit()

    log.info("[auth] signin: %s", user.email)
    return token_resp


@router.post("/refresh", response_model=TokenResponse)
@limiter.limit("20/minute")
async def refresh_token(
    request: Request,
    body: RefreshRequest,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    """Exchange a valid refresh token for a new access token (token rotation)."""
    token_hash = hash_refresh_token(body.refresh_token)
    result = await db.execute(
        select(RefreshToken).where(
            RefreshToken.token_hash == token_hash,
            RefreshToken.is_revoked == False,  # noqa: E712
        )
    )
    rt = result.scalar_one_or_none()

    if rt is None or rt.expires_at.replace(tzinfo=timezone.utc) < datetime.now(timezone.utc):
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token.")

    # Rotate: revoke old, issue new
    rt.is_revoked = True
    db.add(rt)

    user_result = await db.execute(select(User).where(User.id == rt.user_id))
    user = user_result.scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="User not found or inactive.")

    new_rt, token_resp = _build_token_response(user)
    db.add(new_rt)
    await db.commit()

    return token_resp


@router.post("/signout", status_code=204)
@limiter.limit("20/minute")
async def signout(
    request: Request,
    body: RefreshRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    """Revoke the provided refresh token."""
    token_hash = hash_refresh_token(body.refresh_token)
    result = await db.execute(
        select(RefreshToken).where(
            RefreshToken.token_hash == token_hash,
            RefreshToken.user_id == current_user.id,
        )
    )
    rt = result.scalar_one_or_none()
    if rt is not None:
        rt.is_revoked = True
        db.add(rt)
        await db.commit()


@router.delete("/me", status_code=204)
@limiter.limit("3/hour")
async def delete_account(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Permanently delete account data while retaining no-email offer abuse proof."""
    review_ids = list(
        (await db.execute(select(Review.review_id).where(Review.user_id == current_user.id)))
        .scalars()
        .all()
    )
    for review_id in review_ids:
        # Local storage only today; the storage abstraction handles a missing
        # directory harmlessly. A future R2 implementation should mirror this
        # cleanup before enabling that backend for account deletion.
        delete_review_uploads(review_id)

    await db.execute(sa_delete(Review).where(Review.user_id == current_user.id))
    await db.execute(sa_delete(ScanCredit).where(ScanCredit.user_id == current_user.id))
    await db.execute(sa_delete(OnboardingResponse).where(OnboardingResponse.user_id == current_user.id))
    await db.execute(sa_delete(RefreshToken).where(RefreshToken.user_id == current_user.id))
    # ComplimentaryScanRedemption deliberately remains: it contains only an
    # HMAC fingerprint, not an email or user foreign key, and blocks an
    # immediate delete-and-recreate bonus redemption.
    await db.delete(current_user)
    await db.commit()
    log.info("[auth] account deleted: user_id=%s", current_user.id)


@router.get("/me", response_model=UserResponse)
@limiter.limit("60/minute")
async def get_me(request: Request, current_user: User = Depends(get_current_user)) -> UserResponse:
    """Return the current authenticated user's profile."""
    return UserResponse(
        id=current_user.id,
        email=current_user.email,
        name=current_user.name,
        is_verified=current_user.is_verified,
        google_linked=current_user.google_id is not None,
        subscription_tier=current_user.subscription_tier,
        subscription_status=current_user.subscription_status,
        scans_remaining=current_user.scans_remaining or 0,
        # Normalised on the way OUT as well as in. The save path has
        # normalised since jurisdictions were added, but rows written
        # before that still hold aliases like "new_york_city", and every
        # consumer then has to know about them. One tester's dashboard
        # built a builder link reading `?jurisdiction=new_york_city`,
        # which matched none of the canonical slugs the selector offers,
        # so the city was silently dropped and they landed on "Select a
        # city". Returning the canonical slug fixes it for the scanner,
        # the builder, and anything added later.
        default_jurisdiction=normalize_jurisdiction(
            current_user.default_jurisdiction
        ),
    )


@router.patch("/me", response_model=UserResponse)
@limiter.limit("30/minute")
async def update_me(
    request: Request,
    body: UpdateProfileRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserResponse:
    """
    Update the current user's profile. Partial — only the fields present in the
    request body are written.

    Saving `default_jurisdiction` here is what lets the new-review form arrive
    pre-filled. It's stored normalized so the pipeline never has to interpret a
    display string, and an unrecognized value is rejected rather than silently
    dropped — a preference that appears to save but doesn't is worse than an
    error.
    """
    if body.name is not None:
        current_user.name = body.name.strip() or None

    if body.default_jurisdiction is not None:
        raw = body.default_jurisdiction.strip()
        if not raw:
            current_user.default_jurisdiction = None
        else:
            slug = normalize_jurisdiction(raw)
            if slug is None:
                supported = ", ".join(j.slug for j in iter_jurisdictions())
                raise HTTPException(
                    status_code=422,
                    detail=f"Unknown jurisdiction '{raw}'. Supported: {supported}.",
                )
            current_user.default_jurisdiction = slug

    await db.commit()
    await db.refresh(current_user)

    return UserResponse(
        id=current_user.id,
        email=current_user.email,
        name=current_user.name,
        is_verified=current_user.is_verified,
        google_linked=current_user.google_id is not None,
        subscription_tier=current_user.subscription_tier,
        subscription_status=current_user.subscription_status,
        scans_remaining=current_user.scans_remaining or 0,
        # Normalised on the way OUT as well as in. The save path has
        # normalised since jurisdictions were added, but rows written
        # before that still hold aliases like "new_york_city", and every
        # consumer then has to know about them. One tester's dashboard
        # built a builder link reading `?jurisdiction=new_york_city`,
        # which matched none of the canonical slugs the selector offers,
        # so the city was silently dropped and they landed on "Select a
        # city". Returning the canonical slug fixes it for the scanner,
        # the builder, and anything added later.
        default_jurisdiction=normalize_jurisdiction(
            current_user.default_jurisdiction
        ),
    )


# ── Email verification ────────────────────────────────────────────────────────

@router.get("/verify-email", status_code=200)
@limiter.limit("10/minute")
async def verify_email(
    request: Request,
    token: str,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Consume an email verification token and mark the account as verified."""
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    result = await db.execute(select(User).where(User.email_verify_token == token_hash))
    user = result.scalar_one_or_none()

    if user is None:
        raise HTTPException(status_code=400, detail="Invalid or expired verification link.")

    sent_at = user.email_verify_sent_at
    if sent_at is not None:
        sent_at_utc = sent_at.replace(tzinfo=timezone.utc) if sent_at.tzinfo is None else sent_at
        if datetime.now(timezone.utc) - sent_at_utc > timedelta(hours=_VERIFY_TOKEN_EXPIRE_HOURS):
            raise HTTPException(status_code=400, detail="Verification link has expired. Request a new one.")

    user.is_verified = True
    user.email_verify_token = None
    user.email_verify_sent_at = None
    db.add(user)

    # The free scan is granted HERE, not on finishing the onboarding questions.
    #
    # It used to be granted only by `complete_onboarding`, while `skip` granted
    # nothing and the dashboard offered no way back to the questions — so the
    # "first scan free" in every outreach email was reachable only by a path
    # most people never walked. Verifying an email is the thing we actually
    # need to be true before giving something away, and it is the step the user
    # was already asked to take.
    #
    # Non-fatal: a credit that fails to write must not make a verification link
    # look broken. The account is verified either way, and completing the
    # questions still grants as a fallback.
    try:
        granted = await grant_complimentary_scan(
            user_id=user.id, verified_email=user.email, db=db, commit=False
        )
    except Exception:  # noqa: BLE001 — see above; verification outranks the bonus
        granted = False
        log.exception("[auth] complimentary scan grant failed for %s", user.email)

    await db.commit()

    log.info("[auth] email verified: %s (free scan granted: %s)", user.email, granted)
    return {"detail": "Email verified successfully.", "complimentary_scan": granted}


@router.post("/resend-verification", status_code=200)
@limiter.limit("3/minute")
async def resend_verification(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Resend the verification email. Requires a valid access token."""
    if current_user.is_verified:
        return {"detail": "Account is already verified."}

    now = datetime.now(timezone.utc)
    if current_user.email_verify_sent_at is not None:
        sent_at = current_user.email_verify_sent_at
        sent_at_utc = sent_at.replace(tzinfo=timezone.utc) if sent_at.tzinfo is None else sent_at
        if (now - sent_at_utc).total_seconds() < _RESEND_COOLDOWN_SECONDS:
            raise HTTPException(status_code=429, detail="Please wait before requesting another verification email.")

    raw_verify, hashed_verify = _make_token()
    current_user.email_verify_token = hashed_verify
    current_user.email_verify_sent_at = now
    db.add(current_user)
    await db.commit()

    await send_verification_email(to=current_user.email, name=current_user.name, token=raw_verify)
    return {"detail": "Verification email sent."}


# ── Password reset ─────────────────────────────────────────────────────────────

@router.post("/forgot-password", status_code=200)
@limiter.limit("5/minute")
async def forgot_password(
    request: Request,
    body: ForgotPasswordRequest,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Send a password reset email. Always returns 200 to avoid leaking which
    emails are registered.
    """
    result = await db.execute(select(User).where(User.email == body.email))
    user = result.scalar_one_or_none()

    if user is not None and user.hashed_password is not None:
        now = datetime.now(timezone.utc)
        # Throttle: one reset email per minute
        if user.password_reset_sent_at is not None:
            sent_at = user.password_reset_sent_at
            sent_at_utc = sent_at.replace(tzinfo=timezone.utc) if sent_at.tzinfo is None else sent_at
            if (now - sent_at_utc).total_seconds() < _RESEND_COOLDOWN_SECONDS:
                return {"detail": "If that email is registered, a reset link is on its way."}

        raw_reset, hashed_reset = _make_token()
        user.password_reset_token = hashed_reset
        user.password_reset_sent_at = now
        db.add(user)
        await db.commit()

        await send_password_reset_email(to=user.email, name=user.name, token=raw_reset)
        log.info("[auth] password reset requested: %s", user.email)

    return {"detail": "If that email is registered, a reset link is on its way."}


@router.post("/reset-password", status_code=200)
@limiter.limit("10/minute")
async def reset_password(
    request: Request,
    body: ResetPasswordRequest,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Consume a password reset token and set the new password."""
    token_hash = hashlib.sha256(body.token.encode()).hexdigest()
    result = await db.execute(select(User).where(User.password_reset_token == token_hash))
    user = result.scalar_one_or_none()

    if user is None:
        raise HTTPException(status_code=400, detail="Invalid or expired reset link.")

    sent_at = user.password_reset_sent_at
    if sent_at is not None:
        sent_at_utc = sent_at.replace(tzinfo=timezone.utc) if sent_at.tzinfo is None else sent_at
        if datetime.now(timezone.utc) - sent_at_utc > timedelta(hours=_RESET_TOKEN_EXPIRE_HOURS):
            raise HTTPException(status_code=400, detail="Reset link has expired. Request a new one.")

    user.hashed_password = hash_password(body.password)
    user.password_reset_token = None
    user.password_reset_sent_at = None
    # Clear lockout so a legitimate user can sign in after resetting
    user.failed_login_count = 0
    user.locked_until = None
    db.add(user)
    await db.commit()

    log.info("[auth] password reset completed: %s", user.email)
    return {"detail": "Password updated successfully."}


# ── Google OAuth ──────────────────────────────────────────────────────────────

@router.get("/google")
@limiter.limit("10/minute")
async def google_login(request: Request) -> RedirectResponse:
    """Redirect to Google's OAuth consent screen."""
    if not settings.google_client_id:
        raise HTTPException(status_code=501, detail="Google OAuth is not configured.")

    state = generate_oauth_state()
    params = {
        "client_id": settings.google_client_id,
        "redirect_uri": settings.google_redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "access_type": "offline",
        "prompt": "select_account",
    }
    from urllib.parse import urlencode
    url = f"{_GOOGLE_AUTH_URL}?{urlencode(params)}"
    return RedirectResponse(url=url)


@router.get("/google/callback")
@limiter.limit("10/minute")
async def google_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """
    Handle Google OAuth callback. Creates or finds the user and issues tokens,
    then redirects to the frontend with the access token in the URL fragment.
    """
    if error:
        log.warning("[auth] Google OAuth error: %s", error)
        return RedirectResponse(
            url=f"{settings.frontend_url}/auth/callback?error={error}"
        )

    if not code or not state:
        raise HTTPException(status_code=400, detail="Missing code or state parameter.")

    if not verify_oauth_state(state):
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state.")

    # Exchange authorization code for tokens
    async with httpx.AsyncClient() as client:
        token_resp = await client.post(
            _GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "redirect_uri": settings.google_redirect_uri,
                "grant_type": "authorization_code",
            },
            timeout=10.0,
        )

    if token_resp.status_code != 200:
        log.error("[auth] Google token exchange failed: %s", token_resp.text)
        raise HTTPException(status_code=502, detail="Failed to exchange code with Google.")

    google_tokens = token_resp.json()

    # Fetch user info
    async with httpx.AsyncClient() as client:
        info_resp = await client.get(
            _GOOGLE_USERINFO_URL,
            headers={"Authorization": f"Bearer {google_tokens['access_token']}"},
            timeout=10.0,
        )

    if info_resp.status_code != 200:
        raise HTTPException(status_code=502, detail="Failed to fetch Google user info.")

    info = info_resp.json()
    google_id: str = info["sub"]
    email: str = info.get("email", "")
    name: Optional[str] = info.get("name")

    if not email:
        raise HTTPException(status_code=400, detail="Google account has no email address.")

    # Find existing user by google_id, then by email, else create
    result = await db.execute(select(User).where(User.google_id == google_id))
    user = result.scalar_one_or_none()

    if user is None:
        # Check if email already registered (link accounts)
        result = await db.execute(select(User).where(User.email == email))
        user = result.scalar_one_or_none()

    if user is None:
        user = User(
            email=email,
            name=name,
            google_id=google_id,
            is_verified=True,  # Google verifies emails
        )
        db.add(user)
        await db.flush()
    else:
        # Link Google ID if not already linked
        if user.google_id is None:
            user.google_id = google_id
        if not user.is_verified:
            user.is_verified = True
        # A successful Google login clears any password-based lockout state.
        if user.failed_login_count or user.locked_until:
            user.failed_login_count = 0
            user.locked_until = None
        db.add(user)

    rt, token_resp_obj = _build_token_response(user)
    db.add(rt)
    await db.commit()

    log.info("[auth] Google signin: %s", user.email)

    # Redirect to frontend with tokens in fragment (never in query string)
    fragment = (
        f"access_token={token_resp_obj.access_token}"
        f"&refresh_token={token_resp_obj.refresh_token}"
        f"&expires_in={token_resp_obj.expires_in}"
    )
    return RedirectResponse(url=f"{settings.frontend_url}/auth/callback#{fragment}")
