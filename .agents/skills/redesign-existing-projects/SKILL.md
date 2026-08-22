---
name: redesign-existing-projects
description: Audit and improve an existing web interface while preserving its workflows, data semantics, and current stack. Use for UI/UX redesigns, dashboard readability, responsive behaviour, interaction states, accessibility, or visual consistency in an established project. Do not use for backend-only defects or greenfield branding.
---

# Redesign Existing Projects

Improve the interface in place. Treat working behaviour, business terminology, and dense operational data as constraints unless the user explicitly asks to change them.

## Non-negotiables

- Inspect the current UI, state flow, API contracts, and styling system before editing.
- Preserve useful workflows and information density. Do not force marketing-page patterns onto operational dashboards.
- Reuse the existing framework, components, tokens, and assets unless there is evidence they block the requested outcome.
- Do not invent business meanings, labels, data, dependencies, image URLs, or backend capabilities.
- Separate semantic concepts visually. For example, a legal category badge and a performance tier must not share an indistinguishable colour treatment.
- Never hide errors or low-confidence data to make a screen look cleaner.
- Keep keyboard focus visible and maintain readable contrast.

## Workflow

### 1. Establish the behavioural baseline

Read the files that own the affected screen and trace:

- user action -> frontend state -> request -> persisted data -> rendered result;
- loading, empty, success, partial, validation, and error states;
- responsive layout and light/dark theme behaviour;
- any generated or cached CSS/JavaScript assets.

Run the relevant existing tests or reproduce the screen before changing it. Record concrete defects rather than applying a generic aesthetic checklist.

### 2. Diagnose by user task

Prioritise findings in this order:

1. Wrong, ambiguous, or stale information.
2. Inputs that lose focus, move the caret, erase work, or submit unintended values.
3. Actions whose result or scope is unclear.
4. Missing validation, empty, error, or progress feedback.
5. Accessibility and responsive failures.
6. Visual hierarchy and polish.

Confirm that labels match the underlying domain model. Removing a word from the frontend does not authorise removing a persistence key that is still required internally.

### 3. Make the smallest coherent change

- Patch the component and its existing styles together.
- Use shared classes or tokens for repeated states; avoid one-off inline styling.
- Preserve tabular alignment and enable tabular numerals for financial data.
- Let users type intermediate numeric states such as `60.`, `-`, or an empty field. Parse or format on blur/save rather than rewriting a controlled input on every keystroke.
- Use stable keys so rerenders do not replace focused inputs or reset the caret.
- Distinguish category, rank, warning, success, and selection colours by both label and treatment; colour alone is insufficient.
- Add motion only when it clarifies a state change, and respect reduced-motion preferences.

### 4. Validate the complete interaction

Check at least:

- the original happy path;
- the reported defect and one adjacent edge case;
- keyboard navigation and focus retention;
- empty, partial, invalid, loading, and saved states relevant to the change;
- narrow and wide viewport behaviour;
- light/dark themes when both exist;
- hard refresh or asset-version changes if browser caching can mask the fix.

Use screenshots only to verify visual outcomes. Use code-level or API assertions for calculations and data integrity.

## Data-dashboard guidance

- Keep units beside values and preserve the precision defined by the business rule.
- Do not use decorative colour to imply a financial result that the calculation does not support.
- Show provenance or confidence when data is parsed, synthetic, averaged, stale, or manually overridden.
- Keep dense comparison tables scannable with aligned columns, sticky context only where useful, and horizontal overflow rather than clipped data.
- Prefer explicit plain-language tooltips for calculated labels such as tiers, scores, or synthetic quotes.

## Handoff

Report what changed, which behaviour was intentionally preserved, how it was verified, and any browser refresh or migration the user must perform. If the issue is actually backend logic, route it to the owning code instead of disguising it with a frontend redesign.
