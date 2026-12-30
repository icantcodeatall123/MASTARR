# PyInstaller: the server as a folder of its own (build.ps1 runs it). One folder, not one file: a one-file program
# unpacks itself to a temporary folder on every start.
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).parents[1]
BACKEND = ROOT / "backend"
BUILD = Path(os.environ["MASTARR_BUILD_DIR"])  # build.json, and tools\ with 7-Zip

datas = [
    (str(ROOT / "frontend" / "dist"), "frontend/dist"),
    (str(ROOT / "packaging" / "fonts"), "fonts"),
    (str(BUILD / "build.json"), "."),
    # Alembic runs the migrations from their files
    (str(BACKEND / "mastarr" / "migrations" / "versions" / "*.py"), "mastarr/migrations/versions"),
    (str(BACKEND / "mastarr" / "migrations" / "env.py"), "mastarr/migrations"),
    (str(BACKEND / "mastarr" / "migrations" / "script.py.mako"), "mastarr/migrations"),
    *collect_data_files("tzdata"),
    *collect_data_files("certifi"),
]
if (BUILD / "tools").is_dir():
    datas.append((str(BUILD / "tools"), "tools"))

analysis = Analysis(
    [str(ROOT / "packaging" / "windows" / "server.py")],
    pathex=[str(BACKEND)],
    datas=datas,
    binaries=collect_dynamic_libs("pymediainfo"),
    hiddenimports=[
        *collect_submodules("mastarr", filter=lambda name: ".migrations" not in name),
        "logging.config",  # alembic's env
        "uvicorn.lifespan.on",
        "uvicorn.loops.asyncio",
        "uvicorn.protocols.http.httptools_impl",
    ],
    # pulled in by libraries that can do without them
    excludes=["tkinter", "pygments", "rich", "pytest", "_pytest", "setuptools", "pip", "IPython", "watchfiles", "websockets", "lib2to3", "pydoc_data"],
    noarchive=False,
)
exe = EXE(
    PYZ(analysis.pure),
    analysis.scripts,
    exclude_binaries=True,
    name="mastarr-server",
    icon=str(ROOT / "desktop" / "mastarr.ico"),
    console=True,  # started without a window by Mastarr.exe; from a terminal it says what it does
    upx=False,
)
COLLECT(exe, analysis.binaries, analysis.datas, name="server", upx=False)
