# Architecture

`app.py` provides the local HTTP interface. `analysis_core.py`, `muscle_metrics.py`, and `muscle_recovery.py` compute progression and training summaries. `exercise_identity.py` normalizes supported exercise labels, including multilingual aliases.

`user_storage.py` separates per-user filesystem data. `routines.py` stores immutable routine revisions and planned-workout references. `workout_repository.py` and `workout_services.py` expose activity and planning operations. Filesystem persistence remains an implementation constraint; database migration is planned.

`garmin_service.py` and `garmin_workout_export.py` adapt Garmin operations. `fit_workout_file.py`, `companion_handoff.py`, `garmin_companion.py`, and `garmin_ble_transport.py` support workout-file delivery and local device integration. Account connection, workout composition, preview, and external writes are distinct operations.

`mcp_server.py` exposes user-scoped tools. `mcp_auth.py`, `mcp_tokens.py`, `mcp_oauth.py`, and `mcp_oauth_app.py` implement MCP authentication and authorization. Application login, authorization of an MCP client, and upstream Garmin login are separate boundaries.

Tests exercise calculations, isolation, credential lifecycle, routines, HTTP behavior, provider adapters, and FIT/companion behavior using temporary storage and mocks. Build validation checks that source and wheel contents include code and artwork while excluding runtime data and deployment files.

Infrastructure and personal operational configuration are outside this source repository.
