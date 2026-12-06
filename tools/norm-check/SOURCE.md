# Source

`src/` is copied unchanged from the Social Harness repository, so candidates compile exactly as the
daemon would compile them.

| | |
|---|---|
| Repository | https://github.com/chughtapan/social-harness |
| Commit | `d4c9141c1d9fd34d8f8f71a6110f9a70726cc394` (Nov 23, 2026) |
| Copied | Dec 6, 2026 |
| License | Apache-2.0 (`LICENSE`, copied from the repository root) |
| Files | `src/norms/compiler.ts`, `lisp.ts`, `norm.ts`, `index.ts`, `structure-check.ts` → `src/` |
| Dependency | `effect` 3.22.1, the version in the repository's `pnpm-lock.yaml` at that commit |

This copy and `.claude/skills/norm-synthesis/references/` (the language docs) must stay at the same
commit. When the language changes, re-copy both and update both `SOURCE.md` files.
