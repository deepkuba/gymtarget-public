# Roadmap

These are planned development milestones, not prerequisites for making source code publicly visible. No release dates are committed.

## Part 1 — Make the application publicly usable

1. **Security hardening and repeatable scans.** Harden account bootstrap, browser/companion request protections, authentication throttling, request limits, and sensitive-data handling. Add dependency, secret, static-code, and image scanning where applicable. Done when release checks and isolation regression tests pass, and a fresh installation cannot accept blank credentials.
2. **Portable installation and configurable branding.** Make installation-specific URLs, storage, product name, logo, and colors configurable. Keep infrastructure and private operational settings separate from application code. Document supported platforms and backup/restore. Done when independent installations work without source edits. Hosted organization tenancy and billing are separate scope.
3. **Database migration.** Introduce storage interfaces and stable user IDs, then migrate users, routines, activities, drafts, authorization metadata, audit data, and job state. Select supported database engines and implement a repeatable importer, validation, backup, and rollback. Done when multi-user fixtures migrate without data loss and concurrent access remains isolated.
4. **Official Garmin authorization.** Confirm developer-program access, supported API operations, historical-data availability, and permitted AI/MCP use. Replace password/MFA collection with approved authorization, token lifecycle, and event handling. Done when users connect and revoke independently and reconnect without losing existing history. External approval is a dependency.
5. **Non-Garmin integrations.** Define a shared activity/workout model with explicit provider capabilities and provenance. Start with manual/CSV/FIT workflows, then choose and implement one external integration based on user needs and available API access. Done when imports are idempotent and duplicate activities across sources are reconciled.

## Part 2 — New features

1. **In-app LLM advisor.** Provide opt-in advice from a bounded user-scoped data snapshot, clear data-sharing controls, provider/model configuration, and spending limits. Generate validated, editable drafts and require approval for external writes. Done when evaluations cover privacy isolation, malicious imported text, incorrect units, missing data, and provider failures.
2. **Automatic workout planning on a schedule.** Add durable timezone-aware jobs, retry/idempotency controls, pause/resume, and run history. Generate reviewable drafts by default. Done when restarts, duplicate workers, missed runs, and daylight-saving transitions do not create duplicate effects. LLM use is optional.
3. **Weekly planning across gym and other activities.** Combine available time, fixed commitments, priorities, and recovery constraints. Support manual activities before all external integrations exist. Done when locked events and manual overrides survive replanning, conflicts are explained, and timezone changes/duplicate imports do not distort the plan.

## Sequence

Prioritize security and portable configuration. Develop storage interfaces and the database plan while seeking official provider access. An advisor prototype can use existing local/manual data. Durable scheduling needs persistent job storage; weekly planning needs a shared activity model but can start with manual entries. These milestones can be delivered incrementally.
