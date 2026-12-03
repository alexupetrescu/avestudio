"""Run application tests with disposable data; no production credentials or model downloads."""
import json
import importlib
import os
from pathlib import Path
import subprocess
import sys

cfg = json.loads(Path("/app/ops/project.json").read_text())
assert os.environ.get("DJANGO_SETTINGS_MODULE") == "ci_settings"
assert os.environ.get("CI_DATABASE_HOST") == "ci-db"
if cfg.get("test_wheels"):
    subprocess.run([sys.executable, "-m", "pip", "install", "--no-index", "--no-cache-dir", "--no-deps",
                    "--find-links=/test-wheels", "--require-hashes", "--requirement=/app/ops/test-requirements.lock",
                    "--target=/tmp/test-dependencies"], check=True)
    sys.path.insert(0, "/tmp/test-dependencies")
    importlib.invalidate_caches()
    import pymupdf
    assert pymupdf.VersionBind
import django
django.setup()
from django.core.management import call_command
call_command("check")
call_command("makemigrations", check=True, dry_run=True, verbosity=1)
labels = ["portfolio", "clients", "schools", "photo_workflow.tests", "photo_workflow.test_schools", "photo_workflow.test_website", "photo_workflow.test_layout_matching", "photo_workflow.test_delivery", "photo_workflow.test_print_choices", "photo_workflow.test_siblings", "ops.tests.test_private_delivery", "ops.tests.test_r2_setup"] if cfg["project"] == "avestudio" else []
call_command("test", *labels, interactive=False, verbosity=1)
if cfg["project"] == "avestudio":
    import numpy as np
    from PIL import Image
    from photo_workflow.opencv_engine import FaceEngine
    engine = FaceEngine('cpu')
    assert engine.faces(Image.new('RGB', (160, 160), 'white')) == []
    result = engine.embedder.feature(np.zeros((112, 112, 3), dtype=np.uint8))
    assert result.shape == (1, 128) and np.isfinite(result).all()
    print("Pinned offline YuNet + SFace CPU smoke passed; no real photos or runtime downloads")
print("Synthetic backend application tests passed")
