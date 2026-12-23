"""Download every model the desktop app bundles into desktop/build/models."""

import shutil
from pathlib import Path

from waraqa.book.convert import BOOK_MODELS
from waraqa.web.jobs import ModelOptions, _download_model

folder = Path(__file__).parent / "build" / "models"
folder.mkdir(parents=True, exist_ok=True)
for name in ("models/v1.onnx", "models/v1-int8.onnx", *BOOK_MODELS.values()):
    try:
        path = Path(_download_model(name, ModelOptions(model_dir=folder), auxiliary=name.startswith("book/")))
    except Exception as exc:
        if name != BOOK_MODELS["tables"]:  # the only model the pipeline can do without
            raise
        print(f"::warning::{name} is not bundled: {type(exc).__name__}")
        continue
    print(f"{path.stat().st_size / 1e6:8.1f} MB  {name}")
shutil.rmtree(folder / ".cache", ignore_errors=True)  # download records, not needed in the app
