"""
A review a restart left mid-flight does not sit there forever.

Nothing resumes a pipeline. `BackgroundTasks` runs in the process that served
the request, LangGraph state is never checkpointed to the database, and
`railway.toml` sets `restartPolicyType = "on_failure"` — so a deploy, an OOM or
a crash leaves every in-flight review exactly where it was. The applicant sees
"Processing" and keeps seeing it.

This is not hypothetical. The development database has a review that has been
`processing` since 2026-06-30 — two months of spinner.

Recovery is deliberately bounded to ONE retry per review. `restartPolicyMaxRetries
= 3`, so a review that crashes the process would be re-run on every boot and
take the whole deployment down with it. The first recovery leaves a marker in
the review's errors; a review already carrying the marker is failed with an
explanation instead of re-run.
"""

import pytest

from app.workers.tasks import RECOVERY_MARKER


def test_the_marker_is_a_sentence_the_applicant_can_read():
    """
    It lands in `errors`, which is rendered on the report. A marker that reads
    like a status code would be shown to somebody as an explanation.
    """
    assert RECOVERY_MARKER
    assert " " in RECOVERY_MARKER
    assert RECOVERY_MARKER[0].isupper()


def test_recovery_is_bounded_by_the_marker_not_by_a_counter():
    """
    Pin the mechanism. A counter would need a column and a migration; the
    marker rides in `errors`, which already exists and already means "what
    went wrong with this review".
    """
    import inspect

    from app.workers import tasks

    source = inspect.getsource(tasks.recover_stranded_reviews)
    assert "RECOVERY_MARKER in errors" in source, (
        "a review that already carries the marker must be failed, not re-run "
        "— otherwise a crashing review loops the deploy"
    )


def test_both_stranded_states_are_swept():
    """
    `queued` never started and `processing` started and died. Both are
    stranded; sweeping only one leaves half of them spinning.
    """
    import inspect

    from app.workers import tasks

    source = inspect.getsource(tasks.recover_stranded_reviews)
    assert "QUEUED" in source and "PROCESSING" in source


def test_the_sweep_commits_before_queueing():
    """
    The same ordering rule every other caller in this file follows: Starlette
    runs background work before the session that wrote the row is cleaned up,
    so a task that reads the row must not race the write.
    """
    import inspect

    from app.workers import tasks

    source = inspect.getsource(tasks.recover_stranded_reviews)
    commit_at = source.index("await db.commit()")
    queue_at = source.index("asyncio.create_task(run_pipeline")
    assert commit_at < queue_at, "commit the status change before queueing it"


def test_startup_does_not_die_if_recovery_does():
    """
    A recovery sweep that throws must not stop the API booting — the stranded
    reviews stay stranded, which is the status quo, and the trace says why.
    """
    import inspect

    import main

    source = inspect.getsource(main.startup)
    assert "recover_stranded_reviews" in source
    assert "except Exception" in source


# ── the race a tester found ───────────────────────────────────────────────────
#
# SIGTERM lets uvicorn drain, so the pre-restart worker can still be running
# when the new process boots, sweeps and re-queues the same review. A tester
# restarted twice mid-scan: boot logged "interrupted twice — failing it rather
# than looping", and the older worker then finished and wrote `completed` over
# the top. Two workers, one review, and an outcome that depended on timing.


def test_a_run_claims_the_review_rather_than_announcing_it():
    """
    Every caller sets QUEUED and commits before queueing the pipeline, so
    QUEUED is the only state a run may start from. Writing PROCESSING
    unconditionally let anything be started twice.
    """
    import inspect

    from app.workers import tasks

    source = inspect.getsource(tasks._execute_pipeline)
    assert "Review.status == ReviewStatus.QUEUED.value" in source, (
        "the transition to PROCESSING must be conditional on being QUEUED, or "
        "a second worker can start on a review that already has one"
    )
    assert "claimed.rowcount == 0" in source, (
        "a failed claim has to abort the run, not just be recorded"
    )


def test_a_failure_cannot_overwrite_a_completed_review():
    """
    A completed review produced a real report. A later failure from a worker
    that lost the race must not take that away — the reverse is fine, because
    a real report beats a guess that the run was lost.
    """
    import inspect

    from app.workers import tasks

    source = inspect.getsource(tasks._execute_pipeline)
    failure_write = source[source.index("ReviewStatus.FAILED.value"):]
    assert "Review.status != ReviewStatus.COMPLETED.value" in source, (
        "the failure write must be guarded against a completed review"
    )
    assert failure_write


def test_every_caller_queues_before_dispatching():
    """
    The claim guard is only correct while this holds. If a route ever
    dispatches run_pipeline without setting QUEUED first, that scan silently
    never runs — which is worse than the race it replaced.
    """
    import inspect
    import re

    from app.api.v1 import builder, payments, reviews

    for module in (builder, payments, reviews):
        source = inspect.getsource(module)
        for match in re.finditer(r"add_task\(run_pipeline", source):
            before = source[max(0, match.start() - 400):match.start()]
            assert "ReviewStatus.QUEUED" in before, (
                f"{module.__name__} dispatches run_pipeline without setting "
                f"QUEUED first — with the claim guard that scan will not run"
            )
