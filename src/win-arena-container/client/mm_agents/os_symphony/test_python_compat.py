"""Regression tests for upstream annotations and stale bytecode on Python 3.9."""

import importlib
from pathlib import Path
import py_compile
import sys
import tempfile
import types
import unittest

from .python_compat import AnnotationLoader, VendorAnnotationFinder


class AnnotationTests(unittest.TestCase):
    def test_union_annotations_and_docstring_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "example.py"
            path.write_text('"""Documentation."""\ndef f(value: dict | None) -> bytes | None:\n    return value\n')
            namespace = {}
            exec(AnnotationLoader("example", str(path)).get_code("example"), namespace)
            self.assertEqual(namespace["__doc__"], "Documentation.")
            self.assertEqual(namespace["f"].__annotations__["value"], "dict | None")
            self.assertEqual(namespace["f"]({"x": 1}), {"x": 1})

    def test_existing_bytecode_does_not_bypass_postponement(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cached.py"
            path.write_text("def f(value: int) -> str:\n    return str(value)\n")
            py_compile.compile(str(path), doraise=True)
            namespace = {}
            exec(AnnotationLoader("cached", str(path)).get_code("cached"), namespace)
            self.assertEqual(namespace["f"].__annotations__["value"], "int")

    def test_finder_leaves_other_agents_untouched(self):
        finder = VendorAnnotationFinder("/tmp/symphony-vendor")
        self.assertIsNone(finder.find_spec("mm_agents.navi.agent"))
        self.assertIsNone(finder.find_spec("desktop_env"))

    def test_real_import_uses_compat_loader(self):
        import mm_agents.os_symphony as package
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "compat_fixture.py"
            path.write_text("def f(value: dict | None):\n    return value\n")
            finder = VendorAnnotationFinder(directory)
            name = "mm_agents.os_symphony_fix.compat_fixture"
            sys.meta_path.insert(0, finder)
            package.__path__.append(directory)
            try:
                module = importlib.import_module(name)
                self.assertEqual(module.f.__annotations__["value"], "dict | None")
                self.assertIsInstance(module.__loader__, AnnotationLoader)
            finally:
                sys.meta_path.remove(finder)
                package.__path__.remove(directory)
                sys.modules.pop(name, None)


if __name__ == "__main__":
    unittest.main()
