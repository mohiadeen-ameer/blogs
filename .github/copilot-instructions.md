# Repository instructions

Follow the repository root AGENTS.md. It is the source of truth for site-wide conventions and protected layout rules.

## Non-negotiable layout boundaries

- Do not modify the shared header, navigation, brand/logo, theme toggle, footer, or their styling unless the user explicitly asks for that exact change.
- Do not modify left/right page gutters, shared container widths, or shared .wrap rules unless explicitly requested.
- Scope About-page visual changes to About-specific markup and selectors. Do not use broad global selectors to make a page-specific change.
- Do not remove the current employer, job title, or current-role timeline entry when asked to remove only a product/platform label.
- Do not invent career claims, responsibilities, dates, metrics, or outcomes.
- Avoid stacking CSS overrides. Edit the existing component rule and inspect the final diff.
- Verify desktop/mobile and dark/light rendering when browser tooling is available; be honest if visual verification was not possible.

## Commit messages

- Use concise, neutral, professional descriptions of the code/content change.
- Do not mention AI, agents, ChatGPT, Codex, Copilot, Claude, automated generation, or AI assistance in commit messages or trailers.
- Do not add AI co-author trailers.

## Absolute protected-layout rule

The shared site chrome and horizontal grid are immutable by default on **every page**:

- Header/topbar, logo/brand and its typography, navigation, active state, theme toggle, and header dimensions/alignment.
- Footer and all its styling, content, dimensions, and alignment.
- Left/right gutters, shared content width, centering, and `.wrap` rules.

A page-content request, cleanup, redesign, or visual-improvement request is **not** permission to change these elements. Do not change them indirectly through shared CSS, global selectors, variables, font imports, wrappers, assets, or stylesheet changes. Do not append global overrides to fix a page-specific issue.

Before committing, inspect the full diff and confirm protected markup, styles, assets, and layout values are unchanged. If the task requires changing a protected element, stop and ask the user to explicitly authorize that exact element. Only a direct request to change a named protected element grants permission.

Preserve the current employer, job title, and current-role timeline entry unless explicitly asked to remove them. Removing a product/platform label does not authorize removing the role or employer. Remove only the exact section or text the user names.

Do not claim visual verification unless a browser render was actually inspected. When available, compare every affected page at matching desktop and mobile viewport sizes.
