# Orchestrating through child skills

Intent: let a calling skill (for example `fast-multi-agent-tdd`) benefit from a repository's child skill while keeping the versioned Request/Response as the only interface, so the call path is always recorded and never a silent fallback.

Callers that never look for a child keep working unchanged: a direct Request per [call-contract.md](call-contract.md) is always valid.

## Choosing the Request

1. **Look for a child.** A child is a `*-code-smell-monitor` skill in the repository's skills directory whose frontmatter has `generated-by: …(csm-child/1)` (`child_skill.py discover` lists them as `existing_children`). None → build a direct Request and record `path: direct (no child)`.
2. **Check freshness with the child's own script:** `python3 <child>/scripts/monitor_freshness.py --repo . --child <child>`.
   - `fresh` → run the matching command from the child's *Package roots and commands*. It runs the child's copied runner with contract fields (`repo`, `scope`, `install`, `architecture`, `local_detectors`, `out`, `child_skill`). Narrow `scope` to the caller's changed files inside that package root; leave the other flags unchanged. The contract version of the copies is in the child's *Toolkit*; it must satisfy the caller's declared range, otherwise use a direct Request.
   - `stale` → either use the child's command and record the `affected_blocks` as provisional, or use a direct Request; record which and why. Refresh belongs to this skill's *Refresh* mode, not to the caller.
   - `error` → use a direct Request and record `path: direct (child error: <reason>)`.
3. **Declare the range you send.** `local_detectors` and `child_skill` need `code-smell-monitor@^1.1.0` in the caller's `metadata.requires`; a caller declaring `^1.0.0` drops both fields and sends the rest.

## Reading the result

The status rules in `contract.json` are unchanged: a local detector that fails, is missing, times out or is partial makes the result `incomplete`, never `complete`. Record in the caller's log: the Request, `out_dir`, `status`, the call path (child path and freshness, or direct and why), and the child's *Coverage gaps* entries that touch the scope. Compare before/after runs only when both used the same Request and call path.

The caller never edits the child skill or its report directories.
