"""Build the desktop bundle on the platform where it will be used."""

import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import sysconfig
from importlib import metadata
from pathlib import Path

from desktop_protocol import DesktopConnector


ROOT = Path(__file__).resolve().parent
NAME = "GeminiCodex"
SOURCES = ("mcp_transport.py", "desktop_protocol.py")


def pyinstaller(build, name, *options):
    command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--name", name,
               "--specpath", str(build / "spec"), "--distpath", str(build / "out"),
               "--workpath", str(build / "work")]
    environment = {**os.environ, "PYINSTALLER_CONFIG_DIR": str(build / "cache")}
    subprocess.run([*command, *options], cwd=ROOT, env=environment, check=True)


def build():
    if sys.platform not in ("darwin", "win32"):
        raise SystemExit("Build the Mac app on macOS or the Windows app on Windows.")
    from PySide6.QtCore import QLibraryInfo

    plugins = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath)) / "platforms"
    platform_plugin = "libqcocoa.dylib" if sys.platform == "darwin" else "qwindows.dll"
    if not (plugins / platform_plugin).is_file():
        raise SystemExit(f"Qt platform plugin is missing: {plugins / platform_plugin}")
    output = ROOT / "dist"
    output.mkdir(exist_ok=True)
    suffix = ".exe" if os.name == "nt" else ""
    with tempfile.TemporaryDirectory(prefix="gemini-codex-package-") as directory:
        staging = Path(directory)
        icon = staging / ("GeminiCodex.icns" if sys.platform == "darwin" else "GeminiCodex.ico")
        subprocess.run([sys.executable, str(ROOT / "packaging" / "make_icon.py"), str(icon)], check=True)
        notices = staging / "licenses"
        shutil.copytree(ROOT / "licenses", notices)
        shutil.copy2(ROOT / "LICENSE", notices / "GeminiCodex-MIT.txt")
        pylicense = next(p for p in (Path(sysconfig.get_path("stdlib")) / "LICENSE.txt",
                                     Path(sys.base_prefix) / "LICENSE.txt") if p.is_file())
        shutil.copy2(pylicense, notices / "Python.txt")
        installer = metadata.distribution("pyinstaller")
        for file in installer.files or ():
            if file.name == "COPYING.txt":
                shutil.copy2(installer.locate_file(file), notices / "PyInstaller.txt")
                break
        pyinstaller(staging, "GeminiCodexMCP", "--onefile", "--console", str(ROOT / "desktop_protocol.py"))
        helper = staging / "out" / ("GeminiCodexMCP" + suffix)
        options = ["--onedir", "--icon", str(icon), "--add-binary", f"{helper}:.",
                   "--add-data", f"{notices}:licenses"]
        for filename in SOURCES:
            options.extend(("--add-data", f"{ROOT / filename}:."))
        if sys.platform == "darwin":
            options.extend(("--osx-bundle-identifier", "local.geminicodex.desktop"))
        pyinstaller(staging, NAME, "--windowed", *options, str(ROOT / "desktop.py"))
        artifact = NAME + (".app" if sys.platform == "darwin" else "")
        built = staging / "out" / artifact
        target = output / artifact
        if built.is_dir() and not any(built.rglob(platform_plugin)):
            raise SystemExit("The packaged app is missing its Qt window plugin.")
        if sys.platform == "darwin":
            info = built / "Contents" / "Info.plist"
            version = DesktopConnector.server_info["version"]
            plist = plistlib.loads(info.read_bytes())
            plist.update(CFBundleVersion=version, CFBundleShortVersionString=version)
            info.write_bytes(plistlib.dumps(plist))
            subprocess.run(["codesign", "--force", "--sign", "-", str(built)], check=True)
        with tempfile.TemporaryDirectory(prefix=".package-", dir=output) as publish:
            finished = Path(publish) / artifact
            backup = Path(publish) / "previous"
            if built.is_dir():
                shutil.copytree(built, finished, symlinks=True)
            else:
                shutil.copy2(built, finished)
            if target.exists():
                target.rename(backup)
            try:
                finished.rename(target)
            except OSError:
                if backup.exists():
                    backup.rename(target)
                raise
        print(target)


if __name__ == "__main__":
    build()
