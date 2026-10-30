import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from comfy_launcher.data_model import get_application_dir


class ApplicationDirTest(unittest.TestCase):
    def test_dev_application_dir_is_project_root(self):
        root = Path(get_application_dir())

        self.assertTrue((root / "qml").is_dir())
        self.assertTrue((root / "src" / "comfy_launcher" / "app.py").is_file())


if __name__ == "__main__":
    unittest.main()
