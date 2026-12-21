# Agent notes for SwipeCull

## Verification

Before claiming a change to swipe, review, undo, or finalize works, run the project's verification skill from the repo root:

```bash
.claude/skills/verify-swipecull/scripts/verify.sh --feature all
```

The skill's documentation is at `.agents/skills/verify-swipecull/SKILL.md`. It launches the app on a free local port with a scratch SQLite database, drives it in Chromium, saves screenshots to `.verify-evidence/`, and cleans up its own processes and scratch directories. It never uses real Google credentials. Run `mutate.sh --list` in the same directory to see the mutation proofs.
