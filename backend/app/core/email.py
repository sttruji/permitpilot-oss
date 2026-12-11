"""
Transactional email via Resend (https://resend.com).

No-op when RESEND_API_KEY is not configured so local dev works without any
email service. Calls Resend's REST API directly using httpx — no extra package.
"""

from __future__ import annotations

import logging
from typing import Optional

import httpx

from .config import settings

log = logging.getLogger(__name__)

_RESEND_SEND_URL = "https://api.resend.com/emails"


async def _send(*, to: str, subject: str, html: str) -> bool:
    """
    Send one email. Returns whether it actually went out.

    The return value was added on 2026-08-18 for project invites. Verification
    and password-reset mail can fail quietly because the user can ask for
    another one; an invite cannot, because the person who needs to know it
    failed is the SENDER, and they will otherwise sit waiting for a reply from
    somebody who was never told anything. Existing callers ignore the bool and
    are unaffected.
    """
    if not settings.resend_api_key:
        log.info("[email] RESEND_API_KEY not set — skipping email to %s: %s", to, subject)
        return False

    payload = {
        "from": settings.resend_from_email,
        "to": [to],
        "subject": subject,
        "html": html,
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                _RESEND_SEND_URL,
                json=payload,
                headers={"Authorization": f"Bearer {settings.resend_api_key}"},
            )
        if resp.status_code not in (200, 201):
            log.error("[email] Resend error %d for %s: %s", resp.status_code, to, resp.text)
            return False
        log.info("[email] sent '%s' → %s", subject, to)
        return True
    except Exception as exc:
        log.error("[email] failed to send '%s' to %s: %s", subject, to, exc)
        return False


async def send_verification_email(*, to: str, name: Optional[str], token: str) -> None:
    display = name or to.split("@")[0]
    link = f"{settings.frontend_url}/verify?token={token}"
    html = f"""
    <div style="font-family:sans-serif;max-width:480px;margin:0 auto">
      <h2 style="color:#111">Verify your PermitPilot account</h2>
      <p>Hi {display},</p>
      <p>Click the button below to verify your email address. The link expires in 24 hours.</p>
      <p style="margin:32px 0">
        <a href="{link}"
           style="background:#2563eb;color:#fff;padding:12px 24px;border-radius:6px;
                  text-decoration:none;font-weight:600">
          Verify email
        </a>
      </p>
      <p style="color:#6b7280;font-size:13px">
        Or copy this link: <a href="{link}">{link}</a>
      </p>
      <p style="color:#6b7280;font-size:13px">
        If you didn&rsquo;t create a PermitPilot account, you can safely ignore this email.
      </p>
    </div>
    """
    await _send(to=to, subject="Verify your PermitPilot email", html=html)


async def send_password_reset_email(*, to: str, name: Optional[str], token: str) -> None:
    display = name or to.split("@")[0]
    link = f"{settings.frontend_url}/auth/reset-password?token={token}"
    html = f"""
    <div style="font-family:sans-serif;max-width:480px;margin:0 auto">
      <h2 style="color:#111">Reset your PermitPilot password</h2>
      <p>Hi {display},</p>
      <p>We received a request to reset your password. Click the button below — the link
         expires in <strong>1 hour</strong>.</p>
      <p style="margin:32px 0">
        <a href="{link}"
           style="background:#2563eb;color:#fff;padding:12px 24px;border-radius:6px;
                  text-decoration:none;font-weight:600">
          Reset password
        </a>
      </p>
      <p style="color:#6b7280;font-size:13px">
        Or copy this link: <a href="{link}">{link}</a>
      </p>
      <p style="color:#6b7280;font-size:13px">
        If you didn&rsquo;t request a password reset, you can safely ignore this email.
        Your password has not been changed.
      </p>
    </div>
    """
    await _send(to=to, subject="Reset your PermitPilot password", html=html)


