"""Own a Windows job until its entire process tree has exited."""
import ctypes
from ctypes import wintypes
import time


class WindowsJob:
    def __init__(self, process):
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        k = self.kernel
        k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                wintypes.DWORD, ctypes.c_void_p]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        self.handle = k.CreateJobObjectW(None, None)
        if not self.handle or not k.AssignProcessToJobObject(self.handle, int(process._handle)):
            error = ctypes.get_last_error()
            self.close()
            raise ctypes.WinError(error)

    def terminate(self):
        if self.handle and not self.kernel.TerminateJobObject(self.handle, 1):
            raise ctypes.WinError(ctypes.get_last_error())
        deadline = time.monotonic() + 10
        # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION contains four 64-bit times,
        # then TotalPageFaultCount, TotalProcesses and ActiveProcesses.
        counters = (wintypes.DWORD * 12)()
        while self.handle:
            if not self.kernel.QueryInformationJobObject(self.handle, 1, ctypes.byref(counters),
                                                          ctypes.sizeof(counters), None):
                raise ctypes.WinError(ctypes.get_last_error())
            if not counters[10]:
                return
            if time.monotonic() > deadline:
                raise TimeoutError("子进程还未完全退出")
            time.sleep(.025)

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None
