"""Native limits for a newly-created parser process tree, not a filesystem sandbox.

Windows parsers start suspended so a venv launcher cannot spawn an unbounded
descendant before it is assigned to the Job Object. POSIX memory limits are
explicitly unconfigured; virtual-address RLIMIT_AS is unsuitable for this stack.
"""

import ctypes
import os

from workbench.errors import DomainError

MEMORY_LIMIT_BYTES = 4 * 1024**3
ACTIVE_PROCESS_LIMIT = 8
CREATE_SUSPENDED = 0x00000004
CREATE_NO_WINDOW = 0x08000000
JOB_LIMIT_FLAGS = 0x00002000 | 0x00000200 | 0x00000008

DWORD = ctypes.c_uint32
HANDLE = ctypes.c_void_p
SIZE_T = ctypes.c_size_t


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", DWORD),
        ("MinimumWorkingSetSize", SIZE_T),
        ("MaximumWorkingSetSize", SIZE_T),
        ("ActiveProcessLimit", DWORD),
        ("Affinity", SIZE_T),
        ("PriorityClass", DWORD),
        ("SchedulingClass", DWORD),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [
        (field, ctypes.c_uint64)
        for field in (
            "ReadOperationCount",
            "WriteOperationCount",
            "OtherOperationCount",
            "ReadTransferCount",
            "WriteTransferCount",
            "OtherTransferCount",
        )
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimits),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", SIZE_T),
        ("JobMemoryLimit", SIZE_T),
        ("PeakProcessMemoryUsed", SIZE_T),
        ("PeakJobMemoryUsed", SIZE_T),
    ]


class _ThreadEntry(ctypes.Structure):
    _fields_ = [
        ("dwSize", DWORD),
        ("cntUsage", DWORD),
        ("th32ThreadID", DWORD),
        ("th32OwnerProcessID", DWORD),
        ("tpBasePri", ctypes.c_int32),
        ("tpDeltaPri", ctypes.c_int32),
        ("dwFlags", DWORD),
    ]


def _failure(operation, winerror=0):
    # Only fixed operation labels and the numeric OS error enter persisted state.
    return DomainError(
        f"attachment_process_limits_{operation}_{winerror}",
        "解析进程资源硬限未生效，已停止本次解析",
        503,
        {"operation": operation, "winerror": winerror},
    )


def parser_spawn_options():
    return (
        {"creationflags": CREATE_NO_WINDOW | CREATE_SUSPENDED}
        if os.name == "nt"
        else {"start_new_session": True}
    )


