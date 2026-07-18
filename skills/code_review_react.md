# Code Review Checklist — React 18+ / TypeScript

Applies to component/hook diffs. Read the actual component tree before
judging — some of these depend on how a component is used elsewhere, not
just how it's written.

## Hooks correctness
- [ ] No conditional/looped hook calls.
- [ ] `useEffect` dependency array is exhaustive — no suppressed
      `exhaustive-deps` warnings without a comment justifying it.
- [ ] Effects that subscribe/listen/set intervals have a matching cleanup
      function.
- [ ] State that could instead be derived at render time isn't being
      synced via a `useEffect` + `useState` pair.

## State & data flow
- [ ] No direct mutation of state objects/arrays (`state.items.push(...)`
      instead of creating a new array).
- [ ] Server data goes through the project's data-fetching layer (TanStack
      Query/RTK Query/SWR) rather than a hand-rolled `useEffect` + fetch, if
      the project already has that layer established.
- [ ] Props drilled more than 2–3 levels — should this use composition or
      context instead?

## Lists & keys
- [ ] `key` is a stable id, not the array index, for any list that can
      reorder/filter/insert.

## Performance
- [ ] New `React.memo`/`useMemo`/`useCallback` usage is justified by an
      actual re-render cost, not applied reflexively everywhere.
- [ ] Inline object/array/function literals aren't passed as props to a
      component that's memoized specifically to avoid re-renders (defeats
      the memoization).

## TypeScript
- [ ] No `any` introduced where a real type or `unknown` + narrowing would
      work.
- [ ] Event handler types match the actual DOM element
      (`React.ChangeEvent<HTMLInputElement>` etc.).

## Accessibility
- [ ] Interactive elements are real `<button>`/`<a>`/form controls, not
      `<div onClick>`.
- [ ] New images/icons-as-content have `alt` text (or empty `alt=""` if
      decorative).
- [ ] Keyboard operability for any custom widget (modal, dropdown,
      combobox) — can it be reached and operated with Tab/Enter/Escape?

## Async/lifecycle safety
- [ ] Fetch/subscription started in an effect is cancelled/aborted on
      unmount (no "update state after unmount" risk).
- [ ] Loading/error/empty states are all handled, not just the happy path.

## Tests
- [ ] New component behavior has a React Testing Library test that queries
      by role/label/text, not implementation details (internal state,
      class names).
- [ ] Network calls in tests are mocked at the network boundary (MSW),
      not by mocking the fetching hook/library directly, if that's the
      project's existing pattern.

## How to report findings
Cite `path:line`. Distinguish "this will cause a bug" (stale closure,
missing cleanup, wrong key) from "this is a style/perf nit" so the fixes get
prioritized correctly.
