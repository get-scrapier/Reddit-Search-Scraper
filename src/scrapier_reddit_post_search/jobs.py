"""Handles for v1 bulk jobs.

The v1 endpoints are asynchronous: a submit returns ``202`` with a job
descriptor, and the rows arrive over time as the workers chew through the
inputs. A :class:`Job` wraps that descriptor so callers poll through one
object instead of threading a ``job_id`` through their own loop.

Polling is deliberately injected as a callable, so the sync and async clients
share every bit of the state machine below.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional

from ._endpoints import TERMINAL_JOB_STATUSES
from .errors import JobFailedError, ScrapierError

__all__ = ["Job", "AsyncJob"]

_DEFAULT_POLL_INTERVAL = 3.0
_MAX_POLL_INTERVAL = 15.0


class _JobState:
    """Everything about a job that does not involve waiting."""

    def __init__(self, submitted: Dict[str, Any]) -> None:
        job = submitted.get("job") or {}
        if not job.get("job_id"):
            raise ScrapierError(f"The API did not return a job id: {submitted!r}")
        self._job: Dict[str, Any] = dict(job)
        self._data: List[Any] = []
        #: True when the submit was deduplicated against an identical in-flight job.
        self.idempotent: bool = bool(submitted.get("idempotent"))

    # ── identity ──────────────────────────────────────────────────────────
    @property
    def job_id(self) -> str:
        return str(self._job["job_id"])

    @property
    def endpoint(self) -> Optional[str]:
        return self._job.get("endpoint_slug")

    @property
    def status(self) -> str:
        """``queued``, ``processing``, ``completed``, ``partial`` or ``failed``."""
        return str(self._job.get("status") or "queued")

    @property
    def done(self) -> bool:
        return self.status in TERMINAL_JOB_STATUSES

    # ── progress ──────────────────────────────────────────────────────────
    @property
    def progress(self) -> Dict[str, Any]:
        """Chunk and input counters, as reported by the last poll."""
        return dict(self._job.get("progress") or {})

    @property
    def errors(self) -> List[Any]:
        """Per-input failures. Present on ``partial`` and ``failed`` jobs."""
        return list(self._job.get("errors") or [])

    @property
    def warnings(self) -> List[Any]:
        return list(self._job.get("warnings") or [])

    @property
    def incomplete(self) -> bool:
        """True when the rows are short of what was asked without the job failing."""
        return bool(self._job.get("incomplete"))

    @property
    def data(self) -> List[Any]:
        """Rows gathered so far. Partial until :attr:`done`."""
        return self._data

    @property
    def raw(self) -> Dict[str, Any]:
        """The last ``job`` object the API returned, verbatim."""
        return dict(self._job)

    def __repr__(self) -> str:  # pragma: no cover - cosmetic
        return (
            f"<{type(self).__name__} {self.job_id} {self.endpoint} "
            f"status={self.status} rows={len(self._data)}>"
        )

    # ── state transitions ─────────────────────────────────────────────────
    def _absorb(self, body: Dict[str, Any]) -> None:
        job = body.get("job")
        if isinstance(job, dict):
            self._job.update(job)
        data = body.get("data")
        self._data = list(data) if isinstance(data, list) else ([] if data is None else [data])

    def _check_failed(self) -> None:
        if self.status == "failed":
            raise JobFailedError(
                f"Job {self.job_id} failed: {self.errors or 'no error detail reported'}",
                job=self._job,
            )

    @staticmethod
    def _next_interval(interval: float) -> float:
        # Back off gently: a long bulk job should not be polled 300 times.
        return min(_MAX_POLL_INTERVAL, interval * 1.5)

    def _deadline_exceeded(self, started: float, timeout: Optional[float]) -> bool:
        return timeout is not None and (time.monotonic() - started) >= timeout


class Job(_JobState):
    """A submitted v1 bulk job, polled synchronously."""

    def __init__(self, submitted: Dict[str, Any], poll: Callable[[str], Dict[str, Any]]) -> None:
        super().__init__(submitted)
        self._poll = poll

    def refresh(self) -> "Job":
        """Poll once and update this handle in place."""
        self._absorb(self._poll(self.job_id))
        return self

    def wait(
        self,
        *,
        timeout: Optional[float] = 900.0,
        poll_interval: float = _DEFAULT_POLL_INTERVAL,
        raise_on_failure: bool = True,
    ) -> List[Any]:
        """Poll until the job reaches a terminal status, then return its rows.

        Args:
            timeout: Give up after this many seconds. ``None`` waits forever.
            poll_interval: Seconds before the first poll; grows up to 15s.
            raise_on_failure: Raise :class:`~scrapier_airbnb.errors.JobFailedError`
                on a ``failed`` job. With ``False`` the handle is returned in
                whatever state it reached, so ``partial`` rows stay usable.

        Raises:
            TimeoutError: The job was still running when ``timeout`` elapsed.
                The job keeps running server-side and can be polled later.
        """
        started = time.monotonic()
        interval = max(0.5, float(poll_interval))
        while True:
            self.refresh()
            if self.done:
                break
            if self._deadline_exceeded(started, timeout):
                raise TimeoutError(
                    f"Job {self.job_id} was still {self.status} after {timeout}s. "
                    "It is still running — poll it again with refresh()."
                )
            time.sleep(interval)
            interval = self._next_interval(interval)
        if raise_on_failure:
            self._check_failed()
        return self._data


class AsyncJob(_JobState):
    """A submitted v1 bulk job, polled with ``await``."""

    def __init__(
        self, submitted: Dict[str, Any], poll: Callable[[str], Awaitable[Dict[str, Any]]]
    ) -> None:
        super().__init__(submitted)
        self._poll = poll

    async def refresh(self) -> "AsyncJob":
        """Poll once and update this handle in place."""
        self._absorb(await self._poll(self.job_id))
        return self

    async def wait(
        self,
        *,
        timeout: Optional[float] = 900.0,
        poll_interval: float = _DEFAULT_POLL_INTERVAL,
        raise_on_failure: bool = True,
    ) -> List[Any]:
        """Await a terminal status, then return the job's rows.

        See :meth:`Job.wait` for the arguments and failure behaviour.
        """
        started = time.monotonic()
        interval = max(0.5, float(poll_interval))
        while True:
            await self.refresh()
            if self.done:
                break
            if self._deadline_exceeded(started, timeout):
                raise TimeoutError(
                    f"Job {self.job_id} was still {self.status} after {timeout}s. "
                    "It is still running — poll it again with refresh()."
                )
            await asyncio.sleep(interval)
            interval = self._next_interval(interval)
        if raise_on_failure:
            self._check_failed()
        return self._data
