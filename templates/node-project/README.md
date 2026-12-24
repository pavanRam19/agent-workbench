# __DISPLAY_NAME__

**Status:** experimental foundation; no application behavior is implemented yet.

## Goal

Describe this project's purpose, learning outcomes, and chosen framework before
adding application code. Keep `project.json` in sync.

## Setup

Prerequisites: Node.js 22 or newer with npm. Run from `projects/__PROJECT_NAME__/`:

```powershell
npm install
```

Commit the generated `package-lock.json`; CI uses `npm ci`. Never commit `.env`;
use a sanitized `.env.example` if configuration requires credentials.

## Checks

Fast offline checks, from this project directory:

```powershell
npm run typecheck
npm test
```

`tests/setup.ts` starts an MSW server that fails any request without a handler,
so tests cannot reach live providers. Add handlers per test with `server.use()`.

There are no tests yet; `npm test` passes with no test files. Do not treat that
as a successful application check.

## Documentation

See the [docs map](docs/README.md). Keep implementation in `src/`, tests under
`tests/`, and project-specific explanations under `docs/`. Store Git-ignored task
plans in `docs/plan/<task>/`.

## License

Apache-2.0, under the repository's root license. Record any third-party content
and attribution requirements before adding it.
