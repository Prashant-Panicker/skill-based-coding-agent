# Code Review Checklist — Angular 18+

## Change detection & rendering
- [ ] New components use `OnPush` (or match the project's established
      default if it hasn't fully migrated yet).
- [ ] `@for`/`*ngFor` on any mutable list has a stable `track`/`trackBy` —
      never index-based on a reorderable list.
- [ ] No non-trivial function calls left directly in the template (they
      re-run every change-detection cycle) — should be a `computed()` or a
      pure pipe.
- [ ] `@Input()` objects/arrays aren't mutated in place under `OnPush`
      (won't trigger re-render — needs a new reference).

## RxJS & subscriptions
- [ ] Every manual `.subscribe()` has matching teardown
      (`takeUntilDestroyed()` or equivalent) — or better, uses the `async`
      pipe in the template instead.
- [ ] No nested subscribes where `switchMap`/`mergeMap`/`concatMap` would
      flatten dependent async calls.
- [ ] HTTP calls go through a service (not directly in a component) and
      use the project's interceptor chain for auth/error handling
      consistently.

## Signals (17+/18+ codebases)
- [ ] New reactive component state uses signals where the codebase has
      already adopted them, rather than mixing in a new
      `BehaviorSubject`-based pattern inconsistently.
- [ ] `computed()` used for derived state instead of manually recalculating
      in multiple places.
- [ ] `effect()` used only for side effects, not to derive state that
      `computed()` should own.

## Forms
- [ ] Reactive Forms with typed `FormGroup`/`FormControl` for anything with
      validation, matching the project's existing typed/untyped forms
      convention.
- [ ] Async validators are debounced and don't fire on every keystroke.

## DI & structure
- [ ] Standalone vs `NgModule` style matches the rest of the feature area
      (no inconsistent mixing within one feature).
- [ ] Services registered with the correct scope (`providedIn: 'root'` vs
      route/component-level) for their intended lifetime.
- [ ] Functional guards/resolvers/interceptors use `inject()` correctly
      (can't use constructor injection in a plain function).

## Tests
- [ ] New logic covered by a `TestBed`-based test exercising the public
      API (inputs/outputs/DOM), not internal implementation details.
- [ ] HTTP interactions in tests go through
      `HttpTestingController`/`provideHttpClientTesting()`, not a mocked
      service bypassing the real HTTP layer.

## How to report findings
Cite `path:line`. Call out anything that will silently fail to re-render
under `OnPush` (a common, hard-to-spot Angular-specific bug class) as
blocking, separate from style nits.
