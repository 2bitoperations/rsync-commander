"""Unit and integration tests for rcommander.queue.JobQueue."""

import random
import threading
import time

from rcommander.queue import (
    J_CANCELLED,
    J_DONE,
    J_FAILED,
    J_PAUSED,
    J_QUEUED,
    J_RUNNING,
    J_TERMINAL,
    JobQueue,
)


class FakeJob:
    """Lightweight deterministic stand-in for engine.Job."""

    def __init__(self, name="job"):
        self.name = name
        self.lock = threading.Lock()
        self.state = J_QUEUED
        self.t_start = None
        self.paused = False
        self.cancelled = False
        self.on_finished = None
        self.started_count = 0

    def start(self):
        with self.lock:
            if self.t_start is not None or self.cancelled:
                return
            self.t_start = time.time()
            self.state = J_RUNNING
            self.started_count += 1

    def set_paused(self, paused):
        with self.lock:
            if self.state in J_TERMINAL:
                return
            self.paused = paused
            if paused:
                self.state = J_PAUSED
            elif self.t_start is None:
                self.state = J_QUEUED
            else:
                self.state = J_RUNNING

    def set_waiting_for_slot(self):
        with self.lock:
            if self.state in J_TERMINAL:
                return
            self.paused = self.t_start is not None
            self.state = J_QUEUED

    def cancel(self):
        with self.lock:
            if self.state in J_TERMINAL:
                return
            self.cancelled = True
            self.paused = False
            self.state = J_CANCELLED
            started = self.t_start is not None
            cb = self.on_finished
        if started and cb:
            cb(self)

    def finish(self, state=J_DONE):
        with self.lock:
            if self.state in J_TERMINAL:
                return
            self.state = state
            cb = self.on_finished
        if cb:
            cb(self)


def test_default_sequential_queue():
    q = JobQueue()
    j1, j2, j3 = FakeJob("1"), FakeJob("2"), FakeJob("3")
    q.add(j1)
    q.add(j2)
    q.add(j3)

    assert q.running is j1
    assert q.running_count == 1
    assert q.queued_count == 2
    assert j1.state == J_RUNNING
    assert j2.state == J_QUEUED
    assert j3.state == J_QUEUED

    j1.finish()
    assert q.running is j2
    assert j2.state == J_RUNNING
    assert q.queued_count == 1

    j2.finish()
    assert q.running is j3
    assert j3.state == J_RUNNING
    assert q.queued_count == 0

    j3.finish()
    assert q.running is None
    assert q.running_count == 0


def test_pause_non_top_queued_job():
    q = JobQueue()
    j1, j2, j3 = FakeJob("1"), FakeJob("2"), FakeJob("3")
    q.add(j1)
    q.add(j2)
    q.add(j3)

    assert q.pause(j2) is True
    assert j2.state == J_PAUSED
    assert q.is_paused(j2) is True
    assert q.queued_count == 1

    j1.finish()
    assert q.running is j3
    assert j3.state == J_RUNNING
    assert j2.state == J_PAUSED
    assert j2.started_count == 0


def test_pause_active_job_frees_slot():
    q = JobQueue()
    j1, j2 = FakeJob("1"), FakeJob("2")
    q.add(j1)
    q.add(j2)

    assert q.pause(j1) is True
    assert j1.state == J_PAUSED
    assert j1.paused is True
    assert q.is_paused(j1) is True
    assert q.running is j2
    assert j2.state == J_RUNNING
    assert q.running_count == 1


def test_resume_started_job_waits_for_slot():
    q = JobQueue()
    j1, j2 = FakeJob("1"), FakeJob("2")
    q.add(j1)
    q.add(j2)

    q.pause(j1)
    assert j2.state == J_RUNNING

    # Resuming j1 while j2 holds the sole slot puts j1 back into J_QUEUED
    # while keeping j1.paused=True until a slot opens.
    assert q.resume(j1) is True
    assert j1.state == J_QUEUED
    assert j1.paused is True
    assert q.is_paused(j1) is False
    assert q.queued_count == 1
    assert q.running is j2

    j2.finish()
    assert q.running is j1
    assert j1.state == J_RUNNING
    assert j1.paused is False
    assert j1.started_count == 1


def test_resume_when_slot_available():
    q = JobQueue()
    j1, j2 = FakeJob("1"), FakeJob("2")
    q.add(j1)
    q.add(j2)

    # Pause unstarted j2, finish j1, then resume j2 -> starts j2.
    assert q.pause(j2) is True
    j1.finish()
    assert q.running is None
    assert q.resume(j2) is True
    assert q.running is j2
    assert j2.state == J_RUNNING
    assert j2.started_count == 1

    # Pause started j2, then resume with open slot -> unpauses j2 without restarting.
    assert q.pause(j2) is True
    assert j2.state == J_PAUSED
    assert q.resume(j2) is True
    assert q.running is j2
    assert j2.state == J_RUNNING
    assert j2.paused is False
    assert j2.started_count == 1


def test_runtime_max_concurrent():
    q = JobQueue(max_concurrent=1)
    j1, j2, j3, j4 = FakeJob("1"), FakeJob("2"), FakeJob("3"), FakeJob("4")
    for j in (j1, j2, j3, j4):
        q.add(j)

    assert q.running_count == 1
    q.set_max_concurrent(3)
    assert q.max_concurrent == 3
    assert q.running_count == 3
    assert all(j.state == J_RUNNING for j in (j1, j2, j3))
    assert j4.state == J_QUEUED

    # Decreasing lets already-active jobs finish, holding j4 until < 1 active.
    q.set_max_concurrent(1)
    assert q.max_concurrent == 1
    assert q.running_count == 3

    j1.finish()
    assert q.running_count == 2
    assert j4.state == J_QUEUED

    j2.finish()
    assert q.running_count == 1
    assert j4.state == J_QUEUED

    j3.finish()
    assert q.running_count == 1
    assert q.running is j4
    assert j4.state == J_RUNNING

    q.set_max_concurrent(0)
    assert q.max_concurrent == 1


