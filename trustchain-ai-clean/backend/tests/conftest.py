import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["TRUSTCHAIN_UPLOAD_DIR"] = f"{_tmp}/uploads"
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ.pop("NVIDIA_API_KEY", None)
os.environ.pop("GEMINI_API_KEY", None)
os.environ.pop("DEEPSEEK_API_KEY", None)
os.environ.pop("LLM_PROVIDER", None)
for _name in ("GSTINCHECK_API_KEY", "GST_VERIFY_URL", "GST_VERIFY_API_KEY", "GST_VERIFY_HEADERS", "GST_VERIFY_PROVIDER"):
    os.environ.pop(_name, None)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database import ensure_schema  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture()
def client():
    ensure_schema()
    with TestClient(app) as c:
        yield c
