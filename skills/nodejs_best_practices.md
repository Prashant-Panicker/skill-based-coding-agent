# Node.js 20+ Engineering Best Practices

Baseline for Node 20/22 LTS backend/tooling code (Express, Fastify, NestJS,
or plain Node). For a specific package's current API/version, use `fetch_url`
against npm (`https://www.npmjs.com/package/<name>`) or the project's GitHub
README rather than assuming — npm ecosystem churns quickly.

## Runtime & module system
- ESM (`"type": "module"`, `import`/`export`) for new projects; CommonJS
  only when maintaining an existing CJS codebase or a dependency forces it.
- Use built-in `node:` protocol imports (`import fs from 'node:fs/promises'`)
  to make built-ins unambiguous.
- Target the LTS runtime the project's `engines` field declares; use native
  fetch (global since Node 18) instead of adding `axios`/`node-fetch` unless
  you need interceptors/retries beyond what a small wrapper gives you.
- Use `node --watch` / `tsx watch` for dev reload instead of nodemon where
  the Node version supports it natively.

## Async patterns
- `async`/`await` throughout; avoid mixing callback-style and promise-style
  code in the same module.
- Every `await` in a loop that's independent work should usually be
  `Promise.all`/`Promise.allSettled` instead of serial awaits, unless
  ordering or backpressure genuinely requires serial execution.
- Always handle rejected promises — no floating promises. Enable
  `no-floating-promises` (typescript-eslint) if using TypeScript, and set
  a global `unhandledRejection` handler that at least logs before the
  process exits.
- Use `AbortController`/`AbortSignal` to cancel in-flight fetches/DB calls on
  timeout or client disconnect instead of letting them run to completion
  unused.

## API/server layer (Express/Fastify/NestJS)
- Centralized error-handling middleware; never let an unhandled exception in
  a route handler crash the whole process without at least an
  `uncaughtException` safety net that logs and exits cleanly (let a process
  manager restart it — don't try to "recover" from unknown state).
- Validate all input at the boundary with a schema library (Zod, Joi,
  class-validator for NestJS) before it touches business logic.
- Use structured JSON logging (pino, winston) with request-correlation IDs,
  not `console.log`.
- Rate limiting and body-size limits on public endpoints
  (`express-rate-limit` / Fastify's built-in rate-limit plugin) — don't
  leave these unset in production configs.

## Security
- `npm audit` (or `npm audit fix` reviewed, not blindly applied) as part of
  CI; pin dependency versions with a lockfile committed to the repo.
- Never `eval`, `new Function()`, or `child_process.exec` with
  unsanitized user input — use `execFile`/`spawn` with an argument array
  instead of a shell string when running anything user-influenced.
- Helmet (or Fastify's `@fastify/helmet`) for standard HTTP security
  headers; CORS explicitly allowlisted, never `*` with credentials.
- Secrets from environment variables / a secrets manager, never committed —
  `.env` files belong in `.gitignore`.

## TypeScript (when used)
- `strict: true` in `tsconfig.json` for new projects.
- Avoid `any`; use `unknown` + narrowing, or generics, when the exact shape
  isn't known upfront.
- Share types between client and server via a common package/workspace
  rather than duplicating interface definitions.

## Package management & project hygiene
- Lockfile (`package-lock.json`/`pnpm-lock.yaml`/`yarn.lock`) always
  committed; CI installs with `--frozen-lockfile`/`npm ci`, never a bare
  `install` that can silently update versions.
- Scripts in `package.json` for the common flows (`build`, `test`, `lint`,
  `dev`) so CI and developers use the same entry points.
- Monorepos: npm/pnpm/yarn workspaces (or Nx/Turborepo on top) rather than
  hand-rolled symlinking.

## Testing
- Vitest or Jest for unit/integration tests; Supertest (or the framework's
  own test client) for HTTP-layer integration tests without a real network
  socket.
- Testcontainers (or the framework's in-memory equivalent) for
  Postgres/Redis/Kafka integration tests instead of mocking the DB driver
  entirely.
- Contract tests (Pact, or shared OpenAPI/JSON-schema validation) between
  services that talk to each other, if the repo is part of a
  microservice/monorepo split.

## Observability
- OpenTelemetry SDK (`@opentelemetry/sdk-node`) for traces/metrics if the
  service is part of a distributed system, exporting OTLP to whatever
  backend the org uses (App Insights, Datadog, etc.) rather than building
  custom instrumentation.
- Health-check endpoint (`/healthz`/`/livez`/`/readyz`) that actually checks
  downstream dependencies (DB, cache) rather than just returning 200
  unconditionally.

## Common failure modes to catch in review
- Floating (un-awaited, unhandled) promises, especially inside
  `.forEach()` callbacks — `forEach` does not await; use a `for...of` loop
  or `Promise.all(array.map(...))` instead.
- `child_process.exec`/shell string interpolation with any user-controlled
  input.
- Missing `await` before a call that returns a promise, silently swallowing
  errors.
- Blocking the event loop with synchronous CPU-heavy work
  (`crypto.*Sync`, large `JSON.parse` on the request path, tight
  synchronous loops) instead of offloading to a worker thread or a queue.
- No timeout on outbound HTTP/DB calls, so a slow downstream can hang a
  request indefinitely.
