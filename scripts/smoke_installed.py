"""Check the installed wheel without depending on the source checkout."""
import importlib
from pathlib import Path
import sys

import app
import mcp_server
from fit_workout_file import encode_strength_workout_fit

assert Path(app.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()), "App not loaded from installed environment"
assert all(path.is_file() for path in app.PUBLIC_ASSETS.values()), "Missing packaged artwork"
assert callable(app.run_server)
assert mcp_server.app is not None
assert callable(encode_strength_workout_fit)
for name in ("garmin_companion", "garmin_ble_transport", "routines", "workout_services"):
    importlib.import_module(name)
print("Installed application modules and artwork verified.")
