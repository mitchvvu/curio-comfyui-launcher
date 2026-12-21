"""Windows 作业对象（Job Object）进程封装。

启动器把 ComfyUI（以及 pip / git 这类控制台任务）放进独立的 Job 中：

* 作业句柄设置 ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE``，启动器退出或崩溃时
  由系统自动结束作业内所有进程，不会留下孤儿；
* 停止时先向子进程的独立控制台发送 ``CTRL_C_EVENT``，让 Python 产生
  ``KeyboardInterrupt`` 收尾（关闭文件、回滚 pip 安装等）；
* 超时后调用一次 ``TerminateJobObject``，整棵进程树（含运行期新生成的
  子进程）一并结束，不再需要枚举 PID 或 ``taskkill /T``；
* 进程以独立控制台方式启动：控制台对象存在（因此能接收 CTRL_C），
  但窗口使用 ``SW_HIDE`` 不显示，用户看不到黑窗。
"""

from __future__ import annotations

import codecs
import ctypes
import msvcrt
import os
import subprocess
import sys
import time
from ctypes import wintypes

from PySide6.QtCore import QObject, QTimer, Signal

if sys.platform != "win32":  # pragma: no cover - 仅 Windows
    raise RuntimeError("win_job 仅支持 Windows 平台")

k32 = ctypes.WinDLL("kernel32", use_last_error=True)

# ---- 进程创建标志 ----
CREATE_SUSPENDED = 0x00000004
CREATE_NEW_CONSOLE = 0x00000010
CREATE_UNICODE_ENVIRONMENT = 0x00000400

# ---- STARTUPINFO ----
STARTF_USESHOWWINDOW = 0x00000001
STARTF_USESTDHANDLES = 0x00000100
SW_HIDE = 0
SW_SHOWNORMAL = 1

# ---- Job Object ----
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9

# ---- 其他 ----
CTRL_C_EVENT = 0
WAIT_OBJECT_0 = 0x00000000
HANDLE_FLAG_INHERIT = 0x00000001


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.POINTER(ctypes.c_ubyte)),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", wintypes.BOOL),
    ]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


# ---- 函数签名（显式声明，避免 64 位下句柄被截断）----
k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
k32.CreateJobObjectW.restype = wintypes.HANDLE
k32.SetInformationJobObject.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
]
k32.SetInformationJobObject.restype = wintypes.BOOL
k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
k32.AssignProcessToJobObject.restype = wintypes.BOOL
k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
k32.TerminateJobObject.restype = wintypes.BOOL
k32.CloseHandle.argtypes = [wintypes.HANDLE]
k32.CloseHandle.restype = wintypes.BOOL
k32.CreatePipe.argtypes = [
    ctypes.POINTER(wintypes.HANDLE),
    ctypes.POINTER(wintypes.HANDLE),
    ctypes.POINTER(SECURITY_ATTRIBUTES),
    wintypes.DWORD,
]
k32.CreatePipe.restype = wintypes.BOOL
k32.SetHandleInformation.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
k32.SetHandleInformation.restype = wintypes.BOOL
k32.CreateProcessW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.LPWSTR,
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.BOOL,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.LPCWSTR,
    ctypes.POINTER(STARTUPINFOW),
    ctypes.POINTER(PROCESS_INFORMATION),
]
k32.CreateProcessW.restype = wintypes.BOOL
k32.ResumeThread.argtypes = [wintypes.HANDLE]
k32.ResumeThread.restype = wintypes.DWORD
k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
k32.WaitForSingleObject.restype = wintypes.DWORD
k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
k32.GetExitCodeProcess.restype = wintypes.BOOL
k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
k32.TerminateProcess.restype = wintypes.BOOL
k32.PeekNamedPipe.argtypes = [
    wintypes.HANDLE,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(wintypes.DWORD),
]
k32.PeekNamedPipe.restype = wintypes.BOOL
k32.AttachConsole.argtypes = [wintypes.DWORD]
k32.AttachConsole.restype = wintypes.BOOL
k32.FreeConsole.argtypes = []
k32.FreeConsole.restype = wintypes.BOOL
k32.GenerateConsoleCtrlEvent.argtypes = [wintypes.DWORD, wintypes.DWORD]
k32.GenerateConsoleCtrlEvent.restype = wintypes.BOOL
k32.SetConsoleCtrlHandler.argtypes = [ctypes.c_void_p, wintypes.BOOL]
k32.SetConsoleCtrlHandler.restype = wintypes.BOOL


