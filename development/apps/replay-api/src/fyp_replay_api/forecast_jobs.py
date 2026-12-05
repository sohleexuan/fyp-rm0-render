"""Run eligible pre-match jobs independently of the guest's read request."""

import logging
from threading import Event, Lock, Thread
from contextlib import contextmanager
from datetime import timedelta
from uuid import uuid5, NAMESPACE_URL
from fastapi import APIRouter, Depends, HTTPException, Request
from .admin_auth import require_admin
from .upcoming import timestamp, schedule_allows_preparation
from .source_archive import UnverifiedModelInputs

router = APIRouter(
    prefix="/api/v1/admin/forecast-jobs", dependencies=[Depends(require_admin)]
)
log = logging.getLogger("uvicorn.error")


def job_id(f):
    identity = (
        f.season_id,
        f.provider_match_id,
        f.home_team.provider_id,
        f.away_team.provider_id,
        int(f.kickoff_at_utc.timestamp() * 1000000),
    )
    return str(
        uuid5(
            NAMESPACE_URL,
            "urn:fyp:scheduled-forecast:PL/" + "/".join(map(str, identity)),
        )
    )


class ForecastJobs:
    def __init__(self, preview, preparation, history, public, *, enabled):
        self.preview, self.preparation, self.history, self.public = (
            preview,
            preparation,
            history,
            public,
        )
        self.enabled = enabled
        self.stop = Event()
        self.wake = Event()
        self.lock = Lock()
        self.thread = None
        self.items = {}
        self.retries = set()
        self.new_archive = False
        self.checked = None
        self.issue = None

    def start(self):
        if self.enabled:
            self.thread = Thread(
                target=self.run, name="epl-forecast-worker", daemon=True
            )
            self.thread.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        if self.thread:
            self.thread.join()

    def record(self, f, state, reason=None):
        with self.lock:
            previous = self.items.get(f.provider_match_id)
            if not previous or (previous["kickoff"], previous["state"], previous["reason"]) != (
                f.kickoff_at_utc.isoformat(), state, reason
            ):
                log.info("Scheduled EPL match %s kickoff=%s state=%s reason=%s",
                         f.provider_match_id, f.kickoff_at_utc.isoformat(), state, reason)
            self.items[f.provider_match_id] = dict(
                id=f.provider_match_id,
                fixture=f.home_team.name + " v " + f.away_team.name,
                kickoff=f.kickoff_at_utc.isoformat(),
                state=state,
                reason=reason,
                checked=self.preview.clock().isoformat(),
            )

    def status(self):
        with self.lock:
            return dict(
                enabled=self.enabled,
                checked=self.checked,
                issue=self.issue,
                items=list(self.items.values()),
            )

    def archive_accepted(self):
        with self.lock:
            self.new_archive = True
        self.wake.set()

    def retry(self, mid):
        with self.lock:
            if not self.enabled or mid not in self.items:
                raise HTTPException(409, "No scheduled fixture to retry")
            self.retries.add(mid)
        self.wake.set()

    @contextmanager
    def claim(self, mid):
        with self.history.store.database.connect() as c:
            # The job runs on separate connections. Keep this transaction's lock
            # through input verification, model execution, saving and admission.
            c.execute("SET LOCAL idle_in_transaction_session_timeout = '15min'")
            yield c.execute(
                "SELECT pg_try_advisory_xact_lock(%s,%s)", (1162886193, mid)
            ).fetchone()[0]

    def admit(self, f, eid, r):
        d = r["document"]
        p = d["preview"]
        current, listing, reason = self.preview.resolve(f.provider_match_id)
        if (
            r["execution_id"] != eid
            or r["provider_match_id"] != f.provider_match_id
            or d["fixture"]["provider_match_id"] != f.provider_match_id
            or timestamp(d["fixture"]["kickoff_at_utc"]) != f.kickoff_at_utc
            or d.get("evidence_kind") != "local_strict_prediction"
            or d.get("local_strict_prediction", {}).get("snapshot_checks_passed")
            is not True
            or not all(
                p["tasks"][k]["status"] == "computed" for k in ("wdl", "ou", "goals")
            )
            or not timestamp(p["completed_at_utc"])
            <= timestamp(r["saved_at_utc"])
            < f.kickoff_at_utc
        ):
            return self.record(f, "review", "SAVED_RECORD_REQUIRES_REVIEW")
        if (
            reason
            or not schedule_allows_preparation(listing, strict=True)
            or self.preview.clock() >= f.kickoff_at_utc
            or current.status != "TIMED"
            or job_id(current) != eid
        ):
            return self.record(f, "review", reason or "FIXTURE_CHANGED")
        self.public.allow_general_view(r["record_id"], self.history)
        log.info("Scheduled EPL admission match=%s execution=%s record=%s completed=%s saved=%s kickoff=%s",
                 f.provider_match_id, eid, r["record_id"], p["completed_at_utc"], r["saved_at_utc"],
                 f.kickoff_at_utc.isoformat())
        self.record(f, "available")

    def process(self, f, retry=False):
        mid = f.provider_match_id
        eid = job_id(f)
        with self.claim(mid) as acquired:
            if not acquired:
                return self.record(f, "running", "ANOTHER_WORKER")
            if self.public.for_fixture(mid, f.kickoff_at_utc, self.history) is not None:
                return self.record(f, "available")
            r = self.history.store.execution(eid)
            if r:
                return self.admit(f, eid, r)
            if retry:
                self.preview.retry_scheduled(mid, eid)
            status = self.preview.status(mid)
            if status.get("execution_id") == eid and status["state"] == "save_failed":
                self.history.save(mid, eid)
            else:
                check = self.preparation.inspect(mid)
                if (
                    self.preparation.needs_preparation(check)
                    and getattr(
                        self.preparation.evidence_reader, "prepared_store", None
                    )
                    is not None
                ):
                    check = self.preparation.prepare(mid)
                if not check.snapshot_checks_passed:
                    reason = next(
                        (
                            v.reason_code
                            for v in check.checks.values()
                            if v.status != "passed"
                        ),
                        "STRICT_INPUT_CHECKS_INCOMPLETE",
                    )
                    return self.record(f, "missing_inputs", reason)
                result = self.preview.generate(mid, scheduled_execution_id=eid)
                if result.get("execution_id") != eid:
                    return self.record(
                        f, "review", result.get("reason_code") or "OTHER_EXECUTION_HELD"
                    )
                if result["state"] == "running":
                    self.record(f, "running")
                    self.preview.wait_for_scheduled(eid)
            r = self.history.store.execution(eid)
            if not r:
                return self.record(
                    f,
                    "failed",
                    self.preview.status(mid).get("reason_code") or "NO_SAVED_RECEIPT",
                )
            self.admit(f, eid, r)

    def tick(self):
        now = self.preview.clock()

        def current():
            listing = self.preview.schedule.fixtures()
            return listing, [
                f
                for f in listing.items
                if listing.issue != "SCHEDULE_SNAPSHOT_READ_FAILED"
                and f.competition_code == "PL"
                and f.status == "TIMED"
                and f.kickoff_at_utc
                and now < f.kickoff_at_utc <= now + timedelta(hours=72)
            ]

        listing, fixtures = current()
        if (
            fixtures
            and listing.state == "stale"
            and getattr(listing, "schedule_mode", None) != "archive"
        ):
            self.preview.refresh(fixtures[0].provider_match_id)
            listing, fixtures = current()
        with self.lock:
            self.checked = now.isoformat()
            self.issue = getattr(listing, "issue", None)
            retry, self.retries = self.retries, set()
            new_archive, self.new_archive = self.new_archive, False
            active = {f.provider_match_id for f in fixtures}
            self.items = {
                k: v
                for k, v in self.items.items()
                if timestamp(v["kickoff"]) >= now - timedelta(days=2)
            }
            for k, v in self.items.items():
                if k not in active and timestamp(v["kickoff"]) > now:
                    v.update(
                        state="schedule_changed",
                        reason="FIXTURE_NO_LONGER_IN_WINDOW",
                        checked=now.isoformat(),
                    )
        # A later real scan is the witness for the post-admission uniqueness check.
        previously_available = [
            f.provider_match_id for f in fixtures
            if (prior := self.items.get(f.provider_match_id))
            and prior["state"] == "available"
            and prior["kickoff"] == f.kickoff_at_utc.isoformat()
        ]
        if previously_available:
            log.info("Scheduled EPL scan checked=%s previously_available=%s",
                     now.isoformat(), ",".join(map(str, previously_available)))
        for f in fixtures:
            if self.stop.is_set():
                break
            prev = self.items.get(f.provider_match_id)
            if (
                prev
                and prev["kickoff"] == f.kickoff_at_utc.isoformat()
                and f.provider_match_id not in retry
                and (
                    prev["state"] == "available"
                    or (not new_archive and now - timestamp(prev["checked"]) < timedelta(minutes=30))
                )
            ):
                continue
            try:
                self.process(f, f.provider_match_id in retry)
            except UnverifiedModelInputs as error:
                self.record(f, "missing_inputs", error.code)
            except Exception as error:
                self.record(
                    f, "failed", getattr(error, "code", None) or "FORECAST_JOB_FAILED"
                )
                log.warning(
                    "EPL forecast job failed for %s (%s)",
                    f.provider_match_id,
                    type(error).__name__,
                )

    def run(self):
        while not self.stop.is_set():
            try:
                self.tick()
            except Exception:
                with self.lock:
                    self.issue = "SCHEDULE_CHECK_FAILED"
            self.wake.wait(300)
            self.wake.clear()


@router.get("")
def status(request: Request):
    return request.app.state.forecast_jobs.status()


@router.post("/{mid}/retry", status_code=202)
def retry(mid: int, request: Request):
    request.app.state.forecast_jobs.retry(mid)
    return {"state": "queued"}