class WindowsProcessLimits:
    """An unnamed, non-inheritable Job handle owns only one new parser tree."""

    def __init__(self):
        self._job = None
        self._pid = None
        self._attached = False
        if os.name != "nt" or ctypes.sizeof(SIZE_T) < 8:
            raise _failure("platform")
        api = self._api = ctypes.WinDLL("kernel32", use_last_error=True)
        signatures = {
            "CreateJobObjectW": ([HANDLE, ctypes.c_wchar_p], HANDLE),
            "SetInformationJobObject": ([HANDLE, ctypes.c_int, HANDLE, DWORD], ctypes.c_int),
            "QueryInformationJobObject": (
                [HANDLE, ctypes.c_int, HANDLE, DWORD, ctypes.POINTER(DWORD)],
                ctypes.c_int,
            ),
            "OpenProcess": ([DWORD, ctypes.c_int, DWORD], HANDLE),
            "GetExitCodeProcess": ([HANDLE, ctypes.POINTER(DWORD)], ctypes.c_int),
            "AssignProcessToJobObject": ([HANDLE, HANDLE], ctypes.c_int),
            "IsProcessInJob": ([HANDLE, HANDLE, ctypes.POINTER(ctypes.c_int)], ctypes.c_int),
            "CloseHandle": ([HANDLE], ctypes.c_int),
            "CreateToolhelp32Snapshot": ([DWORD, DWORD], HANDLE),
            "Thread32First": ([HANDLE, ctypes.POINTER(_ThreadEntry)], ctypes.c_int),
            "Thread32Next": ([HANDLE, ctypes.POINTER(_ThreadEntry)], ctypes.c_int),
            "OpenThread": ([DWORD, ctypes.c_int, DWORD], HANDLE),
            "ResumeThread": ([HANDLE], DWORD),
        }
        for name, (arguments, result) in signatures.items():
            function = getattr(api, name)
            function.argtypes, function.restype = arguments, result
        self._job = api.CreateJobObjectW(None, None)
        if not self._job:
            raise _failure("create", ctypes.get_last_error())
        try:
            limits = _ExtendedLimits()
            limits.BasicLimitInformation.LimitFlags = JOB_LIMIT_FLAGS
            limits.BasicLimitInformation.ActiveProcessLimit = ACTIVE_PROCESS_LIMIT
            limits.JobMemoryLimit = MEMORY_LIMIT_BYTES
            if not api.SetInformationJobObject(
                self._job, 9, ctypes.byref(limits), ctypes.sizeof(limits)
            ):
                raise _failure("configure", ctypes.get_last_error())
            self._verify_limits()
        except BaseException:
            self.close()
            raise

    def _verify_limits(self):
        limits = _ExtendedLimits()
        if not self._api.QueryInformationJobObject(
            self._job, 9, ctypes.byref(limits), ctypes.sizeof(limits), None
        ):
            raise _failure("query", ctypes.get_last_error())
        if (
            limits.BasicLimitInformation.LimitFlags & JOB_LIMIT_FLAGS != JOB_LIMIT_FLAGS
            or limits.BasicLimitInformation.ActiveProcessLimit != ACTIVE_PROCESS_LIMIT
            or limits.JobMemoryLimit != MEMORY_LIMIT_BYTES
        ):
            raise _failure("verify")

    def attach(self, pid):
        if (
            self._attached
            or not self._job
            or not isinstance(pid, int)
            or pid <= 0
            or pid == os.getpid()
        ):
            raise _failure("target")
        # SET_QUOTA | TERMINATE | QUERY_LIMITED_INFORMATION. Never open the server.
        process = self._api.OpenProcess(0x0100 | 0x0001 | 0x1000, False, pid)
        if not process:
            raise _failure("open", ctypes.get_last_error())
        try:
            code = DWORD()
            if not self._api.GetExitCodeProcess(process, ctypes.byref(code)):
                raise _failure("exit_query", ctypes.get_last_error())
            if code.value != 259:  # STILL_ACTIVE: do not claim a limit on a finished process.
                raise _failure("already_exited")
            if not self._api.AssignProcessToJobObject(self._job, process):
                raise _failure("assign", ctypes.get_last_error())
            contained = ctypes.c_int()
            if not self._api.IsProcessInJob(process, self._job, ctypes.byref(contained)):
                raise _failure("membership", ctypes.get_last_error())
            if not contained.value:
                raise _failure("membership")
            self._pid, self._attached = pid, True
        finally:
            self._api.CloseHandle(process)

    def resume(self, pid):
        if not self._attached or pid != self._pid or not self._job:
            raise _failure("resume_target")
        snapshot = self._api.CreateToolhelp32Snapshot(0x00000004, 0)
        if snapshot == HANDLE(-1).value:
            raise _failure("threads", ctypes.get_last_error())
        try:
            entry = _ThreadEntry()
            entry.dwSize = ctypes.sizeof(entry)
            found = self._api.Thread32First(snapshot, ctypes.byref(entry))
            threads = []
            while found:
                if entry.th32OwnerProcessID == pid:
                    threads.append(entry.th32ThreadID)
                found = self._api.Thread32Next(snapshot, ctypes.byref(entry))
            if len(threads) != 1:
                raise _failure("initial_thread")
            thread = self._api.OpenThread(0x0002, False, threads[0])
            if not thread:
                raise _failure("thread_open", ctypes.get_last_error())
            try:
                previous = self._api.ResumeThread(thread)
                if previous == 0xFFFFFFFF:
                    raise _failure("resume", ctypes.get_last_error())
                if previous != 1:
                    raise _failure("suspend_count")
            finally:
                self._api.CloseHandle(thread)
        finally:
            self._api.CloseHandle(snapshot)

    def process_ids(self):
        """Bounded query for verification; the OS refuses more than eight members."""
        if not self._job:
            return []
        capacity = 16
        buffer = ctypes.create_string_buffer(8 + ctypes.sizeof(SIZE_T) * capacity)
        if not self._api.QueryInformationJobObject(self._job, 3, buffer, len(buffer), None):
            raise _failure("process_query", ctypes.get_last_error())
        count = DWORD.from_buffer(buffer, 4).value
        if count > capacity:
            raise _failure("process_count")
        return list((SIZE_T * count).from_buffer(buffer, 8))

    def describe(self):
        if not self._attached or not self._job:
            raise _failure("not_attached")
        self._verify_limits()
        return {
            "backend": "windows-job-object",
            "native_memory_hard_limit": True,
            "memory_limit_bytes": MEMORY_LIMIT_BYTES,
            "active_process_limit": ACTIVE_PROCESS_LIMIT,
            "kill_on_close": True,
        }

    def close(self):
        if self._job:
            handle, self._job = self._job, None
            if not self._api.CloseHandle(handle):
                # Keep the handle available for a subsequent cleanup attempt.
                self._job = handle
                raise _failure("close", ctypes.get_last_error())


class UnconfiguredProcessLimits:
    def attach(self, pid):
        pass

    def resume(self, pid):
        pass

    def describe(self):
        return {
            "backend": "not-configured",
            "native_memory_hard_limit": False,
            "memory_limit_bytes": None,
            "active_process_limit": None,
            "kill_on_close": False,
        }

    def close(self):
        pass


def create_process_limits():
    return WindowsProcessLimits() if os.name == "nt" else UnconfiguredProcessLimits()
