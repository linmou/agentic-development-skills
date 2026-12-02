#!/usr/bin/env node
// Static, advisory data-access smell candidates for JS/TS, driven by repository query-API descriptors:
// unbounded_read, client_side_pagination, over_fetching, n_plus_one, loop_read and repeated_read.
// Every finding is `static_risk` unless a cited observation (trace, query log, query plan) marks it `observed`.
// No target code is executed. Output follows the local detector result format (csm-detectors/1).
'use strict';
const fs = require('fs');
const path = require('path');
const { createRequire } = require('module');

const DEFAULT_APIS = [{
  name: 'postgrest', entry: { methods: ['from'] }, resource_arg: 0,
  read: ['select'], write: ['insert', 'update', 'upsert', 'delete'],
  bounds: ['limit', 'range', 'single', 'maybeSingle'], bound_args: [],
}];
const ITERATORS = new Set(['map', 'forEach', 'flatMap', 'reduce', 'filter', 'some', 'every', 'find', 'findIndex']);
const PAGINATE = new Set(['slice', 'splice']);
const CLIENT_FILTER = new Set(['filter', 'find', 'findIndex', 'some', 'every']);
const RETRY = /\b(attempts?|retr(y|ies)|tries)\b/i;
const TEST_FILE = /(^|\/)(__tests__|__mocks__|test-support|tests?)\/|\.(test|spec)\.[cm]?[jt]sx?$|(^|\/)test_[^/]*\.py$|_test\.(py|go)$/;
const JS_TS_EXTENSIONS = new Set(['.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx', '.mts', '.cts']);
const TYPE_STUB_EXTENSIONS = new Set(['.pyi']);
const AUXILIARY_SCRIPT_EXTENSIONS = new Set(['.sh', '.bash', '.zsh', '.ps1']);
// Non-test source in other languages/component formats can hold data access this JS/TS detector never sees; it is reported, not ignored.
const OTHER_LANGUAGES = { '.vue': 'vue', '.svelte': 'svelte', '.astro': 'astro', '.py': 'python', '.go': 'go',
  '.rb': 'ruby', '.java': 'java', '.kt': 'kotlin', '.php': 'php', '.cs': 'csharp', '.rs': 'rust', '.swift': 'swift',
  '.scala': 'scala', '.sc': 'scala', '.dart': 'dart', '.ex': 'elixir', '.exs': 'elixir', '.erl': 'erlang', '.c': 'c',
  '.h': 'c', '.cc': 'cpp', '.cpp': 'cpp', '.cxx': 'cpp', '.hpp': 'cpp', '.hh': 'cpp', '.m': 'objective-c',
  '.mm': 'objective-c', '.clj': 'clojure', '.cljs': 'clojure', '.hs': 'haskell', '.lua': 'lua', '.r': 'r', '.R': 'r',
  '.jl': 'julia', '.pl': 'perl', '.pm': 'perl', '.fs': 'fsharp', '.fsx': 'fsharp', '.vb': 'vbnet', '.zig': 'zig',
  '.nim': 'nim', '.cr': 'crystal', '.groovy': 'groovy', '.ml': 'ocaml', '.sol': 'solidity' };
const SKIP_DIRS = new Set(['node_modules', '.git', '.next', 'dist', 'build', 'coverage', '.code-smell-monitor', 'vendor', '__pycache__', '.venv', 'venv', '.serena', '.specify', '.idea', '.vscode']);

