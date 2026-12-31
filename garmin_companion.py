from __future__ import annotations

import argparse
import cgi
import html
import json
import os
import subprocess
import sys
import webbrowser
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import parse_qs, urlparse

from companion_handoff import safe_fit_filename
from fit_workout_file import MAX_FIT_BYTES, validate_workout_fit


@dataclass(frozen=True)
class UploadResult:
    transport: str
    destination: str
    bytes_written: int


def _validate_source_url(source: str) -> str:
    parsed = urlparse(source)
    loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    if parsed.scheme != "https" and not (parsed.scheme == "http" and loopback):
        raise ValueError("Companion source must use HTTPS (or loopback HTTP for development)")
    if not parsed.netloc or parsed.username or parsed.password or parsed.fragment:
        raise ValueError("Companion source URL is invalid")
    if not parsed.path.startswith("/companion-download/"):
        raise ValueError("Companion source is not a Gym Target handoff")
    return source


def parse_companion_uri(uri: str) -> str:
    parsed = urlparse(uri)
    if parsed.scheme != "gymtarget" or parsed.netloc != "import" or parsed.path not in {"", "/"}:
        raise ValueError("Invalid Gym Target companion URI")
    values = parse_qs(parsed.query, strict_parsing=True)
    if set(values) != {"source"} or len(values["source"]) != 1:
        raise ValueError("Companion URI must contain one source")
    return _validate_source_url(values["source"][0])


class CableTransport:
    """Place a FIT file in GARMIN/NewFiles on a mounted Garmin storage root."""

    def __init__(self, device_root: str | Path) -> None:
        self.device_root = Path(device_root).resolve()

    def _destination_dir(self) -> Path:
        candidates = (
            self.device_root / "GARMIN" / "NewFiles",
            self.device_root / "Garmin" / "NewFiles",
            self.device_root if self.device_root.name.lower() == "newfiles" else None,
        )
        for candidate in candidates:
            if candidate is not None and candidate.is_dir():
                return candidate.resolve()
        raise FileNotFoundError("GARMIN/NewFiles was not found on the selected cable device")

    def upload(self, payload: bytes, filename: str) -> UploadResult:
        if not payload:
            raise ValueError("Workout FIT is empty")
        destination_dir = self._destination_dir()
        destination = destination_dir / safe_fit_filename(filename)
        with destination.open("wb") as handle:
            handle.write(payload)
        return UploadResult("cable", str(destination), len(payload))


def discover_cable_roots() -> list[Path]:
    roots: list[Path] = []
    gvfs = Path(f"/run/user/{os.getuid()}/gvfs")
    if gvfs.is_dir():
        for path in gvfs.iterdir():
            if path.name.startswith("mtp:host="):
                for child in path.iterdir():
                    if child.is_dir():
                        roots.append(child)
    return roots


CONFIG_PATH = Path.home() / ".config" / "gym-target-companion" / "config.json"


def load_config() -> dict[str, str]:
    try:
        value = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(config: dict[str, str]) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    CONFIG_PATH.chmod(0o600)


