"""ComfyUI 启动器入口（源码运行与 PyInstaller 打包共用）。"""

import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(BASE_DIR, "src")

# 源码运行时把 src 加入模块搜索路径；打包后包已由 PyInstaller 收集，无需处理。
if not getattr(sys, "frozen", False) and SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from comfy_launcher.app import main  # noqa: E402

if __name__ == "__main__":
    main()
