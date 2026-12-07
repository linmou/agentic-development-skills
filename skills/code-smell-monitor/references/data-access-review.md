# Data-access and redundant-execution review

Intent: find static data-access risks (over-fetching, client-side pagination, N+1 queries, repeated reads) through a repository's real query APIs. Static risk and demonstrated database cost stay separate claims.

## Describe the query APIs

`scripts/data_access.cjs` (TypeScript compiler API, JS/TS only) matches call chains against `csm-query-apis/1` descriptors. A generated child skill keeps one descriptor file per JS/TS package under its `detectors/` and runs the detector through its local-detector manifest.

```json
{"schema": "csm-query-apis/1",
 "apis": [{"name": "supabase", "entry": {"methods": ["from"]}, "resource_arg": 0,
           "read": ["select"], "write": ["insert", "update", "upsert", "delete"],
           "bounds": ["limit", "range", "single", "maybeSingle"], "bound_args": []},
          {"name": "rest", "entry": {"functions": ["apiGet"]}, "resource_arg": 0, "read": [],
           "bound_args": ["limit", "pageSize"]}],
 "observations": [{"file": "src/pages/Home.tsx", "line": 42, "kind": "unbounded_read",
                   "source": "traces/home-load.json", "summary": "query log shows a full scan on page load"}]}
```

- `entry.methods` matches `x.<method>(…)`; `entry.functions` matches a bare call `fn(…)`. Describe the repository's own wrappers, not only the vendor SDK. A wrapper that hides the vendor call needs its own entry.
- `read`/`write` classify a chain by any method in it. An empty `read` list makes every matching call a read.
- `bounds` (chain methods) and `bound_args` (object-literal keys in any chain call) make a read bounded.
- `resource_arg` names the argument that identifies the table, endpoint or gateway operation. Without it the receiver text is used.
- `read_resources` / `write_resources` classify by that literal (for example gateway operation names) and take precedence over method lists.
- `bounded_by_server: true` marks APIs whose reads the server already bounds (a gateway with its own read contract), so they are never `unbounded_read`.

## Candidates

| Type | Signal |
|---|---|
| `unbounded_read` | A read with no bound. |
| `client_side_pagination` | An unbounded read whose result is paged with `.slice`/`.splice`. |
| `over_fetching` | An unbounded read whose result is narrowed with `.filter`/`.find`/`.some`/`.every`. |
| `n_plus_one` | A read or write (`operation`), or a statically resolved call that reaches one, inside a loop over a collection (`for…of`, `for…in`, `map`/`forEach`/… callbacks). `loop.parallel` marks `Promise.all(xs.map(…))`. |
| `loop_read` | The same inside a counter, `while` or `do` loop: paging (`paged: true` when the read is bounded), chunking or polling. Check whether the caller needs every row. Loops whose header names an attempt, retry or tries counter are retries and are not reported. |
| `repeated_read` | Identical read chains in one function, outside mutually exclusive branches and loops. |

Findings in test files (`__tests__`, `__mocks__`, `test-support`, `test(s)/`, `*.test.*`, `*.spec.*`) are skipped unless `--include-tests` is passed. All findings are `classification: candidate`. Interpret them like other redundancy candidates ([redundancy-review.md](redundancy-review.md)):
- A small fixed table justifies an unbounded read.
- A batched `.in()` query is not N+1.
- A re-read after a write or a subscription gap may be required for freshness.

## Evidence labels

- `static_risk` (default): the code can issue this query shape. It says nothing about executed queries, row counts or scans.
- `observed`: a finding whose file, line and kind match a cited observation from an existing trace, query log, profiler export or query plan. Cite the source path in the report.

Query cost inside SQL itself (functions, RLS policies, views) needs a live database. The catalog's `postgres-live-query-review` runtime tool is drafted as a pending `runtime_checks` decision for a human ([catalog.md](catalog.md#runtime-detectors)). Until someone approves it, report SQL data access as awaiting a decision, not as clean. Plans and statistics it produces can be cited as `observations`.

Never write that a page load ran N full-table scans unless an observation shows it. Performance, load and regression testing belong to the testing system. This review only reads existing evidence.

## Coverage

Missing TypeScript → `unavailable`. Parse errors or a file limit → `partial`. A descriptor that matches no call in the package → `partial`, listed in `omissions.unmatched_apis`. Non-test source the detector cannot read inside the scope → `partial`, counted in `omissions.unanalyzed_languages`. That covers other languages (Python, Go, Ruby, Java, …) and component formats (`.vue`, `.svelte`, `.astro`); `.pyi` stubs, shell helper scripts (`.sh`, `.bash`, `.zsh`, `.ps1`) and skill folders inside the scope are skipped because this detector reads plain JS/TS ASTs only. A failed or invalid descriptor → `failed`. Each makes the `data_access` category incomplete. Dynamic dispatch, wrappers outside the descriptors and unresolved imports hide reads; list them as gaps rather than reporting a clean scope.

In the catalog this detector is the tool `data-access-descriptors`. A package with a descriptor selects it automatically, so its coverage cells are filled. For libraries the descriptors cannot follow, the catalog may offer a starter SARIF rule set: `ast-grep-firestore` flags Firestore reads inside loops and collection reads without `.limit(`. Starter rules are advisory; extend them for the repository's own wrappers ([catalog.md](catalog.md)).

For a pattern the JS/TS descriptors cannot express—or for **any non-JS/TS language** (Go, Python, Rust, Java, Ruby, C#, …)—author declarative [`ast-grep`](https://github.com/ast-grep/ast-grep) YAML rules (or `opengrep` rules / custom AST scripts) under the child skill's `detectors/` with `"format": "sarif"` and positive/negative fixtures under `fixtures/`:

```json
{"id": "go-query-in-loop", "categories": ["data_access"], "format": "sarif",
 "path": ".agents/skills/<child>/detectors/go-query-in-loop.yml",
 "command": ["ast-grep", "scan", "--rule", "{manifest_dir}/go-query-in-loop.yml", "--format", "sarif", "{scope_paths}"],
 "fixtures": {"positive": [".agents/skills/<child>/fixtures/positive"],
              "negative": [".agents/skills/<child>/fixtures/negative"]}}
```
