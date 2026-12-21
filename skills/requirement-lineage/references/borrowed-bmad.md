# Borrowed from BMAD

Intent: list which BMAD Method v7 skills and prompts this process borrows, for which step, and what to watch for, so the process stays usable with or without BMAD installed.

The process does not depend on BMAD. Without it, write the same artifacts by hand from [layers.md](../../requirement-create/references/layers.md).

| Step | BMAD skill or prompt | Used for | Notes |
| --- | --- | --- | --- |
| 3 | `bmad` (setup, migrate) | Install, configuration, active initiative | Pin skills to a commit via a GitHub tree URL; commit only the team override file. The v6→v7 migration can misclassify brownfield artifacts — read it before running. |
| 5–6 | `bmad-prd` (Create, fast path; Update; Validate) | Contract document, append-only decision log (`memlog`), addendum, reviewer gate | Requires an active initiative; the contract document lands inside it. The fast path's `[ASSUMPTION]` tags and assumptions index carry over directly. |
| 4 | `bmad-prd` "extract, don't ingest" | Parallel readers, parent works from extracts | See extraction-prompt.md. |
| 9 | `bmad-architecture` | Architecture spine | Reads the code and records existing conventions. |
| 10 | `bmad-agent-po` (Sofia) | Initiative and epic requirement lines `R<n> (source ids)`, `covers`, `Source conflict:`, `Decision:` lines, `tickets.toml` | Epics for built capabilities have no stories; a dated `Decision:` line explains why. |
| 1, 10 | `bmad-deep-recon` | Answering repository questions with cited evidence; proposing decision records from history | |
| 10 | `bmad-retrospective` | Closing an epic against its evidence | At pinned commit `61e01f8` its SKILL.md frontmatter does not parse; a locally escaped copy is needed. |

BMAD has no artifact for the root constitution or for AI behavior constitutions; they are companions that the contract document and epics cite by path.
