# Angular 18+ Engineering Best Practices

Baseline for Angular 18/19+ (standalone-first era). Angular has moved fast on
control flow, signals, and standalone APIs across recent majors — if a task
touches a feature you're not fully certain landed in the target version
(e.g. deferred views, signal-based inputs), use `fetch_url` against
`angular.dev` (the current official docs domain) rather than assuming.

## Application structure
- Standalone components/directives/pipes by default for new code —
  `NgModule` only where the project already has an established
  module-based structure; don't mix paradigms within one feature area.
- Use the `inject()` function for DI in standalone code (functional
  interceptors, guards, resolvers) instead of constructor injection when it
  reads more clearly, especially in functional guards/resolvers which
  require it.
- Lazy-load feature routes with `loadComponent`/`loadChildren` — don't put
  every feature in the initial bundle.

## Signals & reactivity
- Prefer Angular signals (`signal()`, `computed()`, `effect()`) for new
  component-local reactive state in 17+/18+ codebases; use RxJS for
  genuinely async streams (HTTP, websockets, complex event composition) —
  don't force every piece of state through an Observable if a signal is
  simpler.
- Use `computed()` for derived state instead of recalculating in the
  template or duplicating state with manual sync.
- `effect()` is for side effects only (logging, DOM sync, non-reactive
  writes) — never use it to derive state that `computed()` should own.
- With `OnPush` change detection (default recommendation for all new
  components), make sure inputs are treated as immutable and updates go
  through signals or new object/array references — mutating an `@Input()`
  object in place won't trigger a re-render.

## Templates & control flow
- Use the built-in control flow syntax (`@if`, `@for`, `@switch`) introduced
  in v17 instead of `*ngIf`/`*ngFor` structural directives for new templates.
- `@for` requires a `track` expression — always track by a stable id, never
  by index for lists that can reorder.
- Keep templates free of non-trivial logic; push computation into the
  component class (ideally a `computed()`), not inline template
  expressions that re-run every change-detection cycle.

## Forms
- Reactive Forms (`FormGroup`/`FormControl`/`FormBuilder`) for anything with
  validation or dynamic fields; Template-driven forms only for the simplest
  static forms.
- Typed forms (`FormGroup<{...}>` / `FormControl<T>`) — Angular's typed
  reactive forms (v14+) should be the default now, not the old untyped API.
- Custom validators as pure functions returning `ValidationErrors | null`;
  async validators only when the check genuinely requires a network call
  (e.g. username-availability), and debounce them.

## Services & DI
- `providedIn: 'root'` for app-wide singletons; scope providers at the
  route/component level only when the service's state should genuinely be
  scoped that way.
- HTTP calls go through `HttpClient` + a dedicated service/repository layer,
  never directly in components.
- Use `HttpInterceptorFn` (functional interceptors, v15+) for cross-cutting
  concerns (auth headers, error handling, retry) instead of duplicating
  logic per service.

## RxJS discipline
- Always unsubscribe: use the `async` pipe in templates wherever possible
  (handles subscribe/unsubscribe automatically) instead of manual
  `.subscribe()` + manual teardown.
- If manual subscription is unavoidable, use `takeUntilDestroyed()` (Angular
  16+, works with `DestroyRef`) rather than hand-rolled `ngOnDestroy` subject
  patterns.
- Avoid nested subscribes — use `switchMap`/`mergeMap`/`concatMap` to
  flatten dependent async calls instead.

## Performance
- `OnPush` change detection strategy on all new components.
- Defer non-critical UI with `@defer` blocks (v17+) instead of eagerly
  loading everything on initial render.
- `trackBy` (or `@for`'s `track`) on every list render.
- Avoid function calls in templates that aren't memoized (`{{
  calculateTotal() }}` re-runs every CD cycle) — use a `computed()` or a
  pure pipe instead.

## Testing
- Karma+Jasmine is legacy default; many 18+ projects have moved to Jest or
  the Angular CLI's newer Web Test Runner/Vitest builder — check the
  project's actual `angular.json`/`package.json` before assuming Karma.
- `TestBed` for component/service tests; prefer testing through the public
  API (inputs/outputs/DOM) over reaching into component internals.
- Use Angular's `provideHttpClientTesting()`/`HttpTestingController` to mock
  HTTP in tests rather than mocking the service itself.

## Common failure modes to catch in review
- `*ngFor`/`@for` without a stable `trackBy`/`track` on a mutable list.
- Manual `.subscribe()` without unsubscribe/`takeUntilDestroyed`, leaking
  subscriptions on component destroy.
- Mutating an `@Input()` object/array in place under `OnPush` (no
  re-render).
- Business logic embedded in templates instead of the component class.
- Mixing standalone components into a still-module-based feature area
  inconsistently, or vice versa.
- Untyped reactive forms in a codebase that has otherwise adopted typed
  forms elsewhere.
