"""Один управляемый запуск вместе с дочерними CLI."""

import os


def bind_windows_job():
    # Дескриптор принадлежит только этому процессу. При его завершении
    # Windows закрывает последний дескриптор и останавливает всё дерево.
    import ctypes as c
    from ctypes import wintypes as w

    class Limits(c.Structure):
        _fields_ = [
            ("times", c.c_longlong * 2),
            ("flags", w.DWORD),
            ("working_set", c.c_size_t * 2),
            ("processes", w.DWORD),
            ("affinity", c.c_size_t),
            ("priority", w.DWORD),
            ("scheduling", w.DWORD),
            ("io", c.c_ulonglong * 6),
            ("memory", c.c_size_t * 4),
        ]

    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = w.HANDLE
    job = w.HANDLE(kernel.CreateJobObjectW(None, None))
    limits = Limits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not job or not kernel.SetInformationJobObject(
        job, 9, c.byref(limits), c.sizeof(limits)
    ):
        raise c.WinError(c.get_last_error())
    if not kernel.AssignProcessToJobObject(job, w.HANDLE(-1)):
        raise c.WinError(c.get_last_error())


def stop_if_orphaned():
    import multiprocessing
    import signal

    parent = multiprocessing.parent_process()
    if parent:
        parent.join()
        os.killpg(os.getpgrp(), signal.SIGKILL)


def calculate(work, run):
    if os.name == "nt":
        bind_windows_job()
    else:
        import threading

        os.setsid()
        threading.Thread(target=stop_if_orphaned, daemon=True).start()
    from .errors import JobError
    from .jobs import execute_job
    from .runs import RunStore

    try:
        execute_job(RunStore(work, initialize=False), run)
    except JobError as exc:
        if exc.status != 404:
            raise
