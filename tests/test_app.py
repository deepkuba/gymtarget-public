from __future__ import annotations

import unittest
from base64 import b64encode
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd

from app import (
    APP_VERSION,
    PUBLIC_ASSETS,
    AppState,
    GymRequestHandler,
    _authorized_username,
    _build_page,
    _browse_page,
    _current_week_workout_count,
    _executed_workout_text_table,
    _executed_workout_history_text,
    _is_authorized_header,
    _latest_workout_rows,
    _muscle_heat_color,
    _overview_muscle_rest_timers,
    _overview_page,
    _read_dashboard_data,
    _render_activity_tile_chart,
    _render_progress_chart,
    _render_workout_editor,
    _routine_draft_rows,
    _routine_revision_number,
    _routines_history_page,
    _barbell_plates_per_side,
    _exercise_media_visual,
    _exercise_load_visual,
    _progression_settings_from_form,
    _settings_page,
    _send_page,
    _garmin_workouts_page,
    _garmin_workout_editor_page,
    _garmin_mapping_rows_from_form,
    _workout_template_groups,
)
from user_storage import UserStore


class AppRenderingTests(unittest.TestCase):
    def test_muscle_heat_color_interpolates_from_white_to_red(self):
        self.assertEqual(_muscle_heat_color(0, 12), "#ffffff")
        self.assertEqual(_muscle_heat_color(6, 12), "#fba8a4")
        self.assertEqual(_muscle_heat_color(12, 12), "#f85149")

    def test_routine_revision_number_accepts_csv_float_strings(self):
        self.assertEqual(_routine_revision_number("1.0"), 1)
        self.assertEqual(_routine_revision_number(2.0), 2)
        self.assertIsNone(_routine_revision_number("1.5"))
        self.assertIsNone(_routine_revision_number(""))

    def test_progression_settings_form_accepts_multiple_primary_muscles(self):
        class Form:
            values = {
                "row_count": "1",
                "exercise_0": "Bench Press",
                "primary_muscles_0": "Pectoralis major, Triceps brachii, Pectoralis major",
                "secondary_muscles_0": "Anterior deltoid, Triceps brachii",
                "general_labels_0": "Chest, Arms, Chest",
            }

            def getfirst(self, name, default=""):
                return self.values.get(name, default)

        _, _, _, mappings = _progression_settings_from_form(Form())

        self.assertEqual(
            mappings,
            {
                "Bench Press": {
                    "primary": ["Pectoralis Major", "Triceps Brachii"],
                    "secondary": ["Anterior Deltoid"],
                    "labels": ["Chest", "Arms"],
                }
            },
        )

    def test_app_version_is_2_20_2(self):
        self.assertEqual(APP_VERSION, "2.20.2")

    def test_executed_workout_text_table_formats_selected_session(self):
        selected_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Performed_Sets_Log": "100.0kg x [8, 8, 7]",
                },
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Workout_Name": "Push Day",
                    "Exercise": "Dumbbell Flye",
                    "Performed_Sets_Log": "20.0kg x [10, 10, 10]",
                },
            ]
        )

        text = _executed_workout_text_table(selected_df)

        self.assertEqual(
            text,
            "Push Day — 2026-07-22\n\n"
            "| Exercise      | Executed sets         |\n"
            "|---------------|-----------------------|\n"
            "| Bench Press   | 100.0kg x [8, 8, 7]   |\n"
            "| Dumbbell Flye | 20.0kg x [10, 10, 10] |",
        )

    def test_browse_page_renders_copy_executed_workout_button(self):
        report_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push <Day>",
                    "Exercise": "Bench | Press",
                    "Performed_Sets_Log": "100kg x [8] <done>",
                    "Action_Plan": "Hold",
                    "Suggested_Target_Weight": 100,
                    "Max_Weight_Achieved": 100,
                }
            ]
        )

        html = _browse_page(report_df, "7")

        self.assertIn('data-copy-workout-table', html)
        self.assertIn("Copy workout table", html)
        self.assertIn("navigator.clipboard.writeText", html)
        self.assertIn("document.execCommand('copy')", html)
        self.assertIn("Push &lt;Day&gt;", html)
        self.assertIn("Bench \\| Press", html)
        self.assertNotIn("<done>", html)

    def test_executed_workout_history_text_formats_every_session_newest_first(self):
        report_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-07-21"),
                    "Activity_ID": 6,
                    "Workout_Name": "Pull Day",
                    "Exercise": "Rows",
                    "Performed_Sets_Log": "80kg x [10]",
                },
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Performed_Sets_Log": "100kg x [8]",
                },
            ]
        )

        text = _executed_workout_history_text(report_df)

        self.assertLess(text.index("Push Day"), text.index("Pull Day"))
        self.assertEqual(text.count("| Exercise"), 2)
        self.assertIn("\n\n\nPull Day — 2026-07-21\n\n", text)

    def test_browse_page_renders_whole_history_export_controls(self):
        report_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Performed_Sets_Log": "100kg x [8]",
                    "Action_Plan": "Hold",
                    "Suggested_Target_Weight": 100,
                    "Max_Weight_Achieved": 100,
                }
            ]
        )

        page = _browse_page(report_df, "7")

        self.assertIn('data-copy-history', page)
        self.assertIn("Copy whole history", page)
        self.assertIn('href="/export-history"', page)
        self.assertIn("Download whole history", page)
        self.assertIn('data-history-source', page)

    def test_garmin_workouts_page_lists_workouts_and_confirms_deletion(self):
        html = _garmin_workouts_page(
            pd.DataFrame(),
            [
                {
                    "workoutId": 42,
                    "workoutName": "Push <Day>",
                    "description": "Bench & press",
                    "sportType": {"sportTypeKey": "strength_training"},
                }
            ],
            delete_token="csrf-token",
        )

        self.assertIn("Garmin Workouts", html)
        self.assertIn("Push &lt;Day&gt;", html)
        self.assertIn("Bench &amp; press", html)
        self.assertIn("Strength Training", html)
        self.assertIn('action="/delete-garmin-workout"', html)
        self.assertIn('name="workout_id" value="42"', html)
        self.assertIn('name="delete_token" value="csrf-token"', html)
        self.assertIn("confirm(", html)
        self.assertNotIn("Push <Day>", html)

    def test_garmin_workouts_page_only_edits_strength_workouts(self):
        html = _garmin_workouts_page(
            pd.DataFrame(),
            [
                {"workoutId": 42, "workoutName": "Upper", "sportType": {"sportTypeKey": "strength_training"}},
                {"workoutId": 43, "workoutName": "Tempo", "sportType": {"sportTypeKey": "running"}},
            ],
            delete_token="csrf-token",
        )

        self.assertEqual(html.count('action="/edit-garmin-workout"'), 1)
        self.assertIn('name="workout_id" value="42"', html)
        self.assertNotIn('action="/edit-garmin-workout"><input type="hidden" name="workout_id" value="43"', html)

    def test_garmin_workout_editor_renders_fetched_mapping_and_update_form(self):
        html = _garmin_workout_editor_page(
            pd.DataFrame(),
            42,
            "Upper <Day>",
            [
                {
                    "exercise": "Bench Press",
                    "target_weight": 100,
                    "reps": 8,
                    "sets_count": 3,
                    "rest_seconds": 90,
                    "category": "BENCH_PRESS",
                    "exercise_name": "BARBELL_BENCH_PRESS",
                    "superset_group": None,
                }
            ],
            update_token="csrf-token",
        )

        self.assertIn('action="/update-garmin-workout"', html)
        self.assertIn('name="workout_id" value="42"', html)
        self.assertIn('name="update_token" value="csrf-token"', html)
        self.assertIn('name="category_0" value="BENCH_PRESS"', html)
        self.assertIn('name="exercise_name_0" value="BARBELL_BENCH_PRESS"', html)
        self.assertIn('name="routine_id" required', html)
        self.assertIn("Fetched Garmin mapping", html)
        self.assertIn("Upper &lt;Day&gt;", html)

    def test_garmin_workouts_page_shows_connection_error(self):
        html = _garmin_workouts_page(
            pd.DataFrame(),
            [],
            delete_token="csrf-token",
            error="Cached Garmin tokens could not be used.",
        )

        self.assertIn("Cached Garmin tokens could not be used.", html)
        self.assertIn("Connect Garmin from Settings", html)

    def test_app_auth_rejects_missing_or_malformed_credentials(self):
        with TemporaryDirectory() as tmpdir:
            users_dir = Path(tmpdir) / "users"
            (users_dir / "sample").mkdir(parents=True)
            store = UserStore(users_dir)
            with patch("app.USER_STORE", store):
                self.assertFalse(_is_authorized_header(None))
                self.assertFalse(_is_authorized_header("Bearer abc"))
                self.assertFalse(_is_authorized_header("Basic definitely-not-base64"))

    def test_app_auth_resolves_matching_user_folder(self):
        token = b64encode(b"sample:").decode("ascii")
        with TemporaryDirectory() as tmpdir:
            users_dir = Path(tmpdir) / "users"
            (users_dir / "sample").mkdir(parents=True)
            store = UserStore(users_dir)
            with patch("app.USER_STORE", store):
                self.assertTrue(_is_authorized_header(f"Basic {token}"))
                self.assertEqual(_authorized_username(f"Basic {token}"), "sample")
                self.assertFalse(
                    _is_authorized_header(
                        f"Basic {b64encode(b'sample:wrong').decode('ascii')}"
                    )
                )

    def test_dashboard_data_is_scoped_to_authenticated_user_paths(self):
        with TemporaryDirectory() as tmpdir:
            users_dir = Path(tmpdir) / "users"
            (users_dir / "alice").mkdir(parents=True)
            (users_dir / "bob").mkdir()
            store = UserStore(users_dir)
            alice = store.user_paths("alice")
            bob = store.user_paths("bob")
            base_row = {
                "Date": "2026-08-01",
                "Activity_ID": 1,
                "Workout_Name": "Day",
                "Set_Index": 0,
                "Reps": 8,
                "Weight_kg": 10,
            }
            pd.DataFrame([{**base_row, "Exercise": "Squat"}]).to_csv(alice.history, index=False)
            pd.DataFrame([{**base_row, "Exercise": "Bench Press"}]).to_csv(bob.history, index=False)

            alice_report = _read_dashboard_data(alice)
            bob_report = _read_dashboard_data(bob)

            self.assertEqual(alice_report["Exercise"].tolist(), ["Squat"])
            self.assertEqual(bob_report["Exercise"].tolist(), ["Bench Press"])

    def test_settings_page_renders_account_management_for_current_user(self):
        with TemporaryDirectory() as tmpdir:
            users_dir = Path(tmpdir) / "users"
            (users_dir / "alice").mkdir(parents=True)
            paths = UserStore(users_dir).user_paths("alice")
            state = AppState(delete_token="account-csrf")
            with patch("app._exercise_mapping_rows", return_value=([], "No data")):
                html = _settings_page(
                    pd.DataFrame(),
                    username="alice",
                    user_paths=paths,
                    app_state=state,
                )

            self.assertIn('action="/account-username"', html)
            self.assertIn('action="/account-password"', html)
            self.assertIn('action="/delete-account"', html)
            self.assertIn('name="account_token" value="account-csrf"', html)
            self.assertIn(str(paths.garmin_tokens), html)
            self.assertEqual(html.count('<form class="account-form"'), 3)
            self.assertIn("Change username", html)
            self.assertIn("Change access pass", html)
            self.assertIn("Delete account", html)
            self.assertIn(".account-form input:not([type=\"hidden\"])", html)
            self.assertIn("min-height: 44px", html)
            self.assertNotIn("Your workouts, settings, Garmin tokens, and access pass are isolated", html)
            self.assertNotIn("Accounts created as folders", html)

    def test_settings_page_offers_forced_garmin_history_refresh(self):
        with TemporaryDirectory() as tmpdir:
            users_dir = Path(tmpdir) / "users"
            (users_dir / "alice").mkdir(parents=True)
            paths = UserStore(users_dir).user_paths("alice")
            with patch("app._exercise_mapping_rows", return_value=([], "No data")):
                page = _settings_page(
                    pd.DataFrame(),
                    username="alice",
                    user_paths=paths,
                    app_state=AppState(),
                )

        self.assertIn('name="force_refresh" value="1"', page)
        self.assertIn("Force refresh all", page)
        self.assertIn("keeps cached workouts", page)

    def test_progress_chart_accepts_timestamp_selected_date(self):
        report_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Suggested_Target_Weight": 102.5,
                    "Max_Weight_Achieved": 100.0,
                }
            ]
        )

        with patch("app.go.Figure.add_vline", side_effect=AssertionError("add_vline is incompatible with Timestamp annotations")):
            chart_html = _render_progress_chart(report_df, pd.Timestamp("2026-07-22"))

        self.assertIn("2026-07-22", chart_html)
        self.assertIn("Bench Press", chart_html)
        self.assertIn("Selected workout", chart_html)
        self.assertIn("x unified", chart_html)
        self.assertIn("Peak load: %{y:.1f} kg", chart_html)
        self.assertIn("modeBarButtonsToRemove", chart_html)

    def test_workout_editor_renders_editable_form(self):
        html = _render_workout_editor(
            "Push Day",
            "Target: Push Day",
            [
                {
                    "exercise": "Bench Press",
                    "target_weight": 102.5,
                    "reps": 8,
                    "sets_count": 4,
                    "rest_seconds": 120,
                }
            ],
            routines=[{
                "routine_id": "routine_a", "name": "A", "revision": 2,
                "exercises": [{"name": "Bench Press", "app_exercise_id": "bench_press", "sets": 4, "optional": False}],
            }],
            selected_routine_id="routine_a",
        )

        self.assertIn('data-workout-editor', html)
        self.assertIn('action="/send-workout"', html)
        self.assertIn('name="exercise_0"', html)
        self.assertIn('value="Bench Press"', html)
        self.assertIn('name="routine_id" required', html)
        self.assertIn('value="routine_a" selected', html)
        self.assertIn("Routine vs planned workout", html)

    def test_routine_plan_uses_routine_sets_and_progression_weight_and_reps(self):
        routine = {
            "routine_id": "routine_a",
            "name": "A",
            "revision": 1,
            "exercises": [{
                "name": "Bench Press",
                "app_exercise_id": "bench_press",
                "sets": 4,
                "superset_group": None,
                "optional": False,
            }],
        }
        report = pd.DataFrame([{
            "Date": pd.Timestamp("2026-12-01"),
            "Activity_ID": 7,
            "Workout_Name": "Push",
            "Exercise": "Bench Press",
            "App_Exercise_ID": "bench_press",
            "App_Exercise_Name": "Bench Press",
            "Suggested_Target_Weight": 102.5,
            "Target_Reps": 8,
            "Target_Sets": 3,
        }])

        rows = _routine_draft_rows(
            routine,
            report,
            lookup={"bench press": {"category": "BENCH_PRESS", "exerciseName": "BARBELL_BENCH_PRESS"}},
        )

        self.assertEqual(rows[0]["sets_count"], 4)
        self.assertEqual(rows[0]["reps"], 8)
        self.assertEqual(rows[0]["target_weight"], 102.5)

    def test_browse_page_session_selector_submits_on_change(self):
        report_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Performed_Sets_Log": "100 kg x 8",
                    "Action_Plan": "Add 2.5 kg",
                    "Suggested_Target_Weight": 102.5,
                    "Max_Weight_Achieved": 100.0,
                },
                {
                    "Date": pd.Timestamp("2026-07-21"),
                    "Activity_ID": 6,
                    "Workout_Name": "Pull Day",
                    "Exercise": "Rows",
                    "Performed_Sets_Log": "80 kg x 10",
                    "Action_Plan": "Hold",
                    "Suggested_Target_Weight": 82.5,
                    "Max_Weight_Achieved": 80.0,
                },
            ]
        )

        html = _browse_page(report_df, "7")

        self.assertIn('method="get" action="/browse"', html)
        self.assertIn('onchange="this.form.submit()"', html)
        self.assertNotIn("View session", html)

    def test_browse_page_places_workout_session_on_new_toolbar_line(self):
        report_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Performed_Sets_Log": "100 kg x 8",
                    "Action_Plan": "Hold",
                    "Suggested_Target_Weight": 100,
                    "Max_Weight_Achieved": 100,
                }
            ]
        )

        html = _browse_page(report_df, "7")

        group_position = html.index('id="workout_group"')
        break_position = html.index('class="toolbar-line-break"')
        session_position = html.index('id="activity_id"')
        self.assertLess(group_position, break_position)
        self.assertLess(break_position, session_position)
        self.assertIn(".toolbar-line-break {", html)
        self.assertIn("flex-basis: 100%", html)

    def test_browse_page_has_mobile_friendly_controls_and_table(self):
        report_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Performed_Sets_Log": "100 kg x 8",
                    "Action_Plan": "Add 2.5 kg",
                    "Suggested_Target_Weight": 102.5,
                    "Max_Weight_Achieved": 100.0,
                }
            ]
        )

        html = _browse_page(report_df, "7")

        self.assertIn('class="toolbar browse-toolbar"', html)
        self.assertIn('class="mappings-table browse-table"', html)
        self.assertIn('data-label="Exercise"', html)
        self.assertIn('data-label="Workout view"', html)
        self.assertIn('data-label="Target plan"', html)
        self.assertIn(".browse-toolbar > div", html)
        self.assertIn(".browse-table td::before", html)

    def test_browse_page_offers_fullscreen_progress_graph_on_narrow_screens(self):
        report_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Performed_Sets_Log": "100 kg x 8",
                    "Action_Plan": "Hold",
                    "Suggested_Target_Weight": 100,
                    "Max_Weight_Achieved": 100,
                }
            ]
        )

        html = _overview_page(report_df)

        self.assertIn("data-progress-panel", html)
        self.assertIn("data-progress-expand", html)
        self.assertIn("View full screen", html)
        self.assertIn("data-progress-close", html)
        self.assertIn("Close full screen graph", html)
        self.assertIn("ResizeObserver", html)
        self.assertIn("panel.clientWidth < 720", html)
        self.assertIn("event.key === 'Escape'", html)
        self.assertIn("Plotly.relayout", html)
        self.assertIn("Plotly.Plots.resize", html)
        self.assertIn(".progress-fullscreen-shell.is-fullscreen", html)

    def test_workout_template_groups_require_similar_names_and_exercises(self):
        report_df = pd.DataFrame(
            [
                {"Date": pd.Timestamp("2026-07-20"), "Activity_ID": 1, "Workout_Name": "Push Day", "Exercise": exercise}
                for exercise in ["Bench Press", "Shoulder Press", "Dumbbell Flye"]
            ]
            + [
                {"Date": pd.Timestamp("2026-07-22"), "Activity_ID": 2, "Workout_Name": "Target: Push Day updated", "Exercise": exercise}
                for exercise in ["Bench Press", "Shoulder Press", "Dumbbell Flye", "Tricep Extension"]
            ]
            + [
                {"Date": pd.Timestamp("2026-07-21"), "Activity_ID": 3, "Workout_Name": "Pull Day", "Exercise": exercise}
                for exercise in ["Dumbbell Row", "Pulldown", "Curl"]
            ]
            + [
                {"Date": pd.Timestamp("2026-07-23"), "Activity_ID": 4, "Workout_Name": "Push Day", "Exercise": exercise}
                for exercise in ["Squat", "Deadlift", "Leg Press"]
            ]
        )

        groups = _workout_template_groups(report_df)
        grouped_activity_ids = [group["activity_ids"] for group in groups]

        self.assertIn({"1", "2"}, grouped_activity_ids)
        self.assertIn({"3"}, grouped_activity_ids)
        self.assertIn({"4"}, grouped_activity_ids)

    def test_browse_page_filters_sessions_by_workout_group(self):
        report_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Activity_ID": 2,
                    "Workout_Name": "Push Day updated",
                    "Exercise": exercise,
                    "Performed_Sets_Log": "3 sets",
                    "Action_Plan": "Hold",
                    "Suggested_Target_Weight": 10,
                    "Max_Weight_Achieved": 10,
                }
                for exercise in ["Bench Press", "Shoulder Press", "Dumbbell Flye"]
            ]
            + [
                {
                    "Date": pd.Timestamp("2026-07-20"),
                    "Activity_ID": 1,
                    "Workout_Name": "Push Day",
                    "Exercise": exercise,
                    "Performed_Sets_Log": "3 sets",
                    "Action_Plan": "Hold",
                    "Suggested_Target_Weight": 10,
                    "Max_Weight_Achieved": 10,
                }
                for exercise in ["Bench Press", "Shoulder Press", "Dumbbell Flye"]
            ]
            + [
                {
                    "Date": pd.Timestamp("2026-07-21"),
                    "Activity_ID": 3,
                    "Workout_Name": "Pull Day",
                    "Exercise": exercise,
                    "Performed_Sets_Log": "3 sets",
                    "Action_Plan": "Hold",
                    "Suggested_Target_Weight": 10,
                    "Max_Weight_Achieved": 10,
                }
                for exercise in ["Dumbbell Row", "Pulldown", "Curl"]
            ]
        )
        push_group = next(
            group for group in _workout_template_groups(report_df) if group["activity_ids"] == {"1", "2"}
        )

        html = _browse_page(report_df, "2", selected_group=push_group["value"])

        self.assertIn('name="workout_group"', html)
        self.assertIn(f'value="{push_group["value"]}" selected', html)
        self.assertIn('value="2" selected', html)
        self.assertIn('value="1"', html)
        self.assertNotIn('value="3"', html)

    def test_progress_graph_filters_by_routine_identity(self):
        report_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-12-01"), "Activity_ID": 1,
                    "Workout_Name": "Lift A", "Exercise": "Bench Press",
                    "Routine_ID": "routine_a", "Routine_Revision": 1,
                    "Performed_Sets_Log": "4 sets", "Action_Plan": "Hold",
                    "Suggested_Target_Weight": 100, "Max_Weight_Achieved": 100,
                },
                {
                    "Date": pd.Timestamp("2026-12-02"), "Activity_ID": 2,
                    "Workout_Name": "Lift B", "Exercise": "Dumbbell Row",
                    "Routine_ID": "routine_b", "Routine_Revision": 1,
                    "Performed_Sets_Log": "4 sets", "Action_Plan": "Hold",
                    "Suggested_Target_Weight": 40, "Max_Weight_Achieved": 40,
                },
            ]
        )
        routines = [
            {"routine_id": "routine_a", "name": "A", "revision": 1},
            {"routine_id": "routine_b", "name": "B", "revision": 1},
        ]

        with patch("app._render_progress_chart", return_value="<div>filtered chart</div>") as render_chart:
            html = _overview_page(
                report_df, routines=routines, selected_routine_id="routine_a"
            )

        chart_df, selected_date = render_chart.call_args.args
        self.assertEqual(set(chart_df["Activity_ID"].astype(str)), {"1"})
        self.assertIsNone(selected_date)
        self.assertIn('name="overview_routine_id"', html)
        self.assertIn('value="routine_a" selected', html)
        self.assertIn('value="routine_b"', html)

    def test_progress_graph_ignores_unknown_routine_filter(self):
        report_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-12-01"), "Activity_ID": 1,
                    "Workout_Name": "Lift A", "Exercise": "Bench Press",
                    "Routine_ID": "routine_a", "Max_Weight_Achieved": 100,
                    "Performed_Sets_Log": "4 sets", "Action_Plan": "Hold",
                },
                {
                    "Date": pd.Timestamp("2026-12-02"), "Activity_ID": 2,
                    "Workout_Name": "Lift B", "Exercise": "Dumbbell Row",
                    "Routine_ID": "routine_b", "Max_Weight_Achieved": 40,
                    "Performed_Sets_Log": "4 sets", "Action_Plan": "Hold",
                },
            ]
        )

        with patch("app._render_progress_chart", return_value="chart") as render_chart:
            html = _overview_page(
                report_df,
                routines=[{"routine_id": "routine_a", "name": "A", "revision": 1}],
                selected_routine_id="../../other-user",
            )

        self.assertEqual(set(render_chart.call_args.args[0]["Activity_ID"].astype(str)), {"1", "2"})
        self.assertNotIn("../../other-user", html)

    def test_browse_page_offers_ex_post_routine_assignment_for_selected_activity(self):
        report_df = pd.DataFrame([{
            "Date": pd.Timestamp("2026-12-01"), "Activity_ID": 25273056584,
            "Workout_Name": "C", "Exercise": "Weighted Sit Up",
            "Performed_Sets_Log": "2 sets", "Action_Plan": "Hold",
            "Max_Weight_Achieved": 10,
        }])

        html = _browse_page(
            report_df,
            "25273056584",
            routines=[{"routine_id": "routine_c", "name": "C", "revision": 1}],
        )

        self.assertIn('action="/assign-routine"', html)
        self.assertIn('name="activity_id" value="25273056584"', html)
        self.assertIn('name="routine_id"', html)
        self.assertIn('value="routine_c"', html)

    def test_workouts_page_excludes_overview_analytics(self):
        report_df = pd.DataFrame([{
            "Date": pd.Timestamp("2026-12-01"), "Activity_ID": 7,
            "Workout_Name": "C", "Exercise": "Weighted Sit Up",
            "Performed_Sets_Log": "2 sets", "Action_Plan": "Hold",
            "Max_Weight_Achieved": 10,
        }])

        html = _browse_page(report_df, "7")

        self.assertIn("Workout session", html)
        self.assertNotIn("One year activity", html)
        self.assertNotIn("Muscle-group sets", html)
        self.assertNotIn("Progress graph", html)

    def test_overview_page_contains_weekly_analytics_without_workout_actions(self):
        report_df = pd.DataFrame([{
            "Date": pd.Timestamp("2026-12-01"), "Activity_ID": 7,
            "Workout_Name": "C", "Exercise": "Weighted Sit Up",
            "Performed_Set_Count": 2, "Performed_Sets_Log": "2 sets",
            "Action_Plan": "Hold", "Max_Weight_Achieved": 10,
        }])

        html = _overview_page(report_df, routines=[])

        self.assertIn("One year activity", html)
        self.assertIn("Weekly muscle-group sets", html)
        self.assertIn("Progress graph", html)
        self.assertIn('name="week_start"', html)
        self.assertIn('id="week_start_slider"', html)
        self.assertIn('type="range"', html)
        self.assertIn('data-weekly-muscle-panel', html)
        self.assertIn('const preloadedWeeks =', html)
        self.assertNotIn('<select id="week_start"', html)
        self.assertIn("Filter charts by routine", html)
        self.assertNotIn("Create next workout", html)
        self.assertNotIn('action="/assign-routine"', html)

    def test_workouts_page_shows_assigned_routine_as_context_and_preselects_change(self):
        report_df = pd.DataFrame([{
            "Date": pd.Timestamp("2026-12-01"), "Activity_ID": 7,
            "Workout_Name": "C", "Exercise": "Weighted Sit Up",
            "Performed_Sets_Log": "2 sets", "Action_Plan": "Hold",
            "Max_Weight_Achieved": 10,
        }])
        reference = {
            "routine_id": "routine_c", "name": "C", "revision": 1, "assigned": True,
            "difference": {"matches_routine": False, "exercises": []},
        }

        html = _browse_page(
            report_df, "7", routines=[{"routine_id": "routine_c", "name": "C", "revision": 1}],
            routine_reference=reference,
        )

        self.assertIn("Routine C · revision 1", html)
        self.assertIn("<summary>Change routine</summary>", html)
        self.assertIn('value="routine_c" selected', html)
        self.assertIn("Replace the routine assigned to this workout?", html)

    def test_workout_disclosures_open_as_dismissible_overlays_without_layout_shift(self):
        report_df = pd.DataFrame([{
            "Date": pd.Timestamp("2026-12-01"), "Activity_ID": 7,
            "Workout_Name": "C", "Exercise": "Weighted Sit Up",
            "Performed_Sets_Log": "2 sets", "Action_Plan": "Hold",
            "Max_Weight_Achieved": 10,
        }])

        html = _browse_page(report_df, "7")

        self.assertIn(".workout-disclosure-panel", html)
        self.assertIn("position: absolute", html)
        self.assertIn("data-workout-disclosure", html)
        self.assertIn("details.open = false", html)
        self.assertIn("event.key === 'Escape'", html)

    def test_navigation_separates_workouts_and_overview(self):
        workouts = _browse_page(pd.DataFrame(), None)
        overview = _overview_page(pd.DataFrame(), routines=[])

        self.assertIn('href="/browse" aria-current=\'page\'>Workouts</a>', workouts)
        self.assertIn('href="/overview" aria-current=\'page\'>Overview</a>', overview)
        self.assertIn('href="/routines">Routines</a>', workouts)
        self.assertNotIn(">Browsing</a>", workouts)

    def test_routines_history_page_shows_max_reps_at_highest_historical_weight(self):
        routines = [
            {
                "routine_id": "routine_a",
                "name": "Upper A",
                "revision": 3,
                "exercises": [
                    {"app_exercise_id": "bench_press", "name": "Bench Press", "sets": 4, "optional": False},
                    {"app_exercise_id": "dumbbell_curl", "name": "Dumbbell Curl", "sets": 3, "optional": True},
                ],
            },
            {
                "routine_id": "routine_b",
                "name": "Lower B",
                "revision": 1,
                "exercises": [
                    {"app_exercise_id": "squat", "name": "Squat", "sets": 4, "optional": False},
                ],
            },
        ]
        history_df = pd.DataFrame(
            [
                {"Routine_ID": "routine_a", "App_Exercise_ID": "bench_press", "Reps": 5, "Weight_kg": 100, "Activity_ID": 1},
                {"Routine_ID": "routine_a", "App_Exercise_ID": "bench_press", "Reps": 7, "Weight_kg": 100, "Activity_ID": 2},
                {"Routine_ID": "routine_a", "App_Exercise_ID": "bench_press", "Reps": 12, "Weight_kg": 80, "Activity_ID": 2},
                {"Routine_ID": "routine_b", "App_Exercise_ID": "bench_press", "Reps": 20, "Weight_kg": 200, "Activity_ID": 3},
            ]
        )

        page = _routines_history_page(pd.DataFrame(), history_df, routines)

        self.assertIn("<title>Gym Target - Routines</title>", page)
        self.assertIn("Upper A", page)
        self.assertIn("Current revision 3", page)
        self.assertIn("Bench Press", page)
        self.assertIn(
            'href="/routines?view=exercises&amp;exercise=bench_press"',
            page,
        )
        self.assertIn("100 kg × 7 reps", page)
        self.assertNotIn("80 kg × 12 reps", page)
        self.assertIn("Historical best set", page)
        self.assertNotIn("200 kg", page)
        self.assertIn("Dumbbell Curl", page)
        self.assertIn("Optional", page)
        self.assertIn("No assigned workout history", page)

    def test_routine_history_uses_unique_garmin_type_for_legacy_generic_identity(self):
        routines = [{
            "routine_id": "routine_b",
            "name": "B",
            "revision": 1,
            "exercises": [{
                "app_exercise_id": "pectoral_machine_fly",
                "name": "Pectoral Machine Fly",
                "sets": 2,
                "optional": False,
            }],
        }]
        history = pd.DataFrame([{
            "Routine_ID": "routine_b",
            "App_Exercise_ID": "flye",
            "Identity_Source": "garmin",
            "Reps": 12,
            "Weight_kg": 47.5,
            "Activity_ID": 1,
        }])

        page = _routines_history_page(pd.DataFrame(), history, routines)

        self.assertIn("Pectoral Machine Fly", page)
        self.assertIn("47.5 kg × 12 reps", page)
        self.assertNotIn("No assigned workout history", page)

    def test_routine_history_keeps_ambiguous_generic_garmin_type_unassigned(self):
        routines = [{
            "routine_id": "routine_mixed",
            "name": "Mixed",
            "revision": 1,
            "exercises": [
                {"app_exercise_id": "pectoral_machine_fly", "name": "Pectoral Machine Fly", "sets": 2},
                {"app_exercise_id": "cable_crossover", "name": "Cable Crossover", "sets": 2},
            ],
        }]
        history = pd.DataFrame([{
            "Routine_ID": "routine_mixed",
            "App_Exercise_ID": "flye",
            "Identity_Source": "garmin",
            "Reps": 12,
            "Weight_kg": 47.5,
            "Activity_ID": 1,
        }])

        page = _routines_history_page(pd.DataFrame(), history, routines)

        self.assertNotIn("47.5 kg × 12 reps", page)
        self.assertEqual(page.count("No assigned workout history"), 2)

    def test_barbell_plate_layout_uses_iwf_colors_and_balanced_sides(self):
        self.assertEqual(_barbell_plates_per_side(90), [25, 10])
        self.assertEqual(_barbell_plates_per_side(50), [15])
        self.assertEqual(_barbell_plates_per_side(20), [])
        self.assertEqual(_barbell_plates_per_side(37.5), [5, 3.75])

    def test_routines_exercise_browser_keeps_summary_and_offers_illustration_and_video(self):
        routines = [{
            "routine_id": "routine_a",
            "name": "A",
            "revision": 1,
            "exercises": [
                {"app_exercise_id": "barbell_bench_press", "name": "Bench Press", "sets": 4, "optional": False},
                {"app_exercise_id": "dumbbell_lateral_raise", "name": "Lateral Raise", "sets": 3, "optional": True},
            ],
        }]
        history = pd.DataFrame([
            {"Routine_ID": "routine_a", "App_Exercise_ID": "barbell_bench_press", "Reps": 7, "Weight_kg": 90, "Activity_ID": 1},
        ])

        page = _routines_history_page(
            pd.DataFrame(),
            history,
            routines,
            view="exercises",
            selected_exercise_id="barbell_bench_press",
        )

        self.assertIn('href="/routines">Routine overview</a>', page)
        self.assertIn('href="/routines?view=exercises" aria-current="page">Exercise browser</a>', page)
        self.assertIn("1 of 2", page)
        self.assertIn("Bench Press", page)
        self.assertNotIn("No assigned workout history", page)
        self.assertIn("90 kg × 7 reps", page)
        self.assertIn('data-media-choice="illustration"', page)
        self.assertIn('data-media-choice="video"', page)
        self.assertIn('data-media-panel="illustration"', page)
        self.assertIn('data-media-panel="video"', page)
        self.assertIn('/assets/exercises/bench-press/start.webp', page)
        self.assertIn('/assets/exercises/bench-press/end.webp', page)
        self.assertIn('https://wger.de/media/exercise-video/73/', page)
        self.assertIn('Open Exercise Illustrations', page)
        self.assertIn('CC0 1.0', page)
        self.assertIn('Goulart', page)
        self.assertIn('CC BY-SA 4.0', page)
        self.assertIn("localStorage", page)
        self.assertNotIn('data-motion="press"', page)
        self.assertIn('data-equipment="barbell"', page)
        self.assertIn('data-plate-kg="25"', page)
        self.assertIn('data-plate-kg="10"', page)
        self.assertIn('fill="#d32f2f"', page)
        self.assertIn('fill="#388e3c"', page)
        self.assertIn("20 kg Olympic bar", page)
        self.assertIn('href="/routines?view=exercises&amp;exercise=dumbbell_lateral_raise"', page)
        self.assertIn("@media (prefers-reduced-motion: reduce)", page)

    def test_exercise_media_visual_disables_video_without_an_exact_wger_match(self):
        media = _exercise_media_visual("box_squat", "Box Squat")

        self.assertIn('/assets/exercises/box-squat/start.webp', media)
        self.assertIn('data-media-choice="video"', media)
        self.assertIn("disabled", media)
        self.assertIn("No exact wger video match is available", media)
        self.assertNotIn("<video", media)

    def test_all_exercise_illustrations_are_served_from_the_local_allowlist(self):
        exercise_assets = {
            name: path for name, path in PUBLIC_ASSETS.items()
            if name.startswith("exercises/")
        }

        self.assertGreaterEqual(len(exercise_assets), 35)
        self.assertTrue(all(path.is_file() for path in exercise_assets.values()))

    def test_exercise_load_visual_uses_dumbbell_circumference_and_generic_plate_stack(self):
        dumbbell = _exercise_load_visual("dumbbell_lateral_raise", 20)
        generic = _exercise_load_visual("machine_chest_press", 40)

        self.assertIn('data-equipment="dumbbell"', dumbbell)
        self.assertIn('r="32.4"', dumbbell)
        self.assertIn("circumference grows with weight", dumbbell)
        self.assertIn('data-equipment="plates"', generic)
        self.assertEqual(generic.count("<rect "), 4)
        self.assertIn("rectangular plate stack", generic)

    def test_box_squat_uses_olympic_barbell_load_visual(self):
        visual = _exercise_load_visual("box_squat", 70)

        self.assertIn('data-equipment="barbell"', visual)
        self.assertIn("20 kg Olympic bar", visual)
        self.assertIn('data-plate-kg="25"', visual)
        self.assertNotIn("rectangular plate stack", visual)

    def test_pages_use_gym_target_prefixed_titles_and_logo_favicon(self):
        workouts = _browse_page(pd.DataFrame(), None)
        overview = _overview_page(pd.DataFrame(), routines=[])
        legacy = _build_page(pd.DataFrame(), None)

        self.assertIn("<title>Gym Target - Workouts</title>", workouts)
        self.assertIn("<title>Gym Target - Training overview</title>", overview)
        self.assertIn("<title>Gym Target - Dashboard</title>", legacy)
        for page in (workouts, overview, legacy):
            self.assertIn(
                '<link rel="icon" type="image/png" sizes="180x180" href="/assets/gym-target-logo.png">',
                page,
            )
        self.assertTrue(PUBLIC_ASSETS["gym-target-logo.png"].is_file())

    def test_current_week_workout_count_counts_unique_sessions_in_calendar_week(self):
        report_df = pd.DataFrame(
            [
                {"Date": pd.Timestamp("2026-07-20"), "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Bench Press"},
                {"Date": pd.Timestamp("2026-07-20"), "Activity_ID": 1, "Workout_Name": "Push", "Exercise": "Rows"},
                {"Date": pd.Timestamp("2026-07-22"), "Activity_ID": 2, "Workout_Name": "Pull", "Exercise": "Pulldown"},
                {"Date": pd.Timestamp("2026-07-19"), "Activity_ID": 3, "Workout_Name": "Legs", "Exercise": "Squat"},
                {"Date": pd.Timestamp("2026-07-27"), "Activity_ID": 4, "Workout_Name": "Push", "Exercise": "Press"},
            ]
        )

        self.assertEqual(_current_week_workout_count(report_df, today="2026-07-23"), 2)

    def test_browse_page_renders_current_week_workout_counter(self):
        report_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp.today().normalize(),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Performed_Sets_Log": "100 kg x 8",
                    "Action_Plan": "Add 2.5 kg",
                    "Suggested_Target_Weight": 102.5,
                    "Max_Weight_Achieved": 100.0,
                }
            ]
        )

        html = _browse_page(report_df, "7")

        self.assertIn("<span>This week</span>", html)
        self.assertIn("<strong>1</strong><span>This week</span>", html)

    def test_activity_tile_chart_covers_rolling_year_and_marks_progress_days(self):
        report_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2025-08-12"),
                    "Activity_ID": 1,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Action_Plan": "Hold weight",
                },
                {
                    "Date": pd.Timestamp("2025-08-13"),
                    "Activity_ID": 2,
                    "Workout_Name": "Pull Day",
                    "Exercise": "Rows",
                    "Action_Plan": "Increase (+2.5kg) -> Target 82.5kg",
                },
                {
                    "Date": pd.Timestamp("2026-01-03"),
                    "Activity_ID": 3,
                    "Workout_Name": "Leg Day",
                    "Exercise": "Squat",
                    "Action_Plan": "Hold weight",
                },
            ]
        )

        html = _render_activity_tile_chart(report_df, today="2026-08-13")

        self.assertIn("One year activity", html)
        self.assertIn("2025-08-13 to 2026-08-13", html)
        self.assertNotIn('data-date="2025-08-12"', html)
        self.assertIn('data-date="2025-08-13"', html)
        self.assertIn('data-date="2026-01-03"', html)
        self.assertIn('title="2025-08-13: training with progress"', html)
        self.assertIn('title="2026-01-03: training"', html)
        self.assertIn('data-state="training"', html)
        self.assertIn('data-state="progress"', html)
        self.assertIn('data-state="empty"', html)
        self.assertIn('class="activity-months"', html)
        self.assertIn('title="August 2025"', html)
        self.assertIn('title="January 2026"', html)
        self.assertIn('title="August 2026"', html)

    def test_activity_tile_chart_labels_and_highlights_selected_iso_week(self):
        html = _render_activity_tile_chart(
            pd.DataFrame(),
            today="2026-08-13",
            selected_week_start=date(2026, 8, 10),
        )

        self.assertIn('class="activity-week-numbers"', html)
        self.assertIn(
            'class="activity-week-number is-selected" data-week-start="2026-08-10" data-week-number="33"',
            html,
        )
        self.assertIn(
            'class="activity-week is-selected" data-week-start="2026-08-10"',
            html,
        )
        self.assertIn('aria-current="true" aria-label="Selected ISO week 33', html)

    def test_activity_tile_links_to_selected_day_and_week_details(self):
        report_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-08-13"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Performed_Sets_Log": "100 kg x [8, 8, 8]",
                    "Action_Plan": "Hold weight",
                    "Suggested_Target_Weight": 100.0,
                    "Max_Weight_Achieved": 100.0,
                }
            ]
        )

        html = _render_activity_tile_chart(
            report_df,
            today="2026-08-13",
            selected_routine_id="routine_c",
        )

        self.assertIn(
            'href="/overview?week_start=2026-08-10&amp;activity_date=2026-08-13&amp;overview_routine_id=routine_c#selected-training-day"',
            html,
        )
        self.assertIn('aria-label="2026-08-13: training; view day and week details"', html)

    def test_overview_selected_calendar_day_shows_training_details_and_week(self):
        report_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-08-13"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Performed_Set_Count": 3,
                    "Performed_Sets_Log": "100 kg x [8, 8, 8]",
                    "Action_Plan": "Hold weight",
                    "Suggested_Target_Weight": 100.0,
                    "Max_Weight_Achieved": 100.0,
                }
            ]
        )

        html = _overview_page(
            report_df,
            selected_week_start="2026-08-10",
            selected_activity_date="2026-08-13",
        )

        self.assertIn("Training on 2026-08-13", html)
        self.assertIn("Push Day", html)
        self.assertIn("Bench Press", html)
        self.assertIn("100 kg x [8, 8, 8]", html)
        self.assertIn('href="/browse?activity_id=7"', html)
        self.assertIn("2026-08-10 to 2026-08-16", html)

    def test_selected_calendar_day_places_historical_recovery_after_training_details(self):
        report_df = pd.DataFrame([{
            "Date": pd.Timestamp("2026-08-13"),
            "Activity_ID": 7,
            "Workout_Name": "Push Day",
            "Exercise": "Bench Press",
            "Performed_Set_Count": 3,
            "Performed_Sets_Log": "100 kg x [8, 8, 8]",
            "Action_Plan": "Hold weight",
            "Suggested_Target_Weight": 100.0,
            "Max_Weight_Achieved": 100.0,
        }])
        timers = {
            "historical": True,
            "snapshot_label": "After final workout · 2026-08-13 18:30",
            "items": [{
                "muscle_group": "Pectoralis Major", "score": 0,
                "last_exposure_at": "2026-08-13T18:30:00+02:00",
                "ready_at": "2026-08-15T18:30:00+02:00",
                "hours_remaining": 48.0, "exposure": "primary",
                "target_hours": 48, "source_exercise": "Bench Press",
                "activity_id": "7",
            }],
        }

        page = _overview_page(
            report_df,
            selected_week_start="2026-08-10",
            selected_activity_date="2026-08-13",
            muscle_mappings={"Bench Press": {"primary": ["Pectoralis Major"], "secondary": []}},
            muscle_timers=timers,
        )

        self.assertIn('data-recovery-snapshot="historical"', page)
        self.assertIn("After final workout · 2026-08-13 18:30", page)
        self.assertLess(page.index('id="selected-training-day"'), page.index('id="muscle-rest-timers"'))
        self.assertLess(page.index('id="muscle-rest-timers"'), page.index("Weekly muscle-group sets"))

    def test_overview_recovery_snapshot_uses_selected_days_final_workout_time(self):
        history = pd.DataFrame([
            {
                "Date": "2026-08-12", "Workout_Start_Time": "2026-08-12 18:00:00",
                "Activity_ID": 6, "Exercise": "Bench Press", "Set_Role": "work",
            },
            {
                "Date": "2026-08-13", "Workout_Start_Time": "2026-08-13 17:00:00",
                "Activity_ID": 7, "Exercise": "Bench Press", "Set_Role": "work",
            },
            {
                "Date": "2026-08-13", "Workout_Start_Time": "2026-08-13 18:30:00",
                "Activity_ID": 8, "Exercise": "Bench Press", "Set_Role": "work",
            },
        ])

        result = _overview_muscle_rest_timers(
            history,
            {"Bench Press": {"primary": ["Pectoralis Major"], "secondary": []}},
            "2026-08-13",
        )

        self.assertTrue(result["historical"])
        self.assertEqual(result["snapshot_label"], "After final workout · 2026-08-13 18:30")
        self.assertEqual(result["as_of"], "2026-08-13T18:30:00+00:00")
        self.assertEqual(result["items"][0]["score"], 0)
        self.assertEqual(result["items"][0]["activity_id"], "8")

    def test_overview_page_renders_activity_tile_chart(self):
        report_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp.today().normalize(),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Performed_Sets_Log": "100 kg x 8",
                    "Action_Plan": "Increase (+2.5kg) -> Target 102.5kg",
                    "Suggested_Target_Weight": 102.5,
                    "Max_Weight_Achieved": 100.0,
                }
            ]
        )

        html = _overview_page(report_df)

        self.assertIn("One year activity", html)
        self.assertNotIn('id="activity_id"', html)

    def test_overview_week_slider_preloads_all_filtered_week_panels(self):
        report_df = pd.DataFrame([
            {
                "Date": pd.Timestamp("2026-12-01"), "Activity_ID": 7,
                "Workout_Name": "Push Day", "Exercise": "Bench Press",
                "Performed_Set_Count": 3, "Performed_Sets_Log": "100 kg x 8",
                "Action_Plan": "Hold", "Max_Weight_Achieved": 100.0,
            },
            {
                "Date": pd.Timestamp("2026-12-08"), "Activity_ID": 8,
                "Workout_Name": "Push Day", "Exercise": "Bench Press",
                "Performed_Set_Count": 4, "Performed_Sets_Log": "102.5 kg x 8",
                "Action_Plan": "Hold", "Max_Weight_Achieved": 102.5,
            },
        ])

        html = _overview_page(
            report_df,
            muscle_mappings={"Bench Press": {"primary": ["Pectoralis Major"], "secondary": []}},
        )

        self.assertIn('id="week_start_slider" type="range" min="0" max="1" step="1" value="1"', html)
        self.assertIn('name="week_start" value="2026-12-07"', html)
        self.assertIn('"start":"2026-11-30"', html)
        self.assertIn('"start":"2026-12-07"', html)
        self.assertIn('panel.innerHTML = item.panel', html)
        self.assertIn("event.key === 'ArrowLeft'", html)
        self.assertIn("event.key === 'ArrowRight'", html)
        self.assertIn("event.key === 'ArrowUp'", html)
        self.assertIn("event.key === 'ArrowDown'", html)
        self.assertIn("clearDayFocus()", html)
        self.assertIn("showCurrentRecovery()", html)
        self.assertIn("Arrow keys work anywhere", html)
        self.assertIn("if (event.altKey || event.ctrlKey || event.metaKey)", html)
        self.assertNotIn("event.target !== slider && !onDay", html)
        self.assertIn('data-day-index="', html)

    def test_overview_shows_other_garmin_activities_as_separate_context(self):
        html = _overview_page(
            pd.DataFrame(),
            other_activities=[
                {
                    "activity_id": "10",
                    "name": "Evening Run",
                    "activity_type": "running",
                    "started_at": "2026-12-05 18:30:00",
                    "duration_minutes": 45.5,
                    "distance_km": 8.12,
                    "calories": 612.0,
                    "average_heart_rate_bpm": 151.0,
                    "max_heart_rate_bpm": 174.0,
                    "aerobic_training_effect": 3.4,
                    "anaerobic_training_effect": 0.8,
                    "training_load": 121.5,
                },
                {
                    "activity_id": "11",
                    "name": "Push Day must stay in lifting history",
                    "activity_type": "strength_training",
                },
            ],
        )

        self.assertIn("Other Garmin activities", html)
        self.assertIn("Recovery and planning context only", html)
        self.assertIn("Evening Run", html)
        self.assertIn("Running", html)
        self.assertIn("45.5 min", html)
        self.assertIn("8.12 km", html)
        self.assertIn("151 avg / 174 max bpm", html)
        self.assertIn("Load 121.5", html)
        self.assertNotIn("Push Day must stay in lifting history", html)

    def test_overview_page_renders_weekly_muscle_metrics(self):
        report_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-12-01"),
                    "Workout_Start_Time": pd.Timestamp("2026-12-01T18:00:00"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Performed_Set_Count": 3,
                    "Performed_Sets_Log": "100 kg x [8, 8, 8]",
                    "Action_Plan": "Hold",
                    "Max_Weight_Achieved": 100.0,
                    "Suggested_Target_Weight": 100.0,
                }
            ]
        )

        page = _overview_page(
            report_df,
            muscle_mappings={"Bench Press": {"primary": ["Pectoralis Major", "Triceps Brachii"], "secondary": ["Anterior Deltoid"], "labels": ["Chest", "Arms"]}},
        )

        self.assertIn("Weekly muscle-group sets", page)
        self.assertNotIn("Selected workout", page)
        self.assertIn("Selected week", page)
        self.assertIn("Pectoralis Major", page)
        self.assertIn("Triceps Brachii", page)
        self.assertIn("Anterior Deltoid", page)
        self.assertIn('class="muscle-body-map"', page)
        self.assertIn('/assets/anatomy-muscles-front.png', page)
        self.assertIn('/assets/anatomy-muscles-back.png', page)
        self.assertIn('class="anatomy-base"', page)
        self.assertIn('class="muscle-zone-image"', page)
        self.assertIn('<clipPath id="weekly-region-selected-week-front-chest"', page)
        self.assertIn('<feColorMatrix type="matrix"', page)
        self.assertNotIn('class="muscle-zone-fill"', page)
        self.assertIn('data-region="chest"', page)
        self.assertIn('aria-label="Chest: 3 sets"', page)
        self.assertNotIn('<circle cx="80" cy="28"', page)
        self.assertNotIn("<th>Muscle group</th>", page)
        self.assertIn("General labels", page)
        self.assertIn("Chest", page)
        self.assertIn("2026-11-30 to 2026-12-06", page)

    def test_overview_renders_rest_timers_on_a_separate_body_map(self):
        report_df = pd.DataFrame([{
            "Date": pd.Timestamp("2026-12-06"),
            "Workout_Start_Time": pd.Timestamp("2026-12-06T08:00:00"),
            "Activity_ID": 7,
            "Workout_Name": "Push Day",
            "Exercise": "Bench Press",
            "Performed_Set_Count": 3,
            "Performed_Sets_Log": "100 kg x [8, 8, 8]",
            "Action_Plan": "Hold",
            "Max_Weight_Achieved": 100.0,
            "Suggested_Target_Weight": 100.0,
        }])
        timers = {
            "as_of": "2026-12-06T20:00:00+01:00",
            "primary_recovery_hours": 48,
            "secondary_recovery_hours": 24,
            "items": [{
                "muscle_group": "Pectoralis Major",
                "score": 25,
                "last_exposure_at": "2026-12-06T08:00:00+01:00",
                "ready_at": "2026-12-08T08:00:00+01:00",
                "hours_remaining": 36.0,
                "exposure": "primary",
                "target_hours": 48,
                "source_exercise": "Bench Press",
                "activity_id": "7",
            }],
        }

        page = _overview_page(
            report_df,
            muscle_mappings={"Bench Press": {"primary": ["Pectoralis Major"], "secondary": []}},
            muscle_timers=timers,
        )

        self.assertEqual(page.count("Weekly muscle-group sets"), 1)
        self.assertIn('id="muscle-rest-timers"', page)
        self.assertIn("Muscle rest timers", page)
        self.assertIn("Separate from weekly set volume", page)
        self.assertIn('class="muscle-rest-body-map"', page)
        self.assertIn('/assets/anatomy-muscles-front.png', page)
        self.assertIn('/assets/anatomy-muscles-back.png', page)
        recovery_map = page[page.index('id="muscle-rest-timers"'):]
        self.assertIn('class="muscle-rest-zone-image"', page)
        self.assertIn('class="anatomy-base muscle-rest-anatomy-base"', recovery_map)
        self.assertIn('<clipPath id="rest-region-muscle-rest-timers-front-chest"', page)
        self.assertIn('<feColorMatrix type="matrix"', page)
        self.assertNotIn('class="muscle-rest-zone-fill"', recovery_map)
        self.assertIn('class="muscle-rest-inspector"', page)
        self.assertIn('data-rest-preview-image', recovery_map)
        self.assertNotIn('class="muscle-rest-frame-shape"', recovery_map)
        self.assertIn("Pectoralis Major", page)
        self.assertIn("25%", page)
        self.assertIn("36 h remaining", page)
        self.assertIn("Linear · 48 hours", page)
        self.assertLess(page.index("Weekly muscle-group sets"), page.index("Muscle rest timers"))

    def test_activity_tile_chart_uses_calendar_year_for_leap_day(self):
        html = _render_activity_tile_chart(pd.DataFrame(), today="2024-02-29")

        self.assertIn("2023-02-28 to 2024-02-29", html)
        self.assertIn('data-date="2023-02-28"', html)
        self.assertNotIn('data-date="2023-02-27"', html)

    def test_settings_page_renders_progression_increment_form(self):
        report_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Suggested_Target_Weight": 102.5,
                    "Max_Weight_Achieved": 100.0,
                }
            ]
        )

        with (
            patch("app._exercise_mapping_rows", return_value=([], "Mapping unavailable")),
            patch("app.load_progression_settings", return_value={"Bench Press": 1.25}),
            patch("app.load_completion_targets", return_value={"Bench Press": {"sets": 3, "reps": 5}}),
            patch("app.load_bilateral_exercises", return_value={"Bench Press"}),
            patch("app.load_muscle_group_mappings", return_value={"Bench Press": {"primary": ["Pectoralis Major", "Triceps Brachii"], "secondary": ["Anterior Deltoid"], "labels": ["Chest", "Arms"]}}),
        ):
            html = _settings_page(report_df)

        self.assertIn('action="/progression-settings"', html)
        self.assertIn('name="exercise_0" value="Bench Press"', html)
        self.assertIn('name="increment_kg_0"', html)
        self.assertIn('step="0.01"', html)
        self.assertIn('value="1.25"', html)
        self.assertIn('name="target_sets_0"', html)
        self.assertIn('value="3"', html)
        self.assertIn('name="target_reps_0"', html)
        self.assertIn('value="5"', html)
        self.assertIn('name="bilateral_0"', html)
        self.assertIn('type="checkbox"', html)
        self.assertIn('checked', html)
        self.assertIn('name="primary_muscles_0"', html)
        self.assertIn('value="Pectoralis Major, Triceps Brachii"', html)
        self.assertIn('name="secondary_muscles_0"', html)
        self.assertIn('value="Anterior Deltoid"', html)
        self.assertIn('name="general_labels_0"', html)
        self.assertIn('value="Chest, Arms"', html)

    def test_settings_page_renders_editable_garmin_mapping_form(self):
        report_df = pd.DataFrame()
        mapping_rows = [
            {
                "exercise": "Bench Press",
                "category": "BENCH_PRESS",
                "garmin_name": "BARBELL_BENCH_PRESS",
                "status": "Custom",
            }
        ]

        with (
            patch("app._exercise_mapping_rows", return_value=(mapping_rows, None)),
            patch("app._progression_setting_rows", return_value=[]),
        ):
            html = _settings_page(report_df)

        self.assertIn('action="/garmin-mappings"', html)
        self.assertIn('name="mapping_exercise_0" value="Bench Press"', html)
        self.assertIn('name="mapping_category_0" value="BENCH_PRESS"', html)
        self.assertIn('name="mapping_exercise_name_0" value="BARBELL_BENCH_PRESS"', html)
        self.assertIn("Save Garmin mappings", html)

    def test_garmin_mapping_form_allows_reset_and_rejects_partial_mapping(self):
        class Form:
            def __init__(self, values):
                self.values = values

            def getfirst(self, name, default=""):
                return self.values.get(name, default)

        mappings = _garmin_mapping_rows_from_form(
            Form(
                {
                    "mapping_row_count": "2",
                    "mapping_exercise_0": "Bench Press",
                    "mapping_category_0": "BENCH_PRESS",
                    "mapping_exercise_name_0": "BARBELL_BENCH_PRESS",
                    "mapping_exercise_1": "Squat",
                    "mapping_category_1": "",
                    "mapping_exercise_name_1": "",
                }
            )
        )
        self.assertEqual(list(mappings), ["Bench Press"])

        with self.assertRaisesRegex(ValueError, "row 1"):
            _garmin_mapping_rows_from_form(
                Form(
                    {
                        "mapping_row_count": "1",
                        "mapping_exercise_0": "Bench Press",
                        "mapping_category_0": "bench press",
                        "mapping_exercise_name_0": "",
                    }
                )
            )

    def test_latest_workout_rows_uses_start_time_and_exercise_order(self):
        report_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Workout_Start_Time": pd.Timestamp("2026-07-22 07:30:00"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Shoulder Press",
                    "Exercise_Order": 1,
                    "Suggested_Target_Weight": 62.5,
                    "Max_Weight_Achieved": 60.0,
                },
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Workout_Start_Time": pd.Timestamp("2026-07-22 07:30:00"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Exercise_Order": 0,
                    "Suggested_Target_Weight": 102.5,
                    "Max_Weight_Achieved": 100.0,
                },
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Workout_Start_Time": pd.Timestamp("2026-07-22 06:00:00"),
                    "Activity_ID": 6,
                    "Workout_Name": "Push Day",
                    "Exercise": "Rows",
                    "Exercise_Order": 0,
                    "Suggested_Target_Weight": 82.5,
                    "Max_Weight_Achieved": 80.0,
                },
            ]
        )

        rows = _latest_workout_rows(report_df, "Push Day")

        self.assertEqual(rows["Activity_ID"].tolist(), [7, 7])
        self.assertEqual(rows["Exercise"].tolist(), ["Bench Press", "Shoulder Press"])

    def test_page_shell_renders_app_version(self):
        html = _browse_page(pd.DataFrame(), None)

        self.assertIn(f'<footer class="app-footer">Version {APP_VERSION}</footer>', html)
        self.assertEqual(f"GymProgressAnalyzer/{APP_VERSION}", GymRequestHandler.server_version)

    def test_shared_pages_use_github_dark_theme(self):
        html = _browse_page(pd.DataFrame(), None)

        for token in ("color-scheme: dark", "#0d1117", "#161b22", "#30363d", "#2f81f7"):
            self.assertIn(token, html)
        self.assertNotIn("radial-gradient", html)

    def test_legacy_dashboard_uses_github_dark_theme(self):
        html = _build_page(pd.DataFrame(), None)

        for token in ("color-scheme: dark", "#0d1117", "#161b22", "#30363d", "#2f81f7"):
            self.assertIn(token, html)
        self.assertNotIn("radial-gradient", html)

    def test_progress_chart_uses_dark_canvas(self):
        report_df = pd.DataFrame(
            [{"Date": "2026-08-01", "Exercise": "Squat", "Max_Weight_Achieved": 100.0}]
        )

        chart_html = _render_progress_chart(report_df, None)

        self.assertIn('"paper_bgcolor":"#0d1117"', chart_html)
        self.assertIn('"plot_bgcolor":"#0d1117"', chart_html)
        self.assertIn('"font":{"color":"#e6edf3"}', chart_html)

    def test_title_card_stretches_to_match_widget_rows(self):
        html = _browse_page(pd.DataFrame(), None)

        hero_css_start = html.index(".hero {")
        hero_css_end = html.index("}", hero_css_start)
        hero_css = html[hero_css_start:hero_css_end]
        self.assertIn("align-items: stretch", hero_css)
        self.assertNotIn("align-items: end", hero_css)

    def test_send_page_load_editor_result_includes_editor(self):
        report_df = pd.DataFrame(
            [
                {
                    "Date": pd.Timestamp("2026-07-22"),
                    "Activity_ID": 7,
                    "Workout_Name": "Push Day",
                    "Exercise": "Bench Press",
                    "Suggested_Target_Weight": 102.5,
                    "Max_Weight_Achieved": 100.0,
                }
            ]
        )
        draft_rows = [
            {
                "exercise": "Bench Press",
                "target_weight": 102.5,
                "reps": 8,
                "sets_count": 4,
                "rest_seconds": 120,
            }
        ]

        html = _send_page(
            report_df,
            "7",
            "Previewing 'Push Day'. Edit the fields below before sending.",
            "Push Day",
            "Target: Push Day",
            draft_rows,
        )

        self.assertIn("Load editor", html)
        self.assertIn("Edit workout before sending", html)
        self.assertIn('data-workout-editor', html)
        self.assertIn("Bench Press", html)


if __name__ == "__main__":
    unittest.main()
