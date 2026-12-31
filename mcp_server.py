from __future__ import annotations

import functools
import secrets
import time
from dataclasses import dataclass
from datetime import date
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

from garmin_service import connect_garmin, has_cached_tokens, list_garmin_workouts
from mcp_config import McpConfig
from mcp_auth import BearerAuthMiddleware, REQUEST_PRINCIPAL, require_scope
from mcp_audit import McpAuditLog
from mcp_oauth import OAuthRegistry
from mcp_oauth_app import OAuthApplication
from mcp_rate_limits import RateLimiter
from mcp_garmin_workouts import McpGarminWorkoutService
from mcp_garmin_weight import McpGarminWeightService
from mcp_garmin_activities import McpGarminActivitiesService
from mcp_workout_models import PlannedWorkoutInput, RoutineInput
from mcp_tokens import McpTokenRegistry, TokenPrincipal
from user_storage import UserStore
from workout_drafts import WorkoutDraftStore
from workout_repository import WorkoutRepository
from workout_services import WorkoutServices
from routines import RoutineStore, compare_routine_workouts


@dataclass
class McpRuntime:
    config: McpConfig
    store: UserStore
    tokens: McpTokenRegistry
    oauth: OAuthRegistry
    repository: WorkoutRepository
    services: WorkoutServices
    drafts: WorkoutDraftStore
    limiter: RateLimiter
    audit: McpAuditLog
    garmin_workouts: McpGarminWorkoutService
    garmin_weight: McpGarminWeightService
    garmin_activities: McpGarminActivitiesService


def build_runtime(config: McpConfig | None = None) -> McpRuntime:
    config = config or McpConfig.from_env()
    store = UserStore(config.users_dir)
    store.initialize()
    tokens = McpTokenRegistry(config.private_dir)
    repository = WorkoutRepository(config.private_dir, default_page_size=config.default_page_size, max_page_size=config.max_page_size)
    drafts = WorkoutDraftStore(
        ttl_seconds=config.draft_ttl_seconds, max_title=config.title_chars,
        max_description=config.description_chars, max_exercises=config.max_exercises,
        max_steps=config.max_steps,
    )
    return McpRuntime(
        config, store, tokens, OAuthRegistry(config.private_dir, code_ttl=config.oauth_code_ttl_seconds,
            access_ttl=config.oauth_access_ttl_seconds, refresh_idle_ttl=config.oauth_refresh_idle_ttl_seconds,
            refresh_absolute_ttl=config.oauth_refresh_absolute_ttl_seconds, max_clients=config.oauth_max_clients,
            resource_url=config.resource_url),
        repository, WorkoutServices(repository, config.private_dir),
        drafts,
        RateLimiter(), McpAuditLog(config.private_dir / "audit", retention_days=config.audit_retention_days),
        McpGarminWorkoutService(drafts, max_page_size=config.max_page_size),
        McpGarminWeightService(),
        McpGarminActivitiesService(),
    )


