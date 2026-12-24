"""Add the Apple silicon half to the Intel packages installed here, so PyInstaller can build for both.

Usage, on an Intel Mac with the universal2 Python from python.org: python fuse_arm64.py <folder for the downloads>
"""

import importlib.metadata
import subprocess
import sys
import sysconfig
import zipfile
from pathlib import Path

THIN, FAT = b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"


def download(folder):
    """The arm64 wheels of exactly the versions installed here."""
    pins = [f"{d.name}=={d.version}" for d in importlib.metadata.distributions() if d.name not in ("pip", "waraqa")]
    platforms = [f"--platform=macosx_{version}_0_arm64" for version in range(15, 10, -1)]
    subprocess.run(
        [sys.executable, "-m", "pip", "download", "--quiet", "--no-deps", "--only-binary=:all:"]
        + [f"--python-version={sys.version_info[0]}.{sys.version_info[1]}", *platforms, "--dest", folder, *pins],
        check=True,
    )


def fuse(folder, site):
    """Merge every library of the wheels into the file of the same name in `site`."""
    count = 0
    for wheel in sorted(Path(folder).glob("*.whl")):
        with zipfile.ZipFile(wheel) as archive:
            for name in archive.namelist():
                with archive.open(name) as file:
                    magic = file.read(4)
                if magic not in (THIN, FAT):
                    continue
                target = Path(site) / name
                if target.read_bytes()[:4] == FAT:  # a missing file stops the build
                    continue
                other = target.with_name(target.name + ".arm64")
                other.write_bytes(archive.read(name))
                if magic == FAT:  # already has both
                    other.chmod(target.stat().st_mode)
                    other.replace(target)
                else:
                    subprocess.run(["lipo", "-create", target, other, "-output", target], check=True)
                    other.unlink()
                count += 1
    return count


def check(folder, needed):
    """Every program and library under `folder` must have the `needed` halves."""
    count, single = 0, []
    for path in Path(folder).rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as file:
            magic = file.read(4)
        if magic in (THIN, FAT):
            count += 1
            archs = subprocess.run(["lipo", "-archs", path], check=True, capture_output=True, text=True).stdout.split()
            if not needed <= set(archs):
                single.append(path.name)
    # OpenCV's Intel half alone reads AVIF pictures.
    wrong = [name for name in single if not name.startswith(("libavif.", "libaom.", "libvmaf."))]
    assert count and not wrong, wrong
    print(f"{count - len(single)} files have {sorted(needed)}; Intel only: {single}")


if __name__ == "__main__":
    if sys.argv[1] == "--check":
        check(sys.argv[2], set(sys.argv[3:]))
    else:
        download(sys.argv[1])
        print(f"{fuse(sys.argv[1], sysconfig.get_path('platlib'))} libraries now have both halves")
