"""Postpone upstream annotations on Arena's Python 3.9 without editing vendor code."""

import __future__
import importlib.abc
import importlib.machinery
from pathlib import Path
import sys


class AnnotationLoader(importlib.machinery.SourceFileLoader):
    def get_code(self, fullname):
        # Read source rather than an existing .pyc: bytecode compiled without
        # this flag would still evaluate ``dict | None`` during import on 3.9.
        filename = self.get_filename(fullname)
        return compile(self.get_data(filename), filename, "exec",
                       flags=__future__.annotations.compiler_flag, dont_inherit=True)


class VendorAnnotationFinder(importlib.abc.MetaPathFinder):
    def __init__(self, source):
        self.source = Path(source).resolve()

    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith("mm_agents.os_symphony_fix."):
            return None
        spec = importlib.machinery.PathFinder.find_spec(fullname, path)
        if spec is None or not spec.origin or not isinstance(
                spec.loader, importlib.machinery.SourceFileLoader):
            return None
        try:
            Path(spec.origin).resolve().relative_to(self.source)
        except ValueError:
            return None
        # Applies only to this installed vendor tree, never other Arena agents.
        spec.loader = AnnotationLoader(fullname, spec.origin)
        return spec


def install_annotation_compatibility(source):
    """Equivalent to future annotations for vendored modules on Python 3.9."""
    if sys.version_info >= (3, 10):
        return
    source = Path(source).resolve()
    if not any(isinstance(finder, VendorAnnotationFinder) and finder.source == source
               for finder in sys.meta_path):
        sys.meta_path.insert(0, VendorAnnotationFinder(source))
