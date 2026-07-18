# Abyss Design System Best Practices

Use this skill when building or reviewing UI that uses the Abyss Design System.
Treat the live Abyss documentation as authoritative; this file defines the
workflow and guardrails, not a frozen component API.

## Workflow

1. Inspect `package.json` and existing UI code before proposing components.
   - `@uhg-abyss/web` means use Web documentation.
   - `@uhg-abyss/mobile` means use Mobile documentation.
   - If neither dependency is present, ask before adding one.
2. Fetch `https://abyss.uhc.com/llms/llms.txt` with `fetch_url` to discover the
   current official documentation pages.
3. Fetch only the pages relevant to the requested component or pattern. Focus
   on imports, props, examples, accessibility, validation, and theming.
4. Match the installed package version and the repository's established import
   and composition patterns. Do not invent components, props, tokens, or APIs.
5. Make the smallest implementation that satisfies the request, then run the
   repository's configured build and tests.

## Implementation guardrails

- Prefer Abyss components and design tokens over custom controls, hard-coded
  colors, spacing, typography, shadows, or interaction states.
- Preserve semantic HTML, keyboard operation, focus visibility, accessible
  names, error association, and screen-reader announcements.
- Use the documented form primitives and validation contract. Do not duplicate
  state already managed by an Abyss form component.
- Keep responsive layout behavior within documented Abyss layout primitives.
- Reuse the project's existing theme/provider setup; do not introduce a second
  provider or global style reset without an explicit requirement.
- Avoid deep imports into package internals unless the official documentation
  explicitly requires them.
- Do not add another component library to fill a gap without asking the user.

## Review checklist

- Confirm every Abyss import and prop against current official documentation.
- Check loading, empty, error, disabled, read-only, and validation states.
- Check keyboard navigation, focus order, labels, descriptions, and errors.
- Check responsive behavior and token usage.
- Run the configured build/tests and report any unavailable verification.
