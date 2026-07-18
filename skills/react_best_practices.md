# React 18+ Engineering Best Practices

Baseline for writing/modifying React (18/19) + TypeScript code. For anything
version-specific you're unsure of (new hooks, a library's current API), use
`fetch_url` against `react.dev` or the library's docs instead of guessing —
React's own docs and ecosystem move fast enough that trained knowledge can be
stale.

## Component design
- Function components + hooks only for new code; don't introduce new class
  components.
- Keep components small and focused (one responsibility); extract a custom
  hook when logic (not markup) is reused across components.
- Colocate state as low as possible in the tree; lift only when two siblings
  genuinely need to share it. Don't default to global state for everything.
- Prefer composition (children/render props/slots) over deep prop drilling
  or overly configurable "god components" with 15 boolean props.

## Hooks correctness
- Respect the Rules of Hooks: no conditional/looped hook calls, hooks only
  at the top level of a component or custom hook.
- `useEffect` dependency arrays must be exhaustive (use the ESLint
  `react-hooks/exhaustive-deps` rule) — don't suppress it to silence a
  warning; fix the actual dependency or restructure the effect.
- Prefer deriving values during render over syncing them into state with an
  effect ("You Might Not Need an Effect" — if a value can be computed from
  props/state, compute it, don't `useEffect` + `useState` to mirror it).
- Use `useMemo`/`useCallback` for genuinely expensive computations or to
  preserve referential identity for memoized children/effect deps — not as a
  default on every value (unnecessary memoization adds complexity without
  benefit).
- Cleanup functions in `useEffect` for subscriptions, timers, and event
  listeners — every `addEventListener`/`setInterval` needs a matching
  cleanup.

## State management
- Local component state (`useState`/`useReducer`) for UI state; a dedicated
  library (Redux Toolkit, Zustand, Jotai) only once cross-cutting shared
  state actually justifies it.
- Server data (API responses) belongs in a data-fetching library (TanStack
  Query, RTK Query, SWR) with its own cache — don't hand-roll fetch +
  useEffect + useState for server state if the app has more than a couple of
  endpoints; you'll re-invent caching, retries, and race-condition handling
  badly.
- Avoid storing derived data in state; store the source and derive in render
  or with `useMemo`.

## Performance
- `React.memo` for components that re-render often with unchanged props in a
  measured hot path — verify with React DevTools Profiler before optimizing,
  don't guess.
- Virtualize long lists (`@tanstack/react-virtual`, `react-window`) instead
  of rendering thousands of DOM nodes.
- Code-split with `React.lazy` + `Suspense` at route boundaries at minimum.
- Stable `key` props on list items — the item's own id, never the array
  index if the list can reorder/filter/insert.

## TypeScript integration
- Type props explicitly with an interface/type, avoid `any`; use `unknown`
  + narrowing when the shape genuinely isn't known yet.
- Prefer discriminated unions for variant props (e.g. `{status: 'loading'} |
  {status: 'error', error: Error} | {status: 'success', data: T}`) over
  multiple optional fields that can be in invalid combinations.
- Type event handlers with React's event types (`React.ChangeEvent<
  HTMLInputElement>`, etc.), not `any`.

## Forms & side effects
- Controlled inputs by default; uncontrolled + refs only for
  performance-sensitive forms or file inputs.
- Validate on submit (and optionally on blur) with a schema library (Zod,
  Yup) shared between client validation and API contract types where
  possible.
- Debounce/throttle expensive handlers (search-as-you-type, resize) rather
  than firing on every keystroke/frame.

## Accessibility
- Semantic HTML first (`<button>`, `<nav>`, `<label>`) before reaching for
  ARIA attributes.
- Every interactive element keyboard-operable; test tab order on anything
  custom (modals, dropdowns, comboboxes).
- Images need meaningful `alt` text (or `alt=""` if purely decorative).

## Testing
- React Testing Library for component tests — query by role/label/text like
  a user would, not by implementation detail (avoid testing internal state
  or CSS classes).
- Mock network calls at the network boundary (MSW — Mock Service Worker)
  rather than mocking the fetch client/hook itself, so tests exercise the
  real data-fetching code path.
- Playwright/Cypress for critical-path E2E; don't try to E2E-test everything
  a unit/component test already covers.

## Common failure modes to catch in review
- Missing/incorrect `useEffect` deps causing stale closures.
- Mutating state directly instead of `setState`/immutable update (especially
  with objects/arrays).
- `key={index}` on a reorderable/filterable list.
- Fetching in a component that unmounts before the request resolves without
  an abort/cleanup (causes "state update on unmounted component" issues).
- Prop drilling more than 2–3 levels instead of composition or context.
- Inline arrow functions/object literals passed as props to a heavily
  memoized child, defeating the memoization.
