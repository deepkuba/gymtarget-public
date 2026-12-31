#!/usr/bin/env python3
"""Install the Gym Target Garmin Companion for the current Linux user."""

from __future__ import annotations

import shutil
import subprocess
import sys
import venv
from pathlib import Path


SOURCE_FILES = (
    "companion_handoff.py",
    "fit_workout_file.py",
    "garmin_ble_transport.py",
    "garmin_companion.py",
)


def main() -> None:
    source = Path(__file__).resolve().parent
    install_root = Path.home() / ".local" / "share" / "gym-target-companion"
    app_root = install_root / "app"
    venv_root = install_root / "venv"
    applications = Path.home() / ".local" / "share" / "applications"
    app_root.mkdir(parents=True, exist_ok=True)
    applications.mkdir(parents=True, exist_ok=True)

    for filename in SOURCE_FILES:
        shutil.copy2(source / filename, app_root / filename)

    if not (venv_root / "bin" / "python").exists():
        venv.EnvBuilder(with_pip=True).create(venv_root)
    python = venv_root / "bin" / "python"
    subprocess.run(
        [str(python), "-m", "pip", "install", "--upgrade", "garmin-fit-sdk>=21.223,<22", "bleak>=2.1,<3"],
        check=True,
    )

    desktop = applications / "gym-target-companion.desktop"
    desktop.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Gym Target Garmin Companion\n"
        f"Exec={python} {app_root / 'garmin_companion.py'} open-uri %u\n"
        f"TryExec={python}\n"
        "MimeType=x-scheme-handler/gymtarget;\n"
        "Terminal=false\n"
        "Categories=Utility;Sports;\n",
        encoding="utf-8",
    )
    desktop.chmod(0o755)
    subprocess.run(
        ["xdg-mime", "default", desktop.name, "x-scheme-handler/gymtarget"],
        check=True,
    )
    print(f"Installed Gym Target Garmin Companion in {install_root}")
    print(f"Open it with: {python} {app_root / 'garmin_companion.py'} serve")


if __name__ == "__main__":
    main()
