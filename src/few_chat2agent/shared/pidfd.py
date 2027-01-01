"""Linux pidfd operations shared by the scheduler and supervisor."""

import ctypes
import os
import signal


def pidfd_open(pid):
    if hasattr(os, "pidfd_open"):
        return os.pidfd_open(pid)
    # Some prepared Python builds omit wrappers even on supported Linux.
    libc = ctypes.CDLL(None, use_errno=True)
    fd = libc.pidfd_open(pid, 0)
    if fd < 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    return fd


def pidfd_signal(fd, number):
    if hasattr(signal, "pidfd_send_signal"):
        signal.pidfd_send_signal(fd, number)
        return
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.pidfd_send_signal(fd, number, None, 0) < 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
