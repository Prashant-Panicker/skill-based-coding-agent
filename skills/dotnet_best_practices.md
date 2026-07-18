# .NET 8+ Engineering Best Practices

Reference checklist for writing and modifying C# / ASP.NET Core code (.NET 8, 9, 10).
This is a static baseline — if the task involves a specific new API or a package
version you're unsure about, use `fetch_url` against Microsoft Learn
(`https://learn.microsoft.com/...`) or the package's NuGet/GitHub page rather than
guessing.

## Project & solution structure
- Prefer minimal hosting (`Program.cs` top-level statements) over `Startup.cs` for
  new .NET 8+ projects.
- One `.sln` per repo (or per deployable group), one project per logical
  boundary (Api, Application, Domain, Infrastructure) — keep dependencies
  pointing inward (Clean/Onion architecture) when the codebase is more than a
  trivial CRUD service.
- Use `Directory.Build.props` / `Directory.Packages.props` (central package
  management) to pin package versions once across the solution instead of
  per-csproj.

## API design (ASP.NET Core)
- Use minimal APIs for small/medium services, controllers for larger surfaces
  that benefit from filters/conventions; don't mix styles inconsistently in
  the same codebase.
- Always validate input with a dedicated validator (FluentValidation or
  DataAnnotations) — never trust `[FromBody]` payloads directly.
- Return `Results.Problem` / `ProblemDetails` (RFC 7807) for errors instead of
  bare strings or ad-hoc JSON shapes.
- Use API versioning (`Asp.Versioning.Http`) from the start if the API has
  external consumers.
- Enable `Microsoft.AspNetCore.OpenApi` / Swashbuckle for discoverability;
  keep DTOs separate from EF entities.

## Async & performance
- `async`/`await` all the way down for I/O-bound work; never block on async
  code with `.Result` or `.Wait()` (deadlock risk in non-ASP.NET contexts,
  thread-pool starvation in ASP.NET).
- Pass `CancellationToken` through every async method signature that reaches
  an HTTP request or DB call, and honor it.
- Use `IAsyncEnumerable<T>` for streaming large result sets instead of
  materializing full lists.
- Prefer `ValueTask` only in hot paths with measured allocation pressure —
  default to `Task` otherwise; `ValueTask` has sharp edges (can't be awaited
  twice).
- Use `ArrayPool<T>` / `Span<T>` in genuinely hot, allocation-sensitive code
  only — don't reach for them by default, they hurt readability.

## Dependency injection & configuration
- Register services with the narrowest lifetime that's correct: `Scoped` for
  anything touching `DbContext`, `Singleton` for stateless/thread-safe
  services, `Transient` sparingly.
- Never resolve scoped services from a singleton via the root provider
  (captive dependency bug) — inject `IServiceScopeFactory` instead.
- Bind configuration with the options pattern (`IOptions<T>` /
  `IOptionsSnapshot<T>` for values that can change at runtime) instead of
  reading `IConfiguration` ad hoc throughout the codebase.
- Use `IHttpClientFactory` (typed or named clients) — never `new
  HttpClient()` per request (socket exhaustion).

## Entity Framework Core
- Use `AsNoTracking()` for read-only queries.
- Avoid N+1 queries: use `.Include()`/`.ThenInclude()` or projection
  (`Select` into a DTO) instead of lazy loading in hot paths.
- Wrap multi-step writes in an explicit transaction
  (`ExecutionStrategy`-aware if using retrying execution strategies with
  Azure SQL/SQL Server).
- Migrations: one migration per logical schema change, reviewed in PRs like
  any other code; never hand-edit a migration that's already shipped to
  another environment.

## Error handling & resiliency
- Centralize error handling via middleware (`UseExceptionHandler` /
  `IExceptionHandler` in .NET 8+) rather than try/catch sprinkled per
  endpoint.
- Use Polly (or `Microsoft.Extensions.Http.Resilience` built on Polly v8) for
  retry/circuit-breaker/timeout policies on outbound HTTP calls, especially
  to Azure/AWS services.
- Never swallow exceptions silently (`catch { }`); at minimum log with
  context (correlation ID, operation name).

## Security
- Never build SQL with string concatenation — parameterized queries or EF
  Core only.
- Validate/allowlist any user-supplied file paths (see `_safe_path` pattern
  in this agent's own `tools.py` for the idea) — never pass raw user input to
  `Process.Start` or shell-outs.
- Use `Microsoft.AspNetCore.Authentication.JwtBearer` with correct
  `Audience`/`Issuer` validation; don't disable token validation "temporarily"
  in code that reaches shared branches.
- Secrets go in Azure Key Vault / AWS Secrets Manager or user-secrets in dev —
  never in appsettings.json committed to git.

## Testing
- xUnit (or NUnit) + `Microsoft.AspNetCore.Mvc.Testing`'s
  `WebApplicationFactory` for integration tests against an in-memory test
  server.
- Use Testcontainers for real Postgres/SQL Server/Elasticsearch in CI instead
  of mocking the database away entirely for integration-level tests.
- Keep unit tests fast and dependency-free; push anything touching I/O to the
  integration test tier.

## Nullable reference types & style
- Keep `<Nullable>enable</Nullable>` on for all new projects; don't silence
  warnings with `!` unless you've actually proven non-null at that point.
- Use file-scoped namespaces and primary constructors (C# 12+) for new code
  to reduce boilerplate, but don't churn unrelated existing files just to
  adopt the new syntax.
- Records (`record`/`record struct`) for immutable DTOs and value objects.

## Observability
- Structured logging via `ILogger<T>` with message templates
  (`_logger.LogInformation("Order {OrderId} shipped", orderId)`), never
  string-interpolated log messages (breaks structured querying).
- OpenTelemetry (`Azure.Monitor.OpenTelemetry.AspNetCore` for App Insights, or
  vendor-neutral OTLP exporter) for traces/metrics instead of ad hoc custom
  telemetry.
