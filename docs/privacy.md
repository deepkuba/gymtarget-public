# Privacy and development boundaries

The repository contains application code, tests, and static artwork. It contains no account-specific seed plan, production activity export, account credential file, or predefined remote installation origin. Test identities use generic names and reserved example domains. Body-composition test values are deliberately constructed examples.

Running the application can create sensitive data: workout and body-composition records, account password verifiers, upstream session credentials, and MCP authorization metadata. Use separate runtime directories. Ignore rules reduce accidental inclusion; they do not replace review before adding files or sharing logs.

The application has known privacy and security work remaining:

- Complete account deletion across shared metadata, audit logs, temporary state, and backups.
- Apply consistent sensitive-response caching and bounded lifetime for pending MFA credentials.
- Review broad read permissions for body composition and other activity summaries.
- Harden account bootstrap, browser request protection, request limits, and authentication throttling.
- Move to official provider authorization and minimize data sent to external advisors.

Charts currently load a third-party Plotly script, and optional exercise videos load from their external source. Those requests disclose ordinary network/browser information. An MCP client authorized to read health data receives that data; review its permissions and processing policies before connecting it.

Do not post account credentials, health exports, or unredacted runtime logs in public issues. CI uses test data and has no deployment or provider credentials configured by this project.
