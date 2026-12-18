#!/usr/bin/env node
// Static, advisory detector for brittle regex/string-slicing parsing of structured input and source code.
// Uses the TypeScript Compiler API AST (never executes target code; never uses regex over raw source to detect smells).
'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { createRequire } = require('node:module');

const JS_TS_EXTENSIONS = new Set(['.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx', '.mts', '.cts']);
const SKIP_DIRS = new Set([
  'node_modules', '.git', '.hg', '.svn', '.next', '.nuxt', 'dist', 'build',
  'coverage', '.code-smell-monitor', 'vendor', '__pycache__', '.venv', 'venv', '.tools',
]);

const EXT_FORMAT = {
  '.ts': 'source_code', '.tsx': 'source_code', '.mts': 'source_code', '.cts': 'source_code',
  '.js': 'source_code', '.jsx': 'source_code', '.mjs': 'source_code', '.cjs': 'source_code',
  '.py': 'source_code', '.go': 'source_code', '.rs': 'source_code', '.java': 'source_code',
  '.kt': 'source_code', '.rb': 'source_code', '.php': 'source_code', '.cs': 'source_code',
  '.c': 'source_code', '.cpp': 'source_code', '.h': 'source_code', '.sh': 'source_code',
  '.bash': 'source_code', '.zsh': 'source_code', '.swift': 'source_code', '.scala': 'source_code',
  '.sql': 'sql',
  '.json': 'json_or_config', '.jsonc': 'json_or_config', '.yaml': 'json_or_config',
  '.yml': 'json_or_config', '.toml': 'json_or_config', '.ini': 'json_or_config',
  '.html': 'markup', '.htm': 'markup', '.xml': 'markup', '.svg': 'markup', '.xhtml': 'markup',
  '.md': 'markdown', '.mdx': 'markdown',
};

const REMEDIATION = {
  source_code: {
    preferred: 'Eliminate source-text parsing by exporting and consuming a shared typed configuration, constant, or runtime-neutral contract module.',
    parser_alternative: 'If cross-runtime static inspection is unavoidable, parse with TypeScript Compiler API (ts.createSourceFile) or an ESLint/tree-sitter AST visitor.',
  },
  sql: {
    preferred: 'Share typed schema/query metadata or inspect live catalog/migration definitions structurally rather than regex-matching raw SQL.',
    parser_alternative: 'Use a grammar-aware SQL parser (e.g. libpg_query / pgsql-ast-parser / sql-parser) that handles comments, dollar-quoting, and nested blocks.',
  },
  json_or_config: {
    preferred: 'Consume the parsed configuration object directly through a typed loader or shared module.',
    parser_alternative: 'Use JSON.parse (or a YAML/TOML/JSONC parser) followed by schema validation rather than regex extraction.',
  },
  markup: {
    preferred: 'Consume structured data before serialization or use a typed template/component interface instead of scraping rendered markup.',
    parser_alternative: 'Use a DOM/HTML/XML parser (e.g. parse5, cheerio, jsdom, fast-xml-parser, DOMParser) rather than regexes.',
  },
  markdown: {
    preferred: 'Store machine-consumed metadata in structured frontmatter/JSON rather than scraping prose blocks with regexes.',
    parser_alternative: 'Use a Markdown AST parser (e.g. remark / unified / markdown-it) to inspect headings, fences, and links.',
  },
  file_text_unknown: {
    preferred: 'Consume a shared typed interface or structured data format instead of extracting fields from raw file text.',
    parser_alternative: 'Identify the input grammar and use an established parser for that format rather than regex/string slicing.',
  },
};

function argsOf(argv) {
  const opts = { repo: '.', scope: [], scopeFile: null, tsFrom: null, out: null, maxFiles: 6000 };
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === '--repo') opts.repo = argv[++i];
    else if (arg === '--scope-file') opts.scopeFile = argv[++i];
    else if (arg === '--ts-from') opts.tsFrom = argv[++i];
    else if (arg === '--out') opts.out = argv[++i];
    else if (arg === '--max-files') opts.maxFiles = Number(argv[++i]);
    else if (arg === '--scope') {
      while (i + 1 < argv.length && !argv[i + 1].startsWith('--')) {
        opts.scope.push(argv[++i]);
      }
    } else {
      throw new Error('Unknown argument: ' + arg);
    }
  }
  opts.repo = path.resolve(opts.repo);
  if (opts.tsFrom) opts.tsFrom = path.resolve(opts.tsFrom);
  if (!Number.isInteger(opts.maxFiles) || opts.maxFiles < 1) throw new Error('Invalid --max-files');
  if (opts.scopeFile) {
    const lines = fs.readFileSync(opts.scopeFile, 'utf8').split(/\r?\n/).map(s => s.trim()).filter(Boolean);
    opts.scope.push(...lines);
  }
  if (!opts.scope.length) opts.scope = ['.'];
  return opts;
}

