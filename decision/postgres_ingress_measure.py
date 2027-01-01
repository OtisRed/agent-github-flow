"""Measure the local controller process group during synthetic ingress acceptance."""
import os
from pathlib import Path
import threading
import time


def descendants(root):
    seen = set()
    pending = [root]
    while pending:
        process = pending.pop()
        if process in seen:
            continue
        seen.add(process)
        for task in Path(f"/proc/{process}/task").glob("*"):
            try:
                pending.extend(map(int, (task / "children").read_text().split()))
            except (FileNotFoundError, ProcessLookupError):
                continue
    return seen


def totals(root, *, memory):
    ticks = pss = 0
    for process in descendants(root):
        try:
            if memory:
                lines = Path(f"/proc/{process}/smaps_rollup").read_text().splitlines()
                pss += next(int(line.split()[1]) for line in lines if line.startswith("Pss:"))
            else:
                stat = Path(f"/proc/{process}/stat").read_text().rsplit(")", 1)[1].split()
                ticks += sum(map(int, stat[11:15]))
        except (FileNotFoundError, ProcessLookupError, StopIteration):
            continue
    return pss if memory else ticks


def measure(child, action):
    stop = threading.Event()
    memory = [totals(child.pid, memory=True)]

    def sample():
        while not stop.wait(.15):
            memory.append(totals(child.pid, memory=True))

    watcher = threading.Thread(target=sample)
    started = time.monotonic()
    cpu = totals(child.pid, memory=False)
    watcher.start()
    try:
        action()
    finally:
        elapsed = time.monotonic() - started
        cpu = totals(child.pid, memory=False) - cpu
        stop.set()
        watcher.join()
    assert child.poll() is None
    return dict(cpu_ms=round(cpu * 1000 / os.sysconf("SC_CLK_TCK"), 1),
                peak_pss_kib=max(memory), elapsed_s=round(elapsed, 3))