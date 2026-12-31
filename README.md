# Gym Target

Gym Target analyzes strength-training history, calculates progression targets, builds editable workout plans, and compares planned and performed workouts. It includes a local web interface, Garmin integration, a Garmin FIT/USB/Bluetooth companion, and user-scoped MCP tools.

This is a source-only development project. It includes automated tests and a Python package build. It does not include production infrastructure, hosting configuration, container images, or deployment automation. Public-service hardening remains on the [roadmap](ROADMAP.md).

## Features

- Import strength history from Garmin or CSV and browse exercise progression.
- Create versioned routines and editable workouts with sets, repetitions, weights, and supersets.
- Compare planned workouts with recorded sessions and inspect muscle-group volume/recovery estimates.
- Export workout FIT files and use a local companion for supported Garmin devices.
- Expose authenticated MCP tools for workout history, plans, activity summaries, and body-composition data.

## Development

Use Python **3.10–3.12**. The current HTTP handlers use `cgi`, which is not available in Python 3.13. The companion's operating-system integration currently targets Linux; device operations require appropriate hardware and permissions.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e '.[dev]'
python -m unittest discover -s tests -v
```

Tests use temporary storage and example inputs. They do not require a Garmin account or connected watch. Keep personal activity exports, tokens, credentials, and logs outside tracked files.

## Build

```bash
python -m build
python scripts/check_distribution.py
python scripts/check_public_source.py
```

The build produces a wheel and source archive under ignored `dist/`. The wheel includes the application modules and static artwork. CI builds these packages and tests installation in a separate environment, then discards the outputs. It does not upload releases, images, packages, or build artifacts.

## Local web development

Use a new empty data directory for a fresh account. Set an access password before the first launch; this setting initializes the account and is not a password-reset mechanism for existing data.

```bash
export GYM_APP_HOST=127.0.0.1
export GYM_APP_PORT=8000
export GYM_DATA_DIR="$PWD/.local-data"
export GYM_APP_STATE_DIR="$PWD/.local-state"
export GYM_USERS_DIR="$GYM_DATA_DIR/users"
export GYM_AUTH_USERNAME=developer
read -rs -p 'Initial access password (at least 12 characters): ' GYM_AUTH_PASSWORD
echo
export GYM_AUTH_PASSWORD
python main.py
```

Open `http://127.0.0.1:8000`. Configure Garmin only if you intend to use a real account. You can also use CSV input or create routines manually. No predefined personal training plan or activity history is included.

Keep the development server on loopback. Account bootstrap, request protections, and authentication throttling still require hardening before use as a public service. The current Garmin integration uses the unofficial password/MFA connection flow; migration to official authorization is planned.

## Configuration

| Setting | Purpose |
| --- | --- |
| `GYM_APP_HOST`, `GYM_APP_PORT` | Local web bind address and port |
| `GYM_DATA_DIR`, `GYM_APP_STATE_DIR`, `GYM_USERS_DIR` | Runtime storage outside tracked source |
| `GYM_AUTH_USERNAME`, `GYM_AUTH_PASSWORD` | Initial local account configuration |
| `GYM_TIMEZONE` | IANA timezone for workout naming/recovery; defaults to UTC |
| `GYM_PUBLIC_BASE_URL` | Explicit HTTPS origin for companion handoffs outside loopback development |
| `GYM_PUBLIC_HOST`, `GYM_OAUTH_ISSUER`, `GYM_MCP_RESOURCE_URL` | Installation-specific MCP/OAuth configuration |

No non-loopback origin is built in. BLE time responses use the local computer's timezone. Runtime configuration and secrets belong to the operator and are not part of this repository.

## Architecture and roadmap

See [architecture](docs/architecture.md), the [domain vocabulary](CONTEXT.md), [privacy notes](docs/privacy.md), and the [roadmap](ROADMAP.md).

The application's source-code reuse license has not yet been selected. Third-party artwork retains its own attribution and terms: see [exercise illustration sources](assets/exercise-illustrations/SOURCE.md). The repository's visibility does not replace those terms.
