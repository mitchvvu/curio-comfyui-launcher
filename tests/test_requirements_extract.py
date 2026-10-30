import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from comfy_launcher.qml_backend.nodes_backend import read_comfyui_dependencies


class ReadComfyuiDependenciesTest(unittest.TestCase):
    def _write_requirements(self, content):
        tmp = tempfile.NamedTemporaryFile(
            "w", suffix=".txt", encoding="utf-8", delete=False
        )
        self.addCleanup(Path(tmp.name).unlink, missing_ok=True)
        with tmp as f:
            f.write(content)
        return tmp.name

    def test_extracts_comfyui_and_comfy_prefixes(self):
        path = self._write_requirements(
            "# ComfyUI requirements\n"
            "\n"
            "torch==2.1.0\n"
            "comfyui-frontend-package==1.2.3\n"
            "ComfyUI-Workflow-Templates==0.1.0\n"
            "comfy-embedded-docs==0.0.5 ; python_version >= '3.10'\n"
            "  # indented comment\n"
            "-r other.txt\n"
        )

        self.assertEqual(
            read_comfyui_dependencies(path),
            [
                "comfyui-frontend-package==1.2.3",
                "ComfyUI-Workflow-Templates==0.1.0",
                "comfy-embedded-docs==0.0.5 ; python_version >= '3.10'",
            ],
        )

    def test_missing_file_returns_empty_list(self):
        self.assertEqual(
            read_comfyui_dependencies("does-not-exist-requirements.txt"), []
        )

    def test_no_matching_entries(self):
        path = self._write_requirements("torch\nnumpy\n")
        self.assertEqual(read_comfyui_dependencies(path), [])


if __name__ == "__main__":
    unittest.main()