def create_mcp_application(runtime: McpRuntime | None = None) -> tuple[MCPServer, Any]:
    runtime = runtime or build_runtime()
    server = MCPServer("Gym Progress Analyzer", instructions="Access only the authenticated user's workout and Garmin health data.")

    def scope() -> tuple[TokenPrincipal, Any]:
        principal = REQUEST_PRINCIPAL.get()
        return principal, runtime.store.user_paths(principal.username)

    def read_limit(principal: TokenPrincipal) -> None:
        require_scope(principal, "workouts:read")
        runtime.limiter.check(principal.generation_id, "read", limit=runtime.config.read_calls_per_minute, window_seconds=60)

    def routine_store(paths) -> RoutineStore:
        return RoutineStore(paths.routines)

    def with_routine_difference(paths, workout: dict) -> dict:
        store = routine_store(paths)
        plan = store.find_plan(workout_name=workout.get("workout_name"))
        routine_ids = {item.get("routine_id") for item in workout.get("sets", []) if item.get("routine_id")}
        routine_revisions = {item.get("routine_revision") for item in workout.get("sets", []) if item.get("routine_revision")}
        if len(routine_ids) == 1 and len(routine_revisions) == 1:
            routine_id = next(iter(routine_ids))
            routine_revision = next(iter(routine_revisions))
            planned = None
        elif plan:
            routine_id = plan["routine_id"]
            routine_revision = plan["routine_revision"]
            planned = plan["exercises"]
        else:
            return {**workout, "routine": None, "routine_difference": None}
        routine = store.get(routine_id, revision=routine_revision)
        realized = [
            {
                "app_exercise_id": item["app_exercise_id"],
                "name": item["app_exercise_name"],
                "sets": 1,
                "set_role": item.get("set_role", "work"),
            }
            for item in workout.get("sets", [])
        ]
        return {
            **workout,
            "routine": {"routine_id": routine["routine_id"], "name": routine["name"], "revision": routine["revision"]},
            "routine_difference": compare_routine_workouts(
                routine["exercises"], planned=planned, realized=realized,
            ),
        }

    def audited(action: str):
        def decorate(function):
            @functools.wraps(function)
            def wrapped(*args, **kwargs):
                started = time.monotonic()
                outcome = "allowed"
                result = None
                try:
                    result = function(*args, **kwargs)
                    return result
                except (ValueError, TypeError) as exc:
                    outcome = "invalid"
                    raise ToolError(str(exc)) from exc
                except (PermissionError, FileNotFoundError) as exc:
                    outcome = "denied"
                    raise ToolError(str(exc)) from exc
                except Exception:
                    outcome = "failed"
                    raise
                finally:
                    principal = REQUEST_PRINCIPAL.get(None)
                    if principal:
                        workout_id = result.get("workout_id") if isinstance(result, dict) else None
                        runtime.audit.record(
                            correlation_id=secrets.token_urlsafe(12), username=principal.username,
                            action=action, outcome=outcome,
                            duration_ms=int((time.monotonic() - started) * 1000),
                            garmin_workout_id=workout_id,
                        )
            return wrapped
        return decorate

    @server.tool(description="List the authenticated user's strength workout history, newest first.", meta={"securitySchemes": [{"type": "oauth2", "scopes": ["workouts:read"]}]})
    @audited("list_workout_history")
    def list_workout_history(from_date: str | None = None, to_date: str | None = None, cursor: str | None = None, page_size: int | None = None) -> dict:
        principal, paths = scope(); read_limit(principal)
        return runtime.repository.list_history(
            paths,
            from_date=date.fromisoformat(from_date) if from_date else None,
            to_date=date.fromisoformat(to_date) if to_date else None,
            cursor=cursor,
            page_size=page_size,
        )

    @server.tool(description="Get one performed strength workout by its activity ID.", meta={"securitySchemes": [{"type": "oauth2", "scopes": ["workouts:read"]}]})
    @audited("get_workout")
    def get_workout(activity_id: str) -> dict:
        principal, paths = scope(); read_limit(principal)
        result = runtime.repository.get_workout(paths, activity_id)
        if result is None:
            raise ValueError("Workout not found")
        return with_routine_difference(paths, result)

    @server.tool(description="Get the authenticated user's most recent performed workout overall.", meta={"securitySchemes": [{"type": "oauth2", "scopes": ["workouts:read"]}]})
    @audited("get_last_workout")
    def get_last_workout() -> dict:
        principal, paths = scope(); read_limit(principal)
        result = runtime.repository.get_last_workout(paths)
        if result is None:
            raise ValueError("Workout not found")
        return with_routine_difference(paths, result)

    @server.tool(description="Calculate deterministic progression targets for one performed workout.", meta={"securitySchemes": [{"type": "oauth2", "scopes": ["workouts:read"]}]})
    @audited("get_workout_targets")
    def get_workout_targets(activity_id: str) -> dict:
        principal, paths = scope(); read_limit(principal)
        result = runtime.services.targets(paths, activity_id)
        if result is None:
            raise ValueError("Workout not found")
        return result

    @server.tool(description="Run an incremental Garmin strength-history synchronization.", meta={"securitySchemes": [{"type": "oauth2", "scopes": ["workouts:sync"]}]})
    @audited("sync_workout_history")
    def sync_workout_history() -> dict:
        principal, paths = scope()
        require_scope(principal, "workouts:sync")
        runtime.limiter.check(principal.generation_id, "sync", limit=1, window_seconds=runtime.config.sync_cooldown_seconds)
        return runtime.services.sync(paths)

    @server.tool(description="List Garmin-compatible exercise mappings for the authenticated user.", meta={"securitySchemes": [{"type": "oauth2", "scopes": ["workouts:read"]}]})
    @audited("list_exercise_mappings")
    def list_exercise_mappings(search: str | None = None, cursor: str | None = None, page_size: int = 25) -> dict:
        principal, paths = scope(); read_limit(principal)
        return runtime.services.mappings(paths, search=search, cursor=cursor, page_size=page_size)

    @server.tool(description="Validate an authored workout and create an expiring immutable preview.", meta={"securitySchemes": [{"type": "oauth2", "scopes": ["workouts:draft"]}]})
    @audited("create_workout_draft")
    def create_workout_draft(workout: PlannedWorkoutInput) -> dict:
        principal, paths = scope()
        require_scope(principal, "workouts:draft")
        runtime.limiter.check(principal.generation_id, "draft", limit=runtime.config.draft_calls_per_hour, window_seconds=3600)
        names: set[str] = set()
        if has_cached_tokens(paths.garmin_tokens):
            try:
                client = connect_garmin(use_cached_tokens=True, token_dir=paths.garmin_tokens)
                names = {str(item.get("workoutName", "")) for item in list_garmin_workouts(client)}
            except Exception:
                names = set()
        authored = workout.as_authored_workout()
        routine = routine_store(paths).get(authored["routine_id"])
        authored.update({"routine_revision": routine["revision"], "routine_exercises": routine["exercises"]})
        return runtime.drafts.create(
            principal.username, principal.generation_id, authored,
            allowed_mappings=runtime.services.allowed_mappings(paths), existing_names=names,
        )

    @server.tool(description="Explicitly confirm and upload a previously previewed workout draft.", meta={"securitySchemes": [{"type": "oauth2", "scopes": ["garmin:upload"]}]})
    @audited("upload_workout_draft")
    def upload_workout_draft(draft_id: str, confirm_upload: bool) -> dict:
        principal, paths = scope()
        require_scope(principal, "garmin:upload")
        runtime.limiter.check(principal.generation_id, "upload", limit=runtime.config.upload_calls_per_hour, window_seconds=3600)
        if not principal.allow_garmin_upload:
            raise PermissionError("Garmin upload is disabled for this MCP token.")
        client = connect_garmin(use_cached_tokens=True, token_dir=paths.garmin_tokens)
        result = runtime.drafts.upload(
            draft_id, username=principal.username, generation_id=principal.generation_id,
            allow_upload=principal.allow_garmin_upload, confirm_upload=confirm_upload, client=client,
        )
        routine_store(paths).record_plan(
            workout_id=result.get("workout_id"), workout_name=result["uploaded_name"],
            routine_id=result["routine_id"], routine_revision=result["routine_revision"],
            exercises=result.pop("planned_exercises"),
        )
        return result

    @server.tool(description="List planned workouts in the authenticated user's Garmin account.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
        meta={"securitySchemes": [{"type": "oauth2", "scopes": ["workouts:read"]}]})
    @audited("list_planned_garmin_workouts")
    def list_planned_garmin_workouts(cursor: str | None = None, page_size: int = 25) -> dict:
        principal, paths = scope(); read_limit(principal)
        client = connect_garmin(use_cached_tokens=True, token_dir=paths.garmin_tokens)
        return runtime.garmin_workouts.list(client, cursor=cursor, page_size=page_size)

    @server.tool(description="Get one planned Garmin strength workout as an editable exercise plan.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
        meta={"securitySchemes": [{"type": "oauth2", "scopes": ["workouts:read"]}]})
    @audited("get_planned_garmin_workout")
    def get_planned_garmin_workout(workout_id: str) -> dict:
        principal, paths = scope(); read_limit(principal)
        client = connect_garmin(use_cached_tokens=True, token_dir=paths.garmin_tokens)
        result = runtime.garmin_workouts.get(client, workout_id)
        plan = routine_store(paths).find_plan(workout_id=workout_id)
        if not plan:
            return {**result, "routine": None, "routine_difference": None}
        routine = routine_store(paths).get(plan["routine_id"], revision=plan["routine_revision"])
        return {
            **result,
            "routine": {"routine_id": routine["routine_id"], "name": routine["name"], "revision": routine["revision"]},
            "routine_difference": compare_routine_workouts(routine["exercises"], planned=result["exercises"]),
        }

    @server.tool(description="Replace one planned Garmin strength workout after explicit confirmation.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False),
        meta={"securitySchemes": [{"type": "oauth2", "scopes": ["garmin:upload"]}]})
    @audited("update_planned_garmin_workout")
    def update_planned_garmin_workout(workout_id: str, workout: PlannedWorkoutInput, confirm_update: bool) -> dict:
        principal, paths = scope(); require_scope(principal, "garmin:upload")
        if not principal.allow_garmin_upload: raise PermissionError("Garmin writes are disabled for this MCP credential.")
        runtime.limiter.check(principal.generation_id, "upload", limit=runtime.config.upload_calls_per_hour, window_seconds=3600)
        client = connect_garmin(use_cached_tokens=True, token_dir=paths.garmin_tokens)
        authored = workout.as_authored_workout()
        routine = routine_store(paths).get(authored["routine_id"])
        authored.update({"routine_revision": routine["revision"], "routine_exercises": routine["exercises"]})
        result = runtime.garmin_workouts.update(client, workout_id, authored,
            allowed_mappings=runtime.services.allowed_mappings(paths), confirm=confirm_update)
        routine_store(paths).record_plan(
            workout_id=workout_id, workout_name=result["workout_name"],
            routine_id=routine["routine_id"], routine_revision=routine["revision"],
            exercises=authored["exercises"],
        )
        return result

    @server.tool(description="Permanently delete one planned Garmin workout after explicit confirmation.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False),
        meta={"securitySchemes": [{"type": "oauth2", "scopes": ["garmin:upload"]}]})
    @audited("delete_planned_garmin_workout")
    def delete_planned_garmin_workout(workout_id: str, confirm_delete: bool) -> dict:
        principal, paths = scope(); require_scope(principal, "garmin:upload")
        if not principal.allow_garmin_upload: raise PermissionError("Garmin writes are disabled for this MCP credential.")
        runtime.limiter.check(principal.generation_id, "upload", limit=runtime.config.upload_calls_per_hour, window_seconds=3600)
        client = connect_garmin(use_cached_tokens=True, token_dir=paths.garmin_tokens)
        return runtime.garmin_workouts.delete(client, workout_id, confirm=confirm_delete)

    @server.tool(description="Get the authenticated user's Garmin weight and available body-composition history for an inclusive date range of up to 366 days.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
        meta={"securitySchemes": [{"type": "oauth2", "scopes": ["workouts:read"]}]})
    @audited("get_garmin_weight_history")
    def get_garmin_weight_history(from_date: str, to_date: str) -> dict:
        principal, paths = scope()
        require_scope(principal, "workouts:read")
        runtime.limiter.check(principal.generation_id, "read", limit=runtime.config.read_calls_per_minute, window_seconds=60)
        client = connect_garmin(use_cached_tokens=True, token_dir=paths.garmin_tokens)
        return runtime.garmin_weight.get(client, from_date, to_date)

    @server.tool(description="List the authenticated user's non-strength Garmin activities for recovery and workout-planning context. These activities are never included in lifting history or progression metrics.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
        meta={"securitySchemes": [{"type": "oauth2", "scopes": ["workouts:read"]}]})
    @audited("list_other_garmin_activities")
    def list_other_garmin_activities(from_date: str, to_date: str) -> dict:
        principal, paths = scope()
        read_limit(principal)
        client = connect_garmin(use_cached_tokens=True, token_dir=paths.garmin_tokens)
        return runtime.garmin_activities.list(client, from_date, to_date)

    @server.tool(description="Get recorded primary and secondary muscle-group set metrics per workout and Monday-to-Sunday week.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
        meta={"securitySchemes": [{"type": "oauth2", "scopes": ["workouts:read"]}]})
    @audited("get_muscle_group_metrics")
    def get_muscle_group_metrics(from_date: str | None = None, to_date: str | None = None) -> dict:
        principal, paths = scope(); read_limit(principal)
        return runtime.services.muscle_metrics(paths, from_date=from_date, to_date=to_date)

    @server.tool(description="Get linear per-muscle rest timers derived only from completed strength workouts. Primary exposure uses 48 hours and secondary exposure uses 24 hours; warm-ups and non-strength activities are excluded.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
        meta={"securitySchemes": [{"type": "oauth2", "scopes": ["workouts:read"]}]})
    @audited("get_muscle_rest_timers")
    def get_muscle_rest_timers() -> dict:
        principal, paths = scope(); read_limit(principal)
        return runtime.services.muscle_rest_timers(paths)

    @server.tool(description="List the authenticated user's current routines.", meta={"securitySchemes": [{"type": "oauth2", "scopes": ["workouts:read"]}]})
    @audited("list_routines")
    def list_routines() -> dict:
        principal, paths = scope(); read_limit(principal)
        return {"routines": routine_store(paths).list()}

    @server.tool(description="Get one routine revision; omit revision for the current version.", meta={"securitySchemes": [{"type": "oauth2", "scopes": ["workouts:read"]}]})
    @audited("get_routine")
    def get_routine(routine_id: str, revision: int | None = None) -> dict:
        principal, paths = scope(); read_limit(principal)
        return routine_store(paths).get(routine_id, revision=revision)

    @server.tool(description="Create a named routine containing exercise identities and set counts.", meta={"securitySchemes": [{"type": "oauth2", "scopes": ["workouts:draft"]}]})
    @audited("create_routine")
    def create_routine(routine: RoutineInput) -> dict:
        principal, paths = scope(); require_scope(principal, "workouts:draft")
        runtime.limiter.check(principal.generation_id, "draft", limit=runtime.config.draft_calls_per_hour, window_seconds=3600)
        name, exercises = routine.as_routine()
        return routine_store(paths).create(name, exercises)

    @server.tool(description="Create a new immutable revision of an existing routine.", meta={"securitySchemes": [{"type": "oauth2", "scopes": ["workouts:draft"]}]})
    @audited("update_routine")
    def update_routine(routine_id: str, routine: RoutineInput) -> dict:
        principal, paths = scope(); require_scope(principal, "workouts:draft")
        runtime.limiter.check(principal.generation_id, "draft", limit=runtime.config.draft_calls_per_hour, window_seconds=3600)
        name, exercises = routine.as_routine()
        return routine_store(paths).update(routine_id, name, exercises)

    @server.tool(
        description="Assign an exact routine revision to an already performed workout without changing any performed sets; returns the routine-versus-realized difference.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
        meta={"securitySchemes": [{"type": "oauth2", "scopes": ["workouts:draft"]}]},
    )
    @audited("assign_routine")
    def assign_routine(activity_id: str, routine_id: str, routine_revision: int) -> dict:
        principal, paths = scope()
        require_scope(principal, "workouts:draft")
        runtime.limiter.check(principal.generation_id, "draft", limit=runtime.config.draft_calls_per_hour, window_seconds=3600)
        routine_store(paths).get(routine_id, revision=routine_revision)
        runtime.repository.assign_routine(paths, activity_id, routine_id, routine_revision)
        workout = runtime.repository.get_workout(paths, activity_id)
        if workout is None:
            raise ValueError("Workout not found")
        return with_routine_difference(paths, workout)

    inner = server.streamable_http_app(
        streamable_http_path="/mcp", stateless_http=True, json_response=True,
        max_request_body_size=runtime.config.request_body_bytes,
        transport_security=TransportSecuritySettings(
            allowed_hosts=[runtime.config.public_host, f"{runtime.config.public_host}:*", "127.0.0.1:*", "localhost:*"],
            allowed_origins=[f"https://{runtime.config.public_host}"],
        ),
    )
    authenticated = BearerAuthMiddleware(inner, runtime.tokens, runtime.oauth,
        max_body_bytes=runtime.config.request_body_bytes,
        resource_metadata_url=runtime.config.issuer_url + "/.well-known/oauth-protected-resource").with_user_store(runtime.store)
    app = OAuthApplication(authenticated, runtime.config, runtime.oauth, runtime.store)
    return server, app


class LazyMcpApplication:
    def __init__(self) -> None:
        self._app: Any | None = None
        self._lock = __import__("threading").Lock()

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if self._app is None:
            with self._lock:
                if self._app is None:
                    _, self._app = create_mcp_application()
        await self._app(scope, receive, send)


app = LazyMcpApplication()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8001)
