# PyInstaller: pyinstaller desktop/waraqa-backend.spec --distpath desktop/build --workpath desktop/build/work
import os

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

a = Analysis(
    ["backend.py"],
    datas=collect_data_files("waraqa"),
    hiddenimports=collect_submodules("waraqa.web") + collect_submodules("uvicorn")
    + ["huggingface_hub.file_download"],  # imported lazily
    excludes=["torch", "transformers", "matplotlib", "tkinter", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name="waraqa-backend", console=True, upx=False, target_arch=os.environ.get("WARAQA_ARCH"))
COLLECT(exe, a.binaries, a.datas, name="waraqa-backend", upx=False)
