"""ComfyUI 进程管理：Job 作业对象 + 异步状态机。

相比旧实现（cmd.exe 包装 + wmic 猜 PID + taskkill /T）：

* 直接启动 python.exe，不再经过 cmd.exe，参数以 argv 传递；
* 进程与其所有后代都放在同一个 Windows Job 中，停止时一次
  ``TerminateJobObject`` 即可结束整棵进程树；
* 先发送 Ctrl-C 让 Python 优雅退出，超时才强制终止，且全过程不阻塞
  GUI 线程（用 QTimer 轮询退出状态）；
* 工作目录改为显式设置，保持与旧 ``cd`` 行为一致。
"""

from __future__ import annotations

import os
import subprocess
import time

from PySide6.QtCore import QObject, QTimer, Signal

from .data_model import get_application_dir
from .win_job import JobProcess


class ComfyUIProcessManager(QObject):
    # 定义信号
    log_signal = Signal(str)
    status_changed = Signal(bool)  # True 表示启动，False 表示停止
    error_occurred = Signal(str)  # 错误信息

    STATE_STOPPED = "stopped"
    STATE_STARTING = "starting"
    STATE_RUNNING = "running"
    STATE_STOPPING = "stopping"

    # 进程启动后存活时间不足该值，视为一次启动失败
    FAILURE_THRESHOLD_SECONDS = 10
    # 连续失败多少次后放弃自动重启
    MAX_CONSECUTIVE_FAILURES = 3
    # 正常运行时长达该值后，失败计数清零
    HEALTHY_SECONDS = 30
    # 优雅停止等待时间
    STOP_GRACE_MS = 3000

    def __init__(self, data_model):
        super().__init__()
        self.data_model = data_model
        self._state = self.STATE_STOPPED
        self._proc = None
        self._auto_restart = True
        self._stop_requested = False
        self._pending_restart = False
        self._restart_failures = 0
        self._started_at = 0.0
        self._output_tail = ""
        self._closing = False
        self.proxy_commands = []  # 存储代理设置命令

    # ==================== 状态 ====================
    @property
    def state(self):
        return self._state

    def is_running(self):
        """启动中 / 运行中 / 停止中均视为“占用中”，避免重复启动。"""
        return self._state in (
            self.STATE_STARTING,
            self.STATE_RUNNING,
            self.STATE_STOPPING,
        )

    # ==================== 启动 ====================
    def start_comfyui(self, _auto=False):
        """启动 ComfyUI。"""
        if self._closing:
            return False
        if self._state != self.STATE_STOPPED or self._proc is not None:
            return False

        if not _auto:
            self._restart_failures = 0
            self._auto_restart = True

        self._log_proxy_state()

        argv = self.build_command()
        python_exe = argv[0]
        if not python_exe or not os.path.exists(python_exe):
            message = f"找不到 Python 解释器：{python_exe}"
            self.log_signal.emit(f"\n{message}\n")
            self.error_occurred.emit(message)
            self._emit_stopped()
            return False

        main_py = argv[2]
        if not os.path.exists(main_py):
            message = f"找不到 ComfyUI 入口文件：{main_py}"
            self.log_signal.emit(f"\n{message}\n")
            self.error_occurred.emit(message)
            self._emit_stopped()
            return False

        self._stop_requested = False
        self._pending_restart = False
        self._output_tail = ""
        self._state = self.STATE_STARTING

        proc = JobProcess(self)
        proc.stdout_ready.connect(self._on_stdout)
        proc.stderr_ready.connect(self._on_stderr)
        proc.exited.connect(lambda code, p=proc: self._on_exit(p, code))

        try:
            proc.start(
                argv=argv,
                cwd=self.get_working_directory(),
                env=self._build_env(),
                console=False,
                capture=True,
            )
        except Exception as e:
            proc.deleteLater()
            self._state = self.STATE_STOPPED
            message = f"启动 ComfyUI 失败：{str(e)}"
            self.log_signal.emit(f"\n{message}\n")
            self.error_occurred.emit(message)
            self._emit_stopped()
            return False

        self._proc = proc
        self._state = self.STATE_RUNNING
        self._started_at = time.monotonic()
        self.log_signal.emit(f"\n\nComfyUI 正在启动...\n进程 PID: {proc.pid}\n")
        self.status_changed.emit(True)
        return True

    def _begin_pending_restart(self):
        """由日志关键词触发的重启：先停止当前进程，退出后再启动。"""
        if self._proc is not None:
            self._proc.stop(self.STOP_GRACE_MS)

    # ==================== 停止 ====================
    def stop_comfyui(self):
        """停止 ComfyUI：先 Ctrl-C，超时后结束整个作业。"""
        if self._state not in (self.STATE_STARTING, self.STATE_RUNNING):
            return False
        self._stop_requested = True
        self._auto_restart = False
        self._pending_restart = False
        self._state = self.STATE_STOPPING
        self.log_signal.emit("正在停止 ComfyUI...\n")
        if self._proc is not None:
            self._proc.stop(self.STOP_GRACE_MS)
        return True

    def force_kill(self):
        """立即结束 ComfyUI 整棵进程树（不等待优雅退出）。"""
        if self._proc is None:
            self._emit_stopped()
            return False
        self._stop_requested = True
        self._auto_restart = False
        self._pending_restart = False
        self._state = self.STATE_STOPPING
        self.log_signal.emit("正在强制终止 ComfyUI 进程树...\n")
        self._proc.terminate()
        return True

    def restart_comfyui(self):
        """重启 ComfyUI（异步，不阻塞界面）。"""
        if self._state in (self.STATE_STARTING, self.STATE_RUNNING):
            self._pending_restart = True
            self._auto_restart = True
            self._stop_requested = False
            self._state = self.STATE_STOPPING
            self.log_signal.emit("正在重启 ComfyUI...\n")
            if self._proc is not None:
                self._proc.stop(self.STOP_GRACE_MS)
            return True
        if self._state == self.STATE_STOPPED:
            return self.start_comfyui()
        return False

    def shutdown(self):
        """关闭启动器前的清理：立即结束作业，不留残留进程。"""
        self._closing = True
        self._auto_restart = False
        self._pending_restart = False
        self._stop_requested = True
        if self._proc is not None:
            self._proc.close()
            self._proc.deleteLater()
            self._proc = None
        self._state = self.STATE_STOPPED

    # ==================== 进程事件 ====================
    def _on_stdout(self, text):
        self.log_signal.emit(text)
        self._output_tail = (self._output_tail + text)[-256:]
        if self._state != self.STATE_RUNNING:
            return
        if self._pending_restart or self._stop_requested:
            return
        if not self.data_model.get_bool(
            "advanced", "restart_command_intercept_enabled", True
        ):
            return
        keyword = self.data_model.get_value(
            "advanced", "restart_command_keyword", "Restarting..."
        )
        if not keyword or keyword not in self._output_tail:
            return

        self.log_signal.emit(
            "\n检测到 ComfyUI 重启命令，正在由 Manager 接管重启过程...\n"
        )
        self._pending_restart = True
        self._auto_restart = True
        self._stop_requested = False
        self._state = self.STATE_STOPPING
        # 避免在信号处理里直接重入停止流程
        QTimer.singleShot(0, self._begin_pending_restart)

    def _on_stderr(self, text):
        self.log_signal.emit(text)

    def _on_exit(self, proc, exit_code):
        if proc is not self._proc:
            return
        self._proc = None

        if self._pending_restart:
            self._pending_restart = False
            self._stop_requested = False
            self._state = self.STATE_STOPPED
            self._emit_stopped()
            self.log_signal.emit("ComfyUI 进程已结束，正在重新启动...\n")
            QTimer.singleShot(300, lambda: self.start_comfyui(_auto=True))
            return

        if self._stop_requested:
            self._stop_requested = False
            self._state = self.STATE_STOPPED
            self.log_signal.emit("ComfyUI 已停止\n")
            self._emit_stopped()
            return

        ran_seconds = time.monotonic() - self._started_at if self._started_at else 0.0
        self._state = self.STATE_STOPPED
        self._emit_stopped()
        code_text = self._format_exit_code(exit_code)
        self.log_signal.emit(f"\nComfyUI 进程已退出，退出码: {code_text}\n")

        if not self._auto_restart:
            self.error_occurred.emit(f"ComfyUI 进程已退出，退出码: {code_text}")
            return

        if ran_seconds >= self.HEALTHY_SECONDS:
            self._restart_failures = 0
        if ran_seconds < self.FAILURE_THRESHOLD_SECONDS:
            self._restart_failures += 1

        if self._restart_failures >= self.MAX_CONSECUTIVE_FAILURES:
            self._auto_restart = False
            self.error_occurred.emit(
                "ComfyUI 连续启动失败，已停止自动重启，请查看运行日志排查原因"
            )
            return

        self.log_signal.emit("ComfyUI 进程异常退出，正在尝试自动重启...\n")
        QTimer.singleShot(1500, lambda: self.start_comfyui(_auto=True))

    def _emit_stopped(self):
        self.status_changed.emit(False)

    @staticmethod
    def _format_exit_code(code):
        """把 Windows 的 32 位无符号退出码格式化为易读形式。"""
        if code < 0:
            return f"{code} (0x{code & 0xFFFFFFFF:08X})"
        return str(code)

    # ==================== 环境变量 / 代理 ====================
    def _build_env(self):
        """返回子进程环境变量；未启用代理时返回 None（继承当前环境）。"""
        if not self.data_model.get_bool("proxy", "enabled"):
            return None

        proxy_type = self.data_model.get_value("proxy", "proxy_type", "system")
        proxy_host = self.data_model.get_value("proxy", "http_proxy")
        proxy_port = self.data_model.get_value("proxy", "port")
        if isinstance(proxy_type, str) and proxy_type.strip().lower() == "socks5":
            proxy_url = f"socks5://{proxy_host}:{proxy_port}"
        else:
            proxy_url = f"http://{proxy_host}:{proxy_port}"

        env = os.environ.copy()
        for key in [k for k in env if k.lower() in ("http_proxy", "https_proxy")]:
            del env[key]
        env["http_proxy"] = proxy_url
        env["https_proxy"] = proxy_url
        return env

    def _log_proxy_state(self):
        proxy_enabled = self.data_model.get_bool("proxy", "enabled")
        proxy_type = self.data_model.get_value("proxy", "proxy_type", "system")
        if proxy_enabled:
            if isinstance(proxy_type, str) and proxy_type.strip().lower() == "socks5":
                self.log_signal.emit("> 代理状态: 已启用\n> 代理类型: Socks5代理\n")
                self.proxy_commands = ["使用Socks5代理"]
            else:
                self.log_signal.emit("> 代理状态: 已启用\n> 代理类型: 系统代理\n")
                self.proxy_commands = ["使用系统代理"]
        else:
            self.log_signal.emit("> 代理状态: 未启用\n")
            self.proxy_commands = []

    # ==================== 路径与命令 ====================
    def get_python_exe_path(self):
        """获取 Python 解释器路径（未启用自定义路径时返回默认路径）。"""
        if not self.data_model.get_bool("paths", "custom_comfyui_path_enabled"):
            return os.path.join(get_application_dir(), "python_embeded", "python.exe")
        return self.data_model.get_value("paths", "comfyui_path") or ""

    def get_comfyui_path(self):
        """获取 ComfyUI 路径（未启用自定义路径时返回默认路径）。"""
        default_path = os.path.join(get_application_dir(), "ComfyUI")
        if not self.data_model.get_bool("paths", "custom_comfyui_path_enabled"):
            return default_path
        python_path = self.get_python_exe_path()
        if python_path and os.path.exists(python_path):
            parent_dir = os.path.dirname(os.path.dirname(python_path))
            return os.path.join(parent_dir, "ComfyUI")
        return default_path

    def get_working_directory(self):
        """子进程工作目录。

        旧实现通过 ``cd`` 或继承启动器目录决定 cwd；这里显式复现同样的结果，
        避免相对路径参数（如 --output-directory）解析基准发生变化。
        """
        if self.data_model.get_bool("paths", "custom_comfyui_path_enabled"):
            python_path = self.data_model.get_value("paths", "comfyui_path") or ""
            if python_path and os.path.exists(python_path):
                return os.path.dirname(python_path)
        return get_application_dir()

    def build_command(self):
        """构建 ComfyUI 启动参数（argv 列表，不经过 cmd.exe）。"""
        python_exe = self.get_python_exe_path()
        comfyui_path = self.get_comfyui_path()

        argv = [
            python_exe,
            "-s",
            os.path.join(comfyui_path, "main.py"),
            "--windows-standalone-build",
        ]

        # 局域网访问设置
        if self.data_model.get_bool("network", "lan_access"):
            argv.append("--listen")
            argv.append(str(self.data_model.get_value("network", "listen")))

        # 自定义端口
        if self.data_model.get_bool("network", "custom_port_enabled"):
            argv.append("--port")
            argv.append(str(self.data_model.get_value("network", "port")))

        # 保留显存（--reserve-vram 与数值必须分成两个参数）
        if self.data_model.get_bool("advanced", "reserve_vram_enabled"):
            reserve_vram = self.data_model.get_value("advanced", "reserve_vram")
            if reserve_vram:
                argv.append("--reserve-vram")
                argv.append(str(reserve_vram))

        # 输出目录
        if self.data_model.get_bool("advanced", "output_dir_enabled"):
            output_dir = self.data_model.get_value("advanced", "output_dir")
            if output_dir:
                argv.append("--output-directory")
                argv.append(str(output_dir))

        # 输入目录
        if self.data_model.get_bool("advanced", "input_dir_enabled"):
            input_dir = self.data_model.get_value("advanced", "input_dir")
            if input_dir:
                argv.append("--input-directory")
                argv.append(str(input_dir))

        # 显存模式
        if self.data_model.get_bool("advanced", "vram_enabled"):
            vram_mode = self.data_model.get_value("advanced", "vram_mode", "normal")
            vram_args = {
                "gpu_only": "--gpu-only",
                "high": "--highvram",
                "normal": "--normalvram",
                "low": "--lowvram",
                "no": "--novram",
                "cpu": "--cpu",
            }
            flag = vram_args.get(vram_mode)
            if flag:
                argv.append(flag)

        # 禁用元数据
        if self.data_model.get_bool("advanced", "disable_metadata"):
            argv.append("--disable-metadata")

        return argv

    def get_command_string(self):
        """获取当前启动参数的字符串表示（用于界面预览）。"""
        try:
            return subprocess.list2cmdline(self.build_command())
        except Exception as e:
            return f"无法生成启动命令: {str(e)}"