function tryRequireTS(fromPath) {
  try {
    return createRequire(fromPath)('typescript');
  } catch (_) {
    return null;
  }
}

function loadTS(repo, tsFrom, scopedPaths) {
  const candidates = [];
  if (tsFrom) {
    candidates.push(path.join(tsFrom, 'package.json'));
    candidates.push(path.join(tsFrom, '_resolve.js'));
  }
  for (const item of scopedPaths || []) {
    let dir = path.resolve(repo, item);
    try {
      if (fs.statSync(dir).isFile()) dir = path.dirname(dir);
    } catch (_) {
      dir = path.dirname(dir);
    }
    while (dir.startsWith(repo)) {
      candidates.push(path.join(dir, 'package.json'));
      const parent = path.dirname(dir);
      if (parent === dir) break;
      dir = parent;
    }
  }
  candidates.push(path.join(repo, 'package.json'));
  candidates.push(__filename);

  const seen = new Set();
  for (const candidate of candidates) {
    if (seen.has(candidate)) continue;
    seen.add(candidate);
    const ts = tryRequireTS(candidate);
    if (ts) return ts;
  }
  try {
    return require('typescript');
  } catch (_) {
    return null;
  }
}

function isInsideRepo(repo, full) {
  const rel = path.relative(repo, full);
  return rel !== '..' && !rel.startsWith('..' + path.sep) && !path.isAbsolute(rel);
}

function collectFiles(repo, scopeEntries, limit) {
  const found = [];
  const omitted = [];
  const seen = new Set();

  function addFile(full) {
    if (seen.has(full)) return;
    seen.add(full);
    const base = path.basename(full);
    const ext = path.extname(base);
    if (!JS_TS_EXTENSIONS.has(ext) || /\.d\.[cm]?ts$/.test(base)) return;
    if (found.length < limit) found.push(full);
    else omitted.push(full);
  }

  function walk(dir, explicitRoot) {
    let entries;
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch (_) {
      return;
    }
    for (const item of entries) {
      if (item.isSymbolicLink()) continue;
      const full = path.join(dir, item.name);
      if (!isInsideRepo(repo, full)) continue;
      if (item.isDirectory()) {
        if (SKIP_DIRS.has(item.name)) continue;
        if (!explicitRoot && fs.existsSync(path.join(full, 'SKILL.md'))) continue;
        walk(full, false);
      } else if (item.isFile()) {
        addFile(full);
      }
    }
  }

  for (const entry of scopeEntries) {
    const full = path.resolve(repo, entry);
    if (!isInsideRepo(repo, full)) continue;
    let stat;
    try {
      stat = fs.lstatSync(full);
    } catch (_) {
      continue;
    }
    if (stat.isSymbolicLink()) continue;
    if (stat.isFile()) addFile(full);
    else if (stat.isDirectory()) walk(full, true);
  }

  return { files: found.sort(), omitted };
}

function formatFromPathHint(hint) {
  if (!hint || typeof hint !== 'string') return null;
  const cleaned = hint.trim().replace(/['"`]/g, '');
  const ext = path.extname(cleaned.split(/[?#]/)[0]).toLowerCase();
  return EXT_FORMAT[ext] || null;
}

function isAnchoredFixedScalarRegex(pattern) {
  if (!pattern || typeof pattern !== 'string') return false;
  if (!pattern.startsWith('^') || !pattern.endsWith('$')) return false;
  if (/\[\\s\\S\]|\[\\S\\s\]|\[\^[\}\]\);]\]|\.\*[\?\+]?/.test(pattern)) return false;
  if (/\\\{.*\\\}|<[^>]+>/.test(pattern)) return false;
  return true;
}

function isPureLexicalRegex(pattern) {
  if (!pattern || typeof pattern !== 'string') return false;
  // Pure whitespace/line/extension/punctuation/control-char tokenization
  if (/^(?:\\r\?\\n|\\n|\\s\+|\\s\*|\[\\s,;\]\+|\\t|\[\^a-z0-9\]|\\\.\([a-z0-9|]+\)\$?)$/i.test(pattern)) return true;
  if (/^\\\.\([a-z0-9|]+\)(\(\?:.*\))?\$?$/i.test(pattern)) return true;
  if (/^\\s\*$/.test(pattern)) return true;
  return false;
}

function hasNestedDelimiterRegex(pattern) {
  if (!pattern || typeof pattern !== 'string') return false;
  // Delimited blocks with [\s\S]*, [^}]*, [^]]*, [^;]+, or indentation-anchored closing braces
  const braceBody = /\\\{[\s\S]*?(?:\[\\s\\S\]|\[\\S\\s\]|\[\^\\?\}\]|\.\*).*?\\\}/.test(pattern);
  const bracketBody = /\\\[[\s\S]*?(?:\[\\s\\S\]|\[\\S\\s\]|\[\^\\?\]\]|\.\*).*?\\\]/.test(pattern);
  const parenBody = /\\\([\s\S]*?(?:\[\\s\\S\]|\[\\S\\s\]|\[\^\\?\)\]|\.\*).*?\\\)/.test(pattern);
  const declToClose = /\b(?:function|class|interface|type|const|let|var|export|switch|enum)\b[\s\S]*?(?:\[\\s\\S\]\*|\[\^;\]\+|\[\^\\?\}\]\*|\\n\s+\\\})/.test(pattern);
  const stopAtBrace = /(?:\[\\s\\S\]\*\?|\[\^\\?\}\]\*|\[\^\\?\}\]\+)\\?\}/.test(pattern);
  return braceBody || bracketBody || parenBody || declToClose || stopAtBrace;
}

