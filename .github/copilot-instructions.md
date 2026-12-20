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