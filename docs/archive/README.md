# docs/archive — kept deliberately, not authoritative

Nothing here is a live specification. It is retained because deleting project
history is irreversible and some of it is still evidence.

| Path | What it is | Why kept |
|---|---|---|
| `development_state_pre_alphaforge.md` | 835-line implementation record of the pre-AlphaForge build (modules 1.x–8.x, provider chain, model chain) | The only record of *why* existing code looks the way it does. Consult when touching an existing module. Do not append to it — AlphaForge progress goes in a fresh state file. |
| `superseded_planning/` | The three `hypothesis_workspace_*.md` planning docs and `alphaforge_recommendations.md` | Superseded by `docs/FOUNDATION.md`, which is explicitly self-contained. Kept because they record rejected alternatives and the reasoning behind decisions now stated as closed in FOUNDATION Part 18.4. |
| `track0_audits/` | `0.1.md` duplicate-detector reconciliation, `0.2.md` existing-module capability map | Real read-only audits of existing code. Useful during Stage 1 migration decisions. |
| `legacy_release_docs/` | `DOCUMENTATION.md`, `CONSOLIDATION_SUMMARY.md`, `PRE_RELEASE_SUMMARY.md`, `RELEASE_CHECKLIST.md` | July 2026 packaging/release docs for the old miner product. Describe a product shape AlphaForge replaces. |
| `code_backups/` | Five `.bak` / `.pre_session_reuse.bak` files | Untracked in git, so they exist nowhere else. All differ from their live counterparts. Moved out of `core/` and `gui/` so a coding agent cannot mistake them for live source. |

**Rule for coding agents: never import from, edit, or resurrect anything in this
directory. Read it for context only.**