def paired_garmin_devices() -> list[tuple[str, str]]:
    result = None
    for command in (["bluetoothctl", "paired-devices"], ["bluetoothctl", "devices", "Paired"]):
        try:
            candidate = subprocess.run(
                command,
                check=True,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if candidate.stdout.strip():
                result = candidate
                break
        except (OSError, subprocess.SubprocessError):
            continue
    if result is None:
        return []
    devices = []
    for line in result.stdout.splitlines():
        parts = line.split(maxsplit=2)
        is_garmin = len(parts) == 3 and any(
            word in parts[2].lower()
            for word in ("garmin", "descent", "fenix", "forerunner", "venu")
        )
        if is_garmin:
            devices.append((parts[1], parts[2]))
    return devices


def fetch_handoff(source: str) -> tuple[bytes, str]:
    source = _validate_source_url(source)
    request = Request(source, headers={"User-Agent": "GymTargetCompanion/1"})
    with urlopen(request, timeout=20) as response:
        final_url = _validate_source_url(response.geturl())
        if urlparse(final_url).hostname != urlparse(source).hostname:
            raise ValueError("Companion download redirected to another host")
        length = response.headers.get("Content-Length")
        if length and int(length) > MAX_FIT_BYTES:
            raise ValueError("Workout FIT is too large")
        payload = response.read(MAX_FIT_BYTES + 1)
        disposition = response.headers.get("Content-Disposition", "")
    if len(payload) > MAX_FIT_BYTES:
        raise ValueError("Workout FIT is too large")
    summary = validate_workout_fit(payload)
    filename = safe_fit_filename(summary.name)
    if "filename=" in disposition:
        filename = safe_fit_filename(disposition.split("filename=", 1)[1].strip(' \"'))
    return payload, filename


@dataclass
class CompanionState:
    payload: bytes | None = None
    filename: str = "workout.fit"
    message: str = "Choose a FIT workout or open one from Gym Target."
    error: str = ""


def _upload(state: CompanionState, transport: str, root: str, address: str) -> str:
    if state.payload is None:
        raise ValueError("No workout is ready to upload")
    validate_workout_fit(state.payload)
    if transport == "auto":
        transport = "cable" if discover_cable_roots() else "bluetooth"
    if transport == "cable":
        device_root = root or (str(discover_cable_roots()[0]) if discover_cable_roots() else "")
        if not device_root:
            raise ValueError("Connect the watch by cable and mount its storage first")
        result = CableTransport(device_root).upload(state.payload, state.filename)
        return f"Uploaded {result.bytes_written} bytes by cable to {result.destination}."
    if transport == "bluetooth":
        selected = address or load_config().get("bluetooth_address", "")
        if not selected:
            devices = paired_garmin_devices()
            selected = devices[0][0] if devices else ""
        if not selected:
            raise ValueError("Pair the Garmin watch in your operating system first")
        from garmin_ble_transport import upload_fit_sync
        result = upload_fit_sync(selected, state.payload)
        save_config({**load_config(), "bluetooth_address": selected})
        return f"Uploaded {result.bytes_written} bytes over Bluetooth to {selected}."
    raise ValueError("Unknown upload transport")


def _page(state: CompanionState) -> str:
    devices = paired_garmin_devices()
    roots = discover_cable_roots()
    config = load_config()
    selected_address = config.get("bluetooth_address", devices[0][0] if devices else "")
    device_options = "".join(
        f'<option value="{html.escape(address)}"{(" selected" if address == selected_address else "")}>{html.escape(name)} — {html.escape(address)}</option>'
        for address, name in devices
    )
    root_options = "".join(
        f'<option value="{html.escape(str(root))}">{html.escape(str(root))}</option>' for root in roots
    )
    status = f'<p style="color:#3fb950">{html.escape(state.message)}</p>'
    if state.error:
        status = f'<p style="color:#f85149">{html.escape(state.error)}</p>'
    pending = "No workout loaded"
    if state.payload is not None:
        summary = validate_workout_fit(state.payload)
        pending = f"{html.escape(summary.name)} — {summary.steps} steps, {summary.size} bytes"
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Gym Target Garmin Companion</title><style>
body{{font:16px system-ui;background:#0d1117;color:#e6edf3;margin:0}}main{{max-width:760px;margin:40px auto;padding:20px}}
section{{background:#161b22;border:1px solid #30363d;border-radius:12px;padding:20px;margin:16px 0}}label{{display:block;margin:10px 0 4px}}
input,select,button{{font:inherit;padding:10px;border-radius:7px;border:1px solid #30363d;background:#21262d;color:#e6edf3}}button{{background:#1f6feb;cursor:pointer}}
.row{{display:flex;gap:10px;flex-wrap:wrap;align-items:end}}.grow{{flex:1;min-width:220px}}code{{background:#21262d;padding:2px 5px}}</style></head>
<body><main><h1>Gym Target Garmin Companion</h1>{status}
<section><h2>Workout</h2><p>{pending}</p><form method="post" action="/file" enctype="multipart/form-data">
<label>Open a FIT workout</label><input type="file" name="fit" accept=".fit,application/vnd.ant.fit" required> <button>Load file</button></form></section>
<section><h2>Upload</h2><form method="post" action="/upload"><div class="row">
<div><label>Method</label><select name="transport"><option value="auto">Automatic</option><option value="bluetooth">Bluetooth</option><option value="cable">USB cable</option></select></div>
<div class="grow"><label>Paired Bluetooth watch</label><select name="address"><option value="">Detect automatically</option>{device_options}</select></div>
<div class="grow"><label>Cable device</label><select name="root"><option value="">Detect automatically</option>{root_options}</select></div>
<button>Upload to watch</button></div></form></section>
<section><h2>First-time setup</h2><ol><li>Install this companion with <code>python3 garmin_companion.py install</code>.</li>
<li>On the watch, open <strong>Pair Phone</strong>.</li><li>Pair it in the laptop's Bluetooth settings. It will appear above after reloading this page.</li></ol>
<p>For cable upload, connect and unlock the watch; the companion detects mounted Garmin storage.</p></section></main></body></html>"""


def _handler(state: CompanionState):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if urlparse(self.path).path != "/":
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            self._html(_page(state))

        def do_POST(self):
            try:
                form = cgi.FieldStorage(
                    fp=self.rfile,
                    headers=self.headers,
                    environ={"REQUEST_METHOD": "POST", "CONTENT_TYPE": self.headers.get("Content-Type", "")},
                )
                if self.path == "/file":
                    item = form["fit"]
                    payload = item.file.read(MAX_FIT_BYTES + 1)
                    summary = validate_workout_fit(payload)
                    state.payload = payload
                    state.filename = safe_fit_filename(item.filename or summary.name)
                    state.message, state.error = f"Loaded {summary.name}.", ""
                elif self.path == "/upload":
                    state.message = _upload(
                        state,
                        form.getfirst("transport", "auto"),
                        form.getfirst("root", ""),
                        form.getfirst("address", ""),
                    )
                    state.error = ""
                else:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
            except Exception as exc:
                state.error = str(exc)
            self.send_response(HTTPStatus.SEE_OTHER)
            self.send_header("Location", "/")
            self.end_headers()

        def _html(self, value: str):
            payload = value.encode()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, _format, *_args):
            return
    return Handler


def serve(state: CompanionState, *, port: int = 8765, open_browser: bool = True) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", port), _handler(state))
    url = f"http://127.0.0.1:{port}/"
    if open_browser:
        webbrowser.open(url)
    print(f"Gym Target Garmin Companion is running at {url}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def install_protocol_handler() -> Path:
    applications = Path.home() / ".local" / "share" / "applications"
    applications.mkdir(parents=True, exist_ok=True)
    desktop = applications / "gym-target-companion.desktop"
    script = Path(__file__).resolve()
    desktop.write_text(
        "[Desktop Entry]\nType=Application\nName=Gym Target Garmin Companion\n"
        f"Exec={sys.executable} {script} open-uri %u\n"
        "MimeType=x-scheme-handler/gymtarget;\nTerminal=false\nCategories=Utility;Sports;\n",
        encoding="utf-8",
    )
    desktop.chmod(0o755)
    subprocess.run(
        ["xdg-mime", "default", desktop.name, "x-scheme-handler/gymtarget"],
        check=True,
        timeout=10,
    )
    return desktop


def main() -> None:
    parser = argparse.ArgumentParser(description="Gym Target Garmin companion")
    sub = parser.add_subparsers(dest="command", required=True)
    cable = sub.add_parser("cable", help="Upload one FIT workout over a mounted USB/MTP cable")
    cable.add_argument("fit", type=Path)
    cable.add_argument("--root", type=Path, required=True)
    uri = sub.add_parser("check-uri", help="Validate a gymtarget:// handoff URI")
    uri.add_argument("uri")
    opened = sub.add_parser("open-uri", help="Open a workout handoff from the Gym Target website")
    opened.add_argument("uri")
    opened.add_argument("--port", type=int, default=8765)
    local = sub.add_parser("serve", help="Open the local companion")
    local.add_argument("--port", type=int, default=8765)
    sub.add_parser("install", help="Register the gymtarget:// protocol handler for this user")
    args = parser.parse_args()
    if args.command == "cable":
        payload = args.fit.read_bytes()
        result = CableTransport(args.root).upload(payload, args.fit.name)
        print(f"Uploaded {result.bytes_written} bytes to {result.destination}")
    elif args.command == "check-uri":
        print(parse_companion_uri(args.uri))
    elif args.command == "open-uri":
        payload, filename = fetch_handoff(parse_companion_uri(args.uri))
        serve(CompanionState(payload, filename, f"Loaded {filename} from Gym Target."), port=args.port)
    elif args.command == "serve":
        serve(CompanionState(), port=args.port)
    elif args.command == "install":
        print(f"Installed protocol handler: {install_protocol_handler()}")


if __name__ == "__main__":
    main()
