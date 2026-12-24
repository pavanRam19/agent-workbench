---
applyTo: "projects/__PROJECT_NAME__/**"
---

# __DISPLAY_NAME__ (TypeScript)

- Read `projects/__PROJECT_NAME__/README.md` and its `docs/README.md` docs map
  first; open only the docs the task needs.
- Code lives in `src/`; tests are `tests/**/*.test.ts`. Dependencies,
  configuration, and docs stay inside this project.
- Fast offline checks, from `projects/__PROJECT_NAME__/`: `npm run typecheck`,
  `npm test`. Install with `npm ci` when `package-lock.json` exists.
- Ordinary tests mock providers with MSW handlers; unhandled requests fail.
  Live provider runs need explicit approval.
- Commit `package-lock.json` with dependency changes. Never commit `.env`.
- TODO: replace this line with verified project constraints (architecture,
  trust boundaries, cost limits) once they exist.
