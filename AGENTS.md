# Project Udo (`autobot-bailey`) — Agent Guide

- **Start with [`CODE_MAP.md`](./CODE_MAP.md)** before opening large files (`brain.py`, `main_baileys.py`, `index.html`, `database.py`, `baileys_worker/udo_worker.mjs`, `dm_logic.py`, `group_logic.py`).
- Look up the exact symbol's `Lstart-Lend` range first, then read only that slice (or `rg -n` inside giant functions >300 lines).
- Regenerate `CODE_MAP.md` with the `token-management` skill's `scripts/map_repo.py . --out CODE_MAP.md` after significant structural edits or refactors.
- Apply the `common-sense` skill before making fixes: read the actual target code and sibling callers, prefer semantic `gemini-decision-2` triage over brittle typo/slang regexes, respect platform boundaries, test negative cases, and verify live Railway deploy logs.
