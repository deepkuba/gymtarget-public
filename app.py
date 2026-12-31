from __future__ import annotations

import cgi
import base64
import html
import io
import json
import mimetypes
import os
import re
import secrets
import threading
from dataclasses import dataclass, field
from datetime import date, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio

from analysis_core import (
    DATA_DIR,
    DEFAULT_COMPLETION_TARGET_REPS,
    DEFAULT_COMPLETION_TARGET_SETS,
    DEFAULT_PROGRESS_INCREMENT_KG,
    PROGRESSION_SETTINGS_JSON,
    RAW_HISTORY_CSV,
    TARGET_CACHE_CSV,
    compute_progression_targets,
    load_bilateral_exercises,
    load_completion_targets,
    load_history_csv,
    load_garmin_exercise_mappings,
    load_muscle_group_mappings,
    load_progression_cache,
    load_progression_settings,
    save_progression_cache,
    save_garmin_exercise_mappings,
    save_progression_settings,
)
from garmin_workout_export import (
    GarminWorkoutExportError,
    build_strength_workout_payload_from_rows,
    build_workout_draft_rows,
    fetch_garmin_exercise_lookup,
    garmin_strength_workout_rows,
    resolve_garmin_identifiers,
    upload_strength_workout,
    upload_strength_workout_from_rows,
    workout_export_name,
)
from garmin_service import (
    APP_STATE_DIR,
    TOKEN_DIR,
    GarminLoginError,
    GarminMfaRequired,
    connect_garmin,
    delete_garmin_workout,
    get_garmin_workout,
    has_cached_tokens,
    list_garmin_workouts,
    refine_routine_exercise_identities,
    sync_strength_history_from_client,
    update_garmin_workout,
)
from user_storage import UserPaths, UserStore
from mcp_tokens import McpTokenRegistry, TokenMetadata
from mcp_oauth import OAuthRegistry, GrantMetadata
from mcp_garmin_activities import McpGarminActivitiesService
from muscle_metrics import compute_muscle_group_metrics
from muscle_recovery import compute_muscle_rest_timers
from routines import RoutineStore, compare_routine_workouts
from exercise_identity import (
    canonical_exercise_id,
    canonicalize_mapped_exercise_identity,
    routine_garmin_identity_compatible,
)
from exercise_media import (
    EXERCISE_MEDIA,
    OPEN_EXERCISE_LICENSE_URL,
    OPEN_EXERCISE_SOURCE_URL,
    WGER_LICENSE_URL,
    illustration_asset_names,
)
from workout_repository import WorkoutRepository
from companion_handoff import WorkoutHandoffStore
from fit_workout_file import encode_strength_workout_fit


APP_HOST = os.environ.get("GYM_APP_HOST", "127.0.0.1")
APP_PORT = int(os.environ.get("GYM_APP_PORT", "8000"))
AUTH_USERNAME = os.environ.get("GYM_AUTH_USERNAME", "user") or "user"
AUTH_PASSWORD = os.environ.get("GYM_AUTH_PASSWORD", "")
APP_VERSION = os.environ.get("GYM_APP_VERSION", "2.20.2")
PUBLIC_BASE_URL = os.environ.get("GYM_PUBLIC_BASE_URL", "").rstrip("/")
ASSETS_DIR = Path(__file__).with_name("assets")
PUBLIC_ASSETS = {
    "gym-target-logo.png": ASSETS_DIR / "gym-target-logo.png",
    "anatomy-muscles-front.png": ASSETS_DIR / "anatomy-muscles-front.png",
    "anatomy-muscles-back.png": ASSETS_DIR / "anatomy-muscles-back.png",
    **{
        public_name: ASSETS_DIR / relative_path
        for public_name, relative_path in illustration_asset_names().items()
    },
}
USERS_DIR = Path(os.environ.get("GYM_USERS_DIR", str(DATA_DIR / "users")))
USER_STORE = UserStore(
    USERS_DIR,
    legacy_data_dir=DATA_DIR,
    legacy_state_dir=APP_STATE_DIR,
    legacy_username=AUTH_USERNAME,
    legacy_password=AUTH_PASSWORD,
)
COMPANION_HANDOFFS = WorkoutHandoffStore()


GITHUB_DARK_THEME_CSS = """
    :root {
      color-scheme: dark;
      --bg: #0d1117;
      --panel: #161b22;
      --panel-muted: #21262d;
      --panel-border: #30363d;
      --text: #e6edf3;
      --muted: #8b949e;
      --accent: #2f81f7;
      --accent-strong: #1f6feb;
      --success: #3fb950;
      --danger: #f85149;
      --shadow: 0 1px 0 rgba(1, 4, 9, 0.4);
    }
    body { background: var(--bg); }
    ::selection { background: rgba(47, 129, 247, 0.35); }
    a { color: #58a6ff; }
    code {
      padding: 0.2em 0.4em;
      border-radius: 6px;
      background: var(--panel-muted);
      color: var(--text);
    }
    .nav-link {
      color: var(--text);
      background: var(--panel);
      border-color: var(--panel-border);
      border-radius: 6px;
    }
    .nav-link:hover { background: var(--panel-muted); border-color: #8b949e; }
    .nav-link[aria-current="page"] {
      background: var(--accent-strong);
      border-color: var(--accent);
      color: #ffffff;
    }
    .hero-card, .panel, .toolbar, .notice, .empty-state {
      background: var(--panel);
      backdrop-filter: none;
      border-color: var(--panel-border);
      border-radius: 6px;
      box-shadow: var(--shadow);
    }
    .stat {
      background: var(--panel);
      border-color: var(--panel-border);
      border-radius: 6px;
    }
    select, textarea, input:not([type]),
    input[type="file"], input[type="text"], input[type="password"],
    input[type="email"], input[type="number"], input[type="search"] {
      color: var(--text);
      background: var(--bg);
      border-color: var(--panel-border);
      border-radius: 6px;
    }
    input::placeholder, textarea::placeholder { color: #6e7681; }
    input[type="checkbox"] { accent-color: var(--accent-strong); }
    select:focus, textarea:focus, input:focus {
      border-color: var(--accent);
      outline: 2px solid rgba(47, 129, 247, 0.3);
      outline-offset: -1px;
    }
    button {
      background: var(--accent-strong);
      border: 1px solid rgba(240, 246, 252, 0.1);
      border-radius: 6px;
      color: #ffffff;
      box-shadow: 0 1px 0 rgba(1, 4, 9, 0.4);
    }
    button:hover { background: var(--accent); filter: none; }
    button:focus-visible, a:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    .ghost-button {
      background: var(--panel-muted);
      color: var(--text);
      border-color: var(--panel-border);
    }
    .ghost-button:hover { background: #30363d; }
    .ghost-button.danger { color: var(--danger); }
    .notice {
      background: rgba(56, 139, 253, 0.1);
      border-color: rgba(56, 139, 253, 0.4);
      color: #cae8ff;
    }
    .activity-cell, .activity-legend i {
      background: var(--panel-muted);
      border-color: var(--panel-border);
    }
    .activity-cell[data-state="training"], .activity-legend i[data-state="training"] {
      background: #238636;
      border-color: #2ea043;
    }
    .activity-cell[data-state="progress"], .activity-legend i[data-state="progress"] {
      background: #9e6a03;
      border-color: #bb8009;
    }
    .editor-table th, .editor-table td,
    .mappings-table th, .mappings-table td {
      border-bottom-color: var(--panel-border);
    }
"""


@dataclass
class AppState:
    connected_email: str | None = None
    last_sync_at: str | None = None
    automatic_sync_attempted: bool = False
    other_activities: list[dict[str, object]] | None = None
    other_activities_error: str | None = None
    pending_auth_id: str | None = None
    pending_email: str | None = None
    pending_password: str | None = None
    draft_workout_name: str | None = None
    draft_workout_title: str | None = None
    draft_routine_id: str | None = None
    draft_rows: list[dict[str, object]] | None = None
    notice: str | None = None
    delete_token: str = field(default_factory=lambda: secrets.token_urlsafe(32))


APP_STATE = AppState()
APP_STATES: dict[str, AppState] = {}
APP_STATES_LOCK = threading.RLock()


def _auth_enabled() -> bool:
    return True


def _credentials_from_header(header_value: str | None) -> tuple[str, str] | None:
    if not header_value or not header_value.startswith("Basic "):
        return None
    try:
        decoded = base64.b64decode(header_value.removeprefix("Basic ").strip(), validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None
    username, separator, password = decoded.partition(":")
    if not separator:
        return None
    return username, password


def _authorized_username(header_value: str | None, store: UserStore | None = None) -> str | None:
    credentials = _credentials_from_header(header_value)
    if credentials is None:
        return None
    username, password = credentials
    active_store = store or USER_STORE
    return username if active_store.authenticate(username, password) else None


def _is_authorized_header(header_value: str | None) -> bool:
    return _authorized_username(header_value) is not None


def _app_state(username: str) -> AppState:
    with APP_STATES_LOCK:
        return APP_STATES.setdefault(username, AppState())


def _mcp_token_registry() -> McpTokenRegistry:
    return McpTokenRegistry(USER_STORE.root.parent / ".mcp")


def _mcp_oauth_registry() -> OAuthRegistry:
    return OAuthRegistry(USER_STORE.root.parent / ".mcp")


def _format_date(value) -> str:
    if pd.isna(value):
        return "Unknown"
    if isinstance(value, pd.Timestamp):
        return value.date().isoformat()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _session_sort_column(report_df: pd.DataFrame) -> str:
    if "Workout_Start_Time" in report_df.columns and not report_df["Workout_Start_Time"].isna().all():
        return "Workout_Start_Time"
    return "Date"


def _sort_session_rows(session_df: pd.DataFrame) -> pd.DataFrame:
    if "Exercise_Order" in session_df.columns:
        return session_df.sort_values(["Exercise_Order", "Exercise"], kind="stable")
    return session_df.sort_values(["Exercise", "Activity_ID"], kind="stable")


def _plotly_date_value(value) -> str:
    return pd.Timestamp(value).date().isoformat()


def _read_dashboard_data(user_paths: UserPaths | None = None) -> pd.DataFrame:
    cache_path = user_paths.progression_cache if user_paths else Path(TARGET_CACHE_CSV)
    history_path = user_paths.history if user_paths else Path(RAW_HISTORY_CSV)
    settings_path = user_paths.progression_settings if user_paths else Path(PROGRESSION_SETTINGS_JSON)
    if cache_path.exists() and cache_path.stat().st_size > 0:
        report_df = load_progression_cache(cache_path)
        if not report_df.empty:
            return report_df

    if history_path.exists() and history_path.stat().st_size > 0:
        history_df = load_history_csv(history_path)
        report_df = compute_progression_targets(
            history_df,
            progression_increments_kg=load_progression_settings(settings_path),
            completion_targets=load_completion_targets(settings_path),
            bilateral_exercises=load_bilateral_exercises(settings_path),
        )
        save_progression_cache(report_df, cache_path)
        return report_df

    return pd.DataFrame()


def _rebuild_progression_cache_from_history(user_paths: UserPaths | None = None) -> pd.DataFrame:
    history_path = user_paths.history if user_paths else Path(RAW_HISTORY_CSV)
    cache_path = user_paths.progression_cache if user_paths else Path(TARGET_CACHE_CSV)
    settings_path = user_paths.progression_settings if user_paths else Path(PROGRESSION_SETTINGS_JSON)
    history_df = load_history_csv(history_path)
    report_df = compute_progression_targets(
        history_df,
        progression_increments_kg=load_progression_settings(settings_path),
        completion_targets=load_completion_targets(settings_path),
        bilateral_exercises=load_bilateral_exercises(settings_path),
    )
    save_progression_cache(report_df, cache_path)
    return report_df


def _render_progress_chart(report_df: pd.DataFrame, selected_date) -> str:
    if report_df.empty:
        return "<div class='empty-state'>No progression data matches the selected filters.</div>"

    chart_df = report_df.sort_values("Date").copy()
    chart_df["Date"] = pd.to_datetime(chart_df["Date"], errors="coerce").dt.strftime("%Y-%m-%d")
    chart_df = chart_df.dropna(subset=["Date"])
    fig = go.Figure()
    palette = ["#58a6ff", "#3fb950", "#d2a8ff", "#f0883e", "#ff7b72", "#a5d6ff", "#db61a2"]

    for idx, exercise_name in enumerate(chart_df["Exercise"].dropna().unique()):
        df_ex = chart_df[chart_df["Exercise"] == exercise_name]
        fig.add_trace(
            go.Scatter(
                x=df_ex["Date"],
                y=df_ex["Max_Weight_Achieved"],
                mode="lines+markers",
                name=exercise_name,
                line={"width": 2.5, "color": palette[idx % len(palette)]},
                marker={
                    "size": 8,
                    "color": palette[idx % len(palette)],
                    "line": {"width": 1.5, "color": "#0d1117"},
                },
                hovertemplate="<b>%{fullData.name}</b><br>%{x|%d %b %Y}<br>Peak load: %{y:.1f} kg<extra></extra>",
                connectgaps=False,
            )
        )

    if selected_date is not None:
        selected_x = _plotly_date_value(selected_date)
        fig.add_shape(
            type="line",
            x0=selected_x,
            x1=selected_x,
            y0=0,
            y1=1,
            xref="x",
            yref="paper",
            line={"width": 2, "dash": "dash", "color": "#f85149"},
        )
        fig.add_annotation(
            x=selected_x,
            y=1,
            xref="x",
            yref="paper",
            text="Selected workout",
            showarrow=False,
            xanchor="left",
            yanchor="bottom",
            font={"color": "#f85149"},
        )

    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor="#0d1117",
        plot_bgcolor="#0d1117",
        font={"color": "#e6edf3"},
        height=500,
        margin={"l": 54, "r": 18, "t": 28, "b": 105},
        hovermode="x unified",
        xaxis={
            "title": "Date",
            "showgrid": True,
            "gridcolor": "rgba(139, 148, 158, 0.16)",
            "tickformat": "%d %b\n%Y",
            "automargin": True,
        },
        yaxis={
            "title": "Peak load (kg)",
            "showgrid": True,
            "gridcolor": "rgba(139, 148, 158, 0.16)",
            "zeroline": False,
            "automargin": True,
        },
        legend={
            "title": {"text": "Click an exercise to hide/show"},
            "orientation": "h",
            "x": 0,
            "y": -0.22,
            "xanchor": "left",
            "yanchor": "top",
            "bgcolor": "rgba(0,0,0,0)",
        },
    )
    return pio.to_html(
        fig,
        full_html=False,
        include_plotlyjs="cdn",
        config={
            "responsive": True,
            "displaylogo": False,
            "scrollZoom": False,
            "modeBarButtonsToRemove": ["select2d", "lasso2d"],
        },
    )


def _session_options(report_df: pd.DataFrame) -> list[dict[str, str]]:
    if report_df.empty:
        return []

    sort_column = _session_sort_column(report_df)
    session_columns = ["Date", "Workout_Name", "Activity_ID"]
    if sort_column == "Workout_Start_Time":
        session_columns.insert(1, "Workout_Start_Time")
    sessions = (
        report_df[session_columns]
        .drop_duplicates()
        .sort_values(sort_column, ascending=False)
    )
    options = []
    for _, row in sessions.iterrows():
        label = f"{_format_date(row['Date'])} | {row['Workout_Name']}"
        options.append({"label": label, "value": str(row["Activity_ID"])})
    return options


_WORKOUT_GROUP_NOISE_WORDS = {
    "copy",
    "day",
    "modified",
    "strength",
    "target",
    "template",
    "training",
    "updated",
    "workout",
}


def _workout_name_tokens(workout_name: object) -> frozenset[str]:
    tokens = re.findall(r"[a-z0-9]+", workout_export_name(str(workout_name)).lower())
    meaningful_tokens = {
        token
        for token in tokens
        if token not in _WORKOUT_GROUP_NOISE_WORDS and not token.isdigit()
    }
    return frozenset(meaningful_tokens or tokens)


def _template_sessions_are_similar(first: dict[str, object], second: dict[str, object]) -> bool:
    first_name = first["name_tokens"]
    second_name = second["name_tokens"]
    if not isinstance(first_name, frozenset) or not isinstance(second_name, frozenset):
        return False
    shared_name_tokens = first_name & second_name
    names_are_similar = bool(shared_name_tokens) and (
        len(shared_name_tokens) / min(len(first_name), len(second_name)) >= 0.75
    )
    if not names_are_similar:
        return False

    first_exercises = first["exercises"]
    second_exercises = second["exercises"]
    if not isinstance(first_exercises, set) or not isinstance(second_exercises, set):
        return False
    combined_exercises = first_exercises | second_exercises
    if not combined_exercises:
        return False
    return len(first_exercises & second_exercises) / len(combined_exercises) >= 0.6


def _workout_template_group_label(session: dict[str, object]) -> str:
    workout_name = workout_export_name(str(session["workout_name"]))
    exercises = sorted(str(exercise).title() for exercise in session["exercises"])
    preview = ", ".join(exercises[:2])
    if len(exercises) > 2:
        preview += f" +{len(exercises) - 2}"
    return f"{workout_name} — {preview}" if preview else workout_name


def _workout_template_groups(report_df: pd.DataFrame) -> list[dict[str, object]]:
    if report_df.empty:
        return []

    sort_column = _session_sort_column(report_df)
    sessions: list[dict[str, object]] = []
    for activity_id, session_df in report_df.groupby("Activity_ID", sort=False):
        workout_name = str(session_df["Workout_Name"].iloc[0])
        exercises = {
            str(exercise).replace("_", " ").strip().lower()
            for exercise in session_df["Exercise"].dropna()
            if str(exercise).strip()
        }
        sessions.append(
            {
                "activity_id": str(activity_id),
                "workout_name": workout_name,
                "name_tokens": _workout_name_tokens(workout_name),
                "exercises": exercises,
                "sort_value": pd.to_datetime(session_df[sort_column], errors="coerce").max(),
            }
        )

    sessions.sort(
        key=lambda session: (
            pd.Timestamp(session["sort_value"]).value
            if not pd.isna(session["sort_value"])
            else pd.Timestamp.min.value
        ),
        reverse=True,
    )

    grouped_sessions: list[list[dict[str, object]]] = []
    for session in sessions:
        matching_group = next(
            (
                group
                for group in grouped_sessions
                if any(_template_sessions_are_similar(session, member) for member in group)
            ),
            None,
        )
        if matching_group is None:
            grouped_sessions.append([session])
        else:
            matching_group.append(session)

    return [
        {
            "value": f"group-{index}",
            "label": _workout_template_group_label(group[0]),
            "activity_ids": {str(session["activity_id"]) for session in group},
        }
        for index, group in enumerate(grouped_sessions, start=1)
    ]


def _text_table_cell(value: object) -> str:
    if value is None or pd.isna(value):
        return ""
    return " ".join(str(value).splitlines()).replace("\\", "\\\\").replace("|", "\\|")


def _executed_workout_text_table(selected_df: pd.DataFrame) -> str:
    if selected_df.empty:
        return ""

    workout_name = _text_table_cell(selected_df["Workout_Name"].iloc[0])
    workout_date = _format_date(selected_df["Date"].iloc[0])
    table_rows = [
        (
            _text_table_cell(row.get("Exercise")),
            _text_table_cell(row.get("Performed_Sets_Log")),
        )
        for _, row in selected_df.iterrows()
    ]
    identity_columns = {"App_Exercise_ID", "Garmin_Category", "Garmin_Exercise_Name"}
    if identity_columns.issubset(selected_df.columns):
        headers = ("Exercise", "App exercise ID", "Garmin category", "Garmin exercise", "Executed sets")
        detailed_rows = [
            (
                _text_table_cell(row.get("App_Exercise_Name") or row.get("Exercise")),
                _text_table_cell(row.get("App_Exercise_ID")),
                _text_table_cell(row.get("Garmin_Category")),
                _text_table_cell(row.get("Garmin_Exercise_Name")),
                _text_table_cell(row.get("Performed_Sets_Log")),
            )
            for _, row in selected_df.iterrows()
        ]
        widths = [max(len(headers[index]), *(len(row[index]) for row in detailed_rows)) for index in range(len(headers))]
        lines = [
            "| " + " | ".join(f"{header:<{widths[index]}}" for index, header in enumerate(headers)) + " |",
            "|" + "|".join("-" * (width + 2) for width in widths) + "|",
            *[
                "| " + " | ".join(f"{value:<{widths[index]}}" for index, value in enumerate(row)) + " |"
                for row in detailed_rows
            ],
        ]
        return f"{workout_name} — {workout_date}\n\n" + "\n".join(lines)
    headers = ("Exercise", "Executed sets")
    exercise_width = max([len(headers[0]), *(len(row[0]) for row in table_rows)])
    sets_width = max([len(headers[1]), *(len(row[1]) for row in table_rows)])
    lines = [
        f"| {headers[0]:<{exercise_width}} | {headers[1]:<{sets_width}} |",
        f"|{'-' * (exercise_width + 2)}|{'-' * (sets_width + 2)}|",
        *[
            f"| {exercise:<{exercise_width}} | {sets_log:<{sets_width}} |"
            for exercise, sets_log in table_rows
        ],
    ]
    return f"{workout_name} — {workout_date}\n\n" + "\n".join(lines)


def _executed_workout_history_text(report_df: pd.DataFrame) -> str:
    """Render every workout using the same text format as the single-session copy."""
    if report_df.empty:
        return ""

    sort_column = _session_sort_column(report_df)
    sessions: list[tuple[pd.Timestamp, str]] = []
    for _, session_df in report_df.groupby("Activity_ID", sort=False):
        sort_values = pd.to_datetime(session_df[sort_column], errors="coerce")
        sort_value = sort_values.max()
        if pd.isna(sort_value):
            sort_value = pd.Timestamp.min
        sessions.append(
            (
                sort_value,
                _executed_workout_text_table(_sort_session_rows(session_df)),
            )
        )
    sessions.sort(key=lambda session: session[0], reverse=True)
    return "\n\n\n".join(text for _, text in sessions)


def _workout_options(report_df: pd.DataFrame) -> list[dict[str, str]]:
    if report_df.empty:
        return []

    workouts = (
        report_df[["Date", "Workout_Name"]]
        .dropna(subset=["Workout_Name"])
        .drop_duplicates()
        .sort_values("Date", ascending=False)
    )

    seen: set[str] = set()
    options: list[dict[str, str]] = []
    for _, row in workouts.iterrows():
        workout_name = str(row["Workout_Name"])
        if workout_name in seen:
            continue
        seen.add(workout_name)
        options.append({"label": workout_name, "value": workout_name})
    return options


def _latest_workout_rows(report_df: pd.DataFrame, workout_name: str) -> pd.DataFrame:
    df_w = report_df[report_df["Workout_Name"] == workout_name]
    if df_w.empty:
        return df_w

    latest_date = df_w["Date"].max()
    latest_rows = df_w[df_w["Date"] == latest_date]
    if "Workout_Start_Time" in latest_rows.columns and not latest_rows["Workout_Start_Time"].isna().all():
        latest_start_time = latest_rows["Workout_Start_Time"].max()
        latest_rows = latest_rows[latest_rows["Workout_Start_Time"] == latest_start_time]
    return _sort_session_rows(latest_rows)


def _default_workout_title(workout_name: str) -> str:
    return workout_export_name(workout_name)


def _safe_int(value: str, default: int, *, minimum: int = 1, maximum: int = 9999) -> int:
    try:
        parsed = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(min(parsed, maximum), minimum)


def _routine_revision_number(value: object) -> int | None:
    try:
        numeric = float(value)
        revision = int(numeric)
    except (TypeError, ValueError, OverflowError):
        return None
    return revision if revision >= 1 and numeric == revision else None


def _safe_float(value: str, default: float, *, minimum: float = 0.0, maximum: float = 10000.0) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return max(min(parsed, maximum), minimum)


def _draft_rows_from_form(form: cgi.FieldStorage) -> list[dict[str, object]]:
    row_count = _safe_int(_field_value(form, "row_count", "0"), 0, minimum=0, maximum=100)
    rows: list[dict[str, object]] = []
    for idx in range(row_count):
        category = _field_value(form, f"category_{idx}")
        exercise_name = _field_value(form, f"exercise_name_{idx}")
        if bool(category) != bool(exercise_name):
            raise ValueError(f"Exercise row {idx + 1} has an incomplete Garmin mapping.")
        if category and (
            not _GARMIN_MAPPING_ID.fullmatch(category)
            or not _GARMIN_MAPPING_ID.fullmatch(exercise_name)
        ):
            raise ValueError(f"Exercise row {idx + 1} has an invalid Garmin mapping.")
        row = {
            "exercise": _field_value(form, f"exercise_{idx}"),
            "app_exercise_id": _field_value(form, f"app_exercise_id_{idx}"),
            "app_exercise_name": _field_value(form, f"app_exercise_name_{idx}"),
            "target_weight": _safe_float(
                _field_value(form, f"target_weight_{idx}", "0"), 0.0
            ),
            "reps": _safe_int(_field_value(form, f"reps_{idx}", "8"), 8),
            "sets_count": _safe_int(_field_value(form, f"sets_count_{idx}", "4"), 4),
            "rest_seconds": _safe_int(
                _field_value(form, f"rest_seconds_{idx}", "120"), 120
            ),
            "bilateral": _field_value(form, f"bilateral_{idx}").lower()
            in {"1", "true", "yes", "on"},
            "superset_group": _field_value(form, f"superset_group_{idx}") or None,
        }
        if category:
            row["category"] = category
            row["exercise_name"] = exercise_name
        rows.append(row)
    filtered = [row for row in rows if row["exercise"]]
    for row in filtered:
        row["app_exercise_id"], row["app_exercise_name"] = canonicalize_mapped_exercise_identity(
            row["app_exercise_id"],
            row["app_exercise_name"] or row["exercise"],
            row.get("exercise_name"),
        )
    return filtered


def _routine_difference_html(
    comparison: dict[str, object], title: str, *, differences_only: bool = False,
) -> str:
    rows = list(comparison.get("exercises", []))
    if differences_only:
        rows = [
            row for row in rows
            if (
                row["planned_sets"] is not None
                and not row["routine_required_sets"] <= row["planned_sets"] <= row["routine_sets"]
            ) or (
                row["realized_sets"] is not None
                and not row["routine_required_sets"] <= row["realized_sets"] <= row["routine_sets"]
            )
        ]
    body = "".join(
        f"<tr><td>{html.escape(str(row['name']))}</td>"
        f"<td>{row['routine_required_sets']} + {row['routine_optional_sets']} optional</td>"
        f"<td>{'—' if row['planned_sets'] is None else row['planned_sets']}</td>"
        f"<td>{'—' if row['realized_sets'] is None else row['realized_sets']}</td></tr>"
        for row in rows
    )
    if not body:
        body = '<tr><td colspan="4">No differences.</td></tr>'
    status = "Matches routine range" if comparison.get("matches_routine") else "Differences found"
    return f"""
    <div style="overflow-x:auto;margin-top:16px;">
      <h3>{html.escape(title)} — {status}</h3>
      <table class="mappings-table">
        <thead><tr><th>Exercise</th><th>Routine sets</th><th>Planned</th><th>Realized</th></tr></thead>
        <tbody>{body}</tbody>
      </table>
    </div>"""


def _routine_exercises_from_form(form: cgi.FieldStorage) -> list[dict[str, object]]:
    count = _safe_int(_field_value(form, "routine_row_count", "0"), 0, minimum=0, maximum=50)
    exercises = []
    for index in range(count):
        name = _field_value(form, f"routine_exercise_name_{index}")
        exercise_id = _field_value(form, f"routine_exercise_id_{index}")
        if not name and not exercise_id:
            continue
        exercises.append({
            "name": name,
            "app_exercise_id": exercise_id,
            "sets": _safe_int(_field_value(form, f"routine_sets_{index}", "1"), 1, minimum=1, maximum=50),
            "superset_group": _field_value(form, f"routine_superset_{index}") or None,
            "optional": _field_value(form, f"routine_optional_{index}").lower() in {"1", "true", "yes", "on"},
        })
    return exercises


def _routine_form(routine: dict[str, object] | None = None) -> str:
    routine = routine or {"routine_id": "", "name": "", "revision": 0, "exercises": []}
    exercises = list(routine["exercises"]) + [{} for _ in range(3 if routine["exercises"] else 8)]
    action = "/routine-update" if routine["routine_id"] else "/routine-create"
    rows = "".join(
        f"""
        <tr>
          <td><input type="text" name="routine_exercise_name_{index}" value="{html.escape(str(item.get('name', '')))}"></td>
          <td><input type="text" name="routine_exercise_id_{index}" value="{html.escape(str(item.get('app_exercise_id', '')))}" pattern="[a-z0-9]+(?:_[a-z0-9]+)*"></td>
          <td><input type="number" name="routine_sets_{index}" value="{item.get('sets', 1)}" min="1" max="50"></td>
          <td><input type="text" name="routine_superset_{index}" value="{html.escape(str(item.get('superset_group') or ''))}" maxlength="30"></td>
          <td><input type="checkbox" name="routine_optional_{index}" value="true"{' checked' if item.get('optional') else ''}></td>
        </tr>"""
        for index, item in enumerate(exercises)
    )
    return f"""
    <form class="stack" method="post" action="{action}">
      <input type="hidden" name="routine_id" value="{html.escape(str(routine['routine_id']))}">
      <input type="hidden" name="routine_row_count" value="{len(exercises)}">
      <div><label>Routine name</label><input type="text" name="routine_name" value="{html.escape(str(routine['name']))}" required maxlength="80"></div>
      <p class="small-note">Revision {routine['revision']} · saving creates a new immutable revision. Clear a row to remove it.</p>
      <div style="overflow-x:auto;"><table class="mappings-table">
        <thead><tr><th>Exercise</th><th>App exercise ID</th><th>Sets</th><th>Superset</th><th>Optional</th></tr></thead>
        <tbody>{rows}</tbody>
      </table></div>
      <div class="actions"><button type="submit">{'Save new revision' if routine['routine_id'] else 'Create routine'}</button></div>
    </form>"""


