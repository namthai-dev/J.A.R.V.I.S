import shutil
import tempfile
from pathlib import Path

import pytest


@pytest.fixture
def short_tmp_path() -> Path:
    """A temp directory with a short absolute path (for Unix domain sockets)."""
    path = Path(tempfile.mkdtemp(prefix="jv-", dir="/tmp"))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)