def _raise_win_error(operation):
    code = ctypes.get_last_error()
    raise OSError(code, f"{operation} 失败：{ctypes.FormatError(code).strip()}")


def _create_pipe():
    """创建一个可继承的匿名管道，返回 (读端, 写端) 句柄整数。"""
    sa = SECURITY_ATTRIBUTES()
    sa.nLength = ctypes.sizeof(SECURITY_ATTRIBUTES)
    sa.lpSecurityDescriptor = None
    sa.bInheritHandle = True
    read_handle = wintypes.HANDLE()
    write_handle = wintypes.HANDLE()
    if not k32.CreatePipe(
        ctypes.byref(read_handle), ctypes.byref(write_handle), ctypes.byref(sa), 0
    ):
        _raise_win_error("CreatePipe")
    return int(read_handle.value), int(write_handle.value)


def _environment_block(env):
    """把 dict 环境变量转换为 CreateProcessW 需要的双 NUL 结尾块。"""
    items = []
    for key, value in env.items():
        if not key or "=" in key:
            continue
        items.append(f"{key}={value}")
    return "\0".join(items) + "\0\0"


class _Job:
    """作业对象句柄封装。"""

    __slots__ = ("handle",)

    def __init__(self):
        handle = k32.CreateJobObjectW(None, None)
        if not handle:
            _raise_win_error("CreateJobObjectW")
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(
            handle,
            JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(info),
            ctypes.sizeof(info),
        ):
            _raise_win_error("SetInformationJobObject")
        self.handle = handle

    def assign(self, process_handle):
        return bool(k32.AssignProcessToJobObject(self.handle, process_handle))

    def terminate(self, exit_code=1):
        if self.handle:
            k32.TerminateJobObject(self.handle, exit_code)

    def close(self):
        if self.handle:
            k32.CloseHandle(self.handle)
            self.handle = None