function hasMarkupGrammarRegex(pattern) {
  if (!pattern || typeof pattern !== 'string') return false;
  const htmlTagPair = /<[a-zA-Z][\w:-]*[^>]*>[\s\S]*?<\\?\/[a-zA-Z][\w:-]*>/.test(pattern);
  const htmlGenericTag = /<(?:\\w\+|\(\[a-zA-Z\][^)]*\)|\(\[\^>\]\+\))[^>]*>[\s\S]*?<\\?\//.test(pattern);
  const markdownFence = /```[\s\S]*?(?:\[\\s\\S\]|\.\*)[\s\S]*?```/.test(pattern);
  return htmlTagPair || htmlGenericTag || markdownFence;
}

function hasEscapedOrCommentRegex(pattern, prov) {
  if (!pattern || typeof pattern !== 'string') return false;
  // Quoted key/value extraction using [^"]* or [^']* that breaks on escaped quotes
  const quotedProp = /(?:["'][^"'\s]+["']|\w+)\s*[:=]\s*\\s\*["']\(\[\^["']\]\*\)["']/.test(pattern)
    || (/["']\(\[\^["']\]\*\)["']/.test(pattern) && /[:=]/.test(pattern));
  if (quotedProp) return true;
  if (!prov) return false;
  // Exclude URL protocol regexes like https?:// or ://
  if (/:\\?\/\\?\//.test(pattern)) return false;
  // Regex stripping // or /* */ or SQL -- comments on structured text
  const lineComment = /(?:^|\(\?:|\\s|\^)\\\/\\\/(?:\.\*|\[\^\\n\]\*|\[\^\\r\\n\]\*)/.test(pattern);
  const blockComment = /\/\\\*[\s\S]*?(?:\[\\s\\S\]|\.\*)[\s\S]*?\\\*\//.test(pattern);
  const sqlComment = prov.format === 'sql' && /(?:^|\(\?:|\\s|\^)--(?:\.\*|\\s)/.test(pattern);
  return lineComment || blockComment || sqlComment;
}

function hasPropertyOrDeclExtractionRegex(pattern) {
  if (!pattern || typeof pattern !== 'string') return false;
  // Key: value, const X = ..., case 'foo':, property assignment in source/config
  if (/(?:\\b)?[a-zA-Z_][\w$]*\s*:\s*\\s\*/.test(pattern)) return true;
  if (/\$\{[^}]+\}\s*:\s*\\s\*/.test(pattern)) return true;
  if (/\b(?:const|let|var|function|export|case|type|interface|class)\b/.test(pattern)) return true;
  if (/:\s*['"]\([^)]+\)['"]/.test(pattern)) return true;
  if (/[a-zA-Z_][\w$]*\\s\*=\\s\*/.test(pattern)) return true;
  return false;
}

function hasCrossBoundarySpanRegex(pattern) {
  if (!pattern || typeof pattern !== 'string') return false;
  return /\[\\s\\S\]\*|\[\^\\0\]\*/.test(pattern);
}

function isStructuralSplitDelimiter(delim) {
  if (!delim || typeof delim !== 'string') return false;
  if (/^(?:\\r\?\\n|\\n|\r?\n|\s+|,|;?\s*|\t|\||:|=|\/|\.| )$/.test(delim)) {
    // Allow ';' only when explicitly checked against SQL/source below
    return false;
  }
  return /\b(?:await|function|class|export|import|const|let|var|return|SELECT|CREATE|BEGIN|END|def|async|fetch)\b|\($|\{$/.test(delim);
}

function isCodeDeclIncludesTarget(text) {
  if (!text || typeof text !== 'string') return false;
  return /\b(?:export\s+(?:default\s+)?(?:async\s+)?(?:function|const|class|interface|type)|async\s+function\s+\w+|function\s+\w+\s*\(|CREATE\s+(?:TABLE|FUNCTION|INDEX))\b/.test(text);
}

function analyzeFile(ts, repo, fullPath) {
  const rel = path.relative(repo, fullPath).split(path.sep).join('/');
  const sourceText = fs.readFileSync(fullPath, 'utf8');
  const sf = ts.createSourceFile(fullPath, sourceText, ts.ScriptTarget.Latest, true);
  const parseErrors = (sf.parseDiagnostics || []).map(d => ({
    file: rel,
    line: sf.getLineAndCharacterOfPosition(d.start || 0).line + 1,
    message: ts.flattenDiagnosticMessageText(d.messageText, '\n'),
  }));

  const loc = node => {
    const pos = sf.getLineAndCharacterOfPosition(node.getStart(sf));
    return { file: rel, line: pos.line + 1, column: pos.character + 1 };
  };
  const snippet = node => {
    const raw = node.getText(sf).replace(/\s+/g, ' ').trim();
    return raw.length > 160 ? raw.slice(0, 157) + '...' : raw;
  };

  // String constant table, structured-input provenance map, safe parsed-value set, and regex variable table
  const stringConsts = new Map();
  const regexVars = new Map();
  const safeParsedVars = new Set();
  const provenance = new Map(); // varName -> { kind, format, source_hint, via, sliceKind?, line }
  const helperFns = new Map(); // fnName -> { node, params: string[], returnsPseudoScoped?: boolean, returnProv?: object }

  function evalString(node) {
    if (!node) return null;
    if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) return node.text;
    if (ts.isIdentifier(node)) return stringConsts.has(node.text) ? stringConsts.get(node.text) : null;
    if (ts.isTemplateExpression(node)) {
      let out = node.head.text;
      for (const span of node.templateSpans) {
        const inner = evalString(span.expression);
        out += inner !== null ? inner : '${' + span.expression.getText(sf) + '}';
        out += span.literal.text;
      }
      return out;
    }
    if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.PlusToken) {
      const left = evalString(node.left);
      const right = evalString(node.right);
      if (left !== null && right !== null) return left + right;
    }
    if (ts.isCallExpression(node)) {
      const callee = calleeName(node.expression);
      if (callee === 'join' || callee === 'resolve') {
        const parts = node.arguments.map(a => evalString(a) || a.getText(sf));
        return parts.join('/');
      }
    }
    return null;
  }

  function calleeName(expr) {
    if (!expr) return '';
    if (ts.isIdentifier(expr)) return expr.text;
    if (ts.isPropertyAccessExpression(expr)) return expr.name.text;
    return '';
  }

  function fullCalleeName(expr) {
    if (!expr) return '';
    if (ts.isIdentifier(expr)) return expr.text;
    if (ts.isPropertyAccessExpression(expr)) {
      const left = fullCalleeName(expr.expression);
      return left ? `${left}.${expr.name.text}` : expr.name.text;
    }
    return '';
  }

  function extractRegexPattern(node) {
    if (!node) return null;
    if (ts.isRegularExpressionLiteral(node)) {
      const text = node.text;
      const lastSlash = text.lastIndexOf('/');
      return lastSlash > 0 ? text.slice(1, lastSlash) : text;
    }
    if (ts.isNewExpression(node) || ts.isCallExpression(node)) {
      if (calleeName(node.expression) === 'RegExp' && node.arguments && node.arguments.length) {
        return evalString(node.arguments[0]) || node.arguments[0].getText(sf);
      }
    }
    if (ts.isIdentifier(node) && regexVars.has(node.text)) {
      return regexVars.get(node.text);
    }
    return null;
  }

  function isSafeParserCall(node) {
    if (!node) return false;
    if (ts.isAwaitExpression(node)) return isSafeParserCall(node.expression);
    if (ts.isAsExpression(node)) return isSafeParserCall(node.expression);
    if (ts.isCallExpression(node)) {
      const full = fullCalleeName(node.expression);
      const short = calleeName(node.expression);
      if (full === 'JSON.parse' || full === 'ts.createSourceFile' || short === 'createSourceFile') return true;
      if (/^(?:parseDocument|parseFromString|load|safeLoad|parseYaml|parseToml)$/.test(short)) return true;
      if (short === 'parse' && /(?:json|yaml|toml|xml|html|schema|zod|ajv|ast|parser)/i.test(full)) return true;
    }
    if (ts.isPropertyAccessExpression(node) && ts.isCallExpression(node.expression)) {
      return isSafeParserCall(node.expression);
    }
    return false;
  }

  function fileReadProvenance(node) {
    if (!node) return null;
    if (ts.isAwaitExpression(node)) return fileReadProvenance(node.expression);
    if (ts.isCallExpression(node)) {
      const short = calleeName(node.expression);
      const full = fullCalleeName(node.expression);
      if (short === 'toString' && ts.isPropertyAccessExpression(node.expression)) {
        const inner = fileReadProvenance(node.expression.expression);
        if (inner) return inner;
      }
      if (short === 'readFileSync' || short === 'readFile' || full === 'Deno.readTextFile') {
        const hint = evalString(node.arguments[0]) || (node.arguments[0] ? node.arguments[0].getText(sf) : '');
        const format = formatFromPathHint(hint) || 'file_text_unknown';
        return { kind: 'file_read', format, source_hint: hint.slice(0, 120), via: full || short, line: loc(node).line };
      }
      if (short === 'text' && ts.isPropertyAccessExpression(node.expression)
          && ts.isCallExpression(node.expression.expression)
          && fullCalleeName(node.expression.expression.expression) === 'Bun.file') {
        const arg = node.expression.expression.arguments[0];
        const hint = evalString(arg) || (arg ? arg.getText(sf) : '');
        const format = formatFromPathHint(hint) || 'file_text_unknown';
        return { kind: 'file_read', format, source_hint: hint.slice(0, 120), via: 'Bun.file().text()', line: loc(node).line };
      }
    }
    return null;
  }

  function getExprProvenance(node) {
    if (!node) return null;
    if (ts.isParenthesizedExpression(node) || ts.isAwaitExpression(node) || ts.isAsExpression(node)) {
      return getExprProvenance(node.expression);
    }
    const directRead = fileReadProvenance(node);
    if (directRead) return directRead;
    if (ts.isIdentifier(node)) {
      if (safeParsedVars.has(node.text)) return null;
      return provenance.get(node.text) || null;
    }
    if (ts.isCallExpression(node)) {
      if (isSafeParserCall(node)) return null;
      const fnName = calleeName(node.expression);
      if (helperFns.has(fnName)) {
        const info = helperFns.get(fnName);
        if (info.returnProv) return info.returnProv;
      }
      if (ts.isPropertyAccessExpression(node.expression)) {
        const recvProv = getExprProvenance(node.expression.expression);
        if (!recvProv) return null;
        if (fnName === 'slice' || fnName === 'substring') {
          const arg0 = node.arguments[0];
          const arg1 = node.arguments[1];
          const hasIdx0 = arg0 && /\bindexOf\s*\(/.test(arg0.getText(sf));
          const hasIdx1 = arg1 && /\bindexOf\s*\(/.test(arg1.getText(sf));
          if (hasIdx0 && hasIdx1) {
            return { ...recvProv, sliceKind: 'fragile_boundary_slice', via: `${recvProv.via} -> .${fnName}(indexOf, indexOf)` };
          }
          if (hasIdx0 && !arg1) {
            return { ...recvProv, sliceKind: 'unbounded_marker_slice', via: `${recvProv.via} -> .${fnName}(indexOf)` };
          }
          return { ...recvProv, via: `${recvProv.via} -> .${fnName}()` };
        }
        if (fnName === 'split') {
          const delim = evalString(node.arguments[0]);
          const isStructDelim = isStructuralSplitDelimiter(delim)
            || (delim === ';' && (recvProv.format === 'sql' || recvProv.format === 'source_code'));
          return {
            ...recvProv,
            sliceKind: isStructDelim ? 'lexical_construct_split' : recvProv.sliceKind,
            splitDelimiter: delim,
            via: `${recvProv.via} -> .split(${JSON.stringify(delim || '...')})`,
          };
        }
        if (fnName === 'toString' || fnName === 'trim') return recvProv;
      }
    }
    return null;
  }

  // Pass 1a: collect string constants, regex vars, file reads, safe parsed vars, and function declarations
  function collectPass1(node) {
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.initializer) {
      const name = node.name.text;
      if (isSafeParserCall(node.initializer)) {
        safeParsedVars.add(name);
      } else {
        const strVal = evalString(node.initializer);
        if (strVal !== null) stringConsts.set(name, strVal);
        const rePat = extractRegexPattern(node.initializer);
        if (rePat !== null) regexVars.set(name, rePat);
        const prov = getExprProvenance(node.initializer);
        if (prov) provenance.set(name, prov);
      }
    }
    if (ts.isFunctionDeclaration(node) && node.name && node.body) {
      const fnName = node.name.text;
      const params = node.parameters.map(p => ts.isIdentifier(p.name) ? p.name.text : '');
      helperFns.set(fnName, { node, params, returnProv: null, returnsPseudoScoped: false });
    }
    if (ts.isForOfStatement(node) && ts.isVariableDeclarationList(node.initializer)) {
      const decl = node.initializer.declarations[0];
      if (decl && ts.isIdentifier(decl.name)) {
        const iterProv = getExprProvenance(node.expression);
        if (iterProv) provenance.set(decl.name.text, iterProv);
      }
    }
    ts.forEachChild(node, collectPass1);
  }
  collectPass1(sf);

  // Pass 1b: propagate provenance across intra-file helper calls & returns (2 iterations for chained helpers)
  for (let pass = 0; pass < 2; pass++) {
    function propagate(node) {
      if (ts.isCallExpression(node)) {
        const fnName = calleeName(node.expression);
        const fn = helperFns.get(fnName);
        if (fn) {
          node.arguments.forEach((arg, idx) => {
            const pName = fn.params[idx];
            if (!pName) return;
            const argProv = getExprProvenance(arg);
            if (argProv && !provenance.has(pName)) {
              provenance.set(pName, { ...argProv, via: `${argProv.via} -> param ${fnName}(${pName})` });
            }
          });
        }
      }
      if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.initializer && !safeParsedVars.has(node.name.text)) {
        const prov = getExprProvenance(node.initializer);
        if (prov && !provenance.has(node.name.text)) provenance.set(node.name.text, prov);
      }
      if (ts.isForOfStatement(node) && ts.isVariableDeclarationList(node.initializer)) {
        const decl = node.initializer.declarations[0];
        if (decl && ts.isIdentifier(decl.name) && !provenance.has(decl.name.text)) {
          const iterProv = getExprProvenance(node.expression);
          if (iterProv) provenance.set(decl.name.text, iterProv);
        }
      }
      ts.forEachChild(node, propagate);
    }
    propagate(sf);

    for (const [fnName, info] of helperFns.entries()) {
      let hasIndexCheck = false;
      let returnedProv = null;
      let returnsWholeSource = false;
      function scanFn(n) {
        if (ts.isCallExpression(n) && ts.isPropertyAccessExpression(n.expression)) {
          const m = n.expression.name.text;
          if ((m === 'indexOf' || m === 'includes') && getExprProvenance(n.expression.expression)) {
            hasIndexCheck = true;
          }
          if (m === 'match' && getExprProvenance(n.expression.expression)) {
            returnedProv = getExprProvenance(n.expression.expression);
          }
        }
        if (ts.isReturnStatement(n) && n.expression) {
          const rp = getExprProvenance(n.expression);
          if (rp) {
            returnedProv = rp;
            if (ts.isIdentifier(n.expression) && !rp.sliceKind) returnsWholeSource = true;
          }
        }
        ts.forEachChild(n, scanFn);
      }
      scanFn(info.node.body);
      if (returnedProv) {
        if (hasIndexCheck && returnsWholeSource) {
          info.returnsPseudoScoped = true;
          info.returnProv = { ...returnedProv, sliceKind: 'pseudo_scoped_return', via: `${fnName}() checks marker but returns whole source` };
        } else {
          info.returnProv = returnedProv;
        }
      }
    }
  }

  // Pass 2: Collect findings
  const findings = [];
  const seenKeys = new Set();

  function addFinding(node, pattern, inputFormat, prov, failureMechanism, confidence) {
    const location = loc(node);
    const key = `${location.file}:${location.line}:${pattern}`;
    if (seenKeys.has(key)) return;
    seenKeys.add(key);
    const fmt = inputFormat || (prov && prov.format) || 'file_text_unknown';
    findings.push({
      id: `bp-${findings.length + 1}`,
      pattern,
      classification: 'suspected_mismatch',
      confidence: confidence || (prov && prov.kind === 'file_read' ? 'high' : 'medium'),
      location,
      input_format: fmt,
      provenance: prov ? { kind: prov.kind, source_hint: prov.source_hint || null, via: prov.via || null } : { kind: 'structural_pattern_cue', source_hint: null, via: null },
      extraction_logic: snippet(node),
      failure_mechanism: failureMechanism,
      recommended_remediation: REMEDIATION[fmt] || REMEDIATION.file_text_unknown,
    });
  }

  function isInsideThrowAssertion(node) {
    let cur = node.parent;
    while (cur) {
      if (ts.isCallExpression(cur)) {
        const name = calleeName(cur.expression);
        if (/^(?:toThrow|toThrowError|throws|rejects|doesNotThrow)$/.test(name)) return true;
      }
      cur = cur.parent;
    }
    return false;
  }

  function inspectRegexCall(callNode, targetExpr, patternNode, isAssertion) {
    if (isInsideThrowAssertion(callNode)) return;
    const pattern = extractRegexPattern(patternNode);
    if (!pattern) return;
    if (isAnchoredFixedScalarRegex(pattern) || isPureLexicalRegex(pattern)) return;

    // Exclude safe parsed targets
    if (targetExpr && ts.isIdentifier(targetExpr) && safeParsedVars.has(targetExpr.text)) return;
    if (targetExpr && isSafeParserCall(targetExpr)) return;

    const prov = getExprProvenance(targetExpr);

    // 1. Markup grammar mismatch (HTML/XML/Markdown)
    if (hasMarkupGrammarRegex(pattern)) {
      const fmt = (prov && prov.format !== 'file_text_unknown') ? prov.format
        : /```/.test(pattern) ? 'markdown' : 'markup';
      addFinding(
        callNode,
        'markup_grammar_mismatch',
        fmt,
        prov,
        'Regex matching markup tags or fenced blocks breaks on nested elements, attributes containing ">", comments, or variable-length fences.',
        prov ? 'high' : 'medium'
      );
      return;
    }

    // 2. Nested delimiter mismatch (paired {}, [], (), or declaration-to-closing-delimiter regex)
    if (hasNestedDelimiterRegex(pattern)) {
      addFinding(
        callNode,
        'nested_delimiter_mismatch',
        (prov && prov.format) || 'source_code',
        prov,
        'Regex matching delimited blocks or declarations stops early at the first nested inline delimiter or matches delimiters inside strings and comments.',
        prov ? 'high' : 'medium'
      );
      return;
    }

    // 3. Escaped quotes or comment-stripping regex
    if (hasEscapedOrCommentRegex(pattern, prov)) {
      const fmt = (prov && prov.format) || (/["']/.test(pattern) ? 'json_or_config' : 'source_code');
      addFinding(
        callNode,
        'escaped_or_commented_token_mismatch',
        fmt,
        prov,
        'Regex matching quoted strings with negated character classes or stripping comments breaks on escaped quotes (\\") or comment tokens inside string literals.',
        prov ? 'high' : 'medium'
      );
      return;
    }

    // 4. Assertions over structured source (whole file, pseudo-scoped return, or cross-function [\s\S]*)
    if (isAssertion && prov) {
      if (prov.sliceKind === 'pseudo_scoped_return' || hasCrossBoundarySpanRegex(pattern) || hasPropertyOrDeclExtractionRegex(pattern)) {
        addFinding(
          callNode,
          'false_pass_source_assertion',
          prov.format,
          prov,
          prov.sliceKind === 'pseudo_scoped_return'
            ? 'Assertion runs against whole-file source returned by a marker-checking helper; a matching token in an unrelated function or comment can make the test falsely pass.'
            : 'Source-level regex assertion spans across function/block boundaries or matches unanchored tokens; unrelated scopes or comments can make it falsely pass.',
          'high'
        );
        return;
      }
    }

    // 5. Unbounded scope extraction on structured provenance
    if (prov && (hasPropertyOrDeclExtractionRegex(pattern) || prov.sliceKind === 'unbounded_marker_slice' || prov.sliceKind === 'lexical_construct_split')) {
      addFinding(
        callNode,
        'unbounded_scope_extraction',
        prov.format,
        prov,
        prov.sliceKind === 'unbounded_marker_slice'
          ? 'Extracting properties from an open-ended slice (indexOf to EOF) can silently select a repeated property from a nested object, later function, or comment.'
          : 'Unanchored regex extraction over structured source or config text can match repeated property names in unrelated scopes, nested objects, or comments.',
        'high'
      );
    }
  }

  function visit(node) {
    if (ts.isCallExpression(node)) {
      const expr = node.expression;
      const name = calleeName(expr);
      const full = fullCalleeName(expr);

      // A. String slicing/splitting hazards on structured provenance
      if (ts.isPropertyAccessExpression(expr)) {
        const recv = expr.expression;
        const recvProv = getExprProvenance(recv);

        if (recvProv && (name === 'slice' || name === 'substring')) {
          const arg0 = node.arguments[0];
          const arg1 = node.arguments[1];
          const hasIdx0 = arg0 && /\bindexOf\s*\(/.test(arg0.getText(sf));
          const hasIdx1 = arg1 && /\bindexOf\s*\(/.test(arg1.getText(sf));
          if (hasIdx0 && !arg1) {
            addFinding(
              node,
              'unbounded_scope_extraction',
              recvProv.format,
              recvProv,
              'Slicing structured source from indexOf(marker) to EOF leaves the end boundary open; downstream matches can bind to later or nested scopes.',
              'high'
            );
          } else if (hasIdx0 && hasIdx1) {
            addFinding(
              node,
              'false_pass_source_assertion',
              recvProv.format,
              recvProv,
              'Slicing between two indexOf() markers depends on declaration order and silently produces an empty string if markers are reordered or missing.',
              'high'
            );
          }
        }

        if (recvProv && name === 'split' && node.arguments.length) {
          const delim = evalString(node.arguments[0]);
          if (isStructuralSplitDelimiter(delim) || (delim === ';' && (recvProv.format === 'sql' || recvProv.format === 'source_code'))) {
            addFinding(
              node,
              'unbounded_scope_extraction',
              recvProv.format,
              recvProv,
              `Splitting ${recvProv.format} on lexical token ${JSON.stringify(delim)} ignores string literals, comments, and nested blocks.`,
              'high'
            );
          }
        }

        if (recvProv && name === 'includes' && node.arguments.length) {
          const target = evalString(node.arguments[0]);
          if (target && isCodeDeclIncludesTarget(target)) {
            addFinding(
              node,
              'escaped_or_commented_token_mismatch',
              recvProv.format,
              recvProv,
              'Checking source declarations with raw string .includes() matches commented-out code, string literals, and ignores re-exports or formatting changes.',
              'high'
            );
          }
        }

        // B. String regex methods: str.match(re), str.matchAll(re), str.replace(re, ...)
        if ((name === 'match' || name === 'matchAll' || name === 'replace') && node.arguments.length) {
          inspectRegexCall(node, recv, node.arguments[0], false);
        }

        // C. RegExp methods: re.test(str), re.exec(str)
        if ((name === 'test' || name === 'exec') && node.arguments.length) {
          inspectRegexCall(node, node.arguments[0], recv, false);
        }

        // D. Jest/Vitest assertions: expect(x).toMatch(re), expect(x).not.toContain(...)
        if (name === 'toMatch' && node.arguments.length) {
          let base = expr.expression;
          if (ts.isPropertyAccessExpression(base) && base.name.text === 'not') base = base.expression;
          if (ts.isCallExpression(base) && calleeName(base.expression) === 'expect' && base.arguments.length) {
            inspectRegexCall(node, base.arguments[0], node.arguments[0], true);
          }
        }

        if ((name === 'toContain' || name === 'toMatch') && ts.isPropertyAccessExpression(expr.expression) && expr.expression.name.text === 'not') {
          const expectCall = expr.expression.expression;
          if (ts.isCallExpression(expectCall) && calleeName(expectCall.expression) === 'expect' && expectCall.arguments.length) {
            const subject = expectCall.arguments[0];
            const subjProv = getExprProvenance(subject);
            if (subjProv && (subjProv.sliceKind === 'fragile_boundary_slice' || subjProv.sliceKind === 'unbounded_marker_slice')) {
              addFinding(
                node,
                'false_pass_source_assertion',
                subjProv.format,
                subjProv,
                'Negative assertion (.not.toContain / .not.toMatch) on an indexOf-sliced source range can vacuously pass if markers are reordered or absent (producing an empty slice).',
                'high'
              );
            }
          }
        }
      }

      // E. Node assert.match(str, re) / assert.doesNotMatch(str, re)
      if ((full === 'assert.match' || full === 'assert.doesNotMatch') && node.arguments.length >= 2) {
        inspectRegexCall(node, node.arguments[0], node.arguments[1], true);
      }

      // F. Local helper wrapper like matchGroup(pattern, label) that matches against a structured source
      if (helperFns.has(name) && node.arguments.length) {
        const info = helperFns.get(name);
        if (info.returnProv) {
          for (const arg of node.arguments) {
            if (extractRegexPattern(arg)) {
              inspectRegexCall(node, null, arg, false);
            }
          }
        }
      }
    }

    ts.forEachChild(node, visit);
  }

  visit(sf);
  return { parseErrors, findings };
}

function analyze(ts, repo, filenames, omitted = []) {
  const allFindings = [];
  const parseErrors = [];
  for (const full of filenames) {
    const res = analyzeFile(ts, repo, full);
    parseErrors.push(...res.parseErrors);
    for (const f of res.findings) {
      f.id = `bp-${allFindings.length + 1}`;
      allFindings.push(f);
    }
  }
  const status = (parseErrors.length || omitted.length) ? 'partial' : 'covered';
  return {
    status,
    detector: 'typescript-compiler-api',
    category: 'structured_parsing',
    analysis_scope: 'requested',
    scanned_files: filenames.length,
    omissions: {
      file_limit: omitted.length,
      parse_errors: parseErrors,
    },
    findings: allFindings,
    limitations: [
      'AST and intra-module provenance inspection cannot resolve dynamic runtime values or cross-module string flows.',
      'All automated findings are suspected_mismatch candidates; confirm with a grammar-valid counterexample before reporting a confirmed_structural_failure.',
      'Ordinary lexical regexes, anchored fixed-format scalar validation, and post-parser checks are excluded by design.',
      'No target code is executed or modified.',
    ],
  };
}

function main(argv = process.argv.slice(2)) {
  const opts = argsOf(argv);
  const ts = loadTS(opts.repo, opts.tsFrom, opts.scope);
  if (!ts) {
    process.stderr.write('TypeScript compiler API not available in analyzed package, --ts-from, or monitor environment\n');
    process.exit(127);
  }
  const { files, omitted } = collectFiles(opts.repo, opts.scope, opts.maxFiles);
  const output = analyze(ts, opts.repo, files, omitted);
  const json = JSON.stringify(output, null, 2) + '\n';
  if (opts.out) {
    fs.mkdirSync(path.dirname(opts.out), { recursive: true });
    fs.writeFileSync(opts.out, json, 'utf8');
  } else {
    process.stdout.write(json);
  }
  if (output.status === 'failed') process.exit(2);
}

if (require.main === module) {
  try {
    main();
  } catch (err) {
    process.stderr.write(String(err) + '\n');
    process.exit(2);
  }
}

module.exports = { analyze, analyzeFile, argsOf, collectFiles, loadTS };
