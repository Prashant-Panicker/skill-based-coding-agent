# Code Review Checklist — .NET / C# (8+)

Use this when reviewing a diff or a file the model is about to change, in
addition to (not instead of) reading the actual code. Flag violations with
file:line references; don't just recite the checklist back.

## Correctness
- [ ] Async methods actually awaited end-to-end — no `.Result`/`.Wait()` on
      a `Task` outside of `Main`/console entry points.
- [ ] `CancellationToken` threaded through and honored on any newly added
      async call chain that originates from an HTTP request.
- [ ] Nullable reference warnings not silenced with `!` without a preceding
      null check or a genuine invariant.
- [ ] EF Core: no accidental N+1 (missing `.Include`, lazy-loading
      triggered in a loop); no missing `AsNoTracking()` on read-only paths.
- [ ] New DB writes touching more than one aggregate wrapped in a
      transaction.

## Security
- [ ] No string-concatenated SQL.
- [ ] No user input passed to `Process.Start`/shell-outs unsanitized.
- [ ] Auth/authorization attributes (`[Authorize]`, policy checks) present
      on new endpoints that should require them — check against sibling
      endpoints for consistency.
- [ ] No secrets/connection strings added to appsettings.json or committed
      config.

## API/contract
- [ ] New/changed endpoints return `ProblemDetails` on error paths, not
      raw exception messages or ad hoc shapes.
- [ ] Breaking changes to a public DTO are versioned, not silently changed
      in place if the API has external consumers.
- [ ] Input validated (FluentValidation/DataAnnotations) before hitting
      business logic.

## Dependency injection & lifetimes
- [ ] New service registered with the correct lifetime (scoped services
      touching `DbContext`, no captive-dependency singleton holding a
      scoped service).
- [ ] No `new HttpClient()` — uses `IHttpClientFactory`.

## Error handling & logging
- [ ] No empty `catch` blocks; exceptions either handled meaningfully or
      allowed to propagate to central middleware.
- [ ] `ILogger` calls use message templates (`{PropertyName}`), not
      string interpolation, so logs stay structured/queryable.

## Tests
- [ ] New logic has a corresponding unit or integration test; if the
      change is a bug fix, a regression test exists that would have caught
      it.
- [ ] Tests don't depend on execution order or shared mutable static
      state.

## Style/maintainability
- [ ] Matches existing codebase conventions (naming, file-scoped
      namespaces, primary constructors) rather than introducing a new style
      inconsistently in one file.
- [ ] No obviously dead code, commented-out blocks, or leftover debug
      `Console.WriteLine`.

## How to report findings
For each issue: cite `path:line`, state the concrete risk (not just "this
is bad practice"), and suggest the fix. Group by severity (blocking vs
nice-to-have) rather than a flat list, so the person reviewing your review
can triage quickly.