async def send_project_invite_email(
    *,
    to: str,
    project_id: str,
    project_address: Optional[str],
    permit_label: str,
    role: str,
    shared_by: str,
    recipient_needs_verification: bool,
) -> bool:
    """
    Tell someone a permit project has been shared with them.

    **What this email deliberately contains and does not.** It carries the
    project ADDRESS and nothing else about the project — no facts, no drafts,
    no packet contents. The address is what makes the invite actionable (an
    engineer works on many jobs and needs to know which one), and it is also
    the only detail that leaks if the sender mistypes the address. Everything
    beyond it is behind the login.

    `recipient_needs_verification` tailors the most important paragraph. Access
    resolves against a VERIFIED email, so an unverified recipient must be told
    to verify or the share silently does nothing — and telling somebody who is
    already verified to go verify is confusing noise that makes the real
    instruction easier to ignore next time.
    """
    where = project_address or "a permit project"
    link = f"{settings.frontend_url}/builder?project={project_id}"
    can_edit = role == "collaborator"

    verify_block = (
        f"""
      <div style="background:#fffbeb;border:1px solid #fcd34d;border-radius:6px;
                  padding:12px 16px;margin:20px 0">
        <p style="margin:0;color:#92400e;font-size:14px">
          <strong>Verify your email address first.</strong> This project will not
          appear until the address <strong>{to}</strong> is verified on your
          PermitPilot account. If you don&rsquo;t have an account yet, sign up
          with this exact address.
        </p>
      </div>
        """
        if recipient_needs_verification
        else ""
    )

    html = f"""
    <div style="font-family:sans-serif;max-width:520px;margin:0 auto">
      <h2 style="color:#111">{shared_by} shared a permit project with you</h2>
      <p style="font-size:15px;color:#374151">
        <strong>{where}</strong><br>
        <span style="color:#6b7280;font-size:13px">{permit_label}</span>
      </p>
      <p style="color:#374151">
        You have been given
        <strong>{"edit" if can_edit else "view-only"}</strong> access.
        {"You can add project details and accept drafted documents."
         if can_edit else
         "You can read the packet and download the handoff document, but you "
         "cannot change the project or accept drafted documents."}
      </p>
      {verify_block}
      <p style="margin:28px 0">
        <a href="{link}"
           style="background:#2563eb;color:#fff;padding:12px 24px;border-radius:6px;
                  text-decoration:none;font-weight:600">
          Open the project
        </a>
      </p>
      <p style="color:#6b7280;font-size:13px">
        Or copy this link: <a href="{link}">{link}</a>
      </p>
      <p style="color:#6b7280;font-size:13px">
        If you weren&rsquo;t expecting this, you can ignore it — nothing is
        shared with you until you sign in.
      </p>
    </div>
    """
    return await _send(
        to=to,
        subject=f"{shared_by} shared a permit project with you — {where}",
        html=html,
    )


async def send_slot_assignment_email(
    *,
    to: str,
    project_id: str,
    project_address: Optional[str],
    slot_name: str,
    note: str,
    assigned_by: str,
    requires_seal: bool,
) -> bool:
    """
    Tell somebody a specific sheet is theirs.

    Distinct from the share invite on purpose. A share says "you can see this
    project"; this says "this drawing is your job". Sending only the share and
    letting them discover the assignment by opening the project is how a
    delegation quietly goes nowhere — the whole failure this closes.
    """
    where = project_address or "a permit project"
    link = f"{settings.frontend_url}/builder?project={project_id}"
    seal_line = (
        '<p style="color:#b91c1c;font-size:14px;margin:4px 0"><strong>This sheet '
        "requires a professional seal.</strong></p>"
        if requires_seal
        else ""
    )
    note_block = (
        f'<p style="color:#374151;background:#f3f4f6;border-radius:6px;'
        f'padding:10px 14px"><em>{note}</em></p>'
        if note
        else ""
    )
    html = f"""
    <div style="font-family:sans-serif;max-width:520px;margin:0 auto">
      <h2 style="color:#111">{assigned_by} assigned you a drawing</h2>
      <p style="font-size:15px;color:#374151">
        <strong>{slot_name}</strong><br>
        <span style="color:#6b7280;font-size:13px">{where}</span>
      </p>
      {seal_line}
      {note_block}
      <p style="color:#374151">
        Open the project to see the data it should be drawn against, then
        upload the finished sheet — uploading it is what marks your part done.
      </p>
      <p style="margin:28px 0">
        <a href="{link}"
           style="background:#2563eb;color:#fff;padding:12px 24px;border-radius:6px;
                  text-decoration:none;font-weight:600">
          Open the project
        </a>
      </p>
      <p style="color:#6b7280;font-size:13px">
        Or copy this link: <a href="{link}">{link}</a>
      </p>
    </div>
    """
    return await _send(
        to=to, subject=f"{assigned_by} assigned you: {slot_name} — {where}",
        html=html,
    )


async def send_slot_completed_email(
    *,
    to: str,
    project_id: str,
    project_address: Optional[str],
    slot_name: str,
    completed_by: str,
    filename: str,
    remaining: int,
) -> bool:
    """
    Tell the OWNER a delegated sheet came back.

    The half that makes delegation a loop rather than a launch. Without it the
    owner has to keep opening the project to check whether anything arrived,
    which is the same polling that made the handoff-by-PDF workflow tiring.
    """
    where = project_address or "your permit project"
    link = f"{settings.frontend_url}/builder?project={project_id}"
    remaining_line = (
        f"{remaining} required document{'s' if remaining != 1 else ''} still "
        f"outstanding."
        if remaining
        else "Every required document is now accounted for."
    )
    html = f"""
    <div style="font-family:sans-serif;max-width:520px;margin:0 auto">
      <h2 style="color:#111">{completed_by} delivered a drawing</h2>
      <p style="font-size:15px;color:#374151">
        <strong>{slot_name}</strong><br>
        <span style="color:#6b7280;font-size:13px">{where} &middot; {filename}</span>
      </p>
      <p style="color:#374151">{remaining_line}</p>
      <p style="margin:28px 0">
        <a href="{link}"
           style="background:#2563eb;color:#fff;padding:12px 24px;border-radius:6px;
                  text-decoration:none;font-weight:600">
          Open the project
        </a>
      </p>
    </div>
    """
    return await _send(
        to=to, subject=f"{slot_name} delivered — {where}", html=html
    )