function unanalyzedSources(repo, scope, includeTests) {
  const counts = {};
  const visit = full => {
    let stat;
    try { stat = fs.lstatSync(full); } catch (_) { return; }
    if (stat.isSymbolicLink()) return;
    if (stat.isDirectory()) {
      if (SKIP_DIRS.has(path.basename(full)) || (path.basename(full).startsWith('.') && full !== repo)) return;
      if (fs.existsSync(path.join(full, 'SKILL.md'))) return;  // a skill folder (e.g. this child's own copies), not app code
      for (const name of fs.readdirSync(full)) visit(path.join(full, name));
      return;
    }
    const ext = path.extname(full);
    if (TYPE_STUB_EXTENSIONS.has(ext) || AUXILIARY_SCRIPT_EXTENSIONS.has(ext)) return;
    const language = OTHER_LANGUAGES[ext];
    const rel = path.relative(repo, full).split(path.sep).join('/');
    if (language && (includeTests || !TEST_FILE.test(rel))) counts[language] = (counts[language] || 0) + 1;
  };
  for (const entry of scope || ['.']) visit(path.resolve(repo, entry));
  return counts;
}

function argsOf(argv) {
  const opts = { repo: '.', scopeFile: null, out: null, queryApis: null, maxFiles: 6000, includeTests: false };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--include-tests') { opts.includeTests = true; continue; }
    const flag = argv[i], value = argv[++i];
    if (flag === '--repo') opts.repo = value;
    else if (flag === '--scope-file') opts.scopeFile = value;
    else if (flag === '--out') opts.out = value;
    else if (flag === '--query-apis') opts.queryApis = value;
    else if (flag === '--max-files') opts.maxFiles = Number(value);
    else throw new Error('Unknown argument: ' + flag);
  }
  opts.repo = path.resolve(opts.repo);
  return opts;
}

function loadTS(repo) {
  for (const where of [path.join(repo, 'package.json'), __filename]) {
    try { return createRequire(where)('typescript'); } catch (_) { /* try next */ }
  }
  try { return require('typescript'); } catch (_) { return null; }
}

function loadDescriptors(file) {
  if (!file) return { apis: DEFAULT_APIS, observations: [] };
  const raw = JSON.parse(fs.readFileSync(file, 'utf8'));
  if (raw.schema !== 'csm-query-apis/1' || !Array.isArray(raw.apis)) throw new Error('query API file must declare schema csm-query-apis/1 and apis[]');
  for (const api of raw.apis) {
    const entry = api.entry || {};
    if (!api.name || !((entry.methods || []).length || (entry.functions || []).length)) {
      throw new Error(`query API ${api.name || '?'} needs entry.methods or entry.functions`);
    }
  }
  return { apis: raw.apis, observations: Array.isArray(raw.observations) ? raw.observations : [] };
}

function sourceFiles(repo, limit) {
  const found = [], omitted = [];
  const exclude = new Set(['node_modules', '.git', '.next', 'dist', 'build', 'coverage', '.code-smell-monitor', 'vendor']);
  (function walk(dir) {
    for (const item of fs.readdirSync(dir, { withFileTypes: true })) {
      if (item.isSymbolicLink()) continue;
      const full = path.join(dir, item.name);
      if (item.isDirectory()) { if (!exclude.has(item.name) && !item.name.startsWith('.')) walk(full); }
      else if (/\.(ts|tsx|js|jsx|mts|cts|mjs|cjs)$/.test(item.name) && !/\.d\.[cm]?ts$/.test(item.name)) {
        (found.length < limit ? found : omitted).push(full);
      }
    }
  })(repo);
  return { files: found.sort(), omitted };
}

function inScope(rel, scope) {
  return !scope || scope.some(entry => entry === '.' || rel === entry || rel.startsWith(entry.replace(/\/$/, '') + '/'));
}