def _routine_draft_rows(
    routine: dict[str, object],
    report_df: pd.DataFrame,
    *,
    lookup: dict[str, dict[str, str]],
    mapping_overrides: dict[str, dict[str, str]] | None = None,
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for routine_exercise in routine["exercises"]:
        exercise_id = str(routine_exercise["app_exercise_id"])
        matches = pd.DataFrame()
        if not report_df.empty:
            if "App_Exercise_ID" in report_df.columns:
                matches = report_df[report_df["App_Exercise_ID"].astype(str) == exercise_id]
            if matches.empty:
                matches = report_df[
                    report_df["Exercise"].astype(str).str.casefold()
                    == str(routine_exercise["name"]).casefold()
                ]
        if not matches.empty:
            latest = matches.sort_values(_session_sort_column(matches), ascending=False).head(1)
            draft = build_workout_draft_rows(
                latest,
                lookup=lookup,
                mapping_overrides=mapping_overrides,
            )[0]
        else:
            exercise_name = str(routine_exercise["name"])
            mapping = (mapping_overrides or {}).get(exercise_name) or resolve_garmin_identifiers(
                exercise_name, lookup
            )
            draft = {
                "exercise": exercise_name,
                "app_exercise_id": exercise_id,
                "app_exercise_name": exercise_name,
                "target_weight": 0.0,
                "reps": DEFAULT_COMPLETION_TARGET_REPS,
                "sets_count": int(routine_exercise["sets"]),
                "rest_seconds": 120,
                "category": mapping["category"],
                "exercise_name": mapping["exerciseName"],
                "bilateral": False,
                "superset_group": routine_exercise.get("superset_group"),
            }
        draft["exercise"] = str(routine_exercise["name"])
        draft["app_exercise_id"] = exercise_id
        draft["app_exercise_name"] = str(routine_exercise["name"])
        draft["sets_count"] = int(routine_exercise["sets"])
        draft["superset_group"] = routine_exercise.get("superset_group")
        draft["optional"] = bool(routine_exercise.get("optional", False))
        rows.append(draft)
    return rows


def _render_workout_editor(
    workout_name: str,
    title: str,
    rows: list[dict[str, object]],
    *,
    routines: list[dict[str, object]] | None = None,
    selected_routine_id: str | None = None,
) -> str:
    if not rows:
        return "<div class='empty-state'>No workout draft available yet. Preview a workout to edit it.</div>"

    row_markup = []
    for idx, row in enumerate(rows):
        row_markup.append(
            f"""
            <tr class="editor-row" draggable="true" data-editor-row>
              <td class="handle-cell">
                <button type="button" class="row-handle" data-row-handle aria-label="Drag to reorder">⠿</button>
              </td>
              <td>
                <input type="text" data-field="exercise" name="exercise_{idx}" value="{html.escape(str(row.get('exercise', '')))}" required>
                <input type="hidden" data-field="app_exercise_id" name="app_exercise_id_{idx}" value="{html.escape(str(row.get('app_exercise_id', '')))}">
                <input type="hidden" data-field="app_exercise_name" name="app_exercise_name_{idx}" value="{html.escape(str(row.get('app_exercise_name', row.get('exercise', ''))))}">
              </td>
              <td>
                <input type="number" step="0.01" min="0" data-field="target_weight" name="target_weight_{idx}" value="{html.escape(str(row.get('target_weight', 0.0)))}" required>
              </td>
              <td>
                <input type="number" min="1" max="50" data-field="reps" name="reps_{idx}" value="{html.escape(str(row.get('reps', 8)))}" required>
              </td>
              <td>
                <input type="number" min="1" max="20" data-field="sets_count" name="sets_count_{idx}" value="{html.escape(str(row.get('sets_count', 4)))}" required>
              </td>
              <td>
                <input type="number" min="15" max="900" data-field="rest_seconds" name="rest_seconds_{idx}" value="{html.escape(str(row.get('rest_seconds', 120)))}" required>
                <input type="hidden" data-field="bilateral" name="bilateral_{idx}" value="{'true' if row.get('bilateral') else 'false'}">
                <input type="hidden" data-field="superset_group" name="superset_group_{idx}" value="{html.escape(str(row.get('superset_group') or ''))}">
                <input type="hidden" data-field="category" name="category_{idx}" value="{html.escape(str(row.get('category') or ''))}">
                <input type="hidden" data-field="exercise_name" name="exercise_name_{idx}" value="{html.escape(str(row.get('exercise_name') or ''))}">
              </td>
              <td class="row-actions-cell">
                <button type="button" class="ghost-button" data-row-up aria-label="Move row up">↑</button>
                <button type="button" class="ghost-button" data-row-down aria-label="Move row down">↓</button>
                <button type="button" class="ghost-button danger" data-row-remove aria-label="Remove row">✕</button>
              </td>
            </tr>
            """
        )

    row_template = """
    <template id="editor-row-template">
      <tr class="editor-row" draggable="true" data-editor-row>
        <td class="handle-cell">
          <button type="button" class="row-handle" data-row-handle aria-label="Drag to reorder">⠿</button>
        </td>
        <td>
          <input type="text" data-field="exercise" value="" required>
          <input type="hidden" data-field="app_exercise_id" value="">
          <input type="hidden" data-field="app_exercise_name" value="">
        </td>
        <td><input type="number" step="0.01" min="0" data-field="target_weight" value="0" required></td>
        <td><input type="number" min="1" max="50" data-field="reps" value="8" required></td>
        <td><input type="number" min="1" max="20" data-field="sets_count" value="4" required></td>
        <td>
          <input type="number" min="15" max="900" data-field="rest_seconds" value="120" required>
          <input type="hidden" data-field="bilateral" value="false">
          <input type="hidden" data-field="superset_group" value="">
          <input type="hidden" data-field="category" value="">
          <input type="hidden" data-field="exercise_name" value="">
        </td>
        <td class="row-actions-cell">
          <button type="button" class="ghost-button" data-row-up aria-label="Move row up">↑</button>
          <button type="button" class="ghost-button" data-row-down aria-label="Move row down">↓</button>
          <button type="button" class="ghost-button danger" data-row-remove aria-label="Remove row">✕</button>
        </td>
      </tr>
    </template>
    """

    routine_options = "".join(
        f'<option value="{html.escape(str(routine["routine_id"]))}"'
        f'{" selected" if str(routine["routine_id"]) == str(selected_routine_id or "") else ""}>'
        f'{html.escape(str(routine["name"]))} (rev {routine["revision"]})</option>'
        for routine in (routines or [])
    )
    selected_routine = next(
        (routine for routine in (routines or []) if str(routine["routine_id"]) == str(selected_routine_id)),
        None,
    )
    comparison_html = ""
    if selected_routine:
        comparison = compare_routine_workouts(selected_routine["exercises"], planned=rows)
        comparison_html = _routine_difference_html(comparison, "Routine vs planned workout")

    return f"""
    <section class="panel">
      <div class="panel-head">
        <h2>Edit workout before sending</h2>
        <span>{html.escape(workout_name)}</span>
      </div>
      <p class="hint">Edit the title and rows below, then send the updated workout template to Garmin Connect.</p>
      <form class="stack workout-editor" method="post" action="/send-workout" data-workout-editor>
        <input type="hidden" name="workout_name" value="{html.escape(workout_name)}">
        <input type="hidden" name="row_count" value="{len(rows)}" data-row-count>
        <div>
          <label for="routine_id">Routine</label>
          <select id="routine_id" name="routine_id" required>
            <option value="">Choose a routine</option>
            {routine_options}
          </select>
        </div>
        <div>
          <label for="workout_title">Workout title</label>
          <input id="workout_title" name="workout_title" type="text" value="{html.escape(title)}" required>
        </div>
        <div class="actions editor-actions">
          <button type="button" class="ghost-button" data-action="add-row">Add exercise</button>
          <span class="small-note">Drag rows by the handle, or use the arrows.</span>
        </div>
        <div style="overflow-x:auto;">
          <table class="editor-table">
            <thead>
              <tr>
                <th></th>
                <th>Exercise</th>
                <th>Target kg</th>
                <th>Reps</th>
                <th>Sets</th>
                <th>Rest sec</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody data-editor-body>
              {''.join(row_markup)}
            </tbody>
          </table>
        </div>
        <div class="actions">
          <button type="submit">Send edited workout to Garmin Connect</button>
          <button type="submit" class="ghost-button" formaction="/send-workout-companion">Open Garmin companion</button>
        </div>
      </form>
      {comparison_html}
      {row_template}
      <script>
      (() => {{
        const form = document.querySelector('[data-workout-editor]');
        if (!form) return;
        const tbody = form.querySelector('[data-editor-body]');
        const template = document.getElementById('editor-row-template');
        const rowCountInput = form.querySelector('[data-row-count]');
        const addButton = form.querySelector('[data-action="add-row"]');
        let dragSource = null;

        function currentRows() {{
          return Array.from(tbody.querySelectorAll('tr[data-editor-row]'));
        }}

        function syncRowNames() {{
          currentRows().forEach((row, index) => {{
            row.querySelectorAll('[data-field]').forEach((field) => {{
              field.name = `${{field.dataset.field}}_${{index}}`;
            }});
          }});
          rowCountInput.value = String(currentRows().length);
        }}

        function rowFromTemplate() {{
          return template.content.firstElementChild.cloneNode(true);
        }}

        function wireRow(row) {{
          const removeButton = row.querySelector('[data-row-remove]');
          const upButton = row.querySelector('[data-row-up]');
          const downButton = row.querySelector('[data-row-down]');

          row.addEventListener('dragstart', (event) => {{
            dragSource = row;
            row.classList.add('dragging');
            event.dataTransfer.effectAllowed = 'move';
            try {{
              event.dataTransfer.setData('text/plain', 'drag');
            }} catch (error) {{}}
          }});

          row.addEventListener('dragend', () => {{
            row.classList.remove('dragging');
            dragSource = null;
            syncRowNames();
          }});

          row.addEventListener('dragover', (event) => {{
            event.preventDefault();
          }});

          row.addEventListener('drop', (event) => {{
            event.preventDefault();
            if (!dragSource || dragSource === row) return;
            const rows = currentRows();
            const sourceIndex = rows.indexOf(dragSource);
            const targetIndex = rows.indexOf(row);
            if (sourceIndex < 0 || targetIndex < 0) return;
            if (sourceIndex < targetIndex) {{
              tbody.insertBefore(dragSource, row.nextSibling);
            }} else {{
              tbody.insertBefore(dragSource, row);
            }}
            syncRowNames();
          }});

          removeButton.addEventListener('click', () => {{
            row.remove();
            syncRowNames();
            if (!currentRows().length) {{
              addRow();
            }}
          }});

          upButton.addEventListener('click', () => {{
            const prev = row.previousElementSibling;
            if (prev) {{
              tbody.insertBefore(row, prev);
              syncRowNames();
            }}
          }});

          downButton.addEventListener('click', () => {{
            const next = row.nextElementSibling;
            if (next) {{
              tbody.insertBefore(next, row);
              syncRowNames();
            }}
          }});
        }}

        function addRow(values = {{}}) {{
          const row = rowFromTemplate();
          row.querySelector('[data-field="exercise"]').value = values.exercise || '';
          row.querySelector('[data-field="target_weight"]').value = values.target_weight ?? 0;
          row.querySelector('[data-field="reps"]').value = values.reps ?? 8;
          row.querySelector('[data-field="sets_count"]').value = values.sets_count ?? 4;
          row.querySelector('[data-field="rest_seconds"]').value = values.rest_seconds ?? 120;
          row.querySelector('[data-field="bilateral"]').value = values.bilateral ? 'true' : 'false';
          row.querySelector('[data-field="superset_group"]').value = values.superset_group || '';
          wireRow(row);
          tbody.appendChild(row);
          syncRowNames();
          row.querySelector('[data-field="exercise"]').focus();
        }}

        currentRows().forEach(wireRow);
        addButton.addEventListener('click', () => addRow());
        form.addEventListener('submit', () => syncRowNames());
        syncRowNames();
      }})();
      </script>
    </section>
    """


def _current_metrics(report_df: pd.DataFrame) -> dict[str, str | int]:
    metrics: dict[str, str | int] = {
        "sessions": int(report_df["Activity_ID"].nunique()) if not report_df.empty else 0,
        "current_week_workouts": _current_week_workout_count(report_df),
        "exercises": int(report_df["Exercise"].nunique()) if not report_df.empty else 0,
        "first_entry": _format_date(report_df["Date"].min()) if not report_df.empty else "No data",
        "latest": _format_date(report_df["Date"].max()) if not report_df.empty else "No data",
        "weekly_frequency": "0.0 / week",
    }

    if not report_df.empty:
        session_dates = report_df[["Activity_ID", "Date"]].drop_duplicates(subset=["Activity_ID"])
        if not session_dates.empty:
            first_date = pd.to_datetime(session_dates["Date"].min())
            last_date = pd.to_datetime(session_dates["Date"].max())
            span_days = max((last_date - first_date).days + 1, 1)
            weeks = max(span_days / 7.0, 1 / 7.0)
            metrics["weekly_frequency"] = f"{session_dates['Activity_ID'].nunique() / weeks:.1f} / week"

    return metrics


def _current_week_workout_count(report_df: pd.DataFrame, today: object | None = None) -> int:
    if report_df.empty or "Date" not in report_df.columns or "Activity_ID" not in report_df.columns:
        return 0

    current_day = pd.Timestamp(today).normalize() if today is not None else pd.Timestamp.today().normalize()
    week_start = current_day - pd.Timedelta(days=current_day.weekday())
    week_end = week_start + pd.Timedelta(days=7)
    session_dates = report_df[["Activity_ID", "Date"]].drop_duplicates(subset=["Activity_ID"]).copy()
    session_dates["Date"] = pd.to_datetime(session_dates["Date"], errors="coerce")
    session_dates = session_dates.dropna(subset=["Date"])
    in_current_week = (session_dates["Date"] >= week_start) & (session_dates["Date"] < week_end)
    return int(session_dates.loc[in_current_week, "Activity_ID"].nunique())


def _render_stat_cards(metrics: dict[str, str | int]) -> str:
    return f"""
    <div class="stats">
      <div class="stat"><strong>{metrics["sessions"]}</strong><span>Workout sessions</span></div>
      <div class="stat"><strong>{metrics["current_week_workouts"]}</strong><span>This week</span></div>
      <div class="stat"><strong>{metrics["exercises"]}</strong><span>Exercises tracked</span></div>
      <div class="stat"><strong>{html.escape(str(metrics["first_entry"]))}</strong><span>First entry</span></div>
      <div class="stat"><strong>{html.escape(str(metrics["weekly_frequency"]))}</strong><span>Weekly frequency</span></div>
      <div class="stat"><strong>{html.escape(str(metrics["latest"]))}</strong><span>Latest entry</span></div>
    </div>
    """


def _render_activity_tile_chart(
    report_df: pd.DataFrame,
    today: object | None = None,
    *,
    selected_date: date | None = None,
    selected_routine_id: str | None = None,
    selected_week_start: date | None = None,
) -> str:
    current_day = pd.Timestamp(today).normalize() if today is not None else pd.Timestamp.today().normalize()
    rolling_start = current_day - pd.DateOffset(years=1)
    grid_start = rolling_start - pd.Timedelta(days=rolling_start.weekday())
    grid_end = current_day + pd.Timedelta(days=6 - current_day.weekday())

    status_by_day: dict[pd.Timestamp, str] = {}
    if not report_df.empty and {"Date", "Activity_ID"}.issubset(report_df.columns):
        activity_df = report_df.copy()
        activity_df["Date"] = pd.to_datetime(activity_df["Date"], errors="coerce").dt.normalize()
        activity_df = activity_df.dropna(subset=["Date"])
        rolling_df = activity_df[
            (activity_df["Date"] >= rolling_start) & (activity_df["Date"] <= current_day)
        ]
        if not rolling_df.empty:
            has_progress = (
                rolling_df.get("Action_Plan", pd.Series("", index=rolling_df.index))
                .fillna("")
                .astype(str)
                .str.startswith("Increase")
            )
            progress_days = set(rolling_df.loc[has_progress, "Date"])
            training_days = set(rolling_df["Date"])
            for day in training_days:
                status_by_day[pd.Timestamp(day)] = "progress" if day in progress_days else "training"

    weeks: list[str] = []
    week_numbers: list[str] = []
    week_starts = list(pd.date_range(grid_start, grid_end, freq="W-MON"))
    for week_start in week_starts:
        week_date = week_start.date()
        week_number = week_date.isocalendar().week
        is_selected_week = selected_week_start == week_date
        selected_class = " is-selected" if is_selected_week else ""
        selected_attributes = (
            f' aria-current="true" aria-label="Selected ISO week {week_number}, starting {week_date.isoformat()}"'
            if is_selected_week else
            f' aria-label="ISO week {week_number}, starting {week_date.isoformat()}"'
        )
        week_numbers.append(
            f'<span class="activity-week-number{selected_class}" data-week-start="{week_date.isoformat()}" '
            f'data-week-number="{week_number}"{selected_attributes}>{week_number}</span>'
        )
        cells: list[str] = []
        for offset in range(7):
            day = week_start + pd.Timedelta(days=offset)
            if day < rolling_start or day > current_day:
                cells.append('<span class="activity-cell activity-cell-spacer" aria-hidden="true"></span>')
                continue

            day_key = pd.Timestamp(day).normalize()
            state = status_by_day.get(day_key, "empty")
            label = {
                "empty": "no training",
                "training": "training",
                "progress": "training with progress",
            }[state]
            iso_day = day_key.date().isoformat()
            is_selected_day = selected_date == day_key.date()
            cell_attributes = (
                f'class="activity-cell" data-date="{iso_day}" data-state="{state}" '
                f'data-day-index="{offset}" tabindex="{0 if is_selected_day else -1}" '
                f'title="{iso_day}: {label}"'
            )
            if state == "empty":
                cells.append(f'<span {cell_attributes} aria-label="{iso_day}: {label}"></span>')
                continue

            query = (
                f"week_start={_week_start(day_key).isoformat()}"
                f"&amp;activity_date={iso_day}"
            )
            if selected_routine_id:
                query += f"&amp;overview_routine_id={quote(str(selected_routine_id), safe='')}"
            selected_attribute = ' aria-current="date"' if is_selected_day else ""
            cells.append(
                f'<a {cell_attributes} href="/overview?{query}#selected-training-day"{selected_attribute} '
                f'aria-label="{iso_day}: {label}; view day and week details"></a>'
            )
        weeks.append(
            f'<div class="activity-week{selected_class}" data-week-start="{week_date.isoformat()}">'
            f'{"".join(cells)}</div>'
        )

    month_markers = [rolling_start]
    next_month = rolling_start + pd.offsets.MonthBegin(1)
    while next_month <= current_day:
        month_markers.append(next_month)
        next_month += pd.offsets.MonthBegin(1)

    month_positions: list[int] = []
    for marker in month_markers:
        actual_position = ((marker - grid_start).days // 7) + 1
        month_positions.append(max(actual_position, month_positions[-1] + 1 if month_positions else 1))

    month_labels: list[str] = []
    for index, marker in enumerate(month_markers):
        start_column = month_positions[index]
        end_column = month_positions[index + 1] if index + 1 < len(month_positions) else len(week_starts) + 1
        span = max(end_column - start_column, 1)
        month_labels.append(
            f'<span class="activity-month" style="grid-column:{start_column} / span {span}" '
            f'title="{marker.strftime("%B %Y")}">{marker.strftime("%b")}</span>'
        )

    return f"""
    <section class="panel activity-panel">
      <div class="panel-head">
        <h2>One year activity</h2>
        <span>{rolling_start.date().isoformat()} to {current_day.date().isoformat()}</span>
      </div>
      <div class="activity-scroll">
        <div class="activity-scroll-inner">
          <div class="activity-week-numbers" aria-label="ISO week numbers">
            {"".join(week_numbers)}
          </div>
          <div class="activity-chart" aria-label="One year training activity by day">
            {"".join(weeks)}
          </div>
          <div class="activity-months" style="grid-template-columns:repeat({len(week_starts)}, 13px)" aria-label="Activity months">
            {"".join(month_labels)}
          </div>
        </div>
      </div>
      <div class="activity-legend" aria-label="Activity tile legend">
        <span><i data-state="empty"></i>No training</span>
        <span><i data-state="training"></i>Training</span>
        <span><i data-state="progress"></i>Progress reached</span>
      </div>
    </section>
    """


def _render_nav(active_page: str) -> str:
    pages = [
        ("settings", "Settings"),
        ("browse", "Workouts"),
        ("routines", "Routines"),
        ("overview", "Overview"),
        ("send", "Sending"),
        ("garmin-workouts", "Garmin Workouts"),
    ]
    items = []
    for page_key, label in pages:
        active = " aria-current='page'" if page_key == active_page else ""
        items.append(f'<a class="nav-link" href="/{page_key}"{active}>{label}</a>')
    return f"<nav class='top-nav'>{''.join(items)}</nav>"


def _exercise_mapping_rows(
    report_df: pd.DataFrame,
    mapping_overrides: dict[str, dict[str, str]] | None = None,
) -> tuple[list[dict[str, str]], str | None]:
    if report_df.empty:
        return [], "No workout data loaded yet."

    catalog_error: str | None = None
    try:
        lookup = fetch_garmin_exercise_lookup()
    except GarminWorkoutExportError as exc:
        lookup = {}
        catalog_error = str(exc)

    normalized_overrides = {
        exercise_name.replace("_", " ").strip().casefold(): mapping
        for exercise_name, mapping in (mapping_overrides or {}).items()
    }

    rows: list[dict[str, str]] = []
    for exercise_name in sorted(report_df["Exercise"].dropna().astype(str).unique()):
        override = normalized_overrides.get(exercise_name.replace("_", " ").strip().casefold())
        resolved = override or resolve_garmin_identifiers(exercise_name, lookup)
        rows.append(
            {
                "exercise": exercise_name,
                "category": resolved.get("category", "UNKNOWN"),
                "garmin_name": resolved.get("exerciseName", "UNKNOWN"),
                "status": (
                    "Custom"
                    if override
                    else "Mapped"
                    if resolved.get("category") != "UNKNOWN"
                    else "Unavailable"
                    if catalog_error
                    else "Fallback"
                ),
            }
        )
    return rows, None


def _progression_setting_rows(
    report_df: pd.DataFrame,
    settings_path: str | Path = PROGRESSION_SETTINGS_JSON,
) -> list[dict[str, object]]:
    increments = load_progression_settings(settings_path)
    targets = load_completion_targets(settings_path)
    bilateral_exercises = load_bilateral_exercises(settings_path)
    muscle_mappings = load_muscle_group_mappings(settings_path)
    exercise_names = set(increments)
    exercise_names.update(targets)
    exercise_names.update(bilateral_exercises)
    exercise_names.update(muscle_mappings)
    if not report_df.empty and "Exercise" in report_df.columns:
        exercise_names.update(report_df["Exercise"].dropna().astype(str).unique())

    return [
        {
            "exercise": exercise_name,
            "increment_kg": increments.get(exercise_name, DEFAULT_PROGRESS_INCREMENT_KG),
            "target_sets": targets.get(exercise_name, {}).get("sets", DEFAULT_COMPLETION_TARGET_SETS),
            "target_reps": targets.get(exercise_name, {}).get("reps", DEFAULT_COMPLETION_TARGET_REPS),
            "bilateral": exercise_name in bilateral_exercises,
            "primary_muscles": ", ".join(muscle_mappings.get(exercise_name, {}).get("primary", [])),
            "secondary_muscles": ", ".join(muscle_mappings.get(exercise_name, {}).get("secondary", [])),
            "general_labels": ", ".join(muscle_mappings.get(exercise_name, {}).get("labels", [])),
        }
        for exercise_name in sorted(exercise_names)
    ]


def _progression_settings_from_form(
    form: cgi.FieldStorage,
) -> tuple[dict[str, float], dict[str, dict[str, int]], set[str], dict[str, dict[str, object]]]:
    row_count = _safe_int(_field_value(form, "row_count", "0"), 0, minimum=0, maximum=300)
    increments: dict[str, float] = {}
    targets: dict[str, dict[str, int]] = {}
    bilateral_exercises: set[str] = set()
    muscle_mappings: dict[str, dict[str, object]] = {}
    for idx in range(row_count):
        exercise_name = _field_value(form, f"exercise_{idx}")
        if not exercise_name:
            continue
        increments[exercise_name] = _safe_float(
            _field_value(form, f"increment_kg_{idx}", str(DEFAULT_PROGRESS_INCREMENT_KG)),
            DEFAULT_PROGRESS_INCREMENT_KG,
            minimum=0.0,
            maximum=100.0,
        )
        targets[exercise_name] = {
            "sets": _safe_int(
                _field_value(form, f"target_sets_{idx}", str(DEFAULT_COMPLETION_TARGET_SETS)),
                DEFAULT_COMPLETION_TARGET_SETS,
                minimum=1,
                maximum=20,
            ),
            "reps": _safe_int(
                _field_value(form, f"target_reps_{idx}", str(DEFAULT_COMPLETION_TARGET_REPS)),
                DEFAULT_COMPLETION_TARGET_REPS,
                minimum=1,
                maximum=50,
            ),
        }
        if _field_value(form, f"bilateral_{idx}").lower() in {"1", "true", "yes", "on"}:
            bilateral_exercises.add(exercise_name)
        primary_muscles = [
            " ".join(value.split()).title()[:60]
            for value in _field_value(form, f"primary_muscles_{idx}").split(",")
            if value.strip()
        ][:12]
        primary_muscles = list(dict.fromkeys(primary_muscles))
        secondary_muscles = [
            " ".join(value.split()).title()[:60]
            for value in _field_value(form, f"secondary_muscles_{idx}").split(",")
            if value.strip()
        ][:12]
        general_labels = [
            " ".join(value.split()).title()[:60]
            for value in _field_value(form, f"general_labels_{idx}").split(",")
            if value.strip()
        ][:12]
        if primary_muscles:
            muscle_mappings[exercise_name] = {
                "primary": primary_muscles,
                "secondary": list(dict.fromkeys(
                    value for value in secondary_muscles if value not in primary_muscles
                )),
                "labels": list(dict.fromkeys(general_labels)),
            }
    return increments, targets, bilateral_exercises, muscle_mappings


def _page_shell(active_page: str, report_df: pd.DataFrame, title: str, intro: str, body_html: str, *, message: str | None = None) -> str:
    metrics = _current_metrics(report_df)
    notice_html = f"<div class='notice'>{html.escape(message)}</div>" if message else ""
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Gym Target - {html.escape(title)}</title>
  <link rel="icon" type="image/png" sizes="180x180" href="/assets/gym-target-logo.png">
  <style>
    :root {{
      --bg: #f4efe6;
      --panel: rgba(255, 255, 255, 0.84);
      --panel-border: rgba(15, 23, 42, 0.08);
      --text: #102033;
      --muted: #5b6575;
      --accent: #0f766e;
      --accent-strong: #115e59;
      --shadow: 0 18px 50px rgba(15, 23, 42, 0.12);
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      color: var(--text);
      background: var(--bg);
      min-height: 100vh;
    }}
    .wrap {{ max-width: 1220px; margin: 0 auto; padding: 24px 18px 48px; }}
    .top-nav {{
      display: flex;
      gap: 10px;
      flex-wrap: wrap;
      margin-bottom: 18px;
    }}
    .nav-link {{
      text-decoration: none;
      color: var(--text);
      background: rgba(255, 255, 255, 0.7);
      border: 1px solid rgba(15, 23, 42, 0.08);
      border-radius: 999px;
      padding: 10px 14px;
      font-weight: 650;
    }}
    .nav-link[aria-current="page"] {{
      background: linear-gradient(180deg, var(--accent), var(--accent-strong));
      color: white;
    }}
    .hero {{
      display: grid;
      gap: 18px;
      grid-template-columns: 1.7fr 1fr;
      align-items: stretch;
      margin-bottom: 20px;
    }}
    .hero-card, .panel, .toolbar, .notice, .empty-state {{
      background: var(--panel);
      backdrop-filter: blur(10px);
      border: 1px solid var(--panel-border);
      border-radius: 22px;
      box-shadow: var(--shadow);
    }}
    .hero-card {{ padding: 28px; }}
    h1 {{ margin: 0 0 10px; font-size: clamp(2rem, 4vw, 3.5rem); line-height: 0.98; }}
    .subtle {{ color: var(--muted); font-size: 1rem; line-height: 1.6; max-width: 68ch; }}
    .stats {{
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 14px;
    }}
    .stat {{
      padding: 18px;
      border-radius: 18px;
      background: rgba(255, 255, 255, 0.65);
      border: 1px solid rgba(15, 23, 42, 0.06);
    }}
    .stat strong {{ display: block; font-size: 1.35rem; margin-bottom: 4px; }}
    .stat span {{ color: var(--muted); font-size: 0.92rem; }}
    .toolbar, .panel {{ padding: 16px 22px; margin-bottom: 18px; }}
    .toolbar {{
      display: flex;
      gap: 12px;
      align-items: end;
      flex-wrap: wrap;
    }}
    .toolbar-line-break {{
      flex-basis: 100%;
      height: 0;
    }}
    label {{ display: block; font-weight: 650; margin-bottom: 8px; }}
    select, input[type="file"], input[type="text"], input[type="password"], input[type="number"], input[type="search"], button {{
      font: inherit;
      border-radius: 14px;
      border: 1px solid rgba(15, 23, 42, 0.14);
      padding: 12px 14px;
      background: #fff;
    }}
    button {{
      background: linear-gradient(180deg, var(--accent), var(--accent-strong));
      color: white;
      border: none;
      cursor: pointer;
      font-weight: 700;
      padding: 12px 18px;
    }}
    button:hover {{ filter: brightness(1.02); }}
    .ghost-button {{
      background: rgba(15, 23, 42, 0.06);
      color: var(--text);
      border: 1px solid rgba(15, 23, 42, 0.08);
      padding: 8px 10px;
      font-weight: 650;
    }}
    .ghost-button.danger {{ color: #991b1b; }}
    .actions {{ display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }}
    .routine-badge {{
      display: inline-flex;
      align-items: center;
      padding: 7px 10px;
      border: 1px solid rgba(47, 129, 247, 0.45);
      border-radius: 999px;
      background: rgba(47, 129, 247, 0.14);
      color: var(--text);
      font-size: 0.9rem;
      font-weight: 700;
    }}
    .routine-badge-empty {{ border-color: var(--panel-border); background: var(--panel-muted); color: var(--muted); }}
    .routine-assignment, .secondary-actions {{ position: relative; }}
    .routine-assignment[open], .secondary-actions[open] {{ z-index: 40; }}
    .routine-assignment summary, .secondary-actions summary {{
      cursor: pointer;
      color: #58a6ff;
      font-weight: 700;
      padding: 10px 4px;
    }}
    .workout-disclosure-panel {{
      position: absolute;
      top: calc(100% + 4px);
      right: 0;
      z-index: 40;
      display: flex;
      align-items: end;
      gap: 10px;
      flex-wrap: wrap;
      width: max-content;
      min-width: 320px;
      max-width: min(520px, calc(100vw - 32px));
      padding: 12px;
      border: 1px solid var(--panel-border);
      border-radius: 6px;
      background: var(--bg);
      box-shadow: 0 12px 32px rgba(0, 0, 0, 0.38);
    }}
    .overview-toolbar {{ position: sticky; top: 8px; z-index: 20; }}
    .overview-week-picker {{ min-width: min(440px, 100%); flex: 1 1 360px; }}
    .overview-week-label {{ display: flex; justify-content: space-between; gap: 12px; align-items: baseline; }}
    .overview-week-label output {{ color: var(--muted); font-size: .86rem; font-weight: 500; text-align: right; }}
    .overview-week-slider {{ width: 100%; padding: 8px 0; accent-color: var(--accent); cursor: pointer; }}
    .overview-week-slider:disabled {{ cursor: default; opacity: .6; }}
    .overview-week-range {{ display: flex; justify-content: space-between; color: var(--muted); font-size: .75rem; }}
    .overview-week-keyboard-hint {{ margin: 5px 0 0; color: var(--muted); font-size: .75rem; text-align: center; }}
    .button-link {{
      display: inline-flex;
      align-items: center;
      justify-content: center;
      padding: 10px 14px;
      text-decoration: none;
      font: inherit;
    }}
    .stack {{ display: grid; gap: 14px; }}
    .panel-head {{
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      gap: 12px;
      margin-bottom: 18px;
    }}
    .panel h2, .panel h3 {{ margin: 0; }}
    .panel h3 {{ margin-bottom: 10px; font-size: 1.05rem; }}
    .grid-2 {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 20px; }}
    .account-forms {{
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 16px;
      margin-top: 18px;
    }}
    .account-form {{
      display: flex;
      flex-direction: column;
      gap: 14px;
      min-width: 0;
      padding: 18px;
      border: 1px solid var(--panel-border);
      border-radius: 6px;
      background: var(--bg);
    }}
    .account-form h3 {{ margin: 0; }}
    .account-form-description {{
      min-height: 2.8em;
      margin: 0;
      color: var(--muted);
      font-size: 0.9rem;
      line-height: 1.4;
    }}
    .account-form-fields {{ display: grid; gap: 14px; }}
    .account-form input:not([type="hidden"]), .account-form button {{
      width: 100%;
      min-height: 44px;
    }}
    .account-form button {{ margin-top: auto; }}
    .bullets {{ margin: 0; padding-left: 18px; color: var(--text); }}
    .bullets li {{ margin-bottom: 10px; line-height: 1.5; }}
    .notice {{
      padding: 14px 16px;
      margin-bottom: 18px;
      background: rgba(215, 243, 239, 0.75);
      color: #0f5132;
    }}
    .empty-state {{
      padding: 22px;
      color: var(--muted);
      text-align: center;
      margin: 18px 0;
    }}
    .hint {{ color: var(--muted); font-size: 0.93rem; margin-top: 8px; }}
    .small-note {{ color: var(--muted); font-size: 0.93rem; }}
    .app-footer {{
      margin-top: 28px;
      color: var(--muted);
      font-size: 0.86rem;
      text-align: center;
    }}
    .chart {{ margin-top: 8px; }}
    .progress-chart {{
      width: 100%;
      min-width: 0;
      overflow: hidden;
    }}
    .progress-chart > div, .progress-chart .plotly-graph-div {{
      width: 100% !important;
      max-width: 100%;
    }}
    .progress-panel-head {{ align-items: center; }}
    .progress-expand-button {{ margin-left: auto; }}
    .progress-fullscreen-toolbar {{ display: none; }}
    body.progress-fullscreen-open {{ overflow: hidden; }}
    .progress-fullscreen-shell.is-fullscreen {{
      position: fixed;
      inset: 0;
      z-index: 1000;
      display: flex;
      flex-direction: column;
      width: 100vw;
      height: 100vh;
      height: 100dvh;
      padding: 12px;
      background: var(--bg);
    }}
    .progress-fullscreen-shell.is-fullscreen .progress-fullscreen-toolbar {{
      display: flex;
      flex: 0 0 auto;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      padding: 0 0 10px;
    }}
    .progress-fullscreen-shell.is-fullscreen .progress-chart {{
      flex: 1 1 auto;
      min-height: 0;
      width: 100%;
      margin: 0;
    }}
    .progress-fullscreen-shell.is-fullscreen .progress-chart > div,
    .progress-fullscreen-shell.is-fullscreen .progress-chart .plotly-graph-div {{
      width: 100% !important;
      height: 100% !important;
      max-width: none;
    }}
    .activity-panel {{
      overflow: hidden;
    }}
    .activity-scroll {{
      overflow-x: auto;
      padding: 4px 2px 10px;
    }}
    .activity-scroll-inner {{ width: max-content; }}
    .activity-chart {{
      display: flex;
      gap: 4px;
    }}
    .activity-week-numbers {{ display: flex; gap: 4px; margin-bottom: 5px; }}
    .activity-week-number {{
      width: 13px;
      flex: 0 0 13px;
      color: var(--muted);
      font-size: 8px;
      line-height: 12px;
      text-align: center;
      border-radius: 3px;
    }}
    .activity-week-number.is-selected {{ background: var(--accent); color: #fff; font-weight: 800; }}
    .activity-week {{
      display: grid;
      grid-template-rows: repeat(7, 13px);
      gap: 4px;
      flex: 0 0 auto;
      border-radius: 4px;
    }}
    .activity-week.is-selected {{ outline: 2px solid var(--accent); outline-offset: 2px; background: rgba(15,118,110,.12); }}
    .activity-cell {{
      display: block;
      width: 13px;
      height: 13px;
      border-radius: 3px;
      border: 1px solid rgba(15, 23, 42, 0.12);
      background: #ffffff;
    }}
    a.activity-cell {{ cursor: pointer; text-decoration: none; }}
    a.activity-cell:hover {{ transform: scale(1.35); }}
    a.activity-cell[aria-current="date"] {{ outline: 2px solid var(--accent); outline-offset: 2px; }}
    .activity-cell.is-day-focused, .activity-cell:focus-visible {{ outline: 2px solid #d29922; outline-offset: 2px; transform: scale(1.18); }}
    .activity-cell[data-state="training"], .activity-legend i[data-state="training"] {{
      background: #16a34a;
      border-color: rgba(22, 163, 74, 0.35);
    }}
    .activity-cell[data-state="progress"], .activity-legend i[data-state="progress"] {{
      background: #d4a017;
      border-color: rgba(212, 160, 23, 0.42);
    }}
    .activity-cell-spacer {{
      visibility: hidden;
    }}
    .activity-months {{
      display: grid;
      column-gap: 4px;
      margin-top: 8px;
      color: var(--muted);
      font-size: 0.75rem;
      line-height: 1.2;
    }}
    .activity-month {{
      min-width: 0;
      overflow: hidden;
      white-space: nowrap;
    }}
    .activity-legend {{
      display: flex;
      gap: 16px;
      flex-wrap: wrap;
      align-items: center;
      color: var(--muted);
      font-size: 0.88rem;
      margin-top: 8px;
    }}
    .activity-legend span {{
      display: inline-flex;
      gap: 6px;
      align-items: center;
    }}
    .activity-legend i {{
      width: 13px;
      height: 13px;
      border-radius: 3px;
      border: 1px solid rgba(15, 23, 42, 0.12);
      background: #ffffff;
      display: inline-block;
    }}
    .editor-table {{
      width: 100%;
      border-collapse: collapse;
      min-width: 720px;
    }}
    .editor-table th, .editor-table td {{
      text-align: left;
      padding: 10px 8px;
      border-bottom: 1px solid rgba(15, 23, 42, 0.08);
      vertical-align: top;
    }}
    .editor-table th {{
      font-size: 0.85rem;
      color: var(--muted);
      text-transform: uppercase;
      letter-spacing: 0.04em;
    }}
    .editor-table input {{
      width: 100%;
      min-width: 100px;
    }}
    .editor-row.dragging {{ opacity: 0.55; }}
    .handle-cell {{ width: 42px; text-align: center; }}
    .row-actions-cell {{ white-space: nowrap; }}
    .row-handle {{
      cursor: grab;
      background: transparent;
      color: var(--muted);
      border: 1px solid transparent;
      padding: 0 4px;
      font-size: 1.3rem;
      line-height: 1;
    }}
    .mappings-table {{
      width: 100%;
      border-collapse: collapse;
    }}
    .mappings-table th, .mappings-table td {{
      padding: 10px 8px;
      border-bottom: 1px solid rgba(15, 23, 42, 0.08);
      text-align: left;
    }}
    .mappings-table th {{
      color: var(--muted);
      text-transform: uppercase;
      letter-spacing: 0.04em;
      font-size: 0.84rem;
    }}
    .mappings-table input[type="number"] {{
      width: min(180px, 100%);
    }}
    .muscle-maps-grid {{
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 20px;
    }}
    .muscle-visual-card {{
      min-width: 0;
      padding: 16px;
      border: 1px solid var(--panel-border);
      border-radius: 8px;
      background: var(--bg);
    }}
    .muscle-body-map {{
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 8px;
      margin-top: 12px;
    }}
    .muscle-body-view {{ margin: 0; text-align: center; min-width: 0; }}
    .realistic-muscle-map {{
      position: relative;
      width: 100%;
      max-width: 250px;
      aspect-ratio: 2 / 3;
      margin: 0 auto;
    }}
    .realistic-muscle-map .anatomy-base,
    .realistic-muscle-map svg {{ position: absolute; inset: 0; width: 100%; height: 100%; }}
    .realistic-muscle-map .anatomy-base {{
      object-fit: contain;
      filter: grayscale(1) brightness(1.38) contrast(0.78);
      opacity: 0.96;
    }}
    .realistic-muscle-map svg {{ overflow: visible; }}
    .muscle-body-view figcaption {{ color: var(--muted); font-size: 0.8rem; font-weight: 700; text-transform: uppercase; }}
    .muscle-zone {{ cursor: help; }}
    .muscle-zone-image {{ opacity: 0.9; pointer-events: none; transition: opacity 120ms ease; }}
    .muscle-zone:hover .muscle-zone-image {{ opacity: 1; }}
    .muscle-zone-hit {{ fill: transparent; }}
    .muscle-zone text {{ paint-order: stroke; stroke: rgba(13,17,23,.82); stroke-width: 5px; stroke-linejoin: round; pointer-events: none; }}
    .muscle-map-legend {{ display: flex; align-items: center; justify-content: center; gap: 8px; color: var(--muted); font-size: 0.8rem; }}
    .muscle-map-gradient {{ width: 100px; height: 8px; border-radius: 999px; background: linear-gradient(90deg, #ffffff, #f85149); border: 1px solid var(--panel-border); }}
    .muscle-label-chips {{ display: flex; flex-wrap: wrap; gap: 7px; margin-top: 14px; }}
    .muscle-label-chip {{ padding: 5px 9px; border-radius: 999px; background: rgba(47,129,247,.16); border: 1px solid rgba(47,129,247,.38); font-size: 0.82rem; }}
    .muscle-rest-layout {{ display: grid; grid-template-columns: minmax(0, 1.45fr) minmax(280px, 0.75fr); gap: 18px; }}
    .muscle-rest-map-card, .muscle-rest-inspector {{ min-width: 0; padding: 16px; border: 1px solid var(--panel-border); border-radius: 8px; background: var(--bg); }}
    .muscle-rest-body-map {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; margin-top: 12px; }}
    .muscle-rest-zone {{ cursor: pointer; }}
    .muscle-rest-zone-image {{ opacity: 0.9; pointer-events: none; transition: opacity 120ms ease; }}
    .muscle-rest-zone:hover .muscle-rest-zone-image, .muscle-rest-zone:focus .muscle-rest-zone-image, .muscle-rest-zone.is-selected .muscle-rest-zone-image {{ opacity: 1; }}
    .muscle-rest-zone-hit {{ fill: transparent; }}
    .muscle-rest-zone text {{ paint-order: stroke; stroke: rgba(13,17,23,.82); stroke-width: 5px; stroke-linejoin: round; pointer-events: none; }}
    .muscle-rest-legend {{ display: flex; justify-content: center; gap: 14px; flex-wrap: wrap; margin-top: 10px; color: var(--muted); font-size: .8rem; }}
    .muscle-rest-legend span {{ display: inline-flex; align-items: center; gap: 6px; }}
    .muscle-rest-legend i {{ display: inline-block; width: 10px; height: 10px; border-radius: 50%; }}
    .muscle-rest-frame {{ display: grid; place-items: center; min-height: 190px; margin-top: 12px; border: 1px solid var(--panel-border); border-radius: 7px; background: var(--panel); overflow: hidden; }}
    .muscle-rest-frame svg {{ width: 100%; height: 170px; }}
    .muscle-rest-preview-base {{ filter: grayscale(1) brightness(1.38) contrast(0.78); }}
    .muscle-rest-preview-image {{ pointer-events: none; }}
    .muscle-rest-score {{ display: flex; justify-content: space-between; align-items: end; gap: 12px; margin-top: 16px; }}
    .muscle-rest-score strong {{ font-size: 2rem; }}
    .muscle-rest-score span {{ color: var(--muted); padding-bottom: 4px; }}
    .muscle-rest-progress {{ position: relative; height: 10px; margin-top: 10px; border-radius: 999px; background: var(--panel-muted); }}
    .muscle-rest-progress > i {{ display: block; height: 100%; border-radius: inherit; background: #d29922; transition: width 150ms ease; }}
    .muscle-rest-progress > b {{ position: absolute; top: 50%; width: 16px; height: 16px; border: 3px solid var(--bg); border-radius: 50%; background: #d29922; transform: translate(-50%, -50%); transition: left 150ms ease; }}
    .muscle-rest-ticks {{ display: flex; justify-content: space-between; margin-top: 6px; color: var(--muted); font-size: .75rem; }}
    .muscle-rest-facts {{ margin: 18px 0 0; }}
    .muscle-rest-facts div {{ display: flex; justify-content: space-between; gap: 12px; padding: 9px 0; border-top: 1px solid var(--panel-border); }}
    .muscle-rest-facts dt {{ color: var(--muted); }}
    .muscle-rest-facts dd {{ margin: 0; text-align: right; }}
    .sr-only {{ position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0,0,0,0); white-space: nowrap; border: 0; }}
    @media (max-width: 900px) {{
      .hero, .grid-2, .account-forms, .muscle-maps-grid, .muscle-rest-layout {{ grid-template-columns: 1fr; }}
      .stats {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
    }}
    @media (max-width: 560px) {{
      .stats {{ grid-template-columns: 1fr; }}
      .wrap {{ padding: 14px 10px 32px; }}
      .hero-card, .toolbar, .panel {{ padding: 16px 14px; }}
      .panel-head {{ align-items: flex-start; flex-direction: column; gap: 4px; }}
      .browse-toolbar {{ display: grid; width: 100%; }}
      .browse-toolbar > div {{ min-width: 0; width: 100%; }}
      .browse-toolbar select {{ min-height: 44px; width: 100%; }}
      .browse-toolbar .toolbar-line-break {{ display: none; }}
      .browse-actions, .browse-actions form, .browse-actions button, .browse-actions .button-link {{ width: 100%; }}
      .routine-assignment, .secondary-actions, .routine-assignment select, .overview-toolbar, .overview-toolbar > div, .overview-toolbar select {{ width: 100%; }}
      .workout-disclosure-panel {{ left: 0; right: auto; width: min(100%, calc(100vw - 48px)); min-width: 0; }}
      .browse-actions {{ align-items: stretch; }}
      .browse-table thead {{
        position: absolute;
        width: 1px;
        height: 1px;
        padding: 0;
        margin: -1px;
        overflow: hidden;
        clip: rect(0, 0, 0, 0);
        white-space: nowrap;
      }}
      .browse-table, .browse-table tbody, .browse-table tr, .browse-table td {{ display: block; }}
      .browse-table tr {{
        padding: 6px 0;
        border-bottom: 1px solid var(--panel-border);
      }}
      .browse-table tr:last-child {{ border-bottom: 0; }}
      .browse-table td {{
        display: grid;
        grid-template-columns: minmax(92px, 0.38fr) minmax(0, 1fr);
        gap: 12px;
        padding: 8px 4px;
        border-bottom: 0;
        overflow-wrap: anywhere;
      }}
      .browse-table td::before {{
        content: attr(data-label);
        color: var(--muted);
        font-size: 0.75rem;
        font-weight: 700;
        letter-spacing: 0.04em;
        text-transform: uppercase;
      }}
      .browse-table td[colspan] {{ display: block; }}
      .browse-table td[colspan]::before {{ content: none; }}
      .progress-chart {{ margin-inline: -8px; width: calc(100% + 16px); }}
      .progress-chart > div, .progress-chart .plotly-graph-div {{ height: 350px !important; }}
    }}
    {GITHUB_DARK_THEME_CSS}
  </style>
</head>
<body>
  <div class="wrap">
    {_render_nav(active_page)}
    <div class="hero">
      <div class="hero-card">
        <h1>{html.escape(title)}</h1>
        <p class="subtle">{html.escape(intro)}</p>
      </div>
      {_render_stat_cards(metrics)}
    </div>
    {notice_html}
    {body_html}
    <footer class="app-footer">Version {html.escape(APP_VERSION)}</footer>
  </div>
</body>
</html>"""


def _settings_page(
    report_df: pd.DataFrame,
    message: str | None = None,
    *,
    username: str | None = None,
    user_paths: UserPaths | None = None,
    app_state: AppState | None = None,
    mcp_metadata: TokenMetadata | None = None,
    oauth_grants: list[GrantMetadata] | None = None,
    new_mcp_token: str | None = None,
) -> str:
    settings_path = user_paths.progression_settings if user_paths else Path(PROGRESSION_SETTINGS_JSON)
    mapping_rows, mapping_error = _exercise_mapping_rows(
        report_df,
        load_garmin_exercise_mappings(settings_path),
    )
    token_path = user_paths.garmin_tokens if user_paths else Path(TOKEN_DIR)
    progression_rows = _progression_setting_rows(report_df, settings_path)
    routines = RoutineStore(user_paths.routines).list() if user_paths else []
    progression_body = ""
    if progression_rows:
        progression_body = """
        <form class="stack" method="post" action="/progression-settings">
          <input type="hidden" name="row_count" value="{row_count}">
          <div style="overflow-x:auto;">
            <table class="mappings-table">
              <thead>
                <tr>
                  <th>Exercise</th>
                  <th>Increase kg</th>
                  <th>Complete sets</th>
                  <th>Complete reps</th>
                  <th>Bilateral</th>
                  <th>Primary muscles</th>
                  <th>Secondary muscles</th>
                  <th>General labels</th>
                </tr>
              </thead>
              <tbody>
                {rows}
              </tbody>
            </table>
          </div>
          <div class="actions">
            <button type="submit">Save progression settings</button>
          </div>
        </form>
        """.format(
            row_count=len(progression_rows),
            rows="".join(
                f"""
                <tr>
                  <td>
                    {html.escape(str(row['exercise']))}
                    <input type="hidden" name="exercise_{idx}" value="{html.escape(str(row['exercise']))}">
                  </td>
                  <td>
                    <input type="number" name="increment_kg_{idx}" min="0" max="100" step="0.01" value="{html.escape(str(row['increment_kg']))}" required>
                  </td>
                  <td>
                    <input type="number" name="target_sets_{idx}" min="1" max="20" step="1" value="{html.escape(str(row['target_sets']))}" required>
                  </td>
                  <td>
                    <input type="number" name="target_reps_{idx}" min="1" max="50" step="1" value="{html.escape(str(row['target_reps']))}" required>
                  </td>
                  <td>
                    <input type="checkbox" name="bilateral_{idx}" value="true"{' checked' if row['bilateral'] else ''} aria-label="Mark {html.escape(str(row['exercise']))} as bilateral">
                  </td>
                  <td>
                    <input type="text" name="primary_muscles_{idx}" value="{html.escape(str(row['primary_muscles']))}" maxlength="480" placeholder="Pectoralis major, Triceps brachii">
                  </td>
                  <td>
                    <input type="text" name="secondary_muscles_{idx}" value="{html.escape(str(row['secondary_muscles']))}" maxlength="240" placeholder="Triceps, Front delts">
                  </td>
                  <td>
                    <input type="text" name="general_labels_{idx}" value="{html.escape(str(row['general_labels']))}" maxlength="240" placeholder="Chest, Arms">
                  </td>
                </tr>
                """
                for idx, row in enumerate(progression_rows)
            ),
        )
    else:
        progression_body = "<div class='empty-state'>Load workout data to configure exercise progression settings.</div>"

    mapping_body = ""
    if mapping_error:
        mapping_body = f"<div class='empty-state'>{html.escape(mapping_error)}</div>"
    elif mapping_rows:
        mapping_body = """
        <form class="stack" method="post" action="/garmin-mappings">
          <input type="hidden" name="mapping_token" value="{mapping_token}">
          <input type="hidden" name="mapping_row_count" value="{row_count}">
          <div style="overflow-x:auto;">
            <table class="mappings-table">
              <thead>
                <tr>
                  <th>Local exercise</th>
                  <th>Garmin category</th>
                  <th>Garmin exercise</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>{rows}</tbody>
            </table>
          </div>
          <p class="small-note">Clear both Garmin fields to restore automatic matching.</p>
          <div class="actions"><button type="submit">Save Garmin mappings</button></div>
        </form>
        """.format(
            mapping_token=html.escape(app_state.delete_token if app_state else ""),
            row_count=len(mapping_rows),
            rows="".join(
                f"""
                <tr>
                  <td>{html.escape(row['exercise'])}<input type="hidden" name="mapping_exercise_{idx}" value="{html.escape(row['exercise'])}"></td>
                  <td><input type="text" name="mapping_category_{idx}" value="{html.escape(row['category'])}" maxlength="100" pattern="[A-Z0-9_]+"></td>
                  <td><input type="text" name="mapping_exercise_name_{idx}" value="{html.escape(row['garmin_name'])}" maxlength="100" pattern="[A-Z0-9_]+"></td>
                  <td>{html.escape(row['status'])}</td>
                </tr>
                """
                for idx, row in enumerate(mapping_rows)
            )
        )
    else:
        mapping_body = "<div class='empty-state'>No exercises available to map yet.</div>"

    account_body = ""
    if username and app_state:
        escaped_username = html.escape(username)
        account_body = f"""
    <section class="panel">
      <h2>Account</h2>
      <div class="account-forms">
        <form class="account-form" method="post" action="/account-username">
          <input type="hidden" name="account_token" value="{html.escape(app_state.delete_token)}">
          <h3>Change username</h3>
          <p class="account-form-description">Update the name you use to sign in.</p>
          <div class="account-form-fields">
            <div><label for="new_username">Username</label><input id="new_username" name="new_username" value="{escaped_username}" required></div>
            <div><label for="rename_password">Current access pass</label><input id="rename_password" name="current_password" type="password" autocomplete="current-password"></div>
          </div>
          <button type="submit">Change username</button>
        </form>
        <form class="account-form" method="post" action="/account-password">
          <input type="hidden" name="account_token" value="{html.escape(app_state.delete_token)}">
          <h3>Change access pass</h3>
          <p class="account-form-description">Set a new access pass, or leave it empty to remove the current one.</p>
          <div class="account-form-fields">
            <div><label for="current_password">Current access pass</label><input id="current_password" name="current_password" type="password" autocomplete="current-password"></div>
            <div><label for="new_password">New access pass</label><input id="new_password" name="new_password" type="password" autocomplete="new-password"></div>
          </div>
          <button type="submit">Change access pass</button>
        </form>
        <form class="account-form" method="post" action="/delete-account" onsubmit="return confirm('Permanently delete this account and all of its data?');">
          <input type="hidden" name="account_token" value="{html.escape(app_state.delete_token)}">
          <h3>Delete account</h3>
          <p class="account-form-description">Permanently remove this account and all of its data.</p>
          <div class="account-form-fields">
            <div><label for="delete_password">Current access pass</label><input id="delete_password" name="current_password" type="password" autocomplete="current-password"></div>
            <div><label for="confirm_username">Type {escaped_username} to confirm</label><input id="confirm_username" name="confirm_username" required></div>
          </div>
          <button class="ghost-button danger" type="submit">Delete account and all data</button>
        </form>
      </div>
    </section>
        """

        if mcp_metadata:
            mcp_status = (
                f"Created {html.escape(mcp_metadata.created_at)}. "
                f"Last used {html.escape(mcp_metadata.last_used_hour or 'never')}. "
                f"Garmin upload {'enabled' if mcp_metadata.allow_garmin_upload else 'disabled'}."
            )
            create_label = "Replace token"
            policy_form = f"""
              <form method="post" action="/mcp-upload-policy">
                <input type="hidden" name="account_token" value="{html.escape(app_state.delete_token)}">
                <input type="hidden" name="enabled" value="{'0' if mcp_metadata.allow_garmin_upload else '1'}">
                {'<label>Current access pass <input name="current_password" type="password" autocomplete="current-password" required></label>' if not mcp_metadata.allow_garmin_upload else ''}
                <button type="submit">{'Disable' if mcp_metadata.allow_garmin_upload else 'Enable'} Garmin upload</button>
              </form>
              <form method="post" action="/mcp-token-remove">
                <input type="hidden" name="account_token" value="{html.escape(app_state.delete_token)}">
                <button class="ghost-button danger" type="submit">Remove MCP access</button>
              </form>
            """
        else:
            mcp_status = "No MCP token is configured. Garmin upload is disabled by default."
            create_label = "Create token"
            policy_form = ""
        token_once = (
            f"<div class='notice'><strong>Copy this token now; it will not be shown again.</strong>"
            f"<code>{html.escape(new_mcp_token)}</code></div>" if new_mcp_token else ""
        )
        account_body += f"""
    <section class="panel">
      <h2>MCP access</h2>
      {token_once}<p>{mcp_status}</p>
      <div class="actions">
        <form method="post" action="/mcp-token-create">
          <input type="hidden" name="account_token" value="{html.escape(app_state.delete_token)}">
          <label>Current access pass <input name="current_password" type="password" autocomplete="current-password" required></label>
          <button type="submit">{create_label}</button>
        </form>
        {policy_form}
      </div>
    </section>
        """
        grant_rows = "".join(
            f"<li><strong>{html.escape(grant.client_name)}</strong> — {html.escape(', '.join(sorted(grant.scopes)))}. "
            f"Connected {html.escape(grant.created_at)}; last used {html.escape(grant.last_used_hour or 'never')}. "
            f"<form method='post' action='/mcp-oauth-revoke' style='display:inline'>"
            f"<input type='hidden' name='account_token' value='{html.escape(app_state.delete_token)}'>"
            f"<input type='hidden' name='grant_id' value='{html.escape(grant.grant_id)}'>"
            f"<button class='ghost-button danger' type='submit'>Revoke</button></form></li>"
            for grant in (oauth_grants or [])
        ) or "<li>No connected OAuth applications.</li>"
        account_body += f"<section class='panel'><h2>Connected MCP applications</h2><ul>{grant_rows}</ul></section>"

    body = f"""
    {account_body}
    <section class="panel">
      <h2>Garmin auth</h2>
      <p class="hint">Tokens are stored locally in <code>{html.escape(str(token_path))}</code>.</p>
      <form class="stack" method="post" action="/connect">
        <div>
          <label for="email">Garmin email</label>
          <input id="email" name="email" type="text" autocomplete="username">
        </div>
        <div>
          <label for="password">Garmin password</label>
          <input id="password" name="password" type="password" autocomplete="current-password">
        </div>
        <div class="actions">
          <button type="submit">Connect Garmin</button>
          <button type="submit" name="use_cached" value="1">Use cached tokens</button>
        </div>
      </form>
    </section>

    <section class="panel">
      <h2>Data loading</h2>
      <p class="hint">Sync new workouts, force-check Garmin for edits, rebuild from the local CSV, or import a CSV manually. Forced refresh keeps cached workouts that Garmin no longer returns.</p>
      <div class="actions">
        <form method="post" action="/sync">
          <button type="submit">Sync now</button>
          <button class="ghost-button" type="submit" name="force_refresh" value="1">Force refresh all</button>
        </form>
        <form method="post" action="/reload-data">
          <button type="submit">Reload local CSV</button>
        </form>
      </div>
      <form class="stack" method="post" action="/analyze-upload" enctype="multipart/form-data" style="margin-top:14px;">
        <div>
          <label for="history_file">Manual import CSV</label>
          <input id="history_file" type="file" name="history_file" accept=".csv">
        </div>
        <div class="actions">
          <button type="submit">Import and analyze</button>
        </div>
      </form>
    </section>

    <section class="panel">
      <h2>Exercise progression</h2>
      <p class="hint">Set progression rules and categorize each exercise by primary muscles, secondary muscles, and broad labels such as Chest, Back, or Legs. Saved in <code>{html.escape(str(settings_path))}</code>.</p>
      {progression_body}
    </section>

    <section class="panel">
      <h2>Routines</h2>
      <p class="hint">A routine stores exercise identities and sets only. Reps and weights are calculated when a workout is planned.</p>
      {''.join(_routine_form(routine) for routine in routines)}
      <h3 style="margin-top:24px;">Create routine</h3>
      {_routine_form()}
    </section>

    <section class="panel">
      <h2>Garmin exercise mapping</h2>
      <p class="hint">Edit how local exercises map to Garmin Connect workout identifiers. Saved mappings are used for future workout drafts and uploads.</p>
      {mapping_body}
    </section>
    """
    return _page_shell(
        "settings",
        report_df,
        "Settings",
        "Connect Garmin, load data, and inspect exercise mapping before browsing or sending workouts.",
        body,
        message=message,
    )


def _routine_exercise_history(
    history_df: pd.DataFrame,
    routine_id: str,
    app_exercise_id: str,
    routine_exercises: list[dict[str, object]] | None = None,
) -> pd.DataFrame:
    if history_df.empty or "Routine_ID" not in history_df.columns:
        return history_df.iloc[0:0]

    normalized = history_df.copy()
    normalized["Routine_ID"] = normalized["Routine_ID"].fillna("").astype(str)
    if "App_Exercise_ID" in normalized.columns:
        exercise_ids = normalized["App_Exercise_ID"].fillna("").astype(str)
    elif "Exercise" in normalized.columns:
        exercise_ids = normalized["Exercise"].fillna("").astype(str).map(canonical_exercise_id)
    else:
        return normalized.iloc[0:0]
    normalized["_App_Exercise_ID"] = exercise_ids
    exercise_match = normalized["_App_Exercise_ID"] == str(app_exercise_id)
    expected_ids = {
        str(exercise.get("app_exercise_id") or "")
        for exercise in (routine_exercises or [])
        if exercise.get("app_exercise_id")
    }
    if expected_ids:
        identity_sources = normalized.get(
            "Identity_Source", pd.Series("", index=normalized.index)
        ).fillna("").astype(str)

        def uniquely_matches_target(observed_id: str) -> bool:
            compatible = {
                expected_id
                for expected_id in expected_ids
                if routine_garmin_identity_compatible(expected_id, observed_id)
            }
            return compatible == {str(app_exercise_id)}

        exercise_match |= (
            normalized["_App_Exercise_ID"].map(uniquely_matches_target)
            & identity_sources.ne("metadata")
        )
    return normalized[
        (normalized["Routine_ID"] == str(routine_id))
        & exercise_match
    ]


def _historical_best_set(history_df: pd.DataFrame) -> tuple[float | None, int | None]:
    if history_df.empty:
        return None, None
    weights = pd.to_numeric(
        history_df.get("Weight_kg", pd.Series(dtype=float)), errors="coerce"
    )
    max_weight = weights.max()
    if pd.isna(max_weight):
        return None, None
    reps = pd.to_numeric(
        history_df.loc[weights.eq(max_weight), "Reps"]
        if "Reps" in history_df.columns else pd.Series(dtype=float),
        errors="coerce",
    ).max()
    return float(max_weight), int(reps) if pd.notna(reps) else None


def _best_set_text(max_weight: float | None, max_reps: int | None) -> str:
    if max_weight is None or max_reps is None:
        return "—"
    return f"{max_weight:g} kg × {max_reps} reps"


def _barbell_plates_per_side(total_weight_kg: float) -> list[float]:
    remaining = max((float(total_weight_kg) - 20.0) / 2.0, 0.0)
    plates: list[float] = []
    for plate in (25.0, 20.0, 15.0, 10.0, 5.0):
        while remaining + 1e-9 >= plate:
            plates.append(int(plate))
            remaining -= plate
    if remaining > 1e-6:
        plates.append(round(remaining, 2))
    return plates


def _exercise_equipment(app_exercise_id: str) -> str:
    if app_exercise_id == "box_squat" or "barbell" in app_exercise_id:
        return "barbell"
    if "dumbbell" in app_exercise_id:
        return "dumbbell"
    return "plates"


def _exercise_media_visual(app_exercise_id: str, exercise_name: str) -> str:
    media = EXERCISE_MEDIA.get(app_exercise_id, {})
    illustration = media.get("illustration")
    video = media.get("video")
    if not isinstance(illustration, dict):
        return (
            '<section class="exercise-media-unavailable">'
            "No reviewed exercise illustration is available yet."
            "</section>"
        )

    slug = str(illustration["slug"])
    frames = tuple(str(frame) for frame in illustration["frames"])
    source_name = str(illustration["source_name"])
    note = str(illustration.get("note") or "")
    frame_images = "".join(
        f'<img class="exercise-illustration-frame" src="/assets/exercises/{quote(slug, safe="")}/{quote(frame, safe="")}.webp" '
        f'alt="{html.escape(exercise_name)} — {html.escape(frame)} position" loading="eager">'
        for frame in frames
    )
    note_html = f'<p class="media-note">{html.escape(note)}</p>' if note else ""
    illustration_panel = f"""
      <figure class="exercise-media-panel" data-media-panel="illustration">
        <div class="exercise-illustration-stage" data-frame-count="{len(frames)}">{frame_images}</div>
        <figcaption>
          {html.escape(source_name)} ·
          <a href="{html.escape(OPEN_EXERCISE_SOURCE_URL)}" target="_blank" rel="noopener noreferrer">Open Exercise Illustrations</a> ·
          <a href="{html.escape(OPEN_EXERCISE_LICENSE_URL)}" target="_blank" rel="noopener noreferrer">CC0 1.0</a>
        </figcaption>
        {note_html}
      </figure>"""

    has_video = isinstance(video, dict)
    if has_video:
        video_url = str(video["url"])
        wger_id = int(video["exercise_id"])
        video_panel = f"""
      <figure class="exercise-media-panel" data-media-panel="video" hidden>
        <video controls muted loop playsinline preload="none" aria-label="wger video demonstration for {html.escape(exercise_name)}">
          <source src="{html.escape(video_url)}" type="video/mp4">
          Your browser cannot play this exercise video.
        </video>
        <figcaption>
          {html.escape(str(video['source_name']))} · video by Goulart ·
          <a href="https://wger.de/api/v2/exerciseinfo/{wger_id}/" target="_blank" rel="noopener noreferrer">wger</a> ·
          <a href="{html.escape(WGER_LICENSE_URL)}" target="_blank" rel="noopener noreferrer">CC BY-SA 4.0</a>
        </figcaption>
      </figure>"""
    else:
        video_panel = """
      <section class="exercise-media-panel media-unavailable" data-media-panel="video" hidden>
        <p><strong>No exact wger video match is available.</strong></p>
        <p>Gym Target does not substitute a similar movement because equipment, support, or exercise mechanics may differ.</p>
      </section>"""

    video_disabled = "" if has_video else " disabled aria-disabled=\"true\" title=\"No exact wger video match is available\""
    video_availability = "" if has_video else (
        '<span class="media-availability">No exact wger video match is available for this exercise.</span>'
    )
    return f"""
    <section class="exercise-media" data-exercise-media data-has-video="{str(has_video).lower()}">
      <div class="media-source-picker" role="group" aria-label="Exercise demonstration source">
        <button type="button" data-media-choice="illustration" aria-pressed="true">Illustration</button>
        <button type="button" data-media-choice="video" aria-pressed="false"{video_disabled}>Video</button>
      </div>
      {video_availability}
      {illustration_panel}
      {video_panel}
    </section>
    <script>
      (() => {{
        const root = document.querySelector('[data-exercise-media]');
        if (!root) return;
        const preferenceKey = 'gym-target-exercise-media-source';
        const hasVideo = root.dataset.hasVideo === 'true';
        const choose = (requestedSource, persist = true) => {{
          let source = requestedSource;
          if (source === 'video' && !hasVideo) source = 'illustration';
          root.querySelectorAll('[data-media-choice]').forEach(button => {{
            button.setAttribute('aria-pressed', String(button.dataset.mediaChoice === source));
          }});
          root.querySelectorAll('[data-media-panel]').forEach(panel => {{
            panel.hidden = panel.dataset.mediaPanel !== source;
          }});
          const player = root.querySelector('video');
          if (player) {{
            if (source === 'video') player.play().catch(() => {{}});
            else player.pause();
          }}
          if (persist) {{
            try {{ localStorage.setItem(preferenceKey, requestedSource); }} catch (_error) {{}}
          }}
        }};
        root.querySelectorAll('[data-media-choice]:not([disabled])').forEach(button => {{
          button.addEventListener('click', () => choose(button.dataset.mediaChoice));
        }});
        let preferred = 'illustration';
        try {{ preferred = localStorage.getItem(preferenceKey) || preferred; }} catch (_error) {{}}
        choose(preferred, false);
      }})();
    </script>"""


_IWF_PLATE_COLORS = {
    25: "#d32f2f",
    20: "#1976d2",
    15: "#fbc02d",
    10: "#388e3c",
    5: "#f5f5f5",
}


def _barbell_visual(total_weight_kg: float | None) -> str:
    total = max(float(total_weight_kg or 20), 20.0)
    plates = _barbell_plates_per_side(total)
    plate_widths = [max(7.0, min(15.0, 6.0 + plate / 3.0)) for plate in plates]
    left_x = 86.0
    right_x = 234.0
    left_shapes: list[str] = []
    right_shapes: list[str] = []
    legend: list[str] = []
    for plate, width in zip(plates, plate_widths):
        height = max(42.0, min(94.0, 35.0 + plate * 2.2))
        color = _IWF_PLATE_COLORS.get(plate, "#8b949e")
        left_x -= width
        left_shapes.append(
            f'<rect data-plate-kg="{plate:g}" x="{left_x:g}" y="{110-height/2:g}" width="{width:g}" height="{height:g}" rx="3" fill="{color}"/>'
        )
        right_shapes.append(
            f'<rect data-plate-kg="{plate:g}" x="{right_x:g}" y="{110-height/2:g}" width="{width:g}" height="{height:g}" rx="3" fill="{color}"/>'
        )
        right_x += width
        label = f"{plate:g} kg"
        if label not in legend:
            legend.append(label)
    caption = (
        f"<strong>{total:g} kg total</strong> · 20 kg Olympic bar · same plates on each side"
        f"{(' · ' + ', '.join(legend)) if legend else ''}"
        if total_weight_kg is not None
        else "<strong>No historical load</strong> · unloaded 20 kg Olympic bar"
    )
    return f"""
    <figure class="load-visual" data-equipment="barbell">
      <svg viewBox="0 0 320 220" role="img" aria-label="{total:g} kilogram Olympic barbell plate layout">
        <line class="barbell-shaft" x1="35" y1="110" x2="285" y2="110"/>
        <rect class="barbell-sleeve" x="72" y="103" width="32" height="14" rx="3"/>
        <rect class="barbell-sleeve" x="216" y="103" width="32" height="14" rx="3"/>
        {''.join(left_shapes)}{''.join(right_shapes)}
      </svg>
      <figcaption>{caption}</figcaption>
    </figure>"""


def _dumbbell_visual(weight_kg: float | None) -> str:
    weight = max(float(weight_kg or 0), 0.0)
    radius = 18 + min(weight, 50.0) * 0.72
    return f"""
    <figure class="load-visual" data-equipment="dumbbell">
      <svg viewBox="0 0 320 220" role="img" aria-label="Dumbbell size visualization for {weight:g} kilograms">
        <line class="dumbbell-handle" x1="105" y1="110" x2="215" y2="110"/>
        <circle class="dumbbell-head" cx="90" cy="110" r="{radius:g}"/>
        <circle class="dumbbell-head" cx="230" cy="110" r="{radius:g}"/>
      </svg>
      <figcaption><strong>{weight:g} kg recorded load</strong> · circumference grows with weight</figcaption>
    </figure>"""


def _plate_stack_visual(weight_kg: float | None) -> str:
    weight = max(float(weight_kg or 0), 0.0)
    count = max(1, min(8, int((weight + 9.999) // 10))) if weight else 1
    plates = "".join(
        f'<rect x="{88-index*3}" y="{168-index*18}" width="{144+index*6}" height="14" rx="3"/>'
        for index in range(count)
    )
    return f"""
    <figure class="load-visual" data-equipment="plates">
      <svg viewBox="0 0 320 220" role="img" aria-label="Rectangular weight stack visualization for {weight:g} kilograms">{plates}</svg>
      <figcaption><strong>{weight:g} kg recorded load</strong> · rectangular plate stack</figcaption>
    </figure>"""


def _exercise_load_visual(app_exercise_id: str, weight_kg: float | None) -> str:
    equipment = _exercise_equipment(app_exercise_id)
    if equipment == "barbell":
        return _barbell_visual(weight_kg)
    if equipment == "dumbbell":
        return _dumbbell_visual(weight_kg)
    return _plate_stack_visual(weight_kg)


def _routine_exercise_catalog(
    history_df: pd.DataFrame,
    routines: list[dict[str, object]],
) -> list[dict[str, object]]:
    catalog: dict[str, dict[str, object]] = {}
    for routine in routines:
        routine_id = str(routine["routine_id"])
        for exercise in routine.get("exercises", []):
            exercise_id = str(exercise.get("app_exercise_id") or "")
            item = catalog.setdefault(exercise_id, {
                "app_exercise_id": exercise_id,
                "name": str(exercise.get("name") or exercise_id),
                "routines": [],
                "history_frames": [],
            })
            membership = f'{routine["name"]} · {int(exercise.get("sets") or 0)} sets'
            if membership not in item["routines"]:
                item["routines"].append(membership)
            if routine_id not in item.setdefault("history_routine_ids", set()):
                item["history_routine_ids"].add(routine_id)
                item["history_frames"].append(
                    _routine_exercise_history(
                        history_df,
                        routine_id,
                        exercise_id,
                        list(routine.get("exercises", [])),
                    )
                )
    for item in catalog.values():
        frames = [frame for frame in item.pop("history_frames") if not frame.empty]
        history = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        item.pop("history_routine_ids", None)
        item["max_weight"], item["max_reps"] = _historical_best_set(history)
    return sorted(catalog.values(), key=lambda item: str(item["name"]).casefold())


def _exercise_browser(
    history_df: pd.DataFrame,
    routines: list[dict[str, object]],
    selected_exercise_id: str | None,
) -> str:
    exercises = _routine_exercise_catalog(history_df, routines)
    if not exercises:
        return '<div class="empty-state">No routine exercises are available yet.</div>'
    selected_index = next(
        (index for index, item in enumerate(exercises) if item["app_exercise_id"] == selected_exercise_id),
        0,
    )
    selected = exercises[selected_index]
    previous_item = exercises[(selected_index - 1) % len(exercises)]
    next_item = exercises[(selected_index + 1) % len(exercises)]
    options = "".join(
        f'<option value="{html.escape(str(item["app_exercise_id"]))}"'
        f'{" selected" if index == selected_index else ""}>{html.escape(str(item["name"]))}</option>'
        for index, item in enumerate(exercises)
    )
    best_set = _best_set_text(selected["max_weight"], selected["max_reps"])
    routine_chips = "".join(
        f'<span class="routine-badge">{html.escape(str(label))}</span>'
        for label in selected["routines"]
    )
    selected_id = str(selected["app_exercise_id"])
    return f"""
    <style>
      .routine-view-switch {{ display:flex; gap:8px; flex-wrap:wrap; margin-bottom:18px; }}
      .routine-view-switch a {{ text-decoration:none; }}
      .exercise-browser-nav {{ display:grid; grid-template-columns:auto minmax(180px,1fr) auto; gap:12px; align-items:end; }}
      .exercise-browser-card {{ overflow:hidden; }}
      .exercise-browser-meta {{ display:flex; gap:8px; flex-wrap:wrap; margin:12px 0 22px; }}
      .exercise-visual-grid {{ display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:18px; }}
      .exercise-media,.load-visual {{ margin:0; padding:16px; border:1px solid var(--panel-border); border-radius:10px; background:var(--bg); }}
      .media-source-picker {{ display:flex; justify-content:center; gap:8px; margin-bottom:14px; }}
      .media-source-picker button {{ padding:8px 14px; color:var(--muted); background:var(--panel-muted); border:1px solid var(--panel-border); }}
      .media-source-picker button[aria-pressed="true"] {{ color:#fff; background:var(--accent); }}
      .media-source-picker button:disabled {{ cursor:not-allowed; opacity:.45; }}
      .media-availability {{ display:block; margin:-6px 0 12px; color:var(--muted); text-align:center; font-size:.8rem; }}
      .exercise-media-panel {{ margin:0; min-height:310px; }}
      .exercise-media-panel[hidden] {{ display:none !important; }}
      .exercise-illustration-stage {{ min-height:280px; display:grid; place-items:center; overflow:hidden; border-radius:8px; background:#111820; }}
      .exercise-illustration-frame {{ grid-area:1/1; display:block; width:100%; height:280px; object-fit:contain; }}
      .exercise-illustration-frame:nth-child(1) {{ animation:exercise-frame-start 3s ease-in-out infinite; }}
      .exercise-illustration-frame:nth-child(2) {{ opacity:0; animation:exercise-frame-end 3s ease-in-out infinite; }}
      .exercise-media video {{ display:block; width:100%; height:280px; object-fit:contain; border-radius:8px; background:#000; }}
      .exercise-media figcaption,.load-visual figcaption {{ margin-top:10px; color:var(--muted); text-align:center; font-size:.86rem; }}
      .exercise-media figcaption a {{ color:var(--accent); }}
      .media-note {{ margin:8px auto 0; max-width:52ch; color:var(--muted); text-align:center; font-size:.84rem; }}
      .media-unavailable {{ display:grid; place-content:center; text-align:center; color:var(--muted); }}
      @keyframes exercise-frame-start {{ 0%,40%,100% {{ opacity:1; }} 50%,90% {{ opacity:0; }} }}
      @keyframes exercise-frame-end {{ 0%,40%,100% {{ opacity:0; }} 50%,90% {{ opacity:1; }} }}
      .barbell-shaft,.dumbbell-handle {{ stroke:#c9d1d9; stroke-width:8; stroke-linecap:round; }}
      .barbell-sleeve {{ fill:#8b949e; }} .dumbbell-handle {{ stroke-width:16; }}
      .dumbbell-head {{ fill:#58a6ff; stroke:#cae8ff; stroke-width:4; }}
      [data-equipment="plates"] rect {{ fill:#8b949e; stroke:#c9d1d9; stroke-width:2; }}
      @media (max-width:760px) {{ .exercise-visual-grid {{ grid-template-columns:1fr; }} .exercise-browser-nav {{ grid-template-columns:1fr 1fr; }} .exercise-browser-nav form {{ grid-column:1/-1; grid-row:1; }} }}
      @media (prefers-reduced-motion: reduce) {{
        .exercise-illustration-frame {{ animation:none !important; }}
        .exercise-illustration-frame:nth-child(n+2) {{ display:none; }}
      }}
    </style>
    <form class="toolbar exercise-browser-nav" method="get" action="/routines">
      <input type="hidden" name="view" value="exercises">
      <a class="button-link ghost-button" href="/routines?view=exercises&amp;exercise={quote(str(previous_item['app_exercise_id']), safe='')}">Previous</a>
      <div><label for="exercise">Exercise</label><select id="exercise" name="exercise" onchange="this.form.submit()">{options}</select></div>
      <a class="button-link ghost-button" href="/routines?view=exercises&amp;exercise={quote(str(next_item['app_exercise_id']), safe='')}">Next</a>
    </form>
    <section class="panel exercise-browser-card">
      <div class="panel-head"><div><h2>{html.escape(str(selected['name']))}</h2><p class="small-note">{selected_index + 1} of {len(exercises)} · <code>{html.escape(selected_id)}</code></p></div><strong>{html.escape(best_set)}</strong></div>
      <div class="exercise-browser-meta">{routine_chips}</div>
      <div class="exercise-visual-grid">
        {_exercise_media_visual(selected_id, str(selected['name']))}
        {_exercise_load_visual(selected_id, selected['max_weight'])}
      </div>
    </section>"""


def _routines_history_page(
    report_df: pd.DataFrame,
    history_df: pd.DataFrame,
    routines: list[dict[str, object]],
    message: str | None = None,
    *,
    view: str = "summary",
    selected_exercise_id: str | None = None,
) -> str:
    routine_cards: list[str] = []
    for routine in routines:
        routine_id = str(routine["routine_id"])
        exercise_rows: list[str] = []
        for exercise in routine.get("exercises", []):
            app_exercise_id = str(exercise.get("app_exercise_id") or "")
            exercise_history = _routine_exercise_history(
                history_df,
                routine_id,
                app_exercise_id,
                list(routine.get("exercises", [])),
            )
            has_history = not exercise_history.empty
            max_weight, max_reps = _historical_best_set(exercise_history)
            best_set_text = _best_set_text(max_weight, max_reps)
            optional_text = ' <span class="small-note">Optional</span>' if exercise.get("optional") else ""
            no_history = (
                '<br><span class="small-note">No assigned workout history</span>'
                if not has_history else ""
            )
            exercise_rows.append(f"""
              <tr>
                <td data-label="Exercise"><strong><a href="/routines?view=exercises&amp;exercise={quote(app_exercise_id, safe='')}">{html.escape(str(exercise.get("name") or app_exercise_id))}</a></strong>{optional_text}</td>
                <td data-label="Planned sets">{int(exercise.get("sets") or 0)}</td>
                <td data-label="Historical best set"><strong>{html.escape(best_set_text)}</strong>{no_history}</td>
              </tr>""")

        routine_history = (
            history_df[
                history_df.get("Routine_ID", pd.Series("", index=history_df.index))
                .fillna("")
                .astype(str)
                .eq(routine_id)
            ]
            if not history_df.empty else history_df
        )
        workout_count = (
            int(routine_history["Activity_ID"].nunique())
            if "Activity_ID" in routine_history.columns else 0
        )
        workout_label = f"{workout_count} assigned workout{'s' if workout_count != 1 else ''}"
        routine_cards.append(f"""
        <section class="panel routine-history-card">
          <div class="panel-head">
            <div>
              <h2>{html.escape(str(routine["name"]))}</h2>
              <p class="small-note">Current revision {int(routine["revision"])} · {html.escape(workout_label)}</p>
            </div>
          </div>
          <div class="table-scroll">
            <table class="mappings-table browse-table">
              <thead><tr><th>Exercise</th><th>Planned sets</th><th>Historical best set</th></tr></thead>
              <tbody>{''.join(exercise_rows)}</tbody>
            </table>
          </div>
        </section>""")

    summary_body = "".join(routine_cards) or (
        '<div class="empty-state">No routines exist yet. Create one in Settings.</div>'
    )
    is_browser = view == "exercises"
    switch = f"""
    <nav class="routine-view-switch" aria-label="Routine views" style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:18px;">
      <a class="button-link ghost-button" href="/routines"{' aria-current="page"' if not is_browser else ''}>Routine overview</a>
      <a class="button-link ghost-button" href="/routines?view=exercises"{' aria-current="page"' if is_browser else ''}>Exercise browser</a>
    </nav>"""
    body = switch + (
        _exercise_browser(history_df, routines, selected_exercise_id)
        if is_browser else summary_body
    )
    return _page_shell(
        "routines",
        report_df,
        "Routines",
        "See each current routine's highest recorded weight and the most reps completed at that weight.",
        body,
        message=message,
    )


_BODY_REGION_NAMES = {
    "shoulders-front": "Front shoulders",
    "chest": "Chest",
    "arms-front": "Front arms",
    "core": "Core",
    "quads": "Front legs",
    "calves-front": "Front lower legs",
    "shoulders-back": "Rear shoulders",
    "upper-back": "Upper back",
    "lats": "Lats",
    "arms-back": "Back arms",
    "lower-back": "Lower back",
    "glutes": "Glutes",
    "hamstrings": "Back legs",
    "calves-back": "Calves",
}

_BODY_REGION_SHAPES = {
    "front": {
        "shoulders-front": '<ellipse cx="324" cy="335" rx="82" ry="91"/><ellipse cx="700" cy="335" rx="82" ry="91"/>',
        "chest": '<path d="M338 354 Q420 310 500 356 L496 506 Q406 526 330 459 Z"/><path d="M524 356 Q604 310 686 354 L694 459 Q618 526 528 506 Z"/>',
        "arms-front": '<path d="M252 373 Q304 389 315 467 L292 624 Q245 642 218 590 L222 433 Z"/><path d="M189 600 Q245 605 275 651 L218 866 Q157 881 132 823 Z"/><path d="M772 373 Q720 389 709 467 L732 624 Q779 642 806 590 L802 433 Z"/><path d="M835 600 Q779 605 749 651 L806 866 Q867 881 892 823 Z"/>',
        "core": '<path d="M384 505 Q512 536 640 505 L627 810 Q512 851 397 810 Z"/>',
        "quads": '<path d="M353 810 Q426 768 492 833 L477 1112 Q410 1160 350 1086 Z"/><path d="M671 810 Q598 768 532 833 L547 1112 Q614 1160 674 1086 Z"/>',
        "calves-front": '<path d="M365 1112 Q423 1080 472 1132 L456 1409 Q404 1450 369 1387 Z"/><path d="M659 1112 Q601 1080 552 1132 L568 1409 Q620 1450 655 1387 Z"/>',
    },
    "back": {
        "shoulders-back": '<ellipse cx="326" cy="334" rx="84" ry="92"/><ellipse cx="698" cy="334" rx="84" ry="92"/>',
        "upper-back": '<path d="M350 306 Q512 226 674 306 L635 561 Q512 612 389 561 Z"/>',
        "lats": '<path d="M334 447 Q418 470 493 543 L476 792 Q384 750 338 646 Z"/><path d="M690 447 Q606 470 531 543 L548 792 Q640 750 686 646 Z"/>',
        "arms-back": '<path d="M251 375 Q304 389 315 474 L289 629 Q240 644 215 589 L220 433 Z"/><path d="M184 603 Q238 603 272 650 L213 861 Q153 875 128 815 Z"/><path d="M773 375 Q720 389 709 474 L735 629 Q784 644 809 589 L804 433 Z"/><path d="M840 603 Q786 603 752 650 L811 861 Q871 875 896 815 Z"/>',
        "lower-back": '<path d="M421 596 Q512 623 603 596 L625 790 Q512 842 399 790 Z"/>',
        "glutes": '<ellipse cx="421" cy="819" rx="102" ry="112"/><ellipse cx="603" cy="819" rx="102" ry="112"/>',
        "hamstrings": '<path d="M351 891 Q420 846 492 897 L474 1127 Q404 1161 354 1098 Z"/><path d="M673 891 Q604 846 532 897 L550 1127 Q620 1161 670 1098 Z"/>',
        "calves-back": '<path d="M360 1112 Q423 1076 474 1140 L452 1391 Q402 1430 365 1368 Z"/><path d="M664 1112 Q601 1076 550 1140 L572 1391 Q622 1430 659 1368 Z"/>',
    },
}

_BODY_REGION_LABEL_POSITIONS = {
    "front": {
        "shoulders-front": [(324, 348), (700, 348)], "chest": [(512, 427)],
        "arms-front": [(258, 514), (766, 514)], "core": [(512, 659)],
        "quads": [(420, 954), (604, 954)], "calves-front": [(415, 1260), (609, 1260)],
    },
    "back": {
        "shoulders-back": [(326, 350), (698, 350)], "upper-back": [(512, 416)],
        "lats": [(402, 612), (622, 612)], "arms-back": [(256, 514), (768, 514)],
        "lower-back": [(512, 704)], "glutes": [(421, 833), (603, 833)],
        "hamstrings": [(420, 1000), (604, 1000)], "calves-back": [(414, 1260), (610, 1260)],
    },
}

_BODY_REGION_VIEWBOXES = {
    "shoulders-front": "190 220 644 310", "chest": "275 275 474 290",
    "arms-front": "90 320 844 570", "core": "325 455 374 410",
    "quads": "300 750 424 430", "calves-front": "305 1050 414 430",
    "shoulders-back": "190 220 644 310", "upper-back": "300 220 424 410",
    "lats": "285 390 454 450", "arms-back": "85 320 854 570",
    "lower-back": "350 535 324 330", "glutes": "280 680 464 300",
    "hamstrings": "300 820 424 380", "calves-back": "305 1050 414 420",
}


def _muscle_body_region(muscle: object) -> str | None:
    name = str(muscle).casefold()
    if "pectoralis" in name:
        return "chest"
    if "posterior deltoid" in name:
        return "shoulders-back"
    if "deltoid" in name or "supraspinatus" in name:
        return "shoulders-front"
    if "triceps" in name or "anconeus" in name:
        return "arms-back"
    if any(value in name for value in ("biceps brachii", "brachialis", "brachioradialis", "coracobrachialis", "forearm")):
        return "arms-front"
    if any(value in name for value in ("rectus abdominis", "oblique", "serratus")):
        return "core"
    if "latissimus" in name or "teres major" in name:
        return "lats"
    if "trapezius" in name or "rhomboid" in name:
        return "upper-back"
    if "erector spinae" in name:
        return "lower-back"
    if "gluteus" in name:
        return "glutes"
    if any(value in name for value in ("biceps femoris", "semitendinosus", "semimembranosus")):
        return "hamstrings"
    if any(value in name for value in ("quadriceps", "vastus", "rectus femoris", "adductor", "gracilis", "sartorius")):
        return "quads"
    if any(value in name for value in ("gastrocnemius", "soleus", "peroneus", "tibialis")):
        return "calves-back" if "gastrocnemius" in name or "soleus" in name else "calves-front"
    return None


def _body_region_metrics(rows: object) -> tuple[dict[str, dict[str, object]], list[dict[str, object]]]:
    regions: dict[str, dict[str, object]] = {}
    unplaced: list[dict[str, object]] = []
    for row in rows if isinstance(rows, list) else []:
        region = _muscle_body_region(row.get("muscle_group"))
        if region is None:
            unplaced.append(row)
            continue
        values = regions.setdefault(region, {"set_count": 0, "muscles": []})
        values["set_count"] = max(int(values["set_count"]), int(row.get("total_sets", 0)))
        values["muscles"].append(row)
    return regions, unplaced


def _muscle_heat_color(set_count: int, max_sets: int) -> str:
    ratio = min(max(int(set_count), 0) / max(int(max_sets), 1), 1.0)
    start = (255, 255, 255)
    end = (248, 81, 73)
    rgb = tuple(int(source + ((target - source) * ratio)) for source, target in zip(start, end))
    return "#" + "".join(f"{value:02x}" for value in rgb)


def _anatomy_tint_matrix(color: str) -> str:
    red, green, blue = (int(color[index:index + 2], 16) / 255 for index in (1, 3, 5))
    luminance = (0.2126, 0.7152, 0.0722)
    rows = [
        [coefficient * channel for coefficient in luminance]
        for channel in (red, green, blue)
    ]
    return " ".join(
        f"{row[0]:.5f} {row[1]:.5f} {row[2]:.5f} 0 0"
        for row in rows
    ) + " 0 0 0 1 0"


def _body_map_svg(
    regions: dict[str, dict[str, object]],
    side: str,
    max_sets: int,
    map_id: str,
) -> str:
    asset_url = f"/assets/anatomy-muscles-{side}.png"
    definitions = []
    zones = []
    for region, shapes in _BODY_REGION_SHAPES[side].items():
        values = regions.get(region, {"set_count": 0, "muscles": []})
        set_count = int(values["set_count"])
        heat_color = _muscle_heat_color(set_count, max_sets)
        heat_ratio = min(set_count / max(max_sets, 1), 1.0)
        text_color = "#ffffff" if heat_ratio >= 0.48 else "#24292f"
        display_name = _BODY_REGION_NAMES[region]
        details = [
            f"{row['muscle_group']}: {row['primary_sets']} primary, {row['secondary_sets']} secondary"
            for row in values["muscles"]
        ]
        tooltip = html.escape("\n".join([f"{display_name}: {set_count} sets", *details]))
        count_text = "".join(
            f'<text x="{x}" y="{y}" fill="{text_color}" font-size="36" font-weight="800" text-anchor="middle">{set_count}</text>'
            for x, y in _BODY_REGION_LABEL_POSITIONS[side][region]
        ) if set_count else ""
        tinted_image = ""
        if set_count:
            clip_id = f"weekly-region-{map_id}-{side}-{region}"
            filter_id = f"weekly-tint-{map_id}-{side}-{region}"
            definitions.append(
                f'<clipPath id="{clip_id}">{shapes}</clipPath>'
                f'<filter id="{filter_id}" color-interpolation-filters="sRGB">'
                f'<feColorMatrix type="matrix" values="{_anatomy_tint_matrix(heat_color)}"/>'
                f'</filter>'
            )
            tinted_image = (
                f'<image class="muscle-zone-image" href="{asset_url}" width="1024" height="1536" '
                f'preserveAspectRatio="none" clip-path="url(#{clip_id})" filter="url(#{filter_id})"/>'
            )
        zones.append(
            f'<g class="muscle-zone" data-region="{region}" aria-label="{html.escape(display_name)}: {set_count} sets">'
            f'<title>{tooltip}</title>{tinted_image}<g class="muscle-zone-hit">{shapes}</g>{count_text}</g>'
        )
    return f"""
      <figure class="muscle-body-view">
        <div class="realistic-muscle-map">
          <img class="anatomy-base" src="{asset_url}" alt="" aria-hidden="true">
          <svg viewBox="0 0 1024 1536" role="img" aria-label="{side.title()} body muscle set heatmap">
            <defs>{''.join(definitions)}</defs>
            {''.join(zones)}
          </svg>
        </div>
        <figcaption>{side}</figcaption>
      </figure>"""


def _muscle_visual_card(title: str, subtitle: str, item: dict[str, object] | None) -> str:
    rows = (item or {}).get("muscle_groups", [])
    regions, unplaced = _body_region_metrics(rows)
    max_sets = max((int(value["set_count"]) for value in regions.values()), default=1)
    label_rows = (item or {}).get("general_labels", [])
    label_chips = "".join(
        f'<span class="muscle-label-chip">{html.escape(str(row["label"]))}: {int(row["set_count"])} sets</span>'
        for row in label_rows
    )
    exact_summary = "".join(
        f'<li>{html.escape(str(row["muscle_group"]))}: {int(row["primary_sets"])} primary, '
        f'{int(row["secondary_sets"])} secondary sets</li>'
        for row in rows
    )
    unplaced_note = (
        f'<p class="small-note">{len(unplaced)} mapped muscle(s) are listed in the accessible summary but have no silhouette region.</p>'
        if unplaced else ""
    )
    unmapped = int((item or {}).get("unmapped_set_count", 0))
    unmapped_note = f'<p class="small-note">{unmapped} set(s) are not categorized.</p>' if unmapped else ""
    map_id = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-") or "muscle-map"
    return f"""
      <div class="muscle-visual-card">
        <h3>{html.escape(title)}</h3>
        <p class="small-note">{html.escape(subtitle)}</p>
        <div class="muscle-body-map">
          {_body_map_svg(regions, "front", max_sets, map_id)}
          {_body_map_svg(regions, "back", max_sets, map_id)}
        </div>
        <div class="muscle-map-legend"><span>Fewer sets</span><i class="muscle-map-gradient"></i><span>More sets</span></div>
        {f'<h3 style="margin-top:16px;">General labels</h3><div class="muscle-label-chips">{label_chips}</div>' if label_chips else ''}
        <ul class="sr-only">{exact_summary}</ul>
        {unplaced_note}{unmapped_note}
      </div>"""


def _week_start(value: object) -> date:
    selected = pd.Timestamp(value).date()
    return selected - pd.Timedelta(days=selected.weekday())


def _weekly_muscle_metrics_panel(
    report_df: pd.DataFrame,
    selected_week_start: date | None,
    muscle_mappings: dict[str, dict[str, object]],
) -> str:
    if report_df.empty:
        return ""
    metrics = compute_muscle_group_metrics(report_df, muscle_mappings)
    selected_start = selected_week_start or _week_start(report_df["Date"].max())
    return _weekly_muscle_metrics_panel_from_metrics(metrics, selected_start)


def _weekly_muscle_metrics_panel_from_metrics(
    metrics: dict[str, object],
    selected_start: date,
) -> str:
    week = next(
        (
            item for item in metrics.get("weeks", [])
            if isinstance(item, dict) and item.get("week_start") == selected_start.isoformat()
        ),
        None,
    )
    subtitle = (
        f"{week['week_start']} to {week['week_end']}" if week
        else f"{selected_start.isoformat()} to {(selected_start + pd.Timedelta(days=6)).isoformat()}"
    )
    return f"""
    <section class="panel">
      <div class="panel-head"><h2>Weekly muscle-group sets</h2><span>Recorded sets, without fractional weighting</span></div>
      {_muscle_visual_card("Selected week", subtitle, week)}
    </section>"""


def _rest_timer_color(score: object) -> str:
    value = min(100, max(0, int(score or 0)))
    if value <= 50:
        ratio = value / 50
        start, end = (248, 81, 73), (210, 153, 34)
    else:
        ratio = (value - 50) / 50
        start, end = (210, 153, 34), (63, 185, 80)
    rgb = tuple(round(source + ((target - source) * ratio)) for source, target in zip(start, end))
    return "#" + "".join(f"{channel:02x}" for channel in rgb)


def _rest_timer_side(region: str | None) -> str | None:
    if region in _BODY_REGION_SHAPES["front"]:
        return "front"
    if region in _BODY_REGION_SHAPES["back"]:
        return "back"
    return None


def _rest_body_map_svg(
    region_timers: dict[str, list[dict[str, object]]],
    side: str,
    map_id: str,
    selected_muscle: str,
) -> str:
    asset_url = f"/assets/anatomy-muscles-{side}.png"
    definitions = []
    zones = []
    for region, shapes in _BODY_REGION_SHAPES[side].items():
        timers = sorted(
            region_timers.get(region, []),
            key=lambda item: (int(item.get("score", 100)), str(item.get("muscle_group", "")).casefold()),
        )
        representative = timers[0] if timers else None
        if representative:
            muscle = str(representative["muscle_group"])
            score = int(representative["score"])
            color = _rest_timer_color(score)
            details = ", ".join(
                f"{item['muscle_group']} {int(item['score'])}%" for item in timers
            )
            selected = " is-selected" if muscle == selected_muscle else ""
            clip_id = f"rest-region-{map_id}-{side}-{region}"
            filter_id = f"rest-tint-{map_id}-{side}-{region}"
            definitions.append(
                f'<clipPath id="{clip_id}">{shapes}</clipPath>'
                f'<filter id="{filter_id}" color-interpolation-filters="sRGB">'
                f'<feColorMatrix type="matrix" values="{_anatomy_tint_matrix(color)}"/>'
                f'</filter>'
            )
            count_text = "".join(
                f'<text x="{x}" y="{y}" fill="#ffffff" font-size="34" font-weight="800" text-anchor="middle">{score}%</text>'
                for x, y in _BODY_REGION_LABEL_POSITIONS[side][region]
            )
            zones.append(
                f'<a href="#muscle-rest-inspector" class="muscle-rest-zone{selected}" '
                f'data-rest-muscle="{html.escape(muscle, quote=True)}" aria-label="{html.escape(muscle)}: {score}% rest timer">'
                f'<title>{html.escape(details)}</title>'
                f'<image class="muscle-rest-zone-image" href="{asset_url}" width="1024" height="1536" '
                f'preserveAspectRatio="none" clip-path="url(#{clip_id})" filter="url(#{filter_id})"/>'
                f'<g class="muscle-rest-zone-hit">{shapes}</g>{count_text}</a>'
            )
    return f"""
      <figure class="muscle-body-view">
        <div class="realistic-muscle-map">
          <img class="anatomy-base muscle-rest-anatomy-base" src="{asset_url}" alt="" aria-hidden="true">
          <svg viewBox="0 0 1024 1536" role="img" aria-label="{side.title()} body muscle rest timers">
            <defs>
              {''.join(definitions)}
            </defs>
            {''.join(zones)}
          </svg>
        </div>
        <figcaption>{side}</figcaption>
      </figure>"""


def _rest_time_label(value: object) -> str:
    if not value:
        return "No recorded exposure"
    try:
        return pd.Timestamp(value).strftime("%a %d %b, %H:%M")
    except (TypeError, ValueError):
        return str(value)


def _overview_muscle_rest_timers(
    history: pd.DataFrame,
    muscle_mappings: dict[str, dict[str, object]],
    selected_activity_date: str | None = None,
) -> dict[str, object]:
    snapshot_time = None
    snapshot_date = None
    try:
        snapshot_date = date.fromisoformat(str(selected_activity_date)) if selected_activity_date else None
    except ValueError:
        snapshot_date = None

    if snapshot_date and not history.empty:
        date_source = history.get("Date", history.get("Workout_Start_Time", pd.Series(dtype=object)))
        normalized_dates = pd.to_datetime(date_source, errors="coerce").dt.date
        selected_rows = history[normalized_dates == snapshot_date]
        if not selected_rows.empty:
            time_source = selected_rows.get(
                "Workout_Start_Time",
                selected_rows.get("Date", pd.Series(dtype=object)),
            )
            timestamps = pd.to_datetime(time_source, errors="coerce").dropna()
            if not timestamps.empty:
                snapshot_time = pd.Timestamp(timestamps.max()).to_pydatetime()

    result = compute_muscle_rest_timers(
        history,
        muscle_mappings,
        as_of=snapshot_time,
    )
    if snapshot_time is not None:
        current_snapshot = compute_muscle_rest_timers(history, muscle_mappings)
        current_snapshot.update({
            "historical": False,
            "snapshot_date": None,
            "snapshot_label": "Current recovery",
        })
        result.update({
            "historical": True,
            "snapshot_date": snapshot_date.isoformat() if snapshot_date else None,
            "snapshot_label": f"After final workout · {pd.Timestamp(snapshot_time).strftime('%Y-%m-%d %H:%M')}",
            "current_snapshot": current_snapshot,
        })
    else:
        result.update({
            "historical": False,
            "snapshot_date": None,
            "snapshot_label": "Current recovery",
        })
    return result


def _muscle_rest_timer_panel(timers: dict[str, object] | None) -> str:
    raw_items = (timers or {}).get("items", [])
    if not isinstance(raw_items, list) or not raw_items:
        return ""
    items: list[dict[str, object]] = []
    region_timers: dict[str, list[dict[str, object]]] = {}
    for raw_item in raw_items:
        if not isinstance(raw_item, dict) or not raw_item.get("muscle_group"):
            continue
        item = dict(raw_item)
        region = _muscle_body_region(item["muscle_group"])
        side = _rest_timer_side(region)
        score = min(100, max(0, int(item.get("score", 100))))
        color = _rest_timer_color(score)
        item.update({
            "score": score,
            "region": region,
            "side": side,
            "color": color,
            "tint_matrix": _anatomy_tint_matrix(color),
            "view_box": _BODY_REGION_VIEWBOXES.get(str(region), "300 300 424 424"),
            "preview_shapes": _BODY_REGION_SHAPES.get(str(side), {}).get(str(region), '<ellipse cx="512" cy="512" rx="150" ry="100"/>'),
            "last_label": _rest_time_label(item.get("last_exposure_at")),
            "ready_label": _rest_time_label(item.get("ready_at")) if item.get("ready_at") else "Interval elapsed",
            "remaining_label": (
                "Interval elapsed"
                if score >= 100
                else f"{float(item.get('hours_remaining', 0)):g} h remaining"
            ),
            "source_label": (
                f"{item.get('source_exercise')} · {item.get('exposure')}"
                if item.get("source_exercise") and item.get("exposure")
                else "No recorded exposure"
            ),
            "timer_label": (
                f"Linear · {int(item['target_hours'])} hours"
                if item.get("target_hours") else "No active interval"
            ),
        })
        items.append(item)
        if region:
            region_timers.setdefault(region, []).append(item)
    if not items:
        return ""
    items.sort(key=lambda item: (int(item["score"]), str(item["muscle_group"]).casefold()))
    selected = items[0]
    options = "".join(
        f'<option value="{html.escape(str(item["muscle_group"]), quote=True)}"'
        f'{" selected" if item is selected else ""}>{html.escape(str(item["muscle_group"]))} · {int(item["score"])}%</option>'
        for item in items
    )
    payload = json.dumps(items, ensure_ascii=True, separators=(",", ":"))
    payload = payload.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    selected_score = int(selected["score"])
    selected_color = str(selected["color"])
    selected_name = str(selected["muscle_group"])
    historical = bool((timers or {}).get("historical"))
    snapshot_label = str((timers or {}).get("snapshot_label") or "Current recovery")
    map_id = "muscle-rest-timers"
    return f"""
    <section class="panel" id="muscle-rest-timers" data-recovery-snapshot="{'historical' if historical else 'current'}">
      <div class="panel-head"><h2>Muscle rest timers</h2><span>{html.escape(snapshot_label)}</span></div>
      <p class="small-note">Separate from weekly set volume. Linear rest intervals derived only from completed lifting sets. This is a timer, not a measurement of biological regeneration.</p>
      <div class="muscle-rest-layout">
        <div class="muscle-rest-map-card">
          <div class="panel-head"><h3>Recovery map</h3><span>Select a mapped muscle</span></div>
          <div class="muscle-rest-body-map">
            {_rest_body_map_svg(region_timers, "front", map_id, selected_name)}
            {_rest_body_map_svg(region_timers, "back", map_id, selected_name)}
          </div>
          <div class="muscle-rest-legend">
            <span><i style="background:#f85149"></i>Just trained</span>
            <span><i style="background:#d29922"></i>Recovering</span>
            <span><i style="background:#3fb950"></i>Interval elapsed</span>
          </div>
        </div>
        <aside class="muscle-rest-inspector" id="muscle-rest-inspector" aria-live="polite">
          <label for="muscle_rest_selection">Selected muscle</label>
          <select id="muscle_rest_selection" data-rest-select>{options}</select>
          <div class="muscle-rest-frame">
            <svg data-rest-preview viewBox="{selected['view_box']}" role="img" aria-label="{html.escape(selected_name)} muscle region">
              <defs>
                <clipPath id="muscle-rest-preview-clip"><g data-rest-preview-shape>{selected['preview_shapes']}</g></clipPath>
                <filter id="muscle-rest-preview-tint" color-interpolation-filters="sRGB"><feColorMatrix data-rest-preview-matrix type="matrix" values="{selected['tint_matrix']}"/></filter>
              </defs>
              <image class="muscle-rest-preview-base" data-rest-preview-base href="/assets/anatomy-muscles-{selected['side']}.png" width="1024" height="1536" preserveAspectRatio="none"/>
              <image class="muscle-rest-preview-image" data-rest-preview-image href="/assets/anatomy-muscles-{selected['side']}.png" width="1024" height="1536" preserveAspectRatio="none" clip-path="url(#muscle-rest-preview-clip)" filter="url(#muscle-rest-preview-tint)"/>
            </svg>
          </div>
          <div class="muscle-rest-score"><strong data-rest-score>{selected_score}%</strong><span data-rest-remaining>{html.escape(str(selected['remaining_label']))}</span></div>
          <div class="muscle-rest-progress" role="progressbar" aria-label="{html.escape(selected_name)} rest timer" aria-valuemin="0" aria-valuemax="100" aria-valuenow="{selected_score}">
            <i data-rest-fill style="width:{selected_score}%;background:{selected_color}"></i><b data-rest-marker style="left:{selected_score}%;background:{selected_color}"></b>
          </div>
          <div class="muscle-rest-ticks"><span>Just trained</span><span data-rest-mid>{int(selected.get('target_hours') or 0) // 2} h</span><span data-rest-end>{int(selected.get('target_hours') or 0)} h</span></div>
          <dl class="muscle-rest-facts">
            <div><dt>Governing exposure</dt><dd data-rest-source>{html.escape(str(selected['source_label']))}</dd></div>
            <div><dt>Recorded at</dt><dd data-rest-last>{html.escape(str(selected['last_label']))}</dd></div>
            <div><dt>Timer model</dt><dd data-rest-model>{html.escape(str(selected['timer_label']))}</dd></div>
            <div><dt>Reaches 100%</dt><dd data-rest-ready>{html.escape(str(selected['ready_label']))}</dd></div>
          </dl>
        </aside>
      </div>
      <script>
      (() => {{
        const root = document.getElementById('muscle-rest-timers');
        if (!root) return;
        const items = {payload};
        const byName = new Map(items.map((item) => [item.muscle_group, item]));
        const select = root.querySelector('[data-rest-select]');
        const preview = root.querySelector('[data-rest-preview]');
        const previewShape = root.querySelector('[data-rest-preview-shape]');
        const previewBase = root.querySelector('[data-rest-preview-base]');
        const previewImage = root.querySelector('[data-rest-preview-image]');
        const previewMatrix = root.querySelector('[data-rest-preview-matrix]');
        const score = root.querySelector('[data-rest-score]');
        const remaining = root.querySelector('[data-rest-remaining]');
        const fill = root.querySelector('[data-rest-fill]');
        const marker = root.querySelector('[data-rest-marker]');
        const progress = root.querySelector('.muscle-rest-progress');
        const source = root.querySelector('[data-rest-source]');
        const last = root.querySelector('[data-rest-last]');
        const model = root.querySelector('[data-rest-model]');
        const ready = root.querySelector('[data-rest-ready]');
        const mid = root.querySelector('[data-rest-mid]');
        const end = root.querySelector('[data-rest-end]');
        function update(name) {{
          const item = byName.get(name);
          if (!item) return;
          select.value = name;
          score.textContent = `${{item.score}}%`;
          remaining.textContent = item.remaining_label;
          fill.style.width = `${{item.score}}%`;
          fill.style.background = item.color;
          marker.style.left = `${{item.score}}%`;
          marker.style.background = item.color;
          progress.setAttribute('aria-valuenow', String(item.score));
          progress.setAttribute('aria-label', `${{name}} rest timer`);
          preview.setAttribute('viewBox', item.view_box);
          preview.setAttribute('aria-label', `${{name}} muscle region`);
          previewShape.innerHTML = item.preview_shapes;
          const anatomyUrl = `/assets/anatomy-muscles-${{item.side}}.png`;
          previewBase.setAttribute('href', anatomyUrl);
          previewImage.setAttribute('href', anatomyUrl);
          previewMatrix.setAttribute('values', item.tint_matrix);
          source.textContent = item.source_label;
          last.textContent = item.last_label;
          model.textContent = item.timer_label;
          ready.textContent = item.ready_label;
          mid.textContent = item.target_hours ? `${{item.target_hours / 2}} h` : '—';
          end.textContent = item.target_hours ? `${{item.target_hours}} h` : '—';
          root.querySelectorAll('[data-rest-muscle]').forEach((zone) => {{
            zone.classList.toggle('is-selected', zone.dataset.restMuscle === name);
          }});
        }}
        select.addEventListener('change', () => update(select.value));
        root.querySelectorAll('[data-rest-muscle]').forEach((zone) => {{
          zone.addEventListener('click', (event) => {{ event.preventDefault(); update(zone.dataset.restMuscle); }});
        }});
      }})();
      </script>
    </section>"""


def _daily_training_panel(report_df: pd.DataFrame, selected_date: date | None) -> str:
    if selected_date is None:
        return ""

    selected_rows = report_df.iloc[0:0]
    if not report_df.empty and "Date" in report_df.columns:
        normalized_dates = pd.to_datetime(report_df["Date"], errors="coerce").dt.date
        selected_rows = report_df[normalized_dates == selected_date]

    if selected_rows.empty:
        content = '<div class="empty-state">No training was recorded on this day.</div>'
    else:
        sessions: list[str] = []
        for activity_id, activity_rows in selected_rows.groupby("Activity_ID", sort=False):
            workout_name = str(activity_rows.get("Workout_Name", pd.Series(["Workout"])).iloc[0])
            exercise_rows = "".join(
                "<tr>"
                f'<td data-label="Exercise">{html.escape(str(row.get("Exercise", "")))}</td>'
                f'<td data-label="Performed sets">{html.escape(str(row.get("Performed_Sets_Log", "")))}</td>'
                f'<td data-label="Next target">{html.escape(str(row.get("Action_Plan", "")))}</td>'
                "</tr>"
                for _, row in activity_rows.iterrows()
            )
            activity_value = html.escape(str(activity_id))
            sessions.append(f"""
            <section class="daily-training-session">
              <div class="panel-head">
                <h3>{html.escape(workout_name)}</h3>
                <a class="button-link ghost-button" href="/browse?activity_id={quote(str(activity_id), safe='')}">Open workout</a>
              </div>
              <table class="mappings-table browse-table">
                <thead><tr><th>Exercise</th><th>Performed sets</th><th>Next target</th></tr></thead>
                <tbody>{exercise_rows}</tbody>
              </table>
              <span class="sr-only">Activity {activity_value}</span>
            </section>""")
        content = "".join(sessions)

    return f"""
    <section class="panel" id="selected-training-day">
      <div class="panel-head">
        <h2>Training on {selected_date.isoformat()}</h2>
        <span>Day details</span>
      </div>
      {content}
    </section>"""


def _other_activities_panel(
    activities: list[dict[str, object]] | None,
    error: str | None = None,
) -> str:
    def display_number(value: object) -> str:
        return f"{value:g}" if type(value) in (int, float) else str(value)

    if activities is None and not error:
        return ""
    non_strength = [
        activity for activity in (activities or [])
        if not str(activity.get("activity_type") or "").casefold().startswith("strength")
    ]
    rows = []
    for activity in non_strength:
        activity_type = str(activity.get("activity_type") or "other").replace("_", " ").title()
        started_at = str(activity.get("started_at") or "Unknown time")
        duration = activity.get("duration_minutes")
        distance = activity.get("distance_km")
        average_hr = activity.get("average_heart_rate_bpm")
        max_hr = activity.get("max_heart_rate_bpm")
        details = []
        if duration is not None:
            details.append(f"{display_number(duration)} min")
        if distance is not None:
            details.append(f"{display_number(distance)} km")
        if activity.get("calories") is not None:
            details.append(f"{display_number(activity['calories'])} kcal")
        if average_hr is not None or max_hr is not None:
            average_label = display_number(average_hr) if average_hr is not None else "—"
            max_label = display_number(max_hr) if max_hr is not None else "—"
            details.append(f"{average_label} avg / {max_label} max bpm")
        effects = []
        if activity.get("aerobic_training_effect") is not None:
            effects.append(f"Aerobic {display_number(activity['aerobic_training_effect'])}")
        if activity.get("anaerobic_training_effect") is not None:
            effects.append(f"Anaerobic {display_number(activity['anaerobic_training_effect'])}")
        if activity.get("training_load") is not None:
            effects.append(f"Load {display_number(activity['training_load'])}")
        rows.append(
            "<tr>"
            f'<td data-label="Activity"><strong>{html.escape(str(activity.get("name") or "Garmin activity"))}</strong>'
            f'<br><span class="small-note">{html.escape(activity_type)}</span></td>'
            f'<td data-label="When">{html.escape(started_at)}</td>'
            f'<td data-label="Effort">{html.escape(" · ".join(details) or "No effort details")}</td>'
            f'<td data-label="Training effect">{html.escape(" · ".join(effects) or "Not reported")}</td>'
            "</tr>"
        )
    if rows:
        content = f"""
        <table class="mappings-table browse-table">
          <thead><tr><th>Activity</th><th>When</th><th>Effort</th><th>Training effect</th></tr></thead>
          <tbody>{''.join(rows)}</tbody>
        </table>"""
    elif error:
        content = f'<div class="empty-state">Could not load other Garmin activities: {html.escape(error)}</div>'
    else:
        content = '<div class="empty-state">No non-strength Garmin activities were found in the last 14 days.</div>'
    return f"""
    <section class="panel" id="other-garmin-activities">
      <div class="panel-head">
        <h2>Other Garmin activities</h2>
        <span>Recovery and planning context only</span>
      </div>
      <p class="small-note">Kept separate from lifting history, volume, progression, routines, and workout counts.</p>
      {content}
    </section>"""


def _training_page(
    report_df: pd.DataFrame,
    selected_activity_id: str | None,
    message: str | None = None,
    *,
    view: str,
    selected_group: str | None = None,
    selected_routine_id: str | None = None,
    selected_week_start: str | None = None,
    selected_activity_date: str | None = None,
    muscle_mappings: dict[str, dict[str, object]] | None = None,
    routines: list[dict[str, object]] | None = None,
    routine_reference: dict[str, object] | None = None,
    other_activities: list[dict[str, object]] | None = None,
    other_activities_error: str | None = None,
    muscle_timers: dict[str, object] | None = None,
) -> str:
    template_groups = _workout_template_groups(report_df)
    active_group = next(
        (group for group in template_groups if group["value"] == selected_group),
        None,
    )
    filtered_report_df = report_df
    if active_group is not None:
        activity_ids = report_df["Activity_ID"].astype(str)
        filtered_report_df = report_df[activity_ids.isin(active_group["activity_ids"])]

    routine_list = routines or []
    active_routine = next(
        (routine for routine in routine_list if str(routine["routine_id"]) == str(selected_routine_id or "")),
        None,
    )
    progress_report_df = filtered_report_df
    if active_routine is not None:
        if "Routine_ID" in progress_report_df.columns:
            progress_report_df = progress_report_df[
                progress_report_df["Routine_ID"].fillna("").astype(str) == str(active_routine["routine_id"])
            ]
        else:
            progress_report_df = progress_report_df.iloc[0:0]

    available_week_starts = sorted(
        {_week_start(value) for value in progress_report_df.get("Date", pd.Series(dtype=object)).dropna()},
    )
    requested_week_start = None
    try:
        candidate_week_start = date.fromisoformat(str(selected_week_start)) if selected_week_start else None
        if candidate_week_start in available_week_starts:
            requested_week_start = candidate_week_start
    except ValueError:
        pass
    active_week_start = requested_week_start or (available_week_starts[-1] if available_week_starts else None)

    active_activity_date = None
    try:
        active_activity_date = date.fromisoformat(str(selected_activity_date)) if selected_activity_date else None
    except ValueError:
        pass

    selected_df = _selected_session(filtered_report_df, selected_activity_id)
    selected_workout_name = str(selected_df["Workout_Name"].iloc[0]) if not selected_df.empty else ""
    selected_date = _format_date(selected_df["Date"].iloc[0]) if not selected_df.empty else "No session selected"
    routine_difference_panel = ""
    if routine_reference:
        routine_kind = "Assigned routine" if routine_reference.get("assigned") else "Planned routine"
        routine_difference_panel = f"""
        <section class="panel">
          <div class="panel-head"><h2>Routine differences</h2><span>{html.escape(routine_kind)} · {html.escape(str(routine_reference['name']))} rev {routine_reference['revision']}</span></div>
          {_routine_difference_html(routine_reference['difference'], 'Workout difference', differences_only=True)}
        </section>"""

    session_options = _session_options(filtered_report_df)
    session_markup = ""
    if session_options:
        selected_value = str(selected_df["Activity_ID"].iloc[0]) if not selected_df.empty else session_options[0]["value"]
        session_markup = "\n".join(
            f'<option value="{html.escape(option["value"])}"{" selected" if option["value"] == selected_value else ""}>{html.escape(option["label"])}</option>'
            for option in session_options
        )

    rows_html = ""
    copy_controls = ""
    history_export_controls = ""
    if not report_df.empty:
        history_export_controls = """
        <button type="button" class="ghost-button" data-copy-history>Copy whole history</button>
        <a class="button-link ghost-button" href="/export-history" download="workout-history.txt">Download whole history</a>
        <span class="small-note" data-copy-history-status role="status" aria-live="polite"></span>
        <textarea data-history-source aria-hidden="true" tabindex="-1" style="position:fixed;left:-9999px;top:0;"></textarea>
        """
    if not selected_df.empty:
        rows_html = "".join(
            f"<tr><td data-label=\"Exercise\">{html.escape(str(row['Exercise']))}</td><td data-label=\"Workout view\">{html.escape(str(row['Performed_Sets_Log']))}</td><td data-label=\"Target plan\">{html.escape(str(row['Action_Plan']))}</td></tr>"
            for _, row in selected_df.iterrows()
        )
        workout_table = _executed_workout_text_table(selected_df)
        copy_controls = f"""
        <button type="button" class="ghost-button" data-copy-workout-table>Copy workout table</button>
        <span class="small-note" data-copy-workout-status role="status" aria-live="polite"></span>
        <textarea data-workout-table-source aria-hidden="true" tabindex="-1" style="position:fixed;left:-9999px;top:0;">{html.escape(workout_table)}</textarea>
        """

    group_markup = "\n".join(
        [f'<option value=""{" selected" if active_group is None else ""}>All workout groups</option>']
        + [
            f'<option value="{html.escape(str(group["value"]))}"{" selected" if active_group is group else ""}>{html.escape(str(group["label"]))} ({len(group["activity_ids"])})</option>'
            for group in template_groups
        ]
    )
    referenced_routine_id = str((routine_reference or {}).get("routine_id") or "")
    routine_options = "".join(
        f'<option value="{html.escape(str(routine["routine_id"]))}"'
        f'{" selected" if str(routine["routine_id"]) == referenced_routine_id else ""}>'
        f'{html.escape(str(routine["name"]))} (rev {routine["revision"]})</option>'
        for routine in (routines or [])
    )
    assignment_options = "".join(
        f'<option value="{html.escape(str(routine["routine_id"]))}"'
        f'{" selected" if str(routine["routine_id"]) == referenced_routine_id else ""}>'
        f'{html.escape(str(routine["name"]))} (rev {routine["revision"]})</option>'
        for routine in routine_list
    )
    progress_routine_options = "".join(
        f'<option value="{html.escape(str(routine["routine_id"]))}"'
        f'{" selected" if active_routine is routine else ""}>'
        f'{html.escape(str(routine["name"]))}</option>'
        for routine in routine_list
    )
    routine_context = (
        f'<span class="routine-badge">Routine {html.escape(str(routine_reference["name"]))} · revision {routine_reference["revision"]}</span>'
        if routine_reference and routine_reference.get("assigned")
        else f'<span class="routine-badge">Planned with {html.escape(str(routine_reference["name"]))} · revision {routine_reference["revision"]}</span>'
        if routine_reference
        else '<span class="routine-badge routine-badge-empty">No routine assigned</span>'
    )
    assignment_label = "Change routine" if routine_reference and routine_reference.get("assigned") else "Assign routine"

    replace_confirmation = (
        f' data-current-routine="{html.escape(referenced_routine_id)}" '
        'onsubmit="return this.routine_id.value === this.dataset.currentRoutine || '
        "confirm('Replace the routine assigned to this workout?')\""
        if routine_reference and routine_reference.get("assigned") else ""
    )
    workout_body = f"""
    <section class="panel">
      <div class="panel-head">
        <div><h2>{html.escape(selected_workout_name or 'Workout')}</h2><p class="small-note">{html.escape(selected_date)}</p></div>
        {routine_context}
      </div>
      <form class="toolbar browse-toolbar" method="get" action="/browse">
        <div>
          <label for="workout_group">Workout group</label>
          <select id="workout_group" name="workout_group" onchange="this.form.submit()">{group_markup}</select>
        </div>
        <span class="toolbar-line-break" aria-hidden="true"></span>
        <div>
          <label for="activity_id">Workout session</label>
          <select id="activity_id" name="activity_id" onchange="this.form.submit()">{session_markup}</select>
        </div>
      </form>
      <div class="actions browse-actions" style="margin-bottom:14px;">
        <form method="post" action="/preview-workout">
          <input type="hidden" name="workout_name" value="{html.escape(selected_workout_name)}">
          <label for="browse_routine_id">Routine for next workout</label>
          <select id="browse_routine_id" name="routine_id" required><option value="">Choose a routine</option>{routine_options}</select>
          <button type="submit">Create next workout</button>
        </form>
        <details class="routine-assignment" data-workout-disclosure>
          <summary>{assignment_label}</summary>
          <form class="workout-disclosure-panel" method="post" action="/assign-routine"{replace_confirmation}>
            <input type="hidden" name="activity_id" value="{html.escape(str(selected_df['Activity_ID'].iloc[0])) if not selected_df.empty else ''}">
            <label for="assign_routine_id">Routine revision</label>
            <select id="assign_routine_id" name="routine_id" required><option value="">Choose a routine</option>{assignment_options}</select>
            <button type="submit"{' disabled' if selected_df.empty else ''}>{assignment_label}</button>
          </form>
        </details>
        <details class="secondary-actions" data-workout-disclosure>
          <summary>More actions</summary>
          <div class="actions workout-disclosure-panel">{copy_controls}{history_export_controls}</div>
        </details>
      </div>
      <script>
      (() => {{
        const disclosures = [...document.querySelectorAll('[data-workout-disclosure]')];
        disclosures.forEach((details) => {{
          details.addEventListener('toggle', () => {{
            if (!details.open) return;
            disclosures.forEach((other) => {{
              if (other !== details) other.open = false;
            }});
          }});
        }});
        document.addEventListener('click', (event) => {{
          disclosures.forEach((details) => {{
            if (details.open && !details.contains(event.target)) details.open = false;
          }});
        }});
        document.addEventListener('keydown', (event) => {{
          if (event.key === 'Escape') disclosures.forEach((details) => {{ details.open = false; }});
        }});
      }})();
      </script>
      <div>
        <table class="mappings-table browse-table">
          <thead>
            <tr>
              <th>Exercise</th>
              <th>Workout view</th>
              <th>Target plan</th>
            </tr>
          </thead>
          <tbody>
            {rows_html if rows_html else "<tr><td colspan='3'>No workout data available yet.</td></tr>"}
          </tbody>
        </table>
      </div>
      <script>
      (() => {{
        const button = document.querySelector('[data-copy-workout-table]');
        const source = document.querySelector('[data-workout-table-source]');
        const status = document.querySelector('[data-copy-workout-status]');
        if (!button || !source || !status) return;

        function fallbackCopy() {{
          source.focus();
          source.select();
          source.setSelectionRange(0, source.value.length);
          if (!document.execCommand('copy')) throw new Error('Copy command was rejected');
        }}

        button.addEventListener('click', async () => {{
          try {{
            if (navigator.clipboard && window.isSecureContext) {{
              await navigator.clipboard.writeText(source.value);
            }} else {{
              fallbackCopy();
            }}
            status.textContent = 'Copied to clipboard.';
          }} catch (error) {{
            try {{
              fallbackCopy();
              status.textContent = 'Copied to clipboard.';
            }} catch (fallbackError) {{
              status.textContent = 'Copy failed. Select and copy the table manually.';
              source.style.position = 'static';
              source.style.width = '100%';
              source.style.minHeight = '180px';
              source.removeAttribute('aria-hidden');
              source.focus();
              source.select();
            }}
          }}
        }});

        const historyButton = document.querySelector('[data-copy-history]');
        const historySource = document.querySelector('[data-history-source]');
        const historyStatus = document.querySelector('[data-copy-history-status]');
        if (historyButton && historySource && historyStatus) {{
          historyButton.addEventListener('click', async () => {{
            try {{
              const response = await fetch('/export-history', {{credentials: 'same-origin'}});
              if (!response.ok) throw new Error('History export failed');
              historySource.value = await response.text();
              if (navigator.clipboard && window.isSecureContext) {{
                await navigator.clipboard.writeText(historySource.value);
              }} else {{
                historySource.focus();
                historySource.select();
                historySource.setSelectionRange(0, historySource.value.length);
                if (!document.execCommand('copy')) throw new Error('Copy command was rejected');
              }}
              historyStatus.textContent = 'Whole history copied to clipboard.';
            }} catch (error) {{
              historyStatus.textContent = 'History copy failed. Download the file instead.';
            }}
          }});
        }}
      }})();
      </script>
    </section>
    {routine_difference_panel}
    """

    weekly_metrics = (
        compute_muscle_group_metrics(progress_report_df, muscle_mappings or {})
        if view == "overview" and not progress_report_df.empty else {"weeks": []}
    )
    preloaded_weeks = []
    for week_start in available_week_starts:
        week_end = week_start + pd.Timedelta(days=6)
        preloaded_weeks.append({
            "start": week_start.isoformat(),
            "end": week_end.isoformat(),
            "week_number": week_start.isocalendar().week,
            "panel": _weekly_muscle_metrics_panel_from_metrics(weekly_metrics, week_start),
        })
    active_week_index = (
        available_week_starts.index(active_week_start)
        if active_week_start in available_week_starts else 0
    )
    active_week_item = preloaded_weeks[active_week_index] if preloaded_weeks else None
    if active_week_item:
        active_week_item["panel"] = ""
    week_payload = json.dumps(preloaded_weeks, ensure_ascii=True, separators=(",", ":"))
    week_payload = week_payload.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    week_slider_markup = ""
    if active_week_item:
        first_week = preloaded_weeks[0]
        last_week = preloaded_weeks[-1]
        week_slider_markup = f"""
      <div class="overview-week-picker">
        <label class="overview-week-label" for="week_start_slider">Week
          <output for="week_start_slider" data-week-output>Week {active_week_item['week_number']} · {active_week_item['start']} to {active_week_item['end']}</output>
        </label>
        <input class="overview-week-slider" id="week_start_slider" type="range" min="0" max="{len(preloaded_weeks) - 1}" step="1" value="{active_week_index}" data-week-slider{' disabled' if len(preloaded_weeks) == 1 else ''}>
        <input id="week_start" type="hidden" name="week_start" value="{active_week_item['start']}" data-week-input>
        <div class="overview-week-range"><span>Week {first_week['week_number']} · {first_week['start']}</span><span>Week {last_week['week_number']} · {last_week['start']}</span></div>
        <p class="overview-week-keyboard-hint">Arrow keys work anywhere · Left/Right: week · Up/Down: day · Enter: open training</p>
      </div>"""

    overview_activity = (
        _render_activity_tile_chart(
            progress_report_df,
            selected_date=active_activity_date,
            selected_routine_id=str(active_routine["routine_id"]) if active_routine else None,
            selected_week_start=active_week_start,
        )
        if view == "overview" else ""
    )
    overview_day = (
        _daily_training_panel(progress_report_df, active_activity_date)
        if view == "overview" else ""
    )
    overview_muscles = (
        _weekly_muscle_metrics_panel_from_metrics(weekly_metrics, active_week_start)
        if view == "overview" and active_week_start else ""
    )
    overview_other_activities = (
        _other_activities_panel(other_activities, other_activities_error)
        if view == "overview" else ""
    )
    overview_muscle_timers = (
        _muscle_rest_timer_panel(muscle_timers)
        if view == "overview" else ""
    )
    current_recovery_html = (
        _muscle_rest_timer_panel(muscle_timers.get("current_snapshot"))
        if view == "overview" and isinstance(muscle_timers, dict) and isinstance(muscle_timers.get("current_snapshot"), dict)
        else overview_muscle_timers
    )
    current_recovery_payload = json.dumps(current_recovery_html, ensure_ascii=True)
    current_recovery_payload = current_recovery_payload.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    recovery_after_day = overview_muscle_timers if active_activity_date else ""
    recovery_after_week = "" if active_activity_date else current_recovery_html
    overview_chart = _render_progress_chart(progress_report_df, None) if view == "overview" else ""
    overview_body = f"""
    <form class="toolbar overview-toolbar" method="get" action="/overview">
      <div>
        <label for="overview_routine_id">Filter charts by routine</label>
        <select id="overview_routine_id" name="overview_routine_id" onchange="this.form.submit()">
          <option value=""{" selected" if active_routine is None else ""}>All routines</option>
          {progress_routine_options}
        </select>
      </div>
      {week_slider_markup}
    </form>

    {overview_activity}
    {overview_day}
    {recovery_after_day}
    {overview_other_activities}
    <div data-weekly-muscle-panel>{overview_muscles}</div>
    <script>
    (() => {{
      const preloadedWeeks = {week_payload};
      const slider = document.querySelector('[data-week-slider]');
      const hiddenInput = document.querySelector('[data-week-input]');
      const output = document.querySelector('[data-week-output]');
      const panel = document.querySelector('[data-weekly-muscle-panel]');
      const currentRecoveryPanel = document.querySelector('[data-current-recovery-panel]');
      const currentRecoveryHtml = {current_recovery_payload};
      if (!slider || !hiddenInput || !output || !panel || !preloadedWeeks.length) return;
      const initialWeek = preloadedWeeks[Number(slider.value)];
      if (initialWeek && !initialWeek.panel) initialWeek.panel = panel.innerHTML;

      function highlightActivityWeek(start) {{
        document.querySelectorAll('.activity-week, .activity-week-number').forEach((element) => {{
          const selected = element.dataset.weekStart === start;
          element.classList.toggle('is-selected', selected);
          if (!element.classList.contains('activity-week-number')) return;
          const weekNumber = element.dataset.weekNumber;
          element.setAttribute('aria-label', `${{selected ? 'Selected ' : ''}}ISO week ${{weekNumber}}, starting ${{element.dataset.weekStart}}`);
          if (selected) element.setAttribute('aria-current', 'true');
          else element.removeAttribute('aria-current');
        }});
        const marker = document.querySelector(`.activity-week-number[data-week-start="${{start}}"]`);
        const scroller = document.querySelector('.activity-scroll');
        if (marker && scroller) {{
          scroller.scrollLeft = Math.max(0, marker.offsetLeft - (scroller.clientWidth / 2));
        }}
      }}

      function clearDayFocus() {{
        document.querySelectorAll('.activity-cell').forEach((cell) => {{
          cell.classList.remove('is-day-focused');
          cell.setAttribute('tabindex', '-1');
          cell.removeAttribute('aria-current');
        }});
      }}

      function showCurrentRecovery() {{
        if (!currentRecoveryPanel || !currentRecoveryHtml) return;
        currentRecoveryPanel.innerHTML = currentRecoveryHtml;
        currentRecoveryPanel.querySelectorAll('script').forEach((oldScript) => {{
          const script = document.createElement('script');
          script.textContent = oldScript.textContent;
          oldScript.replaceWith(script);
        }});
      }}

      function focusDay(direction) {{
        const selectedWeek = document.querySelector('.activity-week.is-selected');
        if (!selectedWeek) return;
        const cells = [...selectedWeek.querySelectorAll('.activity-cell:not(.activity-cell-spacer)')];
        if (!cells.length) return;
        const activeCell = cells.includes(document.activeElement)
          ? document.activeElement
          : cells.find((cell) => cell.classList.contains('is-day-focused') || cell.getAttribute('aria-current') === 'date');
        const activeIndex = activeCell ? cells.indexOf(activeCell) : (direction > 0 ? -1 : cells.length);
        const nextIndex = Math.min(cells.length - 1, Math.max(0, activeIndex + direction));
        cells.forEach((cell) => {{ cell.classList.remove('is-day-focused'); cell.setAttribute('tabindex', '-1'); }});
        const nextCell = cells[nextIndex];
        nextCell.classList.add('is-day-focused');
        nextCell.setAttribute('tabindex', '0');
        nextCell.focus({{preventScroll: true}});
      }}

      function selectWeek(index) {{
        const item = preloadedWeeks[index];
        if (!item) return;
        clearDayFocus();
        hiddenInput.value = item.start;
        output.textContent = `Week ${{item.week_number}} · ${{item.start}} to ${{item.end}}`;
        panel.innerHTML = item.panel;
        highlightActivityWeek(item.start);
        document.getElementById('selected-training-day')?.remove();
        document.querySelector('[data-recovery-snapshot="historical"]')?.remove();
        showCurrentRecovery();
        const url = new URL(window.location.href);
        url.searchParams.set('week_start', item.start);
        url.searchParams.delete('activity_date');
        url.hash = '';
        window.history.replaceState(null, '', url);
      }}

      function moveWeek(direction) {{
        const nextIndex = Math.min(preloadedWeeks.length - 1, Math.max(0, Number(slider.value) + direction));
        if (nextIndex !== Number(slider.value)) {{
          slider.value = String(nextIndex);
          selectWeek(nextIndex);
        }}
        slider.focus();
      }}

      slider.addEventListener('input', () => selectWeek(Number(slider.value)));
      document.addEventListener('keydown', (event) => {{
        if (event.altKey || event.ctrlKey || event.metaKey) return;
        if (event.key === 'ArrowLeft') {{ event.preventDefault(); moveWeek(-1); }}
        else if (event.key === 'ArrowRight') {{ event.preventDefault(); moveWeek(1); }}
        else if (event.key === 'ArrowUp') {{ event.preventDefault(); focusDay(-1); }}
        else if (event.key === 'ArrowDown') {{ event.preventDefault(); focusDay(1); }}
      }});
      highlightActivityWeek(hiddenInput.value);
    }})();
    </script>
    <div data-current-recovery-panel>{recovery_after_week}</div>
    <section class="panel" data-progress-panel>
      <div class="panel-head progress-panel-head">
        <h2 id="progress_graph_heading">Progress graph</h2>
        <button type="button" class="ghost-button progress-expand-button" data-progress-expand hidden>View full screen</button>
      </div>
      <div class="progress-fullscreen-shell" data-progress-shell role="region" aria-labelledby="progress_graph_heading">
        <div class="progress-fullscreen-toolbar">
          <strong>Progress graph</strong>
          <button type="button" class="ghost-button" data-progress-close>Close full screen graph</button>
        </div>
        <div class="chart progress-chart">{overview_chart}</div>
      </div>
      <script>
      (() => {{
        const panel = document.querySelector('[data-progress-panel]');
        const shell = panel && panel.querySelector('[data-progress-shell]');
        const expandButton = panel && panel.querySelector('[data-progress-expand]');
        const closeButton = panel && panel.querySelector('[data-progress-close]');
        const chart = shell && shell.querySelector('.progress-chart');
        const graph = shell && shell.querySelector('.plotly-graph-div');
        if (!panel || !shell || !expandButton || !closeButton || !chart || !graph) return;

        let previousFocus = null;

        function resizeGraph() {{
          if (window.Plotly && window.Plotly.Plots && window.Plotly.Plots.resize) {{
            const bounds = chart.getBoundingClientRect();
            if (window.Plotly.relayout && bounds.width > 0 && bounds.height > 0) {{
              window.Plotly.relayout(graph, {{width: bounds.width, height: bounds.height}});
            }}
            window.Plotly.Plots.resize(graph);
          }}
        }}

        function updateExpandButton() {{
          const graphIsTooNarrow = panel.clientWidth < 720;
          expandButton.hidden = shell.classList.contains('is-fullscreen') || !graphIsTooNarrow;
        }}

        function openFullscreen() {{
          previousFocus = document.activeElement;
          shell.classList.add('is-fullscreen');
          shell.setAttribute('role', 'dialog');
          shell.setAttribute('aria-modal', 'true');
          document.body.classList.add('progress-fullscreen-open');
          updateExpandButton();
          closeButton.focus();
          requestAnimationFrame(resizeGraph);
        }}

        function closeFullscreen() {{
          shell.classList.remove('is-fullscreen');
          shell.setAttribute('role', 'region');
          shell.removeAttribute('aria-modal');
          document.body.classList.remove('progress-fullscreen-open');
          updateExpandButton();
          requestAnimationFrame(resizeGraph);
          if (previousFocus) previousFocus.focus();
        }}

        expandButton.addEventListener('click', openFullscreen);
        closeButton.addEventListener('click', closeFullscreen);
        document.addEventListener('keydown', (event) => {{
          if (!shell.classList.contains('is-fullscreen')) return;
          if (event.key === 'Escape') closeFullscreen();
          if (event.key === 'Tab') {{
            event.preventDefault();
            closeButton.focus();
          }}
        }});

        if (window.ResizeObserver) {{
          const observer = new ResizeObserver(() => {{
            updateExpandButton();
            if (shell.classList.contains('is-fullscreen')) resizeGraph();
          }});
          observer.observe(panel);
          observer.observe(shell);
        }} else {{
          window.addEventListener('resize', () => {{
            updateExpandButton();
            if (shell.classList.contains('is-fullscreen')) resizeGraph();
          }});
        }}
        updateExpandButton();
      }})();
      </script>
    </section>
    """
    is_overview = view == "overview"
    return _page_shell(
        "overview" if is_overview else "browse",
        report_df,
        "Training overview" if is_overview else "Workouts",
        "Review weekly training volume and long-term progression. Filters on this page never change workout data."
        if is_overview else "Review performed sessions, their assigned routines, and create the next workout.",
        overview_body if is_overview else workout_body,
        message=message,
    )


def _browse_page(
    report_df: pd.DataFrame,
    selected_activity_id: str | None,
    message: str | None = None,
    **kwargs: object,
) -> str:
    return _training_page(
        report_df, selected_activity_id, message, view="workouts", **kwargs,
    )


def _overview_page(
    report_df: pd.DataFrame,
    message: str | None = None,
    *,
    selected_routine_id: str | None = None,
    selected_week_start: str | None = None,
    selected_activity_date: str | None = None,
    muscle_mappings: dict[str, dict[str, object]] | None = None,
    routines: list[dict[str, object]] | None = None,
    other_activities: list[dict[str, object]] | None = None,
    other_activities_error: str | None = None,
    muscle_timers: dict[str, object] | None = None,
) -> str:
    return _training_page(
        report_df,
        None,
        message,
        view="overview",
        selected_routine_id=selected_routine_id,
        selected_week_start=selected_week_start,
        selected_activity_date=selected_activity_date,
        muscle_mappings=muscle_mappings,
        routines=routines,
        other_activities=other_activities,
        other_activities_error=other_activities_error,
        muscle_timers=muscle_timers,
    )


def _garmin_workout_sport(workout: dict[str, object]) -> str:
    sport_type = workout.get("sportType", {})
    if isinstance(sport_type, dict):
        value = sport_type.get("sportTypeKey") or sport_type.get("sportTypeId")
    else:
        value = sport_type
    return str(value or "Unknown").replace("_", " ").title()


def _is_strength_workout(workout: dict[str, object]) -> bool:
    sport_type = workout.get("sportType", {})
    if not isinstance(sport_type, dict):
        return False
    return sport_type.get("sportTypeKey") == "strength_training" or sport_type.get("sportTypeId") == 5


def _listed_garmin_workout(
    workouts: list[dict[str, object]],
    workout_id: str,
) -> dict[str, object] | None:
    try:
        normalized_id = int(workout_id)
    except (TypeError, ValueError):
        return None
    return next(
        (
            workout
            for workout in workouts
            if str(workout.get("workoutId")) == str(normalized_id)
        ),
        None,
    )


def _garmin_workouts_page(
    report_df: pd.DataFrame,
    workouts: list[dict[str, object]],
    *,
    delete_token: str,
    message: str | None = None,
    error: str | None = None,
) -> str:
    rows: list[str] = []
    for workout in workouts:
        raw_id = workout.get("workoutId")
        try:
            workout_id = int(str(raw_id))
        except (TypeError, ValueError):
            continue
        if workout_id < 1:
            continue

        workout_name = str(workout.get("workoutName") or f"Workout {workout_id}")
        description = str(workout.get("description") or "")
        edit_form = ""
        if _is_strength_workout(workout):
            edit_form = f"""
            <form method="get" action="/edit-garmin-workout">
              <input type="hidden" name="workout_id" value="{workout_id}">
              <button class="ghost-button" type="submit">Edit</button>
            </form>
            """
        rows.append(
            f"""
            <tr data-garmin-workout-row>
              <td>{html.escape(workout_name)}</td>
              <td>{html.escape(_garmin_workout_sport(workout))}</td>
              <td>{html.escape(description) if description else "<span class='small-note'>No description</span>"}</td>
              <td>
                <div class="actions">
                {edit_form}
                <form method="post" action="/delete-garmin-workout" onsubmit="return confirm('Delete this workout from Garmin Connect? This cannot be undone.');">
                  <input type="hidden" name="workout_id" value="{workout_id}">
                  <input type="hidden" name="delete_token" value="{html.escape(delete_token)}">
                  <button class="ghost-button danger" type="submit">Delete from Garmin</button>
                </form>
                </div>
              </td>
            </tr>
            """
        )

    if error:
        content = f"""
        <div class="empty-state">
          <p>{html.escape(error)}</p>
          <a href="/garmin-workouts">Reload workouts</a>
          <span aria-hidden="true"> · </span>
          <a href="/settings">Connect Garmin from Settings</a>
        </div>
        """
    elif not rows:
        content = "<div class='empty-state'>No workout templates were found in Garmin Connect.</div>"
    else:
        content = f"""
        <div class="toolbar">
          <div>
            <label for="garmin-workout-search">Filter workouts</label>
            <input id="garmin-workout-search" type="search" placeholder="Search by name, sport, or description">
          </div>
        </div>
        <div style="overflow-x:auto;">
          <table class="mappings-table">
            <thead><tr><th>Name</th><th>Sport</th><th>Description</th><th>Action</th></tr></thead>
            <tbody>{''.join(rows)}</tbody>
          </table>
        </div>
        <script>
        (() => {{
          const search = document.getElementById('garmin-workout-search');
          if (!search) return;
          const rows = Array.from(document.querySelectorAll('[data-garmin-workout-row]'));
          search.addEventListener('input', () => {{
            const query = search.value.trim().toLowerCase();
            rows.forEach((row) => {{
              row.hidden = query && !row.textContent.toLowerCase().includes(query);
            }});
          }});
        }})();
        </script>
        """

    body = f"""
    <section class="panel">
      <div class="panel-head">
        <h2>Workout library</h2>
        <span>{len(rows)} workouts · <a href="/garmin-workouts">Refresh</a></span>
      </div>
      <p class="hint">These templates are stored in Garmin Connect. Deleting one removes it from Garmin Connect and cannot be undone.</p>
      {content}
    </section>
    """
    return _page_shell(
        "garmin-workouts",
        report_df,
        "Garmin Workouts",
        "Browse and manage workout templates currently stored in Garmin Connect.",
        body,
        message=message,
    )


def _garmin_workout_editor_page(
    report_df: pd.DataFrame,
    workout_id: int,
    workout_title: str,
    rows: list[dict[str, object]],
    *,
    update_token: str,
    message: str | None = None,
    routines: list[dict[str, object]] | None = None,
    selected_routine_id: str | None = None,
) -> str:
    row_markup = "".join(
        f"""
        <tr>
          <td>
            <input type="text" name="exercise_{idx}" value="{html.escape(str(row.get('exercise') or ''))}" maxlength="200" required>
            <input type="hidden" name="app_exercise_id_{idx}" value="{html.escape(str(row.get('app_exercise_id') or ''))}">
            <input type="hidden" name="app_exercise_name_{idx}" value="{html.escape(str(row.get('app_exercise_name') or row.get('exercise') or ''))}">
            <input type="hidden" name="set_role_{idx}" value="{html.escape(str(row.get('set_role') or 'work'))}">
          </td>
          <td><input type="number" name="target_weight_{idx}" value="{html.escape(str(row.get('target_weight', 0)))}" min="0" max="10000" step="0.01" required></td>
          <td><input type="number" name="reps_{idx}" value="{html.escape(str(row.get('reps', 8)))}" min="1" max="50" required></td>
          <td><input type="number" name="sets_count_{idx}" value="{html.escape(str(row.get('sets_count', 4)))}" min="1" max="20" required></td>
          <td><input type="number" name="rest_seconds_{idx}" value="{html.escape(str(row.get('rest_seconds', 120)))}" min="1" max="900" required></td>
          <td>
            <label class="small-note" for="category_{idx}">Category</label>
            <input type="text" id="category_{idx}" name="category_{idx}" value="{html.escape(str(row.get('category') or ''))}" maxlength="100" pattern="[A-Z0-9_]+" required>
            <label class="small-note" for="exercise_name_{idx}">Exercise ID</label>
            <input type="text" id="exercise_name_{idx}" name="exercise_name_{idx}" value="{html.escape(str(row.get('exercise_name') or ''))}" maxlength="100" pattern="[A-Z0-9_]+" required>
            <input type="hidden" name="superset_group_{idx}" value="{html.escape(str(row.get('superset_group') or ''))}">
          </td>
        </tr>
        """
        for idx, row in enumerate(rows)
    )
    routine_options = "".join(
        f'<option value="{html.escape(str(routine["routine_id"]))}"'
        f'{" selected" if str(routine["routine_id"]) == str(selected_routine_id or "") else ""}>'
        f'{html.escape(str(routine["name"]))} (rev {routine["revision"]})</option>'
        for routine in (routines or [])
    )
    selected_routine = next(
        (routine for routine in (routines or []) if str(routine["routine_id"]) == str(selected_routine_id)),
        None,
    )
    comparison_html = _routine_difference_html(
        compare_routine_workouts(selected_routine["exercises"], planned=rows),
        "Routine vs planned workout",
    ) if selected_routine else ""
    body = f"""
    <section class="panel">
      <div class="panel-head">
        <h2>Edit strength workout</h2>
        <a href="/garmin-workouts">Back to Garmin Workouts</a>
      </div>
      <p class="hint">Fetched Garmin mapping values come directly from this workout. Keep or edit the category and exercise ID to control the exact Garmin exercise mapping.</p>
      <form class="stack" method="post" action="/update-garmin-workout">
        <input type="hidden" name="workout_id" value="{workout_id}">
        <input type="hidden" name="update_token" value="{html.escape(update_token)}">
        <input type="hidden" name="row_count" value="{len(rows)}">
        <div>
          <label for="garmin_workout_title">Workout title</label>
          <input id="garmin_workout_title" name="workout_title" type="text" value="{html.escape(workout_title)}" maxlength="100" required>
        </div>
        <div>
          <label for="garmin_routine_id">Routine</label>
          <select id="garmin_routine_id" name="routine_id" required><option value="">Choose a routine</option>{routine_options}</select>
        </div>
        <div style="overflow-x:auto;">
          <table class="editor-table">
            <thead><tr><th>Exercise</th><th>kg</th><th>Reps</th><th>Sets</th><th>Rest sec</th><th>Fetched Garmin mapping</th></tr></thead>
            <tbody>{row_markup}</tbody>
          </table>
        </div>
        <div class="actions"><button type="submit">Save changes to Garmin</button></div>
      </form>
      {comparison_html}
    </section>
    """
    return _page_shell(
        "garmin-workouts",
        report_df,
        "Edit Garmin Workout",
        "Review strength workout details and send the updated mapping and training steps back to Garmin Connect.",
        body,
        message=message,
    )


_GARMIN_MAPPING_ID = re.compile(r"^[A-Z0-9_]{1,100}$")


def _garmin_mapping_rows_from_form(
    form: cgi.FieldStorage,
) -> dict[str, dict[str, str]]:
    row_count = _safe_int(
        _field_value(form, "mapping_row_count", "0"),
        0,
        minimum=0,
        maximum=500,
    )
    mappings: dict[str, dict[str, str]] = {}
    for idx in range(row_count):
        exercise = _field_value(form, f"mapping_exercise_{idx}")[:200]
        category = _field_value(form, f"mapping_category_{idx}")
        exercise_name = _field_value(form, f"mapping_exercise_name_{idx}")
        if not exercise:
            continue
        if not category and not exercise_name:
            continue
        if not _GARMIN_MAPPING_ID.fullmatch(category) or not _GARMIN_MAPPING_ID.fullmatch(exercise_name):
            raise ValueError(
                f"Garmin mapping row {idx + 1} must contain uppercase category and exercise IDs, or both fields must be blank."
            )
        mappings[exercise] = {"category": category, "exerciseName": exercise_name}
    return mappings


def _garmin_editor_rows_from_form(form: cgi.FieldStorage) -> list[dict[str, object]]:
    row_count = _safe_int(_field_value(form, "row_count", "0"), 0, minimum=0, maximum=100)
    rows: list[dict[str, object]] = []
    for idx in range(row_count):
        exercise = _field_value(form, f"exercise_{idx}")[:200]
        category = _field_value(form, f"category_{idx}")
        exercise_name = _field_value(form, f"exercise_name_{idx}")
        if not exercise:
            continue
        if not _GARMIN_MAPPING_ID.fullmatch(category) or not _GARMIN_MAPPING_ID.fullmatch(exercise_name):
            raise ValueError(f"Exercise row {idx + 1} has an invalid Garmin mapping.")
        raw_group = _field_value(form, f"superset_group_{idx}")
        superset_group = raw_group if re.fullmatch(r"garmin-group-\d+", raw_group) else None
        app_exercise_id, app_exercise_name = canonicalize_mapped_exercise_identity(
            _field_value(form, f"app_exercise_id_{idx}"),
            _field_value(form, f"app_exercise_name_{idx}") or exercise,
            exercise_name,
        )
        rows.append(
            {
                "exercise": exercise,
                "app_exercise_id": app_exercise_id,
                "app_exercise_name": app_exercise_name,
                "target_weight": _safe_float(_field_value(form, f"target_weight_{idx}", "0"), 0.0),
                "reps": _safe_int(_field_value(form, f"reps_{idx}", "8"), 8, maximum=50),
                "sets_count": _safe_int(_field_value(form, f"sets_count_{idx}", "4"), 4, maximum=20),
                "rest_seconds": _safe_int(_field_value(form, f"rest_seconds_{idx}", "120"), 120, maximum=900),
                "category": category,
                "exercise_name": exercise_name,
                "superset_group": superset_group,
                "set_role": _field_value(form, f"set_role_{idx}") or "work",
            }
        )
    if not rows:
        raise ValueError("At least one mapped exercise is required.")
    return rows


def _send_page(
    report_df: pd.DataFrame,
    selected_activity_id: str | None,
    message: str | None = None,
    draft_workout_name: str | None = None,
    draft_workout_title: str | None = None,
    draft_rows: list[dict[str, object]] | None = None,
    mapping_overrides: dict[str, dict[str, str]] | None = None,
    routines: list[dict[str, object]] | None = None,
    selected_routine_id: str | None = None,
) -> str:
    workout_options = _workout_options(report_df)
    draft_workout_name = draft_workout_name or APP_STATE.draft_workout_name
    draft_workout_title = draft_workout_title or APP_STATE.draft_workout_title
    draft_rows = draft_rows or APP_STATE.draft_rows
    selected_routine_id = selected_routine_id or APP_STATE.draft_routine_id

    if (not draft_workout_name or not draft_rows) and workout_options:
        draft_workout_name = workout_options[0]["value"]
        draft_workout_title = _default_workout_title(draft_workout_name)
        latest_rows = _latest_workout_rows(report_df, draft_workout_name)
        draft_rows = build_workout_draft_rows(
            latest_rows,
            mapping_overrides=mapping_overrides,
        )

    preview_selector = ""
    routine_plan_options = "".join(
        f'<option value="{html.escape(str(routine["routine_id"]))}">{html.escape(str(routine["name"]))} (rev {routine["revision"]})</option>'
        for routine in (routines or [])
    )
    routine_planner = f"""
    <section class="panel">
      <h2>Plan from routine</h2>
      <form class="toolbar" method="post" action="/preview-routine">
        <label for="plan_routine_id">Routine</label>
        <select id="plan_routine_id" name="routine_id" required><option value="">Choose a routine</option>{routine_plan_options}</select>
        <button type="submit">Calculate progression plan</button>
      </form>
    </section>""" if routines else ""
    if workout_options:
        selected_value = draft_workout_name or workout_options[0]["value"]
        options_markup = "\n".join(
            f'<option value="{html.escape(option["value"])}"{" selected" if option["value"] == selected_value else ""}>{html.escape(option["label"])}</option>'
            for option in workout_options
        )
        routine_options = "".join(
            f'<option value="{html.escape(str(routine["routine_id"]))}"'
            f'{" selected" if str(routine["routine_id"]) == str(selected_routine_id or "") else ""}>'
            f'{html.escape(str(routine["name"]))} (rev {routine["revision"]})</option>'
            for routine in (routines or [])
        )
        preview_selector = f"""
        <section class="panel">
          <h2>Choose workout to edit</h2>
          <form class="toolbar" method="post" action="/preview-workout">
            <label for="workout_name">Workout template</label>
            <select id="workout_name" name="workout_name">{options_markup}</select>
            <label for="preview_routine_id">Routine</label>
            <select id="preview_routine_id" name="routine_id" required><option value="">Choose a routine</option>{routine_options}</select>
            <button type="submit">Load editor</button>
          </form>
        </section>
        """

    editor_html = ""
    if draft_workout_name and draft_rows:
        editor_html = _render_workout_editor(
            draft_workout_name,
            draft_workout_title or _default_workout_title(draft_workout_name),
            draft_rows,
            routines=routines,
            selected_routine_id=selected_routine_id,
        )
    else:
        editor_html = "<div class='empty-state'>No workout selected yet. Load one from the selector above.</div>"

    body = f"""
    {routine_planner}
    {preview_selector}
    {editor_html}
    """
    return _page_shell(
        "send",
        report_df,
        "Sending",
        "Edit the workout title and rows here, then push the finished template to Garmin Connect.",
        body,
        message=message,
    )

def _selected_session(report_df: pd.DataFrame, selected_activity_id: str | None) -> pd.DataFrame:
    if report_df.empty:
        return report_df

    activity_ids = report_df["Activity_ID"].astype(str)
    if selected_activity_id and selected_activity_id in set(activity_ids):
        return _sort_session_rows(report_df[activity_ids == selected_activity_id])
    latest_activity_id = str(
        report_df.sort_values(_session_sort_column(report_df), ascending=False)["Activity_ID"].iloc[0]
    )
    return _sort_session_rows(report_df[activity_ids == latest_activity_id])


def _read_uploaded_csv(field_storage: cgi.FieldStorage) -> pd.DataFrame | None:
    file_item = field_storage["history_file"] if "history_file" in field_storage else None
    if not file_item or not getattr(file_item, "filename", ""):
        return None

    raw_bytes = file_item.file.read()
    if not raw_bytes:
        return None

    return pd.read_csv(io.StringIO(raw_bytes.decode("utf-8-sig")))


def _build_page(
    report_df: pd.DataFrame,
    selected_activity_id: str | None,
    draft_workout_name: str | None = None,
    draft_workout_title: str | None = None,
    draft_rows: list[dict[str, object]] | None = None,
    message: str | None = None,
) -> str:
    options = _session_options(report_df)
    workout_options = _workout_options(report_df)
    selected_df = _selected_session(report_df, selected_activity_id)

    session_selector = ""
    if options:
        selected_value = str(selected_df["Activity_ID"].iloc[0]) if not selected_df.empty else options[0]["value"]
        options_markup = "\n".join(
            f'<option value="{html.escape(option["value"])}"{" selected" if option["value"] == selected_value else ""}>{html.escape(option["label"])}</option>'
            for option in options
        )
        session_selector = f"""
        <form class="toolbar" method="get" action="/">
          <label for="activity_id">Workout session</label>
          <select id="activity_id" name="activity_id">{options_markup}</select>
          <button type="submit">View session</button>
        </form>
        """

    workout_selector = ""
    if workout_options:
        latest_workout_name = str(
            report_df.sort_values("Date", ascending=False)["Workout_Name"].dropna().iloc[0]
        )
        workout_markup = "\n".join(
            f'<option value="{html.escape(option["value"])}"{" selected" if option["value"] == latest_workout_name else ""}>{html.escape(option["label"])}</option>'
            for option in workout_options
        )
        workout_selector = f"""
        <form class="toolbar" method="post" action="/preview-workout">
          <label for="workout_name">Workout template</label>
          <select id="workout_name" name="workout_name">{workout_markup}</select>
          <button type="submit">Preview workout</button>
        </form>
        """

    metrics = {
        "sessions": int(report_df["Activity_ID"].nunique()) if not report_df.empty else 0,
        "exercises": int(report_df["Exercise"].nunique()) if not report_df.empty else 0,
        "first_entry": _format_date(report_df["Date"].min()) if not report_df.empty else "No data",
        "latest": _format_date(report_df["Date"].max()) if not report_df.empty else "No data",
        "weekly_frequency": "0.0 / week",
    }

    if not report_df.empty:
        session_dates = report_df[["Activity_ID", "Date"]].drop_duplicates(subset=["Activity_ID"])
        if not session_dates.empty:
            first_date = pd.to_datetime(session_dates["Date"].min())
            last_date = pd.to_datetime(session_dates["Date"].max())
            span_days = max((last_date - first_date).days + 1, 1)
            weeks = max(span_days / 7.0, 1 / 7.0)
            metrics["weekly_frequency"] = f"{session_dates['Activity_ID'].nunique() / weeks:.1f} / week"

    chart_html = _render_progress_chart(report_df, selected_df["Date"].iloc[0] if not selected_df.empty else None)

    recap_blocks = ""
    if not selected_df.empty:
        selected_date = _format_date(selected_df["Date"].iloc[0])
        workout_name = html.escape(str(selected_df["Workout_Name"].iloc[0]))
        recap_lines = []
        action_lines = []
        for _, row in selected_df.iterrows():
            exercise = html.escape(str(row["Exercise"]))
            recap_lines.append(
                f"<li><strong>{exercise}</strong>: {html.escape(str(row['Performed_Sets_Log']))}</li>"
            )
            action_lines.append(
                f"<li><strong>{exercise}</strong>: {html.escape(str(row['Action_Plan']))}</li>"
            )

        recap_blocks = f"""
        <section class="panel">
          <div class="panel-head">
            <h2>{workout_name}</h2>
            <span>{selected_date}</span>
          </div>
          <div class="grid-2">
            <div>
              <h3>Workout recap</h3>
              <ul class="bullets">{''.join(recap_lines)}</ul>
            </div>
            <div>
              <h3>Target plan</h3>
              <ul class="bullets">{''.join(action_lines)}</ul>
            </div>
          </div>
        </section>
        """

    token_status = "cached tokens ready" if has_cached_tokens() else "no cached Garmin tokens yet"
    connection_status = APP_STATE.connected_email or "not connected"
    state_line = f"Connected: {html.escape(connection_status)} · {html.escape(token_status)}"
    sync_line = f"Last sync: {html.escape(APP_STATE.last_sync_at or 'never')}"

    message_html = f"<div class='notice'>{html.escape(message)}</div>" if message else ""

    auth_panel = ""
    if APP_STATE.pending_auth_id:
        auth_panel = f"""
        <section class="panel">
          <h2>Finish Garmin sign-in</h2>
          <p class="hint">Enter the MFA code from Garmin to finish connecting the app.</p>
          <form class="stack" method="post" action="/connect-mfa">
            <input type="hidden" name="auth_id" value="{html.escape(APP_STATE.pending_auth_id)}">
            <div>
              <label for="mfa_code">MFA code</label>
              <input id="mfa_code" name="mfa_code" inputmode="numeric" autocomplete="one-time-code" required>
            </div>
            <button type="submit">Verify code</button>
          </form>
        </section>
        """

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Gym Target - Dashboard</title>
  <link rel="icon" type="image/png" sizes="180x180" href="/assets/gym-target-logo.png">
  <style>
    :root {{
      --bg: #f4efe6;
      --panel: rgba(255, 255, 255, 0.84);
      --panel-border: rgba(15, 23, 42, 0.08);
      --text: #102033;
      --muted: #5b6575;
      --accent: #0f766e;
      --accent-strong: #115e59;
      --shadow: 0 18px 50px rgba(15, 23, 42, 0.12);
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      color: var(--text);
      background: var(--bg);
      min-height: 100vh;
    }}
    .wrap {{ max-width: 1200px; margin: 0 auto; padding: 32px 18px 48px; }}
    .hero {{
      display: grid;
      gap: 18px;
      grid-template-columns: 1.7fr 1fr;
      align-items: stretch;
      margin-bottom: 20px;
    }}
    .hero-card, .panel, .toolbar, .notice, .empty-state {{
      background: var(--panel);
      backdrop-filter: blur(10px);
      border: 1px solid var(--panel-border);
      border-radius: 22px;
      box-shadow: var(--shadow);
    }}
    .hero-card {{ padding: 28px; }}
    h1 {{ margin: 0 0 10px; font-size: clamp(2rem, 4vw, 3.5rem); line-height: 0.98; }}
    .subtle {{ color: var(--muted); font-size: 1rem; line-height: 1.6; max-width: 68ch; }}
    .stats {{
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 14px;
    }}
    .editor-table {{
      width: 100%;
      border-collapse: collapse;
      min-width: 720px;
    }}
    .editor-table th, .editor-table td {{
      text-align: left;
      padding: 10px 8px;
      border-bottom: 1px solid rgba(15, 23, 42, 0.08);
      vertical-align: top;
    }}
    .editor-table th {{
      font-size: 0.85rem;
      color: var(--muted);
      text-transform: uppercase;
      letter-spacing: 0.04em;
    }}
    .editor-table input {{
      width: 100%;
      min-width: 100px;
    }}
    .stat {{
      padding: 18px;
      border-radius: 18px;
      background: rgba(255, 255, 255, 0.65);
      border: 1px solid rgba(15, 23, 42, 0.06);
    }}
    .stat strong {{ display: block; font-size: 1.35rem; margin-bottom: 4px; }}
    .stat span {{ color: var(--muted); font-size: 0.92rem; }}
    .toolbar, .panel {{ padding: 16px 22px; margin-bottom: 18px; }}
    .ghost-button {{
      background: rgba(15, 23, 42, 0.06);
      color: var(--text);
      border: 1px solid rgba(15, 23, 42, 0.08);
      padding: 8px 10px;
      font-weight: 650;
    }}
    .ghost-button.danger {{
      color: #991b1b;
    }}
    .editor-actions {{
      justify-content: space-between;
    }}
    .editor-row.dragging {{
      opacity: 0.55;
    }}
    .handle-cell {{
      width: 42px;
      text-align: center;
    }}
    .row-actions-cell {{
      white-space: nowrap;
    }}
    .row-handle {{
      cursor: grab;
      background: transparent;
      color: var(--muted);
      border: 1px solid transparent;
      padding: 0 4px;
      font-size: 1.3rem;
      line-height: 1;
    }}
    .toolbar {{
      display: flex;
      gap: 12px;
      align-items: end;
      flex-wrap: wrap;
    }}
    label {{ display: block; font-weight: 650; margin-bottom: 8px; }}
    select, input[type="file"], input[type="text"], input[type="password"], button {{
      font: inherit;
      border-radius: 14px;
      border: 1px solid rgba(15, 23, 42, 0.14);
      padding: 12px 14px;
      background: #fff;
    }}
    button {{
      background: linear-gradient(180deg, var(--accent), var(--accent-strong));
      color: white;
      border: none;
      cursor: pointer;
      font-weight: 700;
      padding: 12px 18px;
    }}
    button:hover {{ filter: brightness(1.02); }}
    .actions {{ display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }}
    .stack {{ display: grid; gap: 14px; }}
    .panel-head {{
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      gap: 12px;
      margin-bottom: 18px;
    }}
    .panel h2, .panel h3 {{ margin: 0; }}
    .panel h3 {{ margin-bottom: 10px; font-size: 1.05rem; }}
    .grid-2 {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 20px; }}
    .bullets {{ margin: 0; padding-left: 18px; color: var(--text); }}
    .bullets li {{ margin-bottom: 10px; line-height: 1.5; }}
    .notice {{
      padding: 14px 16px;
      margin-bottom: 18px;
      background: rgba(215, 243, 239, 0.75);
      color: #0f5132;
    }}
    .empty-state {{
      padding: 22px;
      color: var(--muted);
      text-align: center;
      margin: 18px 0;
    }}
    .hint {{ color: var(--muted); font-size: 0.93rem; margin-top: 8px; }}
    .chart {{ margin-top: 8px; }}
    .small-note {{ color: var(--muted); font-size: 0.93rem; }}
    @media (max-width: 900px) {{
      .hero, .grid-2 {{ grid-template-columns: 1fr; }}
      .stats {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
    }}
    @media (max-width: 560px) {{
      .stats {{ grid-template-columns: 1fr; }}
    }}
    {GITHUB_DARK_THEME_CSS}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="hero">
      <div class="hero-card">
        <h1>Gym Progress Analyzer</h1>
        <p class="subtle">
          Connect Garmin once, let the server store tokens locally, then sync strength history and
          browse workout sessions plus progression targets in the browser.
        </p>
        <p class="hint">{html.escape(state_line)} · {html.escape(sync_line)}</p>
      </div>
      <div class="stats">
        <div class="stat"><strong>{metrics["sessions"]}</strong><span>Workout sessions</span></div>
        <div class="stat"><strong>{metrics["exercises"]}</strong><span>Exercises tracked</span></div>
        <div class="stat"><strong>{html.escape(metrics["first_entry"])}</strong><span>First entry</span></div>
        <div class="stat"><strong>{html.escape(metrics["weekly_frequency"])}</strong><span>Weekly frequency</span></div>
        <div class="stat"><strong>{html.escape(metrics["latest"])}</strong><span>Latest entry</span></div>
      </div>
    </div>

    {message_html}

    <section class="panel">
      <h2>Connect Garmin</h2>
      <p class="hint">Tokens are stored locally in <code>{html.escape(str(TOKEN_DIR))}</code>.</p>
      <form class="stack" method="post" action="/connect">
        <div>
          <label for="email">Garmin email</label>
          <input id="email" name="email" type="text" autocomplete="username">
        </div>
        <div>
          <label for="password">Garmin password</label>
          <input id="password" name="password" type="password" autocomplete="current-password">
        </div>
        <div class="actions">
          <button type="submit">Connect Garmin</button>
          <button type="submit" name="use_cached" value="1">Use cached tokens</button>
        </div>
      </form>
    </section>

    {auth_panel}

    <section class="panel">
      <h2>Sync from Garmin</h2>
      <p class="hint">Pull the latest strength history, refresh <code>{html.escape(str(RAW_HISTORY_CSV))}</code>, and rebuild the progress cache.</p>
      <form method="post" action="/sync">
        <button type="submit">Sync now</button>
      </form>
    </section>

    <section class="panel">
      <h2>Send workout to Garmin Connect</h2>
      <p class="hint">This uploads the latest target workout template to Garmin Connect. After that, sync your watch in Garmin Connect Mobile.</p>
      {workout_selector if workout_selector else "<p class='small-note'>No workout templates available yet. Sync or import data first.</p>"}
    </section>

    <section class="panel">
      <h2>Import CSV manually</h2>
      <p class="hint">Use this if you want to upload an exported Garmin CSV instead of syncing from the API.</p>
      <form class="stack" method="post" action="/analyze-upload" enctype="multipart/form-data">
        <div>
          <label for="history_file">Strength history CSV</label>
          <input id="history_file" type="file" name="history_file" accept=".csv">
        </div>
        <div class="actions">
          <button type="submit">Analyze upload</button>
        </div>
      </form>
    </section>

    {session_selector}

    {_render_workout_editor(draft_workout_name, draft_workout_title or _default_workout_title(draft_workout_name), draft_rows) if draft_workout_name and draft_rows else ""}

    {recap_blocks}

    <section class="panel">
      <h2>Progress chart</h2>
      <div class="chart">{chart_html}</div>
    </section>
  </div>
</body>
</html>"""


def _field_value(form: cgi.FieldStorage, name: str, default: str = "") -> str:
    value = form.getfirst(name, default)
    return value.strip() if isinstance(value, str) else default


def _redirect(self, location: str) -> None:
    self.send_response(HTTPStatus.SEE_OTHER)
    self.send_header("Location", location)
    self.end_headers()


def _save_uploaded_history_and_rebuild(
    uploaded_df: pd.DataFrame,
    user_paths: UserPaths | None = None,
) -> pd.DataFrame:
    history_path = user_paths.history if user_paths else Path(RAW_HISTORY_CSV)
    uploaded_df.to_csv(history_path, index=False)
    return _rebuild_progression_cache_from_history(user_paths)


class GymRequestHandler(BaseHTTPRequestHandler):
    server_version = f"GymProgressAnalyzer/{APP_VERSION}"

    def _is_authorized(self) -> bool:
        username = _authorized_username(self.headers.get("Authorization"))
        if username is None:
            return False
        self.current_username = username
        return True

    @property
    def user_paths(self) -> UserPaths:
        return USER_STORE.user_paths(self.current_username)

    @property
    def app_state(self) -> AppState:
        return _app_state(self.current_username)

    def _read_dashboard_data(self) -> pd.DataFrame:
        return _read_dashboard_data(self.user_paths)

    def _rebuild_progression_cache(self) -> pd.DataFrame:
        return _rebuild_progression_cache_from_history(self.user_paths)

    def _connect_garmin(self, *args, **kwargs):
        return connect_garmin(*args, token_dir=self.user_paths.garmin_tokens, **kwargs)

    def _routine_by_revision(self, routine_id: str, revision: int) -> dict[str, object]:
        return RoutineStore(self.user_paths.routines).get(routine_id, revision=revision)

    def _refresh_other_activities(self, client: object) -> None:
        end = date.today()
        start = end - timedelta(days=13)
        try:
            result = McpGarminActivitiesService().list(
                client, start.isoformat(), end.isoformat()
            )
            self.app_state.other_activities = result["activities"]
            self.app_state.other_activities_error = None
        except Exception as exc:
            self.app_state.other_activities = []
            self.app_state.other_activities_error = str(exc)

    def _sync_on_login_once(self) -> None:
        state = self.app_state
        with APP_STATES_LOCK:
            if state.automatic_sync_attempted:
                return
            state.automatic_sync_attempted = True

        if not has_cached_tokens(self.user_paths.garmin_tokens):
            return

        try:
            client = self._connect_garmin(use_cached_tokens=True)
            history_df = sync_strength_history_from_client(
                client,
                self.user_paths.history,
                user_mappings=load_garmin_exercise_mappings(
                    self.user_paths.progression_settings
                ),
                routine_lookup=self._routine_by_revision,
            )
            self._refresh_other_activities(client)
            self._rebuild_progression_cache()
            state.last_sync_at = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M")
            state.connected_email = state.connected_email or "cached Garmin session"
            workout_count = (
                history_df["Activity_ID"].nunique()
                if not history_df.empty and "Activity_ID" in history_df.columns
                else 0
            )
            state.notice = f"Automatically synced {workout_count} workouts from Garmin."
        except Exception as exc:
            state.notice = f"Automatic Garmin sync failed: {exc}"

    def _settings_page(self, report_df: pd.DataFrame, message: str | None = None) -> str:
        return _settings_page(
            report_df,
            message,
            username=self.current_username,
            user_paths=self.user_paths,
            app_state=self.app_state,
            mcp_metadata=_mcp_token_registry().metadata(self.current_username),
            oauth_grants=_mcp_oauth_registry().list_grants(self.current_username),
        )

    def _validate_account_token(self, form: cgi.FieldStorage) -> None:
        submitted = _field_value(form, "account_token")
        if not submitted or not secrets.compare_digest(submitted, self.app_state.delete_token):
            raise ValueError("The account request expired. Reload Settings and try again.")

    def _send_auth_challenge(self) -> None:
        payload = b"Authentication required."
        self.send_response(HTTPStatus.UNAUTHORIZED)
        self.send_header("WWW-Authenticate", 'Basic realm="Gym Progress Analyzer"')
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/healthz":
            self._send_text("ok")
            return
        if parsed.path.startswith("/companion-download/"):
            self._send_companion_download(parsed.path)
            return
        if not self._is_authorized():
            self._send_auth_challenge()
            return
        if parsed.path.startswith("/assets/"):
            asset_name = parsed.path.removeprefix("/assets/")
            asset_path = PUBLIC_ASSETS.get(asset_name)
            if asset_path is None or not asset_path.is_file():
                self._send_text("Asset not found.", status=HTTPStatus.NOT_FOUND)
            else:
                self._send_asset(asset_path)
            return
        self._sync_on_login_once()
        if parsed.path in {"", "/"}:
            _redirect(self, "/settings")
            return
        if parsed.path == "/settings":
            report_df = self._read_dashboard_data()
            page = self._settings_page(report_df, self.app_state.notice)
            self._send_html(page)
            return
        if parsed.path == "/routines":
            params = parse_qs(parsed.query)
            report_df = self._read_dashboard_data()
            history_df = pd.DataFrame()
            if self.user_paths.history.exists() and self.user_paths.history.stat().st_size > 0:
                history_df = load_history_csv(self.user_paths.history)
                history_df = refine_routine_exercise_identities(
                    history_df,
                    routine_lookup=self._routine_by_revision,
                    user_mappings=load_garmin_exercise_mappings(
                        self.user_paths.progression_settings
                    ),
                )
            page = _routines_history_page(
                report_df,
                history_df,
                RoutineStore(self.user_paths.routines).list(),
                self.app_state.notice,
                view=params.get("view", ["summary"])[0],
                selected_exercise_id=params.get("exercise", [None])[0],
            )
            self._send_html(page)
            return
        if parsed.path == "/browse":
            params = parse_qs(parsed.query)
            report_df = self._read_dashboard_data()
            selected_activity_id = params.get("activity_id", [None])[0]
            selected_group = params.get("workout_group", [None])[0]
            selected_session = _selected_session(report_df, selected_activity_id)
            routine_reference = None
            if not selected_session.empty:
                routine_store = RoutineStore(self.user_paths.routines)
                plan = routine_store.find_plan(workout_name=str(selected_session["Workout_Name"].iloc[0]))
                routine_ids = set(selected_session.get("Routine_ID", pd.Series(dtype=str)).dropna().astype(str)) - {""}
                routine_revisions = set(selected_session.get("Routine_Revision", pd.Series(dtype=str)).dropna().astype(str)) - {""}
                has_assigned_routine = len(routine_ids) == 1 and len(routine_revisions) == 1
                routine_id = next(iter(routine_ids), None) if has_assigned_routine else plan["routine_id"] if plan else None
                routine_revision = (
                    _routine_revision_number(next(iter(routine_revisions), None))
                    if has_assigned_routine
                    else int(plan["routine_revision"]) if plan else None
                )
                if routine_id and routine_revision is not None:
                    routine = routine_store.get(routine_id, revision=routine_revision)
                    realized = []
                    for _, row in selected_session.iterrows():
                        base = {
                            "app_exercise_id": str(row.get("App_Exercise_ID") or canonical_exercise_id(str(row["Exercise"]))),
                            "name": str(row["Exercise"]),
                        }
                        required_sets = int(row.get("Performed_Required_Set_Count", 0) or 0)
                        optional_sets = int(row.get("Performed_Optional_Set_Count", 0) or 0)
                        unclassified_sets = int(row.get("Performed_Unclassified_Set_Count", 0) or 0)
                        if required_sets or optional_sets:
                            if required_sets:
                                realized.append({**base, "sets": required_sets, "set_role": "required"})
                            if optional_sets:
                                realized.append({**base, "sets": optional_sets, "set_role": "optional"})
                            if unclassified_sets:
                                realized.append({**base, "sets": unclassified_sets, "set_role": "work"})
                        else:
                            realized.append({
                                **base,
                                "sets": int(row.get("Performed_Set_Count", row.get("Target_Sets", 1))),
                            })
                    routine_reference = {
                        "routine_id": routine["routine_id"],
                        "name": routine["name"], "revision": routine["revision"],
                        "assigned": has_assigned_routine,
                        "difference": compare_routine_workouts(
                            routine["exercises"], planned=None if has_assigned_routine else plan["exercises"] if plan else None, realized=realized,
                        ),
                    }
            page = _browse_page(
                report_df,
                selected_activity_id,
                self.app_state.notice,
                selected_group=selected_group,
                routines=RoutineStore(self.user_paths.routines).list(),
                routine_reference=routine_reference,
            )
            self._send_html(page)
            return
        if parsed.path == "/overview":
            params = parse_qs(parsed.query)
            selected_activity_date = params.get("activity_date", [None])[0]
            report_df = self._read_dashboard_data()
            history_df = (
                load_history_csv(self.user_paths.history)
                if self.user_paths.history.exists() and self.user_paths.history.stat().st_size > 0
                else pd.DataFrame()
            )
            muscle_mappings = load_muscle_group_mappings(self.user_paths.progression_settings)
            page = _overview_page(
                report_df,
                self.app_state.notice,
                selected_routine_id=params.get("overview_routine_id", [None])[0],
                selected_week_start=params.get("week_start", [None])[0],
                selected_activity_date=selected_activity_date,
                muscle_mappings=muscle_mappings,
                routines=RoutineStore(self.user_paths.routines).list(),
                other_activities=self.app_state.other_activities,
                other_activities_error=self.app_state.other_activities_error,
                muscle_timers=_overview_muscle_rest_timers(
                    history_df,
                    muscle_mappings,
                    selected_activity_date,
                ),
            )
            self._send_html(page)
            return
        if parsed.path == "/export-history":
            history_text = _executed_workout_history_text(self._read_dashboard_data())
            self._send_history_export(history_text)
            return
        if parsed.path == "/send":
            params = parse_qs(parsed.query)
            report_df = self._read_dashboard_data()
            selected_activity_id = params.get("activity_id", [None])[0]
            page = _send_page(
                report_df,
                selected_activity_id,
                self.app_state.notice,
                mapping_overrides=load_garmin_exercise_mappings(
                    self.user_paths.progression_settings
                ),
                routines=RoutineStore(self.user_paths.routines).list(),
                selected_routine_id=self.app_state.draft_routine_id,
            )
            self._send_html(page)
            return
        if parsed.path == "/garmin-workouts":
            report_df = self._read_dashboard_data()
            try:
                client = self._connect_garmin(use_cached_tokens=True)
                workouts = list_garmin_workouts(client)
                page = _garmin_workouts_page(
                    report_df,
                    workouts,
                    delete_token=self.app_state.delete_token,
                    message=self.app_state.notice,
                )
            except Exception as exc:
                page = _garmin_workouts_page(
                    report_df,
                    [],
                    delete_token=self.app_state.delete_token,
                    error=str(exc),
                )
            self.app_state.notice = None
            self._send_html(page)
            return
        if parsed.path == "/edit-garmin-workout":
            params = parse_qs(parsed.query)
            report_df = self._read_dashboard_data()
            workouts: list[dict[str, object]] = []
            try:
                workout_id = params.get("workout_id", [""])[0]
                client = self._connect_garmin(use_cached_tokens=True)
                workouts = list_garmin_workouts(client)
                summary = _listed_garmin_workout(workouts, workout_id)
                if summary is None:
                    raise ValueError("That workout is no longer present in Garmin Connect.")
                if not _is_strength_workout(summary):
                    raise ValueError("Only strength workouts can be edited here.")
                detail = get_garmin_workout(client, workout_id)
                if not detail.get("sportType"):
                    detail["sportType"] = summary.get("sportType")
                rows = garmin_strength_workout_rows(detail)
                routine_store = RoutineStore(self.user_paths.routines)
                plan = routine_store.find_plan(workout_id=workout_id)
                page = _garmin_workout_editor_page(
                    report_df,
                    int(workout_id),
                    str(detail.get("workoutName") or summary.get("workoutName") or "Strength Workout"),
                    rows,
                    update_token=self.app_state.delete_token,
                    routines=routine_store.list(),
                    selected_routine_id=plan["routine_id"] if plan else None,
                )
            except Exception as exc:
                page = _garmin_workouts_page(
                    report_df,
                    workouts,
                    delete_token=self.app_state.delete_token,
                    error=f"Could not open workout editor: {exc}",
                )
            self._send_html(page)
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self):
        parsed = urlparse(self.path)
        if not self._is_authorized():
            self._send_auth_challenge()
            return
        content_type = self.headers.get("Content-Type", "")
        form = cgi.FieldStorage(
            fp=self.rfile,
            headers=self.headers,
            environ={
                "REQUEST_METHOD": "POST",
                "CONTENT_TYPE": content_type,
            },
        )

        try:
            if parsed.path == "/connect":
                self._handle_connect(form)
                return
            if parsed.path == "/connect-mfa":
                self._handle_connect_mfa(form)
                return
            if parsed.path == "/sync":
                self._handle_sync(form)
                return
            if parsed.path == "/reload-data":
                self._handle_reload_data()
                return
            if parsed.path == "/progression-settings":
                self._handle_progression_settings(form)
                return
            if parsed.path == "/routine-create":
                self._handle_routine_create(form)
                return
            if parsed.path == "/routine-update":
                self._handle_routine_update(form)
                return
            if parsed.path == "/assign-routine":
                self._handle_assign_routine(form)
                return
            if parsed.path == "/garmin-mappings":
                self._handle_garmin_mappings(form)
                return
            if parsed.path == "/preview-workout":
                self._handle_preview_workout(form)
                return
            if parsed.path == "/preview-routine":
                self._handle_preview_routine(form)
                return
            if parsed.path == "/send-workout":
                self._handle_send_workout(form)
                return
            if parsed.path == "/send-workout-companion":
                self._handle_send_workout_companion(form)
                return
            if parsed.path == "/analyze-upload":
                self._handle_upload(form)
                return
            if parsed.path == "/delete-garmin-workout":
                self._handle_delete_garmin_workout(form)
                return
            if parsed.path == "/update-garmin-workout":
                self._handle_update_garmin_workout(form)
                return
            if parsed.path == "/account-username":
                self._handle_account_username(form)
                return
            if parsed.path == "/account-password":
                self._handle_account_password(form)
                return
            if parsed.path == "/delete-account":
                self._handle_delete_account(form)
                return
            if parsed.path == "/mcp-token-create":
                self._handle_mcp_token_create(form)
                return
            if parsed.path == "/mcp-token-remove":
                self._handle_mcp_token_remove(form)
                return
            if parsed.path == "/mcp-upload-policy":
                self._handle_mcp_upload_policy(form)
                return
            if parsed.path == "/mcp-oauth-revoke":
                self._handle_mcp_oauth_revoke(form)
                return
            self.send_error(HTTPStatus.NOT_FOUND, "Not found")
        except Exception as exc:
            report_df = self._read_dashboard_data()
            self.app_state.notice = f"Action failed: {exc}"
            page = self._settings_page(report_df, self.app_state.notice)
            self._send_html(page, status=HTTPStatus.BAD_REQUEST)

    def _handle_connect(self, form: cgi.FieldStorage):
        email = _field_value(form, "email")
        password = _field_value(form, "password")
        use_cached = _field_value(form, "use_cached") == "1"

        if use_cached:
            self._connect_garmin(use_cached_tokens=True)
            self.app_state.connected_email = email or "cached Garmin session"
            self.app_state.notice = "Connected using cached Garmin tokens."
            report_df = self._read_dashboard_data()
            page = self._settings_page(report_df, self.app_state.notice)
            self._send_html(page)
            return

        try:
            self._connect_garmin(email=email, password=password)
            self.app_state.connected_email = email
            self.app_state.pending_auth_id = None
            self.app_state.pending_email = None
            self.app_state.pending_password = None
            self.app_state.notice = "Garmin connection established."
            report_df = self._read_dashboard_data()
            page = self._settings_page(report_df, self.app_state.notice)
            self._send_html(page)
        except GarminMfaRequired:
            self.app_state.pending_auth_id = "garmin-mfa"
            self.app_state.pending_email = email
            self.app_state.pending_password = password
            self.app_state.notice = "Garmin needs an MFA code to finish connecting."
            report_df = self._read_dashboard_data()
            page = self._settings_page(report_df, self.app_state.notice)
            self._send_html(page)
        except GarminLoginError as exc:
            raise GarminLoginError(str(exc))

    def _handle_connect_mfa(self, form: cgi.FieldStorage):
        auth_id = _field_value(form, "auth_id")
        mfa_code = _field_value(form, "mfa_code")

        if not self.app_state.pending_auth_id or auth_id != self.app_state.pending_auth_id:
            raise GarminLoginError("No pending Garmin sign-in is waiting for MFA.")

        self._connect_garmin(
            email=self.app_state.pending_email,
            password=self.app_state.pending_password,
            mfa_code=mfa_code,
        )
        self.app_state.connected_email = self.app_state.pending_email
        self.app_state.pending_auth_id = None
        self.app_state.pending_email = None
        self.app_state.pending_password = None
        self.app_state.notice = "Garmin connection finished and tokens were saved locally."
        report_df = self._read_dashboard_data()
        page = self._settings_page(report_df, self.app_state.notice)
        self._send_html(page)

    def _handle_sync(self, form: cgi.FieldStorage):
        force_refresh = _field_value(form, "force_refresh") == "1"
        client = self._connect_garmin(use_cached_tokens=True)
        history_df = sync_strength_history_from_client(
            client,
            self.user_paths.history,
            force_refresh=force_refresh,
            user_mappings=load_garmin_exercise_mappings(
                self.user_paths.progression_settings
            ),
            routine_lookup=self._routine_by_revision,
        )
        self._refresh_other_activities(client)
        report_df = self._rebuild_progression_cache()
        self.app_state.last_sync_at = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M")
        if not self.app_state.connected_email:
            self.app_state.connected_email = "cached Garmin session"
        action = "Force-refreshed" if force_refresh else "Synced"
        self.app_state.notice = f"{action} {history_df['Activity_ID'].nunique() if not history_df.empty else 0} workouts from Garmin."
        page = self._settings_page(report_df, self.app_state.notice)
        self._send_html(page)

    def _handle_reload_data(self):
        if not self.user_paths.history.exists():
            raise ValueError("No local CSV found to reload.")
        report_df = self._rebuild_progression_cache()
        self.app_state.notice = "Reloaded local CSV and rebuilt the progress cache."
        page = self._settings_page(report_df, self.app_state.notice)
        self._send_html(page)

    def _handle_progression_settings(self, form: cgi.FieldStorage):
        increments, targets, bilateral_exercises, muscle_mappings = _progression_settings_from_form(form)
        save_progression_settings(
            increments,
            targets,
            self.user_paths.progression_settings,
            bilateral_exercises=bilateral_exercises,
            muscle_group_mappings=muscle_mappings,
        )

        if self.user_paths.history.exists() and self.user_paths.history.stat().st_size > 0:
            report_df = self._rebuild_progression_cache()
            self.app_state.notice = f"Saved progression settings for {len(increments)} exercises and rebuilt targets."
        else:
            report_df = self._read_dashboard_data()
            self.app_state.notice = f"Saved progression settings for {len(increments)} exercises."

        page = self._settings_page(report_df, self.app_state.notice)
        self._send_html(page)

    def _handle_garmin_mappings(self, form: cgi.FieldStorage):
        submitted_token = _field_value(form, "mapping_token")
        if not submitted_token or not secrets.compare_digest(
            submitted_token,
            self.app_state.delete_token,
        ):
            raise ValueError("The mapping request expired. Reload Settings and try again.")

        mappings = _garmin_mapping_rows_from_form(form)
        save_garmin_exercise_mappings(mappings, self.user_paths.progression_settings)
        self.app_state.draft_workout_name = None
        self.app_state.draft_workout_title = None
        self.app_state.draft_rows = None
        self.app_state.notice = f"Saved {len(mappings)} custom Garmin exercise mappings."
        report_df = self._read_dashboard_data()
        page = self._settings_page(report_df, self.app_state.notice)
        self._send_html(page)

    def _handle_routine_create(self, form: cgi.FieldStorage):
        name = _field_value(form, "routine_name")
        exercises = _routine_exercises_from_form(form)
        routine = RoutineStore(self.user_paths.routines).create(name, exercises)
        self.app_state.notice = f"Created routine '{routine['name']}' revision 1."
        self._send_html(self._settings_page(self._read_dashboard_data(), self.app_state.notice))

    def _handle_routine_update(self, form: cgi.FieldStorage):
        routine_id = _field_value(form, "routine_id")
        name = _field_value(form, "routine_name")
        exercises = _routine_exercises_from_form(form)
        routine = RoutineStore(self.user_paths.routines).update(routine_id, name, exercises)
        self.app_state.notice = f"Saved routine '{routine['name']}' revision {routine['revision']}."
        self._send_html(self._settings_page(self._read_dashboard_data(), self.app_state.notice))

    def _handle_assign_routine(self, form: cgi.FieldStorage):
        activity_id = _field_value(form, "activity_id")
        routine_id = _field_value(form, "routine_id")
        if not activity_id:
            raise ValueError("Please choose a performed workout.")
        routine = RoutineStore(self.user_paths.routines).get(routine_id)
        repository = WorkoutRepository(self.user_paths.root / ".repository")
        repository.assign_routine(
            self.user_paths, activity_id, routine["routine_id"], int(routine["revision"])
        )
        _rebuild_progression_cache_from_history(self.user_paths)
        self.app_state.notice = (
            f"Assigned routine '{routine['name']}' revision {routine['revision']} "
            f"to workout {activity_id}."
        )
        _redirect(self, f"/browse?activity_id={quote(activity_id)}")

    def _handle_preview_workout(self, form: cgi.FieldStorage):
        workout_name = _field_value(form, "workout_name")
        routine_id = _field_value(form, "routine_id")
        if not workout_name:
            raise ValueError("Please choose a workout template to preview.")
        if not routine_id:
            raise ValueError("Please choose a routine.")
        routine_store = RoutineStore(self.user_paths.routines)
        routine_store.get(routine_id)

        report_df = self._read_dashboard_data()
        if report_df.empty:
            raise GarminWorkoutExportError("No analyzed workout cache is available yet.")

        session_rows = _latest_workout_rows(report_df, workout_name)
        draft_df = session_rows
        if draft_df.empty:
            raise GarminWorkoutExportError(f"No rows found for workout '{workout_name}'.")

        draft_rows = build_workout_draft_rows(
            draft_df,
            mapping_overrides=load_garmin_exercise_mappings(
                self.user_paths.progression_settings
            ),
        )
        self.app_state.draft_workout_name = workout_name
        self.app_state.draft_workout_title = _default_workout_title(workout_name)
        self.app_state.draft_routine_id = routine_id
        self.app_state.draft_rows = draft_rows
        self.app_state.notice = f"Previewing '{workout_name}'. Edit the fields below before sending."
        page = _send_page(
            report_df,
            draft_df["Activity_ID"].astype(str).iloc[0],
            self.app_state.notice,
            workout_name,
            _default_workout_title(workout_name),
            draft_rows,
            routines=routine_store.list(),
            selected_routine_id=routine_id,
        )
        self._send_html(page)

    def _handle_preview_routine(self, form: cgi.FieldStorage):
        routine_id = _field_value(form, "routine_id")
        if not routine_id:
            raise ValueError("Please choose a routine.")
        store = RoutineStore(self.user_paths.routines)
        routine = store.get(routine_id)
        report_df = self._read_dashboard_data()
        mappings = load_garmin_exercise_mappings(self.user_paths.progression_settings)
        draft_rows = _routine_draft_rows(
            routine,
            report_df,
            lookup=fetch_garmin_exercise_lookup(),
            mapping_overrides=mappings,
        )
        workout_name = routine["name"]
        self.app_state.draft_workout_name = workout_name
        self.app_state.draft_workout_title = f"Lift {routine['name']}"
        self.app_state.draft_routine_id = routine_id
        self.app_state.draft_rows = draft_rows
        self.app_state.notice = f"Planned routine '{routine['name']}' revision {routine['revision']} using current progression targets."
        self._send_html(_send_page(
            report_df,
            None,
            self.app_state.notice,
            workout_name,
            self.app_state.draft_workout_title,
            draft_rows,
            mapping_overrides=mappings,
            routines=store.list(),
            selected_routine_id=routine_id,
        ))

    def _handle_upload(self, form: cgi.FieldStorage):
        uploaded_df = _read_uploaded_csv(form)
        if uploaded_df is None:
            raise ValueError("Please choose a CSV file before uploading.")

        uploaded_df = refine_routine_exercise_identities(
            uploaded_df,
            routine_lookup=self._routine_by_revision,
            user_mappings=load_garmin_exercise_mappings(
                self.user_paths.progression_settings
            ),
        )

        report_df = _save_uploaded_history_and_rebuild(uploaded_df, self.user_paths)
        self.app_state.notice = f"Imported {report_df['Activity_ID'].nunique() if not report_df.empty else 0} workout sessions from the upload."
        page = self._settings_page(report_df, self.app_state.notice)
        self._send_html(page)

    def _handle_send_workout(self, form: cgi.FieldStorage):
        workout_name = _field_value(form, "workout_name")
        if not workout_name:
            raise ValueError("Please choose a workout template to send.")
        routine_id = _field_value(form, "routine_id")
        if not routine_id:
            raise ValueError("Routine is required.")
        routine_store = RoutineStore(self.user_paths.routines)
        routine = routine_store.get(routine_id)

        client = self._connect_garmin(use_cached_tokens=True)

        edited_rows = _draft_rows_from_form(form)
        workout_title = _field_value(form, "workout_title", self.app_state.draft_workout_title or _default_workout_title(workout_name))
        if edited_rows:
            result = upload_strength_workout_from_rows(
                client, workout_title, edited_rows,
                routine_id=routine_id, routine_revision=routine["revision"],
            )
        else:
            report_df = self._read_dashboard_data()
            if report_df.empty:
                raise GarminWorkoutExportError("No analyzed workout cache is available yet.")
            result = upload_strength_workout(
                client,
                report_df,
                workout_name,
                mapping_overrides=load_garmin_exercise_mappings(
                    self.user_paths.progression_settings
                ),
                routine_id=routine_id,
                routine_revision=routine["revision"],
            )

        routine_store.record_plan(
            workout_id=result.get("workoutId"), workout_name=result["workoutName"],
            routine_id=routine_id, routine_revision=routine["revision"],
            exercises=edited_rows,
        )

        self.app_state.connected_email = self.app_state.connected_email or "cached Garmin session"
        self.app_state.draft_workout_name = None
        self.app_state.draft_workout_title = None
        self.app_state.draft_routine_id = None
        self.app_state.draft_rows = None
        self.app_state.notice = (
            f"{result['status'].capitalize()} Garmin workout '{result['workoutName']}'"
            f"{' with existing template' if result['status'] == 'exists' else ''}."
            " Sync Garmin Connect Mobile to send it to your watch."
        )
        report_df = self._read_dashboard_data()
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", "/browse")
        self.end_headers()

    def _handle_send_workout_companion(self, form: cgi.FieldStorage):
        workout_name = _field_value(form, "workout_name")
        if not workout_name:
            raise ValueError("Please choose a workout template to send.")
        routine_id = _field_value(form, "routine_id")
        if not routine_id:
            raise ValueError("Routine is required.")
        routine = RoutineStore(self.user_paths.routines).get(routine_id)
        rows = _draft_rows_from_form(form)
        if not rows:
            raise ValueError("The workout must contain at least one exercise.")
        title = _field_value(
            form,
            "workout_title",
            self.app_state.draft_workout_title or _default_workout_title(workout_name),
        )
        payload = encode_strength_workout_fit(
            title,
            rows,
            description=f"Gym Target routine {routine_id} revision {routine['revision']}",
        )
        handoff = COMPANION_HANDOFFS.create(
            self.current_username,
            f"{title}.fit",
            payload,
        )
        base_url = self._companion_public_base_url()
        source = f"{base_url}/companion-download/{handoff.token}"
        companion_uri = f"gymtarget://import?source={quote(source, safe='')}"
        page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Open Garmin companion</title><style>{GITHUB_DARK_THEME_CSS}</style></head>
<body><main class="page-shell"><section class="panel">
  <h1>Workout ready</h1>
  <p><strong>{html.escape(title)}</strong> is ready to upload to your watch.</p>
  <div class="actions">
    <a class="button" href="{html.escape(companion_uri, quote=True)}">Open Garmin companion</a>
    <a class="ghost-button" href="{html.escape(source, quote=True)}">Download FIT file</a>
  </div>
  <p class="small-note">The download link expires shortly and can be used once.</p>
</section></main>
<script>window.setTimeout(() => {{ window.location.href = {json.dumps(companion_uri)}; }}, 250);</script>
</body></html>"""
        self._send_html(page, cache_control="no-store")

    def _companion_public_base_url(self) -> str:
        if PUBLIC_BASE_URL:
            parsed = urlparse(PUBLIC_BASE_URL)
            loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
            if parsed.scheme != "https" and not (parsed.scheme == "http" and loopback):
                raise ValueError("GYM_PUBLIC_BASE_URL must use HTTPS")
            return PUBLIC_BASE_URL
        host = self.headers.get("Host", "")
        if re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?", host):
            return f"http://{host}"
        raise ValueError("GYM_PUBLIC_BASE_URL is required for companion handoffs")

    def _send_companion_download(self, path: str) -> None:
        token = path.removeprefix("/companion-download/")
        if not token or "/" in token:
            self.send_error(HTTPStatus.NOT_FOUND, "Workout handoff not found")
            return
        try:
            handoff = COMPANION_HANDOFFS.consume(token)
        except FileNotFoundError:
            self.send_error(HTTPStatus.NOT_FOUND, "Workout handoff not found")
            return
        payload = handoff.payload
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/vnd.ant.fit")
        self.send_header("Content-Disposition", f'attachment; filename="{handoff.filename}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("Pragma", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _handle_delete_garmin_workout(self, form: cgi.FieldStorage):
        report_df = self._read_dashboard_data()
        workouts: list[dict[str, object]] = []
        try:
            submitted_token = _field_value(form, "delete_token")
            if not submitted_token or not secrets.compare_digest(
                submitted_token,
                self.app_state.delete_token,
            ):
                raise ValueError("The delete request expired. Reload the Garmin Workouts page and try again.")

            workout_id = _field_value(form, "workout_id")
            client = self._connect_garmin(use_cached_tokens=True)
            workouts = list_garmin_workouts(client)
            matching_workout = next(
                (
                    workout
                    for workout in workouts
                    if str(workout.get("workoutId")) == workout_id
                ),
                None,
            )
            if matching_workout is None:
                raise ValueError("That workout is no longer present in Garmin Connect.")

            delete_garmin_workout(client, workout_id)
            workout_name = str(matching_workout.get("workoutName") or f"Workout {workout_id}")
            self.app_state.notice = f"Deleted Garmin workout '{workout_name}'."
            self.send_response(HTTPStatus.SEE_OTHER)
            self.send_header("Location", "/garmin-workouts")
            self.end_headers()
        except Exception as exc:
            page = _garmin_workouts_page(
                report_df,
                workouts,
                delete_token=self.app_state.delete_token,
                error=f"Could not delete workout: {exc}",
            )
            self._send_html(page, status=HTTPStatus.BAD_REQUEST)

    def _handle_account_username(self, form: cgi.FieldStorage):
        self._validate_account_token(form)
        old_username = self.current_username
        new_username = _field_value(form, "new_username")
        current_password = _field_value(form, "current_password")
        if not USER_STORE.authenticate(old_username, current_password):
            raise PermissionError("Current access pass is incorrect.")
        _mcp_token_registry().revoke(old_username)
        _mcp_oauth_registry().revoke_user(old_username)
        USER_STORE.rename_user(old_username, current_password, new_username)
        with APP_STATES_LOCK:
            state = APP_STATES.pop(old_username, self.app_state)
            APP_STATES[new_username] = state
        self.current_username = new_username
        state.notice = "Username changed. Use the new username when your browser asks you to sign in again."
        page = self._settings_page(self._read_dashboard_data(), state.notice)
        self._send_html(page)

    def _handle_account_password(self, form: cgi.FieldStorage):
        self._validate_account_token(form)
        current_password = _field_value(form, "current_password")
        new_password = _field_value(form, "new_password")
        USER_STORE.set_password(self.current_username, current_password, new_password)
        _mcp_token_registry().revoke(self.current_username)
        _mcp_oauth_registry().revoke_user(self.current_username)
        self.app_state.notice = "Access pass changed. Use it when your browser asks you to sign in again."
        page = self._settings_page(self._read_dashboard_data(), self.app_state.notice)
        self._send_html(page)

    def _handle_delete_account(self, form: cgi.FieldStorage):
        self._validate_account_token(form)
        username = self.current_username
        current_password = _field_value(form, "current_password")
        confirmation = _field_value(form, "confirm_username")
        if confirmation != username:
            raise ValueError("Account confirmation does not match the username.")
        if not USER_STORE.authenticate(username, current_password):
            raise PermissionError("Current access pass is incorrect.")
        _mcp_token_registry().revoke(username)
        _mcp_oauth_registry().revoke_user(username)
        USER_STORE.delete_user(
            username,
            current_password,
            confirmation,
        )
        with APP_STATES_LOCK:
            APP_STATES.pop(username, None)
        self._send_html(
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<title>Gym Target - Account deleted</title></head><body>"
            "<h1>Account deleted</h1><p>Your account and all of its stored data were removed.</p>"
            "</body></html>"
        )

    def _handle_mcp_token_create(self, form: cgi.FieldStorage):
        self._validate_account_token(form)
        token = _mcp_token_registry().create(
            USER_STORE, self.current_username, _field_value(form, "current_password")
        )
        page = _settings_page(
            self._read_dashboard_data(), username=self.current_username,
            user_paths=self.user_paths, app_state=self.app_state,
            mcp_metadata=_mcp_token_registry().metadata(self.current_username),
            oauth_grants=_mcp_oauth_registry().list_grants(self.current_username),
            new_mcp_token=token,
        )
        self._send_html(page, cache_control="no-store")

    def _handle_mcp_token_remove(self, form: cgi.FieldStorage):
        self._validate_account_token(form)
        _mcp_token_registry().revoke(self.current_username)
        self.app_state.notice = "MCP access removed."
        self._send_html(self._settings_page(self._read_dashboard_data(), self.app_state.notice))

    def _handle_mcp_upload_policy(self, form: cgi.FieldStorage):
        self._validate_account_token(form)
        enabled = _field_value(form, "enabled") == "1"
        _mcp_token_registry().set_upload_policy(
            USER_STORE, self.current_username, enabled,
            current_password=_field_value(form, "current_password") if enabled else None,
        )
        self.app_state.notice = f"Garmin upload {'enabled' if enabled else 'disabled'} for MCP."
        self._send_html(self._settings_page(self._read_dashboard_data(), self.app_state.notice))

    def _handle_mcp_oauth_revoke(self, form: cgi.FieldStorage):
        self._validate_account_token(form)
        _mcp_oauth_registry().revoke_grant(self.current_username, _field_value(form, "grant_id"))
        self.app_state.notice = "OAuth application access revoked."
        self._send_html(self._settings_page(self._read_dashboard_data(), self.app_state.notice))

    def _handle_update_garmin_workout(self, form: cgi.FieldStorage):
        report_df = self._read_dashboard_data()
        workouts: list[dict[str, object]] = []
        try:
            submitted_token = _field_value(form, "update_token")
            if not submitted_token or not secrets.compare_digest(
                submitted_token,
                self.app_state.delete_token,
            ):
                raise ValueError("The update request expired. Reload the workout editor and try again.")

            workout_id = _field_value(form, "workout_id")
            workout_title = _field_value(form, "workout_title")[:100]
            if not workout_title:
                raise ValueError("Workout title is required.")
            routine_id = _field_value(form, "routine_id")
            if not routine_id:
                raise ValueError("Routine is required.")
            routine_store = RoutineStore(self.user_paths.routines)
            routine = routine_store.get(routine_id)
            rows = _garmin_editor_rows_from_form(form)
            roles_by_id: dict[str, list[bool]] = {}
            for exercise in routine["exercises"]:
                roles_by_id.setdefault(str(exercise["app_exercise_id"]), []).append(
                    bool(exercise.get("optional", False))
                )
            for row in rows:
                if row.get("set_role") == "warmup":
                    continue
                roles = roles_by_id.get(str(row.get("app_exercise_id") or ""), [])
                optional = roles.pop(0) if roles else False
                row["optional"] = optional
                row["set_role"] = "optional" if optional else "required"

            client = self._connect_garmin(use_cached_tokens=True)
            workouts = list_garmin_workouts(client)
            summary = _listed_garmin_workout(workouts, workout_id)
            if summary is None:
                raise ValueError("That workout is no longer present in Garmin Connect.")
            if not _is_strength_workout(summary):
                raise ValueError("Only strength workouts can be edited here.")

            existing_detail = get_garmin_workout(client, workout_id)
            if not existing_detail.get("sportType"):
                existing_detail["sportType"] = summary.get("sportType")
            if not _is_strength_workout(existing_detail):
                raise ValueError("Garmin returned a non-strength workout for this ID.")

            rebuilt = build_strength_workout_payload_from_rows(
                workout_title, rows, lookup={},
                routine_id=routine_id, routine_revision=routine["revision"],
            )
            payload = {**existing_detail, **rebuilt, "workoutId": int(workout_id)}
            update_garmin_workout(client, workout_id, payload)
            routine_store.record_plan(
                workout_id=workout_id, workout_name=workout_title,
                routine_id=routine_id, routine_revision=routine["revision"], exercises=rows,
            )
            self.app_state.notice = f"Updated Garmin workout '{workout_title}'."
            self.send_response(HTTPStatus.SEE_OTHER)
            self.send_header("Location", "/garmin-workouts")
            self.end_headers()
        except Exception as exc:
            page = _garmin_workouts_page(
                report_df,
                workouts,
                delete_token=self.app_state.delete_token,
                error=f"Could not update workout: {exc}",
            )
            self._send_html(page, status=HTTPStatus.BAD_REQUEST)

    def _send_html(self, html_text: str, status: HTTPStatus = HTTPStatus.OK, *, cache_control: str | None = None):
        payload = html_text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        self.send_header("X-Frame-Options", "DENY")
        if cache_control:
            self.send_header("Cache-Control", cache_control)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _send_text(self, text: str, status: HTTPStatus = HTTPStatus.OK):
        payload = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _send_asset(self, path: Path):
        payload = path.read_bytes()
        content_type = {
            ".png": "image/png",
            ".webp": "image/webp",
        }.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "private, max-age=86400")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _send_history_export(self, text: str):
        payload = text.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Disposition", 'attachment; filename="workout-history.txt"')
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format, *args):
        return


def run_server(host: str = APP_HOST, port: int = APP_PORT):
    USER_STORE.initialize()
    server = ThreadingHTTPServer((host, port), GymRequestHandler)
    print(f"Gym progress analyzer running at http://{host}:{port}")
    print(f"User storage: {USER_STORE.root}")
    print(f"Available users: {', '.join(USER_STORE.list_users()) or 'none'}")
    print("App authorization: per-user HTTP Basic auth enabled")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()