class JobProcess(QObject):
    """在 Job 中运行一个 Windows 进程，并提供异步读取与停止。"""

    stdout_ready = Signal(str)
    stderr_ready = Signal(str)
    exited = Signal(int)

    POLL_INTERVAL_MS = 40

    def __init__(self, parent=None):
        super().__init__(parent)
        self._job = None
        self._hproc = None
        self._hthread = None
        self._pid = 0
        self._exit_code = None
        self._console_mode = False

        self._stdout_handle = None
        self._stderr_handle = None
        self._stdout_fd = None
        self._stderr_fd = None
        self._out_decoder = None
        self._err_decoder = None

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(self.POLL_INTERVAL_MS)
        self._poll_timer.timeout.connect(self._poll)

        self._grace_timer = QTimer(self)
        self._grace_timer.setSingleShot(True)
        self._grace_timer.timeout.connect(self.terminate)

        # 控制台任务退出后延迟关闭作业，给 pip / git 子进程留出收尾时间
        self._finalize_timer = QTimer(self)
        self._finalize_timer.setSingleShot(True)
        self._finalize_timer.timeout.connect(self._finalize)

    # ==================== 属性 ====================
    @property
    def pid(self):
        return self._pid

    def is_running(self):
        return self._hproc is not None and self._exit_code is None

    # ==================== 启动 ====================
    def start(
        self,
        argv=None,
        command_line=None,
        cwd=None,
        env=None,
        console=False,
        capture=True,
    ):
        """启动进程。

        :param argv: 参数列表；与 command_line 二选一。
        :param command_line: 原始命令行（如 ``cmd.exe /c ...``）。
        :param console: True 时使用可见控制台（pip / git 用）；
                        False 时使用隐藏控制台（ComfyUI 用）。
        :param capture: True 时通过管道读取输出（隐藏控制台模式必须为 True）。
        """
        self._reset()
        self._console_mode = bool(console)

        application = None
        if argv:
            application = argv[0]
            if command_line is None:
                command_line = subprocess.list2cmdline(argv)
        if not command_line:
            raise ValueError("必须提供 argv 或 command_line")

        si = STARTUPINFOW()
        si.cb = ctypes.sizeof(STARTUPINFOW)
        si.dwFlags = STARTF_USESHOWWINDOW
        si.wShowWindow = SW_SHOWNORMAL if console else SW_HIDE

        inherit_handles = False
        stdin_read = stdin_write = None
        out_read = out_write = None
        err_read = err_write = None

        if capture:
            stdin_read, stdin_write = _create_pipe()
            out_read, out_write = _create_pipe()
            err_read, err_write = _create_pipe()
            # 父进程保留的读端不可被后续子进程继承
            k32.SetHandleInformation(out_read, HANDLE_FLAG_INHERIT, 0)
            k32.SetHandleInformation(err_read, HANDLE_FLAG_INHERIT, 0)
            si.dwFlags |= STARTF_USESTDHANDLES
            si.hStdInput = stdin_read
            si.hStdOutput = out_write
            si.hStdError = err_write
            inherit_handles = True

        # 始终为子进程创建独立控制台：只有存在控制台才能发送 CTRL_C 事件；
        # 不使用 CREATE_NEW_PROCESS_GROUP，因为该标志会禁用 Ctrl-C。
        flags = CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT | CREATE_NEW_CONSOLE

        env_ptr = None
        env_buffer = None
        if env is not None:
            env_buffer = ctypes.create_unicode_buffer(_environment_block(env))
            env_ptr = ctypes.cast(env_buffer, ctypes.c_void_p)

        cmd_buffer = ctypes.create_unicode_buffer(command_line)
        pi = PROCESS_INFORMATION()

        ok = k32.CreateProcessW(
            application,
            cmd_buffer,
            None,
            None,
            inherit_handles,
            flags,
            env_ptr,
            cwd or None,
            ctypes.byref(si),
            ctypes.byref(pi),
        )
        if not ok:
            for handle in (stdin_read, stdin_write, out_read, out_write, err_read, err_write):
                if handle:
                    k32.CloseHandle(handle)
            _raise_win_error("CreateProcessW")

        # 父进程不再需要的子进程端句柄
        for handle in (stdin_read, stdin_write, out_write, err_write):
            if handle:
                k32.CloseHandle(handle)

        self._hproc = pi.hProcess
        self._hthread = pi.hThread
        self._pid = int(pi.dwProcessId)

        try:
            job = _Job()
        except OSError:
            job = None
        if job is not None and not job.assign(pi.hProcess):
            # 进程可能已处于不允许嵌套的作业中，退化为只结束主进程
            job.close()
            job = None
        self._job = job

        if capture:
            self._stdout_handle = out_read
            self._stderr_handle = err_read
            self._stdout_fd = msvcrt.open_osfhandle(out_read, os.O_RDONLY | os.O_BINARY)
            self._stderr_fd = msvcrt.open_osfhandle(err_read, os.O_RDONLY | os.O_BINARY)
            self._out_decoder = codecs.getincrementaldecoder("utf-8")(errors="ignore")
            self._err_decoder = codecs.getincrementaldecoder("utf-8")(errors="ignore")

        if k32.ResumeThread(pi.hThread) == 0xFFFFFFFF:
            # 恢复失败时尽量清理，避免留下挂起的进程
            self.terminate()
        self._poll_timer.start()
        return True

    # ==================== 停止 ====================
    def stop(self, grace_ms=3000):
        """先礼后兵：发送 Ctrl-C 优雅退出，超时后终止整个作业。"""
        if not self.is_running():
            return False
        if self._send_ctrl_c():
            self._grace_timer.start(max(200, int(grace_ms)))
        else:
            self.terminate()
        return True

    def terminate(self):
        """立即终止整个作业（或退化为只结束主进程）。"""
        self._grace_timer.stop()
        if self._exit_code is not None:
            return
        if self._job is not None:
            self._job.terminate(1)
        elif self._hproc is not None:
            k32.TerminateProcess(self._hproc, 1)

    def close(self):
        """释放句柄；仍在运行时会先终止，之后由系统关闭作业。"""
        self._poll_timer.stop()
        self._grace_timer.stop()
        self._finalize_timer.stop()
        if self._exit_code is None and (self._job is not None or self._hproc is not None):
            self.terminate()
        self._close_handles()

    def _send_ctrl_c(self):
        """向子进程的独立控制台发送 CTRL_C，让 Python 产生 KeyboardInterrupt。

        AttachConsole 要求调用进程当前没有控制台；打包后的 GUI 启动器满足，
        源码模式在终端里运行时可能失败，此时直接退化为终止作业。
        """
        if not self._pid:
            return False
        if not k32.AttachConsole(self._pid):
            return False
        try:
            # CTRL_C 会命中同一控制台内的所有进程，包括刚附加进来的启动器
            # 自身，所以先屏蔽本进程对 Ctrl-C 的处理，发送完再恢复。
            k32.SetConsoleCtrlHandler(None, True)
            ok = bool(k32.GenerateConsoleCtrlEvent(CTRL_C_EVENT, 0))
            # 给控制台线程一点时间完成事件派发，避免紧接着 FreeConsole 时丢失
            time.sleep(0.05)
            return ok
        finally:
            k32.SetConsoleCtrlHandler(None, False)
            k32.FreeConsole()

    # ==================== 事件循环 ====================
    def _poll(self):
        if self._exit_code is not None:
            return
        self._drain()
        if self._hproc and k32.WaitForSingleObject(self._hproc, 0) == WAIT_OBJECT_0:
            self._finish()

    def _drain(self):
        self._drain_stream(
            self._stdout_handle, self._stdout_fd, self._out_decoder, self.stdout_ready
        )
        self._drain_stream(
            self._stderr_handle, self._stderr_fd, self._err_decoder, self.stderr_ready
        )

    @staticmethod
    def _drain_stream(handle, fd, decoder, signal):
        if handle is None or fd is None or decoder is None:
            return
        while True:
            available = wintypes.DWORD(0)
            if not k32.PeekNamedPipe(
                handle, None, 0, None, ctypes.byref(available), None
            ):
                return
            if available.value == 0:
                return
            try:
                chunk = os.read(fd, available.value)
            except OSError:
                return
            if not chunk:
                return
            text = decoder.decode(chunk)
            if text:
                signal.emit(text)

    def _finish(self):
        self._poll_timer.stop()
        self._grace_timer.stop()
        code = wintypes.DWORD(0)
        k32.GetExitCodeProcess(self._hproc, ctypes.byref(code))
        # 尽量取完管道里剩余的输出
        self._drain()
        for decoder, signal in (
            (self._out_decoder, self.stdout_ready),
            (self._err_decoder, self.stderr_ready),
        ):
            if decoder is not None:
                tail = decoder.decode(b"", final=True)
                if tail:
                    signal.emit(tail)
        self._exit_code = int(code.value)
        # Windows 退出码是 32 位无符号数（例如 Ctrl-C 的 0xC000013A），
        # 而 Qt 的 Signal(int) 只接受有符号 32 位，必须转换后发出，
        # 否则会抛出 OverflowError 并卡住停止流程。
        exit_code = self._exit_code
        if exit_code >= 0x80000000:
            exit_code -= 0x100000000

        if self._console_mode:
            # 控制台任务的主进程是 cmd.exe，它通常会先于 pip / git 子进程退出。
            # 延迟关闭作业，给子进程时间响应 Ctrl-C 自行收尾（回滚安装等）。
            self._finalize_timer.start(1500)
        else:
            self._finalize()
        self.exited.emit(exit_code)

    def _finalize(self):
        self._finalize_timer.stop()
        self._close_handles()
        self.deleteLater()

    # ==================== 清理 ====================
    def _reset(self):
        if self._hproc is not None or self._job is not None:
            self.close()
        self._exit_code = None
        self._pid = 0

    def _close_handles(self):
        for attr in ("_stdout_fd", "_stderr_fd"):
            fd = getattr(self, attr)
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
                setattr(self, attr, None)
        self._stdout_handle = None
        self._stderr_handle = None
        self._out_decoder = None
        self._err_decoder = None
        if self._hthread is not None:
            k32.CloseHandle(self._hthread)
            self._hthread = None
        if self._hproc is not None:
            k32.CloseHandle(self._hproc)
            self._hproc = None
        if self._job is not None:
            # 关闭作业会终止其中仍存活的残留子进程
            self._job.close()
            self._job = None
