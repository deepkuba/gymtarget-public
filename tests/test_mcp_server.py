from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd

from mcp_auth import REQUEST_PRINCIPAL
from mcp_config import McpConfig
from mcp_server import build_runtime, create_mcp_application
from mcp_tokens import TokenPrincipal
from routines import RoutineStore


async def asgi_request(app, *, path="/mcp", headers=()):
    sent = []
    delivered = False

    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": b"", "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    await app({"type": "http", "asgi": {"version": "3.0"}, "method": "POST", "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"", "headers": list(headers), "client": ("127.0.0.1", 1), "server": ("localhost", 80)}, receive, send)
    return sent


class McpServerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        root = Path(self.temporary.name)
        users = root / "users"
        (users / "alice").mkdir(parents=True)
        config = McpConfig(data_dir=root, public_host="localhost")
        self.runtime = build_runtime(config)
        self.runtime.store.set_password("alice", "", "correct horse battery")
        self.token = self.runtime.tokens.create(self.runtime.store, "alice", "correct horse battery")
        self.server, self.app = create_mcp_application(self.runtime)

    def tearDown(self):
        self.temporary.cleanup()

    async def test_mcp_transport_requires_bearer_authentication(self):
        response = await asgi_request(self.app)
        self.assertEqual(response[0]["status"], 401)
        response = await asgi_request(self.app, headers=[(b"authorization", b"Basic abc")])
        self.assertEqual(response[0]["status"], 401)

    async def test_mcp_transport_rejects_oversized_request_before_tool_dispatch(self):
        response = await asgi_request(self.app, headers=[
            (b"authorization", f"Bearer {self.token}".encode()),
            (b"content-length", str(self.runtime.config.request_body_bytes + 1).encode()),
        ])
        self.assertEqual(response[0]["status"], 413)

    def test_server_exposes_approved_tools(self):
        names = [tool.name for tool in self.server._tool_manager.list_tools()]
        self.assertEqual(names, [
            "list_workout_history", "get_workout", "get_last_workout", "get_workout_targets",
            "sync_workout_history", "list_exercise_mappings", "create_workout_draft", "upload_workout_draft",
            "list_planned_garmin_workouts", "get_planned_garmin_workout",
            "update_planned_garmin_workout", "delete_planned_garmin_workout",
            "get_garmin_weight_history", "list_other_garmin_activities", "get_muscle_group_metrics",
            "get_muscle_rest_timers",
            "list_routines", "get_routine", "create_routine", "update_routine", "assign_routine",
        ])

    def test_tool_schemas_contain_no_user_path_or_force_refresh_inputs(self):
        forbidden = {"username", "user", "path", "force_refresh", "token", "authorization"}
        for tool in self.server._tool_manager.list_tools():
            properties = set(tool.parameters.get("properties", {}))
            self.assertTrue(properties.isdisjoint(forbidden), (tool.name, properties))

    def test_tools_publish_oauth_scope_metadata(self):
        expected = {
            "list_workout_history": "workouts:read", "get_workout": "workouts:read",
            "get_last_workout": "workouts:read", "get_workout_targets": "workouts:read",
            "sync_workout_history": "workouts:sync", "list_exercise_mappings": "workouts:read",
            "create_workout_draft": "workouts:draft", "upload_workout_draft": "garmin:upload",
            "list_planned_garmin_workouts": "workouts:read", "get_planned_garmin_workout": "workouts:read",
            "update_planned_garmin_workout": "garmin:upload", "delete_planned_garmin_workout": "garmin:upload",
            "get_garmin_weight_history": "workouts:read",
            "list_other_garmin_activities": "workouts:read",
            "get_muscle_group_metrics": "workouts:read",
            "get_muscle_rest_timers": "workouts:read",
            "list_routines": "workouts:read", "get_routine": "workouts:read",
            "create_routine": "workouts:draft", "update_routine": "workouts:draft",
            "assign_routine": "workouts:draft",
        }
        for tool in self.server._tool_manager.list_tools():
            self.assertEqual(tool.meta["securitySchemes"][0]["scopes"], [expected[tool.name]])

    def test_muscle_metrics_service_reads_authenticated_users_history_and_settings(self):
        paths = self.runtime.store.user_paths("alice")
        paths.history.write_text(
            "Date,Activity_ID,Workout_Name,Exercise,Set_Index,Reps,Weight_kg\n"
            "2026-12-01,7,Push,Bench Press,1,8,100\n"
            "2026-12-01,7,Push,Bench Press,2,8,100\n",
            encoding="utf-8",
        )
        paths.progression_settings.write_text(
            '{"muscle_groups":{"Bench Press":{"primary":"Chest","secondary":["Triceps"]}}}',
            encoding="utf-8",
        )

        result = self.runtime.services.muscle_metrics(paths)

        self.assertEqual(result["workouts"][0]["activity_id"], "7")
        self.assertEqual(result["workouts"][0]["muscle_groups"][0]["primary_sets"], 2)

    def test_other_activities_tool_uses_authenticated_users_garmin_connection(self):
        paths = self.runtime.store.user_paths("alice")
        tool = next(
            tool for tool in self.server._tool_manager.list_tools()
            if tool.name == "list_other_garmin_activities"
        )
        client = object()
        expected = {
            "from_date": "2026-12-01",
            "to_date": "2026-12-06",
            "count": 0,
            "activities": [],
        }
        marker = REQUEST_PRINCIPAL.set(TokenPrincipal(
            username="alice", generation_id="other-activities", allow_garmin_upload=False,
        ))
        try:
            with (
                patch("mcp_server.connect_garmin", return_value=client) as connect,
                patch.object(self.runtime.garmin_activities, "list", return_value=expected) as listing,
            ):
                result = tool.fn("2026-12-01", "2026-12-06")
        finally:
            REQUEST_PRINCIPAL.reset(marker)

        self.assertEqual(result, expected)
        connect.assert_called_once_with(use_cached_tokens=True, token_dir=paths.garmin_tokens)
        listing.assert_called_once_with(client, "2026-12-01", "2026-12-06")

    def test_muscle_rest_timers_tool_uses_authenticated_users_history(self):
        paths = self.runtime.store.user_paths("alice")
        expected = {
            "as_of": "2026-12-06T12:00:00+01:00",
            "primary_recovery_hours": 48,
            "secondary_recovery_hours": 24,
            "items": [],
        }
        tool = next(
            tool for tool in self.server._tool_manager.list_tools()
            if tool.name == "get_muscle_rest_timers"
        )
        marker = REQUEST_PRINCIPAL.set(TokenPrincipal(
            username="alice", generation_id="muscle-rest", allow_garmin_upload=False,
        ))
        try:
            with patch.object(
                self.runtime.services, "muscle_rest_timers", return_value=expected
            ) as timers:
                result = tool.fn()
        finally:
            REQUEST_PRINCIPAL.reset(marker)

        self.assertEqual(result, expected)
        timers.assert_called_once_with(paths)

    def test_workout_write_tools_publish_concrete_round_trip_schema(self):
        tools = {tool.name: tool for tool in self.server._tool_manager.list_tools()}
        for name in ("create_workout_draft", "update_planned_garmin_workout"):
            schema = tools[name].parameters
            workout = schema["properties"]["workout"]
            reference = workout.get("$ref")
            if reference:
                workout = schema["$defs"][reference.rsplit("/", 1)[-1]]
            self.assertEqual(
                set(workout["properties"]),
                {"routine_id", "name", "description", "sport_type", "exercises"},
            )
            self.assertIn("routine_id", workout["required"])
            self.assertFalse(workout["additionalProperties"])
            self.assertEqual(workout["properties"]["sport_type"]["const"], "strength_training")

    def test_assign_routine_tool_preserves_sets_and_returns_realized_difference(self):
        paths = self.runtime.store.user_paths("alice")
        routine = RoutineStore(paths.routines).create("C", [{
            "name": "Weighted Sit Up", "app_exercise_id": "weighted_sit_up", "sets": 3,
        }])
        pd.DataFrame([
            {
                "Date": "2026-12-01", "Workout_Start_Time": "2026-12-01T10:00:00",
                "Activity_ID": 25273056584, "Workout_Name": "C", "Exercise": "Weighted Sit Up",
                "App_Exercise_ID": "weighted_sit_up", "App_Exercise_Name": "Weighted Sit Up",
                "Exercise_Order": 0, "Set_Index": index, "Reps": 10, "Weight_kg": 10,
            }
            for index in range(2)
        ]).to_csv(paths.history, index=False)
        tool = next(tool for tool in self.server._tool_manager.list_tools() if tool.name == "assign_routine")
        marker = REQUEST_PRINCIPAL.set(TokenPrincipal(
            username="alice", generation_id="test", allow_garmin_upload=False,
        ))
        try:
            result = tool.fn("25273056584", routine["routine_id"], 1)
        finally:
            REQUEST_PRINCIPAL.reset(marker)

        weighted_sit_up = next(
            row for row in result["routine_difference"]["exercises"]
            if row["app_exercise_id"] == "weighted_sit_up"
        )
        self.assertEqual(len(result["sets"]), 2)
        self.assertEqual({row["routine_id"] for row in result["sets"]}, {routine["routine_id"]})
        self.assertEqual({row["routine_revision"] for row in result["sets"]}, {1})
        self.assertEqual(weighted_sit_up["routine_required_sets"], 3)
        self.assertEqual(weighted_sit_up["realized_sets"], 2)
        self.assertFalse(result["routine_difference"]["matches_routine"])


if __name__ == "__main__":
    unittest.main()
