"""
Pipeline runner — executes the LangGraph review pipeline in a thread.

FastAPI BackgroundTasks dispatches here after payment confirmation (or
immediately in dev mode). The sync LangGraph invoke runs in a thread
pool via asyncio.to_thread so it doesn't block the event loop.

DB ops (load review, mark processing, save results) happen in the async
context before and after the sync thread so we never call await inside
a thread pool worker.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from sqlalchemy import update as sa_update

from ..agents.graph import compiled_graph
from ..agents.jurisdictions import (
    LEGACY_DEFAULT_JURISDICTION,
    normalize as normalize_jurisdiction,
)
from ..core.config import settings
from ..core.observability import record_pipeline_outcome
from ..db.session import AsyncSessionLocal
from ..models.review import Review
from ..services.review_store import ReviewStatus, review_store

log = logging.getLogger(__name__)

# Lazy-instantiated so the semaphore binds to the running event loop
# rather than module-import time.
_PIPELINE_SEMAPHORE: Optional[asyncio.Semaphore] = None
_SLOW_QUEUE_WARN_SECONDS = 10.0


def _get_pipeline_semaphore() -> asyncio.Semaphore:
    global _PIPELINE_SEMAPHORE
    if _PIPELINE_SEMAPHORE is None:
        _PIPELINE_SEMAPHORE = asyncio.Semaphore(settings.max_concurrent_pipelines)
    return _PIPELINE_SEMAPHORE


# Best-effort counters for observability. Updated under the semaphore.
_active_pipelines = 0
_waiting_pipelines = 0


def pipeline_stats() -> Dict[str, int]:
    """Snapshot for /health — active, waiting, and capacity."""
    return {
        "active": _active_pipelines,
        "waiting": _waiting_pipelines,
        "capacity": settings.max_concurrent_pipelines,
    }


async def _builder_conditions(db, review) -> Dict[str, Any]:
    """
    Resolve the builder project's answers into checklist condition flags.

    Only for reviews that came from a project — an uploaded packet has no
    intake to consult. Unresolved facts stay out of the dict entirely rather
    than going in as None, so "the user never said" is distinguishable from
    "the user said no" and the scanner falls through to its own reading.

    Failures here are logged and swallowed: a scan that runs with the packet
    alone is the old behaviour and is still useful, whereas a scan that does not
    run because the intake could not be loaded is not.
    """
    # Read the attribute, do not `getattr(..., None)` it.
    #
    # That default existed to mean "this review did not come from a project".
    # `ReviewRecord` — the DTO the pipeline actually gets, not the ORM row —
    # had no such property, so it meant "wrong object type" instead, on every
    # single builder scan, silently, for as long as the bridge has existed. An
    # AttributeError here would have been a stack trace on day one.
    project_id = review.builder_project_id
    if not project_id:
        return {}
    try:
        from ..builder.project import CONDITION_RESOLVERS
        from ..builder.repository import load_project

        loaded = await load_project(db, project_id)
        if loaded is None:
            return {}
        resolved: Dict[str, Any] = {}
        # Measurements the applicant stated, so the scanner can tell a lot area
        # from a floor area when a drawing's own label is lost to OCR.
        #
        # `address` and `converted_area_sqft` are here for `field_validator`,
        # which reports a required field that never reached the drawings. It
        # was telling applicants their address "could not be extracted from any
        # page — verify the field is present and legible", minutes after they
        # typed it into the intake on the same screen. The finding is right
        # about the DRAWINGS and its severity does not change; what changes is
        # that the report stops pretending we do not know the value.
        for key in ("lot_area_sqft", "existing_gfa_sqft", "added_gfa_sqft",
                    "total_gfa_sqft", "building_footprint_sqft", "address"):
            value = loaded.project.facts.get(key)
            if value is not None:
                resolved[key] = value
        for key, resolver in CONDITION_RESOLVERS.items():
            try:
                value = resolver(loaded.project.facts)
            except Exception:
                continue
            if value is not None:
                resolved[key] = value
        log.info(
            "[tasks] review %s seeded with %d builder conditions",
            review.review_id, len(resolved),
        )
        return resolved
    except Exception as exc:
        log.warning("[tasks] could not read builder project %s: %s", project_id, exc)
        return {}


async def _builder_documents(db, review) -> Dict[str, list]:
    """
    Which requirements the applicant SAID each attached file covers.

    Same bridge as `_builder_conditions`, one axis over: that one carries the
    facts a person stated about their project, this one carries the facts a
    person stated about their documents. Both were being re-derived by the
    scanner and both were being contradicted.

    Empty for an uploaded packet, which has no intake and therefore nobody to
    have said anything. Failures are logged and swallowed for the same reason:
    a scan that classifies for itself is the old behaviour and still useful.
    """
    project_id = review.builder_project_id
    if not project_id:
        return {}
    try:
        from ..builder.repository import stated_slot_documents

        stated = await stated_slot_documents(db, project_id)
        log.info(
            "[tasks] review %s seeded with %d stated document associations",
            review.review_id, len(stated),
        )
        return stated
    except Exception as exc:
        log.warning(
            "[tasks] could not read builder documents for %s: %s", project_id, exc
        )
        return {}


async def _builder_unsatisfied_slots(db, review) -> list:
    """
    Requirements whose only evidence in this packet is a draft WE wrote.

    The failure this exists for, found 2026-09-02. New York's three draftable
    sheets — the PW1 worksheet, the Tenant Protection Plan brief and the PW3
    data — all carry `satisfies_requirement=False`, so accepting one correctly
    leaves the builder's own requirement open. They are then rendered into the
    packet and scanned, and `match_by_aliases` finds "DOB NOW" and "Registered
    Design Professional" in OUR OWN worksheet text and reports both
    requirements Present, Critical.

    So the applicant is told a job filing exists because we printed the words
    on a sheet describing the job filing they have not made, and that sealed
    drawings exist because our worksheet names the professional who has not
    drawn them. It is the "a mention is not a presence" defect with the mention
    generated by us — the strongest possible version of it, because the packet
    really does contain the words and nothing in the text says otherwise.

    Empty for an uploaded packet. A slot where the applicant has ALSO attached
    a real document and said so is not listed, because then something other
    than our draft is in evidence and tier 0 should settle it.
    """
    project_id = review.builder_project_id
    if not project_id:
        return []
    try:
        from ..builder.drafts import CAPABILITIES, DraftStatus
        from ..builder.repository import load_project, stated_slot_documents

        loaded = await load_project(db, project_id)
        if loaded is None:
            return []
        stated = await stated_slot_documents(db, project_id)

        blocked = [
            slot_id
            for slot_id, draft in (loaded.drafts or {}).items()
            if draft.status is DraftStatus.ACCEPTED
            and slot_id not in stated
            and (cap := CAPABILITIES.get(slot_id)) is not None
            and not cap.satisfies_requirement
        ]
        if blocked:
            log.info(
                "[tasks] review %s: %d requirement(s) may not be satisfied by "
                "our own draft — %s",
                review.review_id, len(blocked), ", ".join(sorted(blocked)),
            )
        return blocked
    except Exception as exc:
        log.warning(
            "[tasks] could not read builder drafts for %s: %s", project_id, exc
        )
        return []


def _builder_generated_files(review) -> list:
    """
    Pages in this packet that the builder produced, by filename.

    Our accepted sheets are a restatement of the applicant's own intake, so
    extracting measurements from them and then comparing those measurements
    against that intake is circular: it can agree with itself, or it can
    manufacture a contradiction out of a rendering quirk. It did the second.
    The zoning tabulation lays "Item / Proposed / Allowed / Status" out as a
    column header above its rows, and a nearest-marker reader takes "Allowed"
    to be labelling the first figure after it — so the sheet's own proposed
    2,300 was read as an allowance and its 2,800 allowance as a project area,
    and a correct Austin packet was told its addition area was
    "620 vs 2300 vs 2800".

    The applicant's drawings are the evidence. Ours are not.
    """
    project_id = review.builder_project_id
    if not project_id:
        return []
    from ..builder.sheets import drafts_filename

    return [drafts_filename(project_id)]


def _build_initial_state(
    review_id: str,
    file_paths: list,
    permit_type: Any,
    address: Any,
    scan_type: str = "light",
    jurisdiction: Any = None,
    builder_conditions: Optional[Dict[str, Any]] = None,
    builder_documents: Optional[Dict[str, list]] = None,
    builder_unsatisfied_slots: Optional[list] = None,
    builder_generated_files: Optional[list] = None,
) -> Dict[str, Any]:
    return {
        # What the applicant actually told the builder, keyed by the same
        # condition names the checklist uses.
        #
        # Without this the scanner re-derived every condition from packet
        # keywords and contradicted the intake that produced the packet: a plan
        # sheet reading "NO HISTORIC DISTRICT OR INDIVIDUAL LANDMARK PER OWNER"
        # activated the landmark requirement, because the phrase contains the
        # words. The builder had crossed that requirement off; the scan put it
        # back, and the two surfaces showed different checklists for one project.
        #
        # Kept in its own key rather than merged into the flat state, because
        # the review agents WRITE those same keys from the corpus and run before
        # missing_document — merged, the keyword guess would silently overwrite
        # the stated fact. Separate, the precedence is explicit and auditable.
        "builder_conditions": dict(builder_conditions or {}),
        # Slot id -> filenames a PERSON said cover that requirement.
        #
        # The scanner classified the same drawing set the builder had already
        # been told about, disagreed with itself across the two surfaces, and
        # reported documents missing that the applicant had attached and
        # confirmed. Testimony beats classification for the question "is this
        # document here"; it does not touch the question "is this document
        # any good", which the drawing agents still answer on their own.
        "builder_documents": dict(builder_documents or {}),
        # Requirements our own accepted draft must NOT be allowed to
        # satisfy. The draft is in the packet and its text names the
        # document it is a worksheet FOR, so every corpus tier matches it.
        "builder_unsatisfied_slots": list(builder_unsatisfied_slots or []),
        # Filenames in this packet that WE generated. Their contents are a
        # restatement of the intake, so reading measurements off them and
        # comparing those against the intake can only agree with itself.
        "builder_generated_files": list(builder_generated_files or []),
        "review_id": review_id,
        "file_paths": file_paths,
        "permit_type": permit_type,
        "address": address,
        "scan_type": scan_type,
        # Reviews created before the jurisdiction column existed have NULL
        # here; normalize() maps that to None and every resolver falls back to
        # San José, which is what those reviews actually were.
        "jurisdiction": normalize_jurisdiction(jurisdiction) or LEGACY_DEFAULT_JURISDICTION,
        # All list/optional fields start empty — agents fill them
        "documents": [],
        "all_pages": [],
        "sheet_index": [],
        "detected_forms": [],
        "adu_subtype": None,
        "adu_construction_type": None,
        "findings": [],
        "extracted_fields": None,
        "classified_permit_type": None,
        "readiness_score": None,
        "correction_risk": None,
        "confidence_score": None,
        "risk_deduction_log": None,
        "report": None,
        "errors": [],
        "agent_log": [],
    }


def _safe_json(value: Any) -> Any:
    """Round-trip through JSON to strip any non-serializable objects from agent output."""
    try:
        return json.loads(json.dumps(value, default=str))
    except Exception:
        return str(value)


async def _execute_pipeline(review_id: str) -> None:
    """
    Three-phase execution:
      1. Load review data from DB and mark as processing (async).
      2. Run the LangGraph pipeline in a thread pool (sync, no DB).
      3. Persist results back to DB (async).
    """
    # ── Phase 1: load + mark processing ──────────────────────────────────────
    async with AsyncSessionLocal() as db:
        review = await review_store.get(review_id, db)
        if review is None:
            log.error("[tasks] review %s not found — aborting pipeline", review_id)
            return
        file_paths = review.file_paths
        permit_type = review.permit_type
        address = review.address
        scan_type = review.scan_type
        jurisdiction = review.jurisdiction
        builder_conditions = await _builder_conditions(db, review)
        builder_documents = await _builder_documents(db, review)
        builder_unsatisfied = await _builder_unsatisfied_slots(db, review)
        builder_generated = _builder_generated_files(review)
        # CLAIM the review, rather than announcing that we have taken it.
        #
        # Every caller sets QUEUED and commits before queueing this, so QUEUED
        # is the only state a run may legitimately start from. Writing
        # PROCESSING unconditionally meant anything could be started twice —
        # and the restart-recovery sweep made that reachable: SIGTERM lets
        # uvicorn drain, so the pre-restart worker can still be running when
        # the new process boots, sweeps, and re-queues the same review.
        #
        # A tester produced exactly that and watched the outcome flip. This
        # stops a second worker starting on a review that is already
        # `processing`, and stops any worker starting on one that has already
        # finished. It does NOT retract the older worker, which will still
        # write its result at the end — that result is a real report, so the
        # outcome stays correct even though the path is ugly. Retracting it
        # needs a lease column, which is more machinery than this earns.
        claimed = await db.execute(
            sa_update(Review)
            .where(
                Review.review_id == review_id,
                Review.status == ReviewStatus.QUEUED.value,
            )
            .values(status=ReviewStatus.PROCESSING.value, updated_at=datetime.now(timezone.utc))
        )
        await db.commit()
        if claimed.rowcount == 0:
            log.info(
                "[tasks] review %s is not queued (status=%s) — another worker "
                "has it or it is already finished; not running it again",
                review_id, review.status.value,
            )
            return

    log.info("[tasks] pipeline starting for review %s", review_id)
    started = time.monotonic()
    success = False
    result: Optional[Dict[str, Any]] = None
    error_msg = ""

    # ── Phase 2: run pipeline in thread (no DB access) ────────────────────────
    try:
        initial_state = _build_initial_state(
            review_id=review_id,
            file_paths=file_paths,
            permit_type=permit_type,
            address=address,
            scan_type=scan_type,
            jurisdiction=jurisdiction,
            builder_conditions=builder_conditions,
            builder_documents=builder_documents,
            builder_unsatisfied_slots=builder_unsatisfied,
            builder_generated_files=builder_generated,
        )
        result = await asyncio.to_thread(compiled_graph.invoke, initial_state)
        success = True
        log.info(
            "[tasks] pipeline complete for review %s — score=%s duration=%.1fs",
            review_id,
            result.get("readiness_score"),
            time.monotonic() - started,
        )
    except Exception as exc:
        log.exception("[tasks] pipeline failed for review %s", review_id)
        error_msg = str(exc)
    finally:
        record_pipeline_outcome(time.monotonic() - started, success=success)

    # ── Phase 3: persist results (explicit SQL — bypasses ORM change tracking) ──
    try:
        async with AsyncSessionLocal() as db:
            now = datetime.now(timezone.utc)
            if success and result is not None:
                await db.execute(
                    sa_update(Review)
                    .where(Review.review_id == review_id)
                    .values(
                        status=ReviewStatus.COMPLETED.value,
                        report=_safe_json(result.get("report")),
                        readiness_score=result.get("readiness_score"),
                        correction_risk=result.get("correction_risk"),
                        confidence_score=result.get("confidence_score"),
                        errors=_safe_json(result.get("errors", [])),
                        updated_at=now,
                    )
                )
                log.info("[tasks] results saved for review %s (score=%s)", review_id, result.get("readiness_score"))
            else:
                # Guarded, unlike the success write. A completed review is a
                # review that produced a real report, and a later failure from
                # a worker that lost the race must not take that away — where
                # the reverse is fine, because a real report beats a guess that
                # the run was lost.
                await db.execute(
                    sa_update(Review)
                    .where(
                        Review.review_id == review_id,
                        Review.status != ReviewStatus.COMPLETED.value,
                    )
                    .values(
                        status=ReviewStatus.FAILED.value,
                        errors=_safe_json([error_msg]),
                        updated_at=now,
                    )
                )
                log.info("[tasks] review %s marked failed", review_id)
            await db.commit()
    except Exception:
        log.exception("[tasks] CRITICAL — failed to persist results for review %s", review_id)


#: Marker written into a review's `errors` when a restart interrupted it.
#:
#: Stored rather than counted so recovery is bounded WITHOUT a new column: a
#: review carrying this has already been given its second chance.
RECOVERY_MARKER = "Interrupted by a server restart — re-queued automatically."

#: What a review is told when its second chance was also interrupted.
_RECOVERY_EXHAUSTED = (
    "This scan was interrupted by a server restart twice and was not re-run "
    "automatically. Nothing was charged for the second attempt — start a new "
    "scan, and tell us if it happens again."
)


async def recover_stranded_reviews() -> int:
    """
    Re-queue reviews that a restart left mid-flight. Returns how many.

    Nothing resumes a pipeline. `BackgroundTasks` runs in the process that
    served the request, LangGraph state is never checkpointed, and Railway
    restarts on every deploy and on any crash — so a review that was `queued`
    or `processing` at that moment stays there forever, and the applicant
    watches a spinner that will never resolve. The dev database has one that
    has been `processing` since 2026-06-30.

    Bounded on purpose. `restartPolicyMaxRetries = 3` means a review that
    crashes the process would be re-run on every boot and take the deployment
    down with it, so a review is given exactly one second chance: the first
    recovery leaves `RECOVERY_MARKER` in its errors, and a review that already
    carries the marker is failed with an explanation instead of re-run.

    Billing is untouched either way — settlement happened before the pipeline
    was ever queued, so re-running costs the applicant nothing.
    """
    from sqlalchemy import select

    stranded_ids: list[str] = []
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                select(Review).where(
                    Review.status.in_(
                        [ReviewStatus.QUEUED.value, ReviewStatus.PROCESSING.value]
                    )
                )
            )
        ).scalars().all()

        for row in rows:
            errors = list(row.errors or [])
            if RECOVERY_MARKER in errors:
                log.error(
                    "[tasks] review %s interrupted twice — failing it rather "
                    "than looping the deploy", row.review_id,
                )
                row.status = ReviewStatus.FAILED.value
                row.errors = errors + [_RECOVERY_EXHAUSTED]
                continue
            log.warning(
                "[tasks] review %s was left %s by a restart — re-queueing",
                row.review_id, row.status,
            )
            row.errors = errors + [RECOVERY_MARKER]
            row.status = ReviewStatus.QUEUED.value
            row.updated_at = datetime.now(timezone.utc)
            stranded_ids.append(row.review_id)

        await db.commit()

    # Queued AFTER the commit, for the same reason every other caller does it:
    # a task that reads this row must not race the write that tells it there
    # is anything to do. The semaphore caps how many actually start.
    for review_id in stranded_ids:
        asyncio.create_task(run_pipeline(review_id))

    if stranded_ids:
        log.info("[tasks] re-queued %d stranded review(s)", len(stranded_ids))
    return len(stranded_ids)


async def run_pipeline(review_id: str) -> None:
    """
    Async entry point — offloads blocking pipeline to a thread pool.
    Called from FastAPI BackgroundTasks.

    Admission control: only `max_concurrent_pipelines` run at once. Excess
    pipelines wait on the semaphore — the review stays in `queued` status
    (which is what the user already sees in the UI) until a slot opens.
    """
    global _active_pipelines, _waiting_pipelines

    sem = _get_pipeline_semaphore()
    wait_started = time.monotonic()
    _waiting_pipelines += 1
    acquired = False
    try:
        async with sem:
            acquired = True
            _waiting_pipelines -= 1
            _active_pipelines += 1
            wait_elapsed = time.monotonic() - wait_started
            if wait_elapsed > _SLOW_QUEUE_WARN_SECONDS:
                log.warning(
                    "[tasks] pipeline %s waited %.1fs in admission queue (cap=%d)",
                    review_id, wait_elapsed, settings.max_concurrent_pipelines,
                )
            try:
                await _execute_pipeline(review_id)
            finally:
                _active_pipelines -= 1
    finally:
        # Only decrement waiting if we never entered the with-block.
        if not acquired:
            _waiting_pipelines -= 1
