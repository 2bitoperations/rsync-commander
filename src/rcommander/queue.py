"""Shared transfer job queue and state constants.

This module provides :class:`JobQueue` that schedules job objects with a
bounded concurrency level. It depends only on the Python standard library so
that it can be unit-tested independently of endpoint/UI layers.
"""

import threading
from typing import Any, Callable, List, Optional, Tuple

J_PLANNING, J_RUNNING, J_PAUSED, J_DONE, J_FAILED, J_CANCELLED, J_QUEUED = range(7)

J_NAMES = [
    "planning",
    "running",
    "paused",
    "done",
    "done with errors",
    "cancelled",
    "queued",
]

J_TERMINAL = (J_DONE, J_FAILED, J_CANCELLED)


class JobQueue:
    """A bounded-concurrency queue of jobs.

    Lock-order invariant: ``JobQueue._lock`` may acquire ``Job.lock`` but never
    the reverse. User callbacks (``_on_finished`` / ``_on_change``) and
    ``job.cancel()`` for already-started jobs are never invoked while holding
    ``JobQueue._lock``.
    """

    def __init__(
        self,
        max_concurrent: int = 1,
        on_finished: Optional[Callable[[Any], None]] = None,
        on_change: Optional[Callable[[], None]] = None,
    ) -> None:
        # Re-entrant so synchronous job.start() -> on_finished cannot deadlock.
        self._lock = threading.RLock()
        self.jobs: List[Any] = []
        self._active: List[Any] = []
        self._paused: set = set()
        self._max_concurrent = max(1, int(max_concurrent))
        self._on_finished = on_finished
        self._on_change = on_change

    @property
    def max_concurrent(self) -> int:
        with self._lock:
            return self._max_concurrent

    @max_concurrent.setter
    def max_concurrent(self, value: int) -> None:
        self.set_max_concurrent(value)

    @property
    def active_jobs(self) -> List[Any]:
        with self._lock:
            return list(self._active)

    @property
    def running(self) -> Optional[Any]:
        with self._lock:
            return self._active[0] if self._active else None

    @property
    def running_count(self) -> int:
        with self._lock:
            return len(self._active)

    @property
    def queued_count(self) -> int:
        with self._lock:
            return sum(
                1
                for j in self.jobs
                if (
                    j not in self._active
                    and j not in self._paused
                    and not getattr(j, "cancelled", False)
                    and j.state not in J_TERMINAL
                )
            )

    def _notify_change(self) -> None:
        if self._on_change is not None:
            self._on_change()

    def add(self, job: Any) -> None:
        job.on_finished = self._handle_finished
        with self._lock:
            self.jobs.append(job)
            self._kick_locked()
        self._notify_change()

    def set_max_concurrent(self, n: int) -> None:
        new_val = max(1, int(n))
        with self._lock:
            self._max_concurrent = new_val
            self._kick_locked()
        self._notify_change()

    def is_paused(self, job: Any) -> bool:
        with self._lock:
            return job in self._paused

    def pause(self, job: Any) -> bool:
        with self._lock:
            if job not in self.jobs or job.state in J_TERMINAL:
                return False
            self._paused.add(job)
            if job in self._active:
                self._active.remove(job)
            job.set_paused(True)
            self._kick_locked()
        self._notify_change()
        return True

    def resume(self, job: Any) -> bool:
        with self._lock:
            if job not in self.jobs or job.state in J_TERMINAL:
                return False
            self._paused.discard(job)
            if job in self._active:
                job.set_paused(False)
            elif len(self._active) < self._max_concurrent:
                self._activate_locked(job)
            else:
                job.set_waiting_for_slot()
            self._kick_locked()
        self._notify_change()
        return True

    def toggle_pause(self, job: Any) -> bool:
        with self._lock:
            paused = job in self._paused
        return self.resume(job) if paused else self.pause(job)

    def cancel(self, job: Any) -> None:
        with self._lock:
            if job not in self.jobs:
                return
            self._paused.discard(job)
            was_started = getattr(job, "t_start", None) is not None
            if not was_started:
                if job in self._active:
                    self._active.remove(job)
                job.cancel()
                self._kick_locked()
        if was_started:
            job.cancel()
        self._notify_change()

    def move(self, job: Any, delta: int) -> Optional[Tuple[int, int]]:
        res = None
        with self._lock:
            if job not in self.jobs:
                return None
            old = self.jobs.index(job)
            new = max(0, min(len(self.jobs) - 1, old + delta))
            if new != old:
                self.jobs.pop(old)
                self.jobs.insert(new, job)
                res = (old, new)
        if res is not None:
            self._notify_change()
        return res

    def clear_finished(self) -> List[Any]:
        with self._lock:
            removed = [j for j in self.jobs if j.state in J_TERMINAL]
            if not removed:
                return []
            rem_set = set(removed)
            self.jobs = [j for j in self.jobs if j not in rem_set]
            self._active = [j for j in self._active if j not in rem_set]
            self._paused.difference_update(rem_set)
        self._notify_change()
        return removed

    def _activate_locked(self, job: Any) -> None:
        # Append to _active BEFORE starting so synchronous start() -> on_finished works.
        if job not in self._active:
            self._active.append(job)
        if getattr(job, "t_start", None) is None:
            job.paused = False
            job.start()
        else:
            job.set_paused(False)

    def _kick_locked(self) -> None:
        while len(self._active) < self._max_concurrent:
            target = None
            for j in self.jobs:
                if (
                    j not in self._active
                    and j not in self._paused
                    and not getattr(j, "cancelled", False)
                    and j.state not in J_TERMINAL
                ):
                    target = j
                    break
            if target is None:
                break
            self._activate_locked(target)

    def _handle_finished(self, job: Any) -> None:
        with self._lock:
            if job in self._active:
                self._active.remove(job)
            self._paused.discard(job)
            self._kick_locked()
        if self._on_finished is not None:
            self._on_finished(job)
        self._notify_change()