def test_move_reordering():
    q = JobQueue()
    j1, j2, j3 = FakeJob("1"), FakeJob("2"), FakeJob("3")
    q.add(j1)
    q.add(j2)
    q.add(j3)

    assert q.move(j1, -1) is None
    assert q.move(j3, 1) is None
    assert q.move(j3, -1) == (2, 1)
    assert q.jobs == [j1, j3, j2]

    j1.finish()
    assert q.running is j3
    assert j3.state == J_RUNNING
    assert j2.state == J_QUEUED


def test_cancel_states():
    q = JobQueue()
    j1, j2, j3, j4 = FakeJob("1"), FakeJob("2"), FakeJob("3"), FakeJob("4")
    for j in (j1, j2, j3, j4):
        q.add(j)

    # j1 active, j2 paused unstarted, j3 queued, j4 will become paused started.
    q.pause(j2)
    q.cancel(j3)
    assert j3.state == J_CANCELLED
    assert j3.cancelled is True

    q.cancel(j2)
    assert j2.state == J_CANCELLED
    assert q.is_paused(j2) is False

    # Cancel active j1 -> j4 starts immediately.
    q.cancel(j1)
    assert j1.state == J_CANCELLED
    assert q.running is j4
    assert j4.state == J_RUNNING

    # Pause started j4, then cancel it.
    q.pause(j4)
    assert j4.state == J_PAUSED
    q.cancel(j4)
    assert j4.state == J_CANCELLED
    assert q.running_count == 0

    # Terminal jobs reject pause/resume.
    assert q.pause(j1) is False
    assert q.resume(j1) is False


def test_clear_finished():
    q = JobQueue(max_concurrent=1)
    j1, j2, j3, j4, j5, j6 = [FakeJob(str(i)) for i in range(6)]
    for j in (j1, j2, j3, j4, j5, j6):
        q.add(j)

    j1.finish(J_DONE)
    j2.finish(J_FAILED)
    q.cancel(j3)
    q.pause(j5)

    removed = q.clear_finished()
    assert removed == [j1, j2, j3]
    assert q.jobs == [j4, j5, j6]
    assert j4.state == J_RUNNING
    assert j5.state == J_PAUSED
    assert j6.state == J_QUEUED


def test_concurrent_stress():
    rng = random.Random(42)
    q = JobQueue(max_concurrent=2)
    jobs = [FakeJob(str(i)) for i in range(20)]
    for j in jobs:
        q.add(j)

    errors = []
    stop = threading.Event()
    observed_max = 0

    worker_rng = random.Random(43)

    def worker_finisher():
        nonlocal observed_max
        while not stop.is_set():
            act = q.active_jobs
            observed_max = max(observed_max, len(act))
            if act:
                worker_rng.choice(act).finish()
            else:
                time.sleep(0.002)

    t = threading.Thread(target=worker_finisher, daemon=True)
    t.start()
    try:
        for _ in range(80):
            q.set_max_concurrent(rng.randint(1, 4))
            j = rng.choice(jobs)
            act = rng.randint(0, 3)
            if act == 0:
                q.pause(j)
            elif act == 1:
                q.resume(j)
            elif act == 2 and j not in jobs[:5]:
                q.cancel(j)
            time.sleep(0.001)

        # Resume any remaining paused jobs and let all finish.
        q.set_max_concurrent(4)
        for j in jobs:
            q.resume(j)
        deadline = time.time() + 5.0
        while time.time() < deadline:
            if all(j.state in J_TERMINAL for j in jobs):
                break
            time.sleep(0.005)
    except Exception as ex:
        errors.append(ex)
    finally:
        stop.set()
        t.join(timeout=2)

    assert not errors
    assert observed_max <= 4
    assert all(j.state in J_TERMINAL for j in jobs)


def test_engine_integration(tmp_path):
    from rcommander import engine
    from rcommander.endpoint import LocalEndpoint

    ep = LocalEndpoint()
    jobs = []
    for i in range(3):
        src = tmp_path / f"src{i}"
        dst = tmp_path / f"dst{i}"
        src.mkdir()
        dst.mkdir()
        (src / f"f{i}.bin").write_bytes(f"payload-{i}".encode() * 1024)
        jobs.append(engine.Job(ep, [str(src / f"f{i}.bin")], ep, str(dst)))

    done_ev = threading.Event()

    def on_done(_job):
        if all(j.state in J_TERMINAL for j in jobs):
            done_ev.set()

    gate = threading.Event()
    for j in jobs[:2]:
        orig_plan = j._plan

        def gated_plan(_orig=orig_plan):
            gate.wait(timeout=10)
            return _orig()

        j._plan = gated_plan

    q = engine.JobQueue(max_concurrent=2, on_finished=on_done)
    for j in jobs:
        q.add(j)
    assert jobs[2].state == J_QUEUED
    assert q.pause(jobs[2]) is True
    assert jobs[2].state == J_PAUSED
    assert q.resume(jobs[2]) is True
    assert jobs[2].state == J_QUEUED
    gate.set()

    assert done_ev.wait(timeout=30)
    for i, j in enumerate(jobs):
        j.wait(5)
        assert j.state == J_DONE
        assert (tmp_path / f"dst{i}" / f"f{i}.bin").read_bytes() == (
            tmp_path / f"src{i}" / f"f{i}.bin"
        ).read_bytes()
