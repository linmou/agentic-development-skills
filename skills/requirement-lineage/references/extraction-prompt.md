# Extraction prompt

Intent: give each parallel reader in step 4 the same instructions, so extracts are comparable and the drafting agent can assemble requirements without reading raw sources.

Fill in the brackets and send one prompt per source group.

```
You are extracting requirements for a brownfield requirement system.
Repository root: [path]. Product: [one line]. Users: [roles].
Read-only: modify no repository file.

Scope of this extract: [product area].
Read in full: [source paths, with any layering rule such as "the revision banner at the top overrides older text"].
Confirm current behavior in code where documents disagree: [code paths].
Known verified facts: [facts settled in step 1, with dates].

Write the full extract to [scratch path]/extract-[letter]-[area].md with these sections:
1. Capabilities: name; candidate requirement "<Actor> can <capability> <conditions>";
   2–6 testable consequences (rules, invariants, failure paths); legacy IDs carried,
   cited with their source; evidence guarding it (test or feature files confirmed to
   exist); status: current | superseded (by what) | stale (evidence).
2. Cross-feature interactions: shared state and the invariant that must hold, with source.
3. Constraints and non-functional requirements, with source IDs.
4. Non-goals stated in sources.
5. Glossary: every domain noun with a definition and the synonyms in use.
6. Conflicts between sources, or between sources and code, with path:line.
7. Items that are process or evaluation rather than product behavior.
8. Open questions for the owner.
Cite path:line. Label which claims come from code or tests and which from documents.

Return only a summary of at most 250 words: counts per section, the five most
important conflicts or open questions, and the extract file path.
```