function analyze(ts, repo, filenames, { apis = DEFAULT_APIS, observations = [], scope = null, omitted = [], includeTests = false } = {}) {
  const unanalyzed = unanalyzedSources(repo, scope, includeTests);
  const rel = file => path.relative(repo, file).split(path.sep).join('/');
  const options = { allowJs: true, checkJs: false, noEmit: true, skipLibCheck: true, jsx: ts.JsxEmit.React,
    target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, moduleResolution: ts.ModuleResolutionKind.NodeJs };
  const configPath = ts.findConfigFile(repo, ts.sys.fileExists, 'tsconfig.json');
  if (configPath && path.dirname(configPath).startsWith(repo)) {
    const conf = ts.readConfigFile(configPath, ts.sys.readFile);
    if (!conf.error) Object.assign(options, ts.parseJsonConfigFileContent(conf.config, ts.sys, path.dirname(configPath)).options,
      { noEmit: true, allowJs: true, skipLibCheck: true });
  }
  const program = ts.createProgram(filenames, options);
  const checker = program.getTypeChecker();
  const wanted = new Set(filenames.map(file => path.resolve(file)));
  const own = program.getSourceFiles().filter(sf => wanted.has(path.resolve(sf.fileName)));
  const parseErrors = own.filter(sf => sf.parseDiagnostics && sf.parseDiagnostics.length)
    .map(sf => ({ file: rel(sf.fileName), count: sf.parseDiagnostics.length }));
  const loc = node => {
    const sf = node.getSourceFile();
    const at = sf.getLineAndCharacterOfPosition(node.getStart());
    return { file: rel(sf.fileName), line: at.line + 1, column: at.character + 1 };
  };
  const isFn = node => ts.isFunctionDeclaration(node) || ts.isFunctionExpression(node) || ts.isArrowFunction(node)
    || ts.isMethodDeclaration(node) || ts.isConstructorDeclaration(node) || ts.isGetAccessorDeclaration(node);
  const enclosingFn = node => { let n = node.parent; while (n && !isFn(n)) n = n.parent; return n || null; };
  const calleeName = call => ts.isIdentifier(call.expression) ? call.expression.text
    : ts.isPropertyAccessExpression(call.expression) ? call.expression.name.text : '';
  const topChain = from => {
    let n = from;
    while (n.parent && ((ts.isPropertyAccessExpression(n.parent) && n.parent.expression === n)
      || (ts.isCallExpression(n.parent) && n.parent.expression === n))) n = n.parent;
    return n;
  };
  const chainCalls = top => {
    const out = [];
    let n = top;
    while (n) {
      if (ts.isCallExpression(n)) { out.push(n); n = n.expression; }
      else if (ts.isPropertyAccessExpression(n)) n = n.expression;
      else break;
    }
    return out;
  };
  const objectKeys = call => call.arguments.flatMap(arg => ts.isObjectLiteralExpression(arg)
    ? arg.properties.map(p => p.name && p.name.getText()).filter(Boolean) : []);
  const unwrap = node => {
    while (node) {
      if (ts.isParenthesizedExpression(node) || ts.isNonNullExpression(node) || ts.isAsExpression(node)) node = node.expression;
      else if (ts.isBinaryExpression(node) && [ts.SyntaxKind.QuestionQuestionToken, ts.SyntaxKind.BarBarToken].includes(node.operatorToken.kind)) node = node.left;
      else return node;
    }
    return node;
  };

  // 1. Query operations, by matching descriptors against call chains.
  const ops = [];
  const opByTop = new Map();
  for (const sf of own) {
    (function visit(node) {
      if (ts.isCallExpression(node)) {
        const name = calleeName(node);
        for (const api of apis) {
          const methods = (api.entry && api.entry.methods) || [], functions = (api.entry && api.entry.functions) || [];
          const viaMethod = ts.isPropertyAccessExpression(node.expression) && methods.includes(name);
          const viaFunction = ts.isIdentifier(node.expression) && functions.includes(name);
          if (!viaMethod && !viaFunction) continue;
          const top = topChain(node);
          if (opByTop.has(top)) continue;
          const calls = chainCalls(top);
          const names = calls.map(calleeName);
          const read = api.read || [], write = api.write || [];
          const arg = Number.isInteger(api.resource_arg) ? node.arguments[api.resource_arg] : null;
          const literal = arg && ts.isStringLiteralLike(arg) ? arg.text : null;
          const operation = literal && (api.write_resources || []).includes(literal) ? 'write'
            : literal && (api.read_resources || []).includes(literal) ? 'read'
            : names.some(n => write.includes(n)) ? 'write'
            : (names.some(n => read.includes(n)) || !read.length) ? 'read' : null;
          if (!operation) continue;
          const bounded = api.bounded_by_server === true || names.some(n => (api.bounds || []).includes(n))
            || calls.some(call => objectKeys(call).some(key => (api.bound_args || []).includes(key)));
          const resource = literal
            || (ts.isPropertyAccessExpression(node.expression) ? node.expression.expression.getText() : name);
          const op = { api: api.name, operation, bounded, resource: `${api.name}:${resource}`, node, top,
            text: top.getText().replace(/\s+/g, ''), fn: enclosingFn(node), at: loc(node) };
          ops.push(op);
          opByTop.set(top, op);
          break;
        }
      }
      ts.forEachChild(node, visit);
    })(sf);
  }

  // 2. Functions that perform data operations, transitively through statically resolved calls.
  const declFn = decl => {
    if (!decl) return null;
    if (isFn(decl)) return decl;
    if (ts.isVariableDeclaration(decl) && decl.initializer && (ts.isArrowFunction(decl.initializer) || ts.isFunctionExpression(decl.initializer))) return decl.initializer;
    return null;
  };
  const resolveCall = call => {
    try {
      const target = ts.isPropertyAccessExpression(call.expression) ? call.expression.name : call.expression;
      let symbol = checker.getSymbolAtLocation(target);
      if (symbol && symbol.flags & ts.SymbolFlags.Alias) symbol = checker.getAliasedSymbol(symbol);
      const decl = symbol && (symbol.valueDeclaration || (symbol.declarations || [])[0]);
      return decl && wanted.has(path.resolve(decl.getSourceFile().fileName)) ? declFn(decl) : null;
    } catch (_) { return null; }
  };
  const edges = new Map();
  const callSites = [];
  for (const sf of own) {
    (function visit(node) {
      if (ts.isCallExpression(node) && !opByTop.has(topChain(node))) {
        const target = resolveCall(node);
        if (target) {
          const from = enclosingFn(node);
          callSites.push({ node, target, from });
          if (from) { const list = edges.get(from) || new Set(); list.add(target); edges.set(from, list); }
        }
      }
      ts.forEachChild(node, visit);
    })(sf);
  }
  const performs = new Map();
  for (const op of ops) if (op.fn && (!performs.has(op.fn) || op.operation === 'read' && performs.get(op.fn).operation !== 'read')) performs.set(op.fn, op);
  for (let changed = true; changed;) {
    changed = false;
    for (const [from, targets] of edges) {
      if (performs.has(from)) continue;
      for (const target of targets) if (performs.has(target)) { performs.set(from, performs.get(target)); changed = true; break; }
    }
  }

  // 3. Findings.
  const findings = [];
  const add = (type, at, extra) => { if (inScope(at.file, scope) && (includeTests || !TEST_FILE.test(at.file))) findings.push({ type, classification: 'candidate', evidence_label: 'static_risk', ...at, ...extra }); };
  const loopOf = node => {
    for (let n = node.parent; n; n = n.parent) {
      if (ts.isForOfStatement(n) || ts.isForInStatement(n)) {
        return { kind: ts.SyntaxKind[n.kind], collection: true, parallel: false, at: loc(n) };
      }
      if (ts.isForStatement(n) || ts.isWhileStatement(n) || ts.isDoStatement(n)) {
        const header = ts.isForStatement(n) ? [n.initializer, n.condition, n.incrementor] : [n.expression];
        const retry = header.some(part => part && RETRY.test(part.getText()));
        return { kind: ts.SyntaxKind[n.kind], collection: false, retry, parallel: false, at: loc(n) };
      }
      if (isFn(n)) {
        const call = n.parent;
        if (call && ts.isCallExpression(call) && call.arguments.includes(n) && ts.isPropertyAccessExpression(call.expression)
            && ITERATORS.has(call.expression.name.text)) {
          const outer = call.parent && ts.isCallExpression(call.parent) ? call.parent : null;
          const parallel = !!outer && /^Promise\.(all|allSettled)$/.test(outer.expression.getText());
          return { kind: call.expression.name.text, collection: true, parallel, at: loc(call) };
        }
        return null;
      }
    }
    return null;
  };
  // Collection loops issue one query per item (N+1); counter/condition loops page or chunk; retry loops are neither.
  function reportLoop(loop, at, op, extra, bounded) {
    if (loop.retry) return;
    const via = extra.via ? `call that performs ` : '';
    if (loop.collection) {
      add('n_plus_one', at, { api: op.api, resource: op.resource, operation: op.operation, loop, ...extra,
        message: `${via}${op.resource} ${op.operation} inside ${loop.parallel ? 'a parallel ' : 'a '}${loop.kind} over a collection; one request per item` });
    } else if (op.operation === 'read') {
      add('loop_read', at, { api: op.api, resource: op.resource, loop, paged: bounded === true, ...extra,
        message: `${via}${op.resource} read repeated per ${loop.kind} iteration (${bounded === true ? 'paging' : 'chunking or polling'}); check the total rows the caller needs` });
    }
  }
  const specific = new Set();
  for (const op of ops) {
    const loop = loopOf(op.node);
    if (loop) reportLoop(loop, op.at, op, { expression: op.text.slice(0, 160) }, op.bounded);
    if (op.operation !== 'read' || op.bounded || !op.fn) continue;
    let holder = op.top.parent;
    if (holder && ts.isAwaitExpression(holder)) holder = holder.parent;
    if (!holder || !ts.isVariableDeclaration(holder)) continue;
    const names = ts.isIdentifier(holder.name) ? [holder.name.text]
      : ts.isObjectBindingPattern(holder.name) ? holder.name.elements.filter(el => ts.isIdentifier(el.name)).map(el => el.name.text) : [];
    (function visit(node) {
      if (ts.isPropertyAccessExpression(node)) {
        const base = unwrap(node.expression);
        const method = node.name.text;
        if (base && ts.isIdentifier(base) && names.includes(base.text) && (PAGINATE.has(method) || CLIENT_FILTER.has(method))) {
          const type = PAGINATE.has(method) ? 'client_side_pagination' : 'over_fetching';
          if (!specific.has(`${type}:${op.at.file}:${op.at.line}`)) {
            specific.add(`${type}:${op.at.file}:${op.at.line}`);
            specific.add(`op:${op.at.file}:${op.at.line}`);
            add(type, op.at, { api: op.api, resource: op.resource, use: { method, ...loc(node) }, expression: op.text.slice(0, 160),
              message: type === 'client_side_pagination' ? `all ${op.resource} rows fetched, then paged with .${method}()`
                : `all ${op.resource} rows fetched, then narrowed with .${method}()` });
          }
        }
      }
      ts.forEachChild(node, visit);
    })(op.fn);
  }
  for (const op of ops.filter(item => item.operation === 'read' && !item.bounded)) {
    if (!specific.has(`op:${op.at.file}:${op.at.line}`)) {
      add('unbounded_read', op.at, { api: op.api, resource: op.resource, expression: op.text.slice(0, 160),
        message: `${op.resource} read has no bound (${'limit/range/single or a bound argument'})` });
    }
  }
  for (const site of callSites) {
    const loop = performs.has(site.target) ? loopOf(site.node) : null;
    if (loop) reportLoop(loop, loc(site.node), performs.get(site.target), { via: site.node.expression.getText().slice(0, 80) }, null);
  }
  const branches = node => {
    const out = [];
    for (let n = node; n && n.parent && !isFn(n); n = n.parent) {
      const p = n.parent;
      if (ts.isIfStatement(p)) out.push([p, p.thenStatement === n ? 'then' : p.elseStatement === n ? 'else' : 'cond']);
      else if (ts.isConditionalExpression(p)) out.push([p, p.whenTrue === n ? 'then' : p.whenFalse === n ? 'else' : 'cond']);
      else if (ts.isCaseClause(p) || ts.isDefaultClause(p)) out.push([p.parent, p]);
    }
    return out;
  };
  const exclusive = (a, b) => {
    const left = new Map(branches(a));
    return branches(b).some(([node, side]) => left.has(node) && left.get(node) !== side && side !== 'cond' && left.get(node) !== 'cond');
  };
  const groups = new Map();
  for (const op of ops.filter(item => item.operation === 'read' && item.fn)) {
    const key = `${op.at.file}:${op.fn.getStart()}:${op.text}`;
    groups.set(key, [...(groups.get(key) || []), op]);
  }
  for (const group of groups.values()) {
    const sites = group.filter((op, i) => group.some((other, j) => i !== j && !exclusive(op.node, other.node)));
    if (sites.length < 2) continue;
    const loop = loopOf(sites[0].node);
    if (loop && !loop.retry) continue;
    add('repeated_read', sites[0].at, { api: sites[0].api, resource: sites[0].resource, callSites: sites.map(op => op.at),
      expression: sites[0].text.slice(0, 160), message: `identical ${sites[0].resource} read issued ${sites.length} times in one function` });
  }

  // 4. Cited observations upgrade matching findings; nothing else claims runtime cost.
  for (const finding of findings) {
    const matched = observations.filter(obs => obs.file === finding.file && Number(obs.line) === finding.line
      && (!obs.kind || obs.kind === finding.type));
    if (matched.length) { finding.evidence_label = 'observed'; finding.observations = matched; }
  }
  // A descriptor that matches no call in the package is a configuration gap, not a clean result.
  const matchedApis = new Set(ops.map(op => op.api));
  const unmatched = apis.map(api => api.name).filter(name => !matchedApis.has(name));
  findings.sort((a, b) => a.file.localeCompare(b.file) || a.line - b.line || a.type.localeCompare(b.type));
  return {
    status: parseErrors.length || omitted.length || unmatched.length || Object.keys(unanalyzed).length ? 'partial' : 'covered',
    detector: 'data-access',
    apis: apis.map(api => api.name), scanned_files: own.length, findings,
    omissions: { file_limit: omitted.length, parse_errors: parseErrors, unmatched_apis: unmatched, unanalyzed_languages: unanalyzed },
    limitations: [
      'Static call chains only; dynamic dispatch, wrappers outside the descriptors and unresolved imports hide reads.',
      'static_risk findings do not establish executed queries, row counts or scans; cite a trace, query log or plan for observed cost.',
      'Branch exclusivity is checked for if/else, conditional expressions and switch cases only.',
    ],
  };
}

