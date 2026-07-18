# Code Review Checklist — Node.js 20+

## Async correctness
- [ ] No floating (un-awaited) promises — especially inside `.forEach()`
      callbacks, which do not await; should be `for...of` or
      `Promise.all(array.map(...))`.
- [ ] Independent async work in a loop uses `Promise.all`/`allSettled`
      instead of serial `await` unless ordering/backpressure genuinely
      requires it.
- [ ] Every promise chain has error handling — no silently swallowed
      rejections.
- [ ] Outbound HTTP/DB calls have a timeout (via `AbortController` or the
      client library's own option) so a slow downstream can't hang a
      request indefinitely.

## Security
- [ ] No `child_process.exec`/shell-string interpolation with
      user-controlled input — should be `execFile`/`spawn` with an argument
      array.
- [ ] No `eval`/`new Function()` on any data derived from user input.
- [ ] New public endpoints have input validation (Zod/Joi/class-validator)
      before touching business logic.
- [ ] No secrets/API keys added to code or `.env` files committed to the
      repo.
- [ ] CORS config isn't newly opened to `*` with credentials enabled.

## Error handling & process stability
- [ ] Route/handler errors go through centralized error-handling
      middleware, not ad hoc per-route try/catch with inconsistent
      responses.
- [ ] No new code path that could crash the process on bad input without
      going through the app's error boundary.

## Performance
- [ ] No new synchronous CPU-heavy work on the request path
      (`crypto.*Sync`, large synchronous JSON parsing, tight synchronous
      loops) that would block the event loop — offloaded to a worker thread
      or queue if unavoidable.

## Package hygiene
- [ ] New dependency actually necessary (not reinventing something Node's
      built-ins or an existing project dependency already covers).
- [ ] Lockfile updated and committed alongside the `package.json` change.

## TypeScript (if used)
- [ ] No `any` introduced where `unknown` + narrowing or a generic would
      work.
- [ ] Types shared with the client (if a shared package/workspace exists)
      rather than duplicated.

## Tests
- [ ] New logic has a Vitest/Jest test; HTTP-layer changes have a
      Supertest (or framework test client) test.
- [ ] Tests mock at the network/DB boundary, not by stubbing out the
      function under test itself.

## How to report findings
Cite `path:line`. Flag anything that can hang the event loop or leave a
promise unhandled as blocking — these are the failure modes that only show
up under production load, not in a quick manual test.
