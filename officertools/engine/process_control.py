"""Control only the process tree launched for one conversion command."""
import ctypes
import os
import signal
import subprocess
from ctypes import wintypes


class PosixProcessTree:
    spawn_options = {"start_new_session": True}

    def __init__(self, process):
        self.process = process

    def _signal(self, value):
        try:
            os.killpg(self.process.pid, value)
        except ProcessLookupError:
            pass
        except PermissionError as error:
            # Darwin may return EPERM for a group containing only our
            # unreaped zombie leader. Reap that child and retry the same group;
            # a live leader or a still-inaccessible helper must still fail.
            try:
                self.process.wait(timeout=.1)
            except subprocess.TimeoutExpired:
                raise error
            try:
                os.killpg(self.process.pid, value)
            except ProcessLookupError:
                pass

    def suspend(self):
        self._signal(signal.SIGSTOP)

    def resume(self):
        self._signal(signal.SIGCONT)

    def terminate(self):
        # SIGTERM cannot be handled while stopped.
        self._signal(signal.SIGTERM)
        self._signal(signal.SIGCONT)

    def kill(self):
        self._signal(signal.SIGKILL)

    def close(self):
        # Do not leave helpers running after the command finishes.
        self.kill()


class WindowsProcessTree:
    # Assign to our Job Object before the executable can launch any helper.
    spawn_options = {"creationflags": 0x08000000 | 0x00000004}

    def __init__(self, process):
        self.process = process
        self.suspended = {}
        self.job = None
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.native = ctypes.WinDLL("ntdll")
        handle, pointer, size = wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t
        signatures = {
            "CreateJobObjectW": ([pointer, wintypes.LPCWSTR], handle),
            "AssignProcessToJobObject": ([handle, handle], wintypes.BOOL),
            "SetInformationJobObject": ([handle, ctypes.c_int, pointer, wintypes.DWORD], wintypes.BOOL),
            "QueryInformationJobObject": ([handle, ctypes.c_int, pointer, wintypes.DWORD, pointer], wintypes.BOOL),
            "TerminateJobObject": ([handle, wintypes.UINT], wintypes.BOOL),
            "OpenProcess": ([wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], handle),
            "CloseHandle": ([handle], wintypes.BOOL),
        }
        for name, (args, result) in signatures.items():
            function = getattr(self.kernel, name)
            function.argtypes, function.restype = args, result
        for name in ("NtSuspendProcess", "NtResumeProcess"):
            function = getattr(self.native, name)
            function.argtypes, function.restype = [handle], wintypes.LONG

        class BasicLimits(ctypes.Structure):
            _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
                        ("flags", wintypes.DWORD), ("minimum", size), ("maximum", size),
                        ("active", wintypes.DWORD), ("affinity", size),
                        ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD)]

        class Limits(ctypes.Structure):
            _fields_ = [("basic", BasicLimits), ("io", ctypes.c_uint64 * 6),
                        ("process_memory", size), ("job_memory", size),
                        ("peak_process_memory", size), ("peak_job_memory", size)]

        try:
            self.job = self.kernel.CreateJobObjectW(None, None)
            if not self.job:
                raise ctypes.WinError(ctypes.get_last_error())
            limits = Limits()
            limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not self.kernel.SetInformationJobObject(self.job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                raise ctypes.WinError(ctypes.get_last_error())
            if not self.kernel.AssignProcessToJobObject(self.job, int(process._handle)):
                raise ctypes.WinError(ctypes.get_last_error())
            if self.native.NtResumeProcess(int(process._handle)) < 0:
                raise RuntimeError("无法启动转换进程。")
        except BaseException:
            process.kill()
            self.close()
            raise

    def members(self):
        count = 16
        while count <= 65536:
            buffer = ctypes.create_string_buffer(8+count*ctypes.sizeof(ctypes.c_size_t))
            if self.kernel.QueryInformationJobObject(self.job, 3, buffer, len(buffer), None):
                actual = ctypes.c_uint32.from_buffer(buffer, 4).value
                array = (ctypes.c_size_t * actual).from_buffer(buffer, 8)
                return [int(pid) for pid in array]
            if ctypes.get_last_error() != 234:  # ERROR_MORE_DATA
                raise ctypes.WinError(ctypes.get_last_error())
            count *= 2
        raise RuntimeError("转换进程数量超出可管理范围。")

    def suspend(self):
        # Freeze the parent first, then all descendants contained by this job.
        members = self.members()
        members.sort(key=lambda pid: pid != self.process.pid)
        for pid in members:
            if pid in self.suspended:
                continue
            handle = self.kernel.OpenProcess(0x0800 | 0x1000, False, pid)
            if not handle:
                if pid not in self.members():  # Exited between enumeration/open.
                    continue
                raise ctypes.WinError(ctypes.get_last_error())
            status = self.native.NtSuspendProcess(handle)
            if status < 0:
                self.kernel.CloseHandle(handle)
                if pid not in self.members():
                    continue
                raise RuntimeError("无法暂停转换进程，进程编号：{}".format(pid))
            self.suspended[pid] = handle

    def resume(self):
        failure = None
        for pid, handle in list(self.suspended.items()):
            if self.native.NtResumeProcess(handle) < 0 and pid in self.members():
                failure = RuntimeError("无法继续转换进程，进程编号：{}".format(pid))
            self.kernel.CloseHandle(handle)
            del self.suspended[pid]
        if failure:
            raise failure

    def terminate(self):
        if self.job:
            self.kernel.TerminateJobObject(self.job, 1)

    kill = terminate

    def close(self):
        for handle in self.suspended.values():
            self.kernel.CloseHandle(handle)
        self.suspended.clear()
        if self.job:
            self.kernel.CloseHandle(self.job)
            self.job = None


def controller_class():
    return WindowsProcessTree if os.name == "nt" else PosixProcessTree


def communicate(process, job, controller, input_failed=None):
    suspended = False
    try:
        while True:
            if job and job.cancel.is_set():
                controller.terminate()
                try:
                    process.communicate(timeout=2)
                except subprocess.TimeoutExpired:
                    controller.kill()
                    process.communicate()
                job.checkpoint()
            if input_failed is not None and input_failed.is_set():
                controller.kill()
                output, _ = process.communicate()
                return output
            wanted = bool(job and job.cooperative_pause and job.pause.is_set())
            if wanted:
                controller.suspend()
                if not suspended:
                    suspended = True
                    job.progress(job.progress_value, "外部转换进程已暂停。")
            elif suspended:
                controller.resume()
                suspended = False
                job.progress(job.progress_value, "外部转换进程已继续。")
            try:
                output, _ = process.communicate(timeout=.1)
                if job:
                    job.checkpoint()
                return output
            except subprocess.TimeoutExpired:
                continue
    except BaseException:
        controller.kill()
        process.communicate()
        raise
    finally:
        controller.close()
