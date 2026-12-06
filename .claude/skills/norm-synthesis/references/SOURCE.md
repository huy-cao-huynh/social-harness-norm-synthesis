# Source

These files are copied unchanged from the Social Harness repository.

| | |
|---|---|
| Repository | https://github.com/chughtapan/social-harness |
| Commit | `d4c9141c1d9fd34d8f8f71a6110f9a70726cc394` (Nov 23, 2026) |
| Copied | Dec 2, 2026 |
| License | Apache-2.0 (`LICENSE`, copied from the repository root) |

| Copy | Original |
|---|---|
| `norms.md` | `docs/norms.md`: the norm language (grammar, field types, well-formedness rules, how a message is checked, refusals) |
| `spec.md` | `docs/spec.md`: vocabulary, daemon, messaging and firewall. `norms.md` links into it, so keep the two side by side. |
| `examples/*.lisp` | `examples/meetings/*.lisp`: the four example norms |

The compiler the skill runs, `tools/norm-check/src/` at the repository root, is copied from the same
commit (`src/norms/`); see `tools/norm-check/SOURCE.md`.

Every norm the pipeline writes is compiled against this commit, so the language change log's
`language_commit` should match it. When the language changes, re-copy all of these files and the
compiler together, and update this page and `tools/norm-check/SOURCE.md`.
