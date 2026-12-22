# Twiggy Genie workspace

Read [PROJECT_STATUS.md](PROJECT_STATUS.md) before changing a feature. Use it as the single source of truth for what works and what is next. Follow the user's latest priority.

## Git and documentation

- Work on dev. Keep main as the release baseline until the project is complete and the user requests the final merge.
- For each completed change, inspect the staged diff for secrets and unrelated files. Commit only that change and push it to origin/dev before starting another commit. Verify the remote result. If a push fails, resolve it before creating another commit. Never force push.
- Explain code changes in plain language. Keep README.md setup, .env.example, safe demo login instructions, feature status, test results and AI usage log current. Never publish private credentials.
- Keep ARCHITECTURE.md and architecture.drawio aligned with changes to services, data relationships, approval flow and design trade-offs. Distinguish planned work from verified behaviour.

- Work on one small, testable feature at a time unless the user requests a broader change. Identify the feature ID, prerequisites and completion check before implementation.
- Update PROJECT_STATUS.md in the same change whenever a feature is added, modified, fixed, blocked, reopened or completed. Keep stable IDs and add a row for new scope.
- Keep the headline counts, date, current capabilities, next action, row status and work log consistent. Record test commands, results and relevant file links. Include the cause and next action for blocked work.
- Mark Done only after verifying the row's completion check. Report any skipped checks or incomplete integration honestly. Keep design documents aligned when contracts change. Never put secrets in evidence.