function main() {
  const opts = argsOf(process.argv.slice(2));
  const ts = loadTS(opts.repo);
  if (!ts) { process.stderr.write('TypeScript compiler API not available\n'); process.exit(127); }
  let result;
  try {
    const { apis, observations } = loadDescriptors(opts.queryApis);
    const scope = opts.scopeFile ? fs.readFileSync(opts.scopeFile, 'utf8').split('\n').map(s => s.trim()).filter(Boolean) : null;
    const { files, omitted } = sourceFiles(opts.repo, opts.maxFiles);
    result = analyze(ts, opts.repo, files, { apis, observations, scope, omitted, includeTests: opts.includeTests });
  } catch (error) {
    result = { status: 'failed', error: String(error && error.message || error), findings: [] };
  }
  const json = JSON.stringify(result, null, 2) + '\n';
  if (opts.out) fs.writeFileSync(opts.out, json); else process.stdout.write(json);
  process.exit(result.status === 'failed' ? 2 : result.findings.length ? 1 : 0);
}

if (require.main === module) main();
module.exports = {
  analyze, loadDescriptors, DEFAULT_APIS,
  JS_TS_EXTENSIONS: [...JS_TS_EXTENSIONS],
  OTHER_LANGUAGES,
  TYPE_STUB_EXTENSIONS: [...TYPE_STUB_EXTENSIONS],
  AUXILIARY_SCRIPT_EXTENSIONS: [...AUXILIARY_SCRIPT_EXTENSIONS],
  TEST_FILE,
};
