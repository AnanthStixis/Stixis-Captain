# Accessibility checks

Written 2026-12-20. This is **not** an accessibility audit and not a claim of WCAG
conformance. It records what is checked automatically and what is not.

## Checked automatically
`console/src/a11y.test.tsx` renders every console page with the data a brand-new install
shows (nothing yet) and runs axe-core on it (rules for WCAG 2.x A and AA that a browser
simulation can evaluate). It runs with the other console tests (`npx vitest run`). A page
that crashes on its data fails the test; it is not counted as passing.

Found and fixed with it: table columns that held only buttons had an empty header cell
(5 pages and the model picker). They now carry a screen-reader-only name.

## Not checked
- **Colour contrast.** The simulated browser cannot compute colours, so the rule is off. Check
  in a real browser (axe DevTools, Lighthouse) before a client release.
- **Pages with data, dialogs and menus.** Only the empty state of each page is tested.
- **Keyboard use and focus order**, **screen-reader behaviour** (NVDA, VoiceOver), **zoom to
  200%** and **reduced motion**. These need a person.
- Charts: axe cannot judge whether a chart's meaning is available without sight.

An accessibility audit to the standard a client may ask for (v0.9 section 8) still needs an
independent reviewer.
