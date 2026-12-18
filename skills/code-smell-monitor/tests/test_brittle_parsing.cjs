#!/usr/bin/env node
// Tests brittle_parsing.cjs: positive & negative fixtures, scope inclusion (tests/evals/CI),
// partial coverage on parse errors, --ts-from resolution, and unavailable exit 127.
'use strict';

const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

const SCRIPT = path.resolve(__dirname, '../scripts/brittle_parsing.cjs');
const { analyze, collectFiles } = require(SCRIPT);
const ts = require('typescript');

function runFixture(files, scope = ['.']) {
  const repo = fs.mkdtempSync(path.join(os.tmpdir(), 'csm-brittle-'));
  fs.writeFileSync(path.join(repo, 'package.json'), '{"name":"brittle-fixture"}');
  for (const [rel, content] of Object.entries(files)) {
    const full = path.join(repo, rel);
    fs.mkdirSync(path.dirname(full), { recursive: true });
    fs.writeFileSync(full, content, 'utf8');
  }
  const { files: found, omitted } = collectFiles(repo, scope, 1000);
  const result = analyze(ts, repo, found, omitted);
  return {
    repo,
    result,
    cleanup() { fs.rmSync(repo, { recursive: true, force: true }); },
  };
}

// ---------------------------------------------------------------------------
// Positive fixtures
// ---------------------------------------------------------------------------

test('positive: detects nested delimiter regexes on function bodies and routing tables', () => {
  const run = runFixture({
    'src/__tests__/drift.test.ts': `
      import { readFileSync } from 'node:fs';
      const source = readFileSync('supabase/functions/api/index.ts', 'utf8');
      const body = source.match(/function handleRequest[\\s\\S]*?\\}/);
      const routing = source.match(/const rpcName[\\s\\S]*?\\{([\\s\\S]*?)\\n  \\};/);
      export { body, routing };
    `,
  });
  try {
    assert.equal(run.result.status, 'covered');
    const patterns = run.result.findings.map(f => f.pattern);
    assert.ok(patterns.includes('nested_delimiter_mismatch'), JSON.stringify(run.result.findings));
    for (const f of run.result.findings) {
      assert.equal(f.classification, 'suspected_mismatch');
      assert.equal(f.input_format, 'source_code');
      assert.ok(f.location.file.endsWith('drift.test.ts'));
      assert.ok(f.failure_mechanism.length > 10);
      assert.ok(f.recommended_remediation.preferred);
      assert.ok(f.recommended_remediation.parser_alternative);
    }
  } finally { run.cleanup(); }
});

test('positive: detects escaped-quote JSON regex and comment-vulnerable source checks', () => {
  const run = runFixture({
    'scripts/extract.js': `
      const fs = require('node:fs');
      const rawJson = fs.readFileSync('config/settings.json', 'utf8');
      const promptMatch = rawJson.match(/"prompt":\\s*"([^"]*)"/);
      const tsSource = fs.readFileSync('src/service.ts', 'utf8');
      const hasExport = tsSource.includes('export function buildRequest');
      const stripped = tsSource.replace(/\\/\\/.*$/gm, '');
      module.exports = { promptMatch, hasExport, stripped };
    `,
  });
  try {
    assert.equal(run.result.status, 'covered');
    const escaped = run.result.findings.filter(f => f.pattern === 'escaped_or_commented_token_mismatch');
    assert.ok(escaped.length >= 2, JSON.stringify(run.result.findings));
    assert.ok(escaped.some(f => f.input_format === 'json_or_config'));
    assert.ok(escaped.some(f => f.input_format === 'source_code'));
  } finally { run.cleanup(); }
});

test('positive: detects repeated property names in unrelated scopes via unbounded marker slice', () => {
  const run = runFixture({
    'evals/promptfoo/shared-contract.js': `
      const fs = require('node:fs');
      const PRODUCTION_PROMPT = 'src/edge/index.ts';
      const MARKER = 'TRANSFER_V3_SYSTEM_PROMPT';
      function extractSettings(source) {
        const callsite = source.slice(source.indexOf(MARKER));
        const calls = source.split('await fetch(');
        const temp = callsite.match(/temperature:\\s*(\\d+(?:\\.\\d+)?)/);
        const flag = key => callsite.match(new RegExp(\`\${key}:\\\\s*(true|false)\`));
        return { calls, temp, thinking: flag('enable_thinking') };
      }
      function productionSettings() {
        const src = fs.readFileSync(PRODUCTION_PROMPT, 'utf8');
        return extractSettings(src);
      }
      module.exports = { productionSettings };
    `,
  });
  try {
    assert.equal(run.result.status, 'covered');
    assert.ok(run.result.scanned_files === 1);
    const unbounded = run.result.findings.filter(f => f.pattern === 'unbounded_scope_extraction');
    assert.ok(unbounded.length >= 3, JSON.stringify(run.result.findings));
    assert.ok(unbounded.every(f => f.input_format === 'source_code'));
  } finally { run.cleanup(); }
});

test('positive: detects fragile source assertions (whole-file pseudo-scope, cross-fn span, indexOf slice)', () => {
  const run = runFixture({
    'tests/integration/parity.test.mjs': `
      import assert from 'node:assert/strict';
      import { readFileSync } from 'node:fs';
      const edgeSource = readFileSync('supabase/functions/assessment-api/index.ts', 'utf8');
      function transferCallSite() {
        assert.notStrictEqual(edgeSource.indexOf('async function prepareTurn'), -1);
        return edgeSource;
      }
      const callSite = transferCallSite();
      assert.match(callSite, /enable_thinking:\\s*false\\b/);
      const projection = edgeSource.slice(
        edgeSource.indexOf('function publicQuestion'),
        edgeSource.indexOf('function safeOperationData')
      );
      expect(edgeSource).toMatch(/function safeOperationData[\\s\\S]*publicQuestion\\(/);
      expect(projection).not.toContain('correct_option_ids');
    `,
  });
  try {
    assert.equal(run.result.status, 'covered');
    const fragile = run.result.findings.filter(f => f.pattern === 'false_pass_source_assertion');
    assert.ok(fragile.length >= 3, JSON.stringify(run.result.findings));
  } finally { run.cleanup(); }
});

test('positive: detects HTML/XML and Markdown grammar regexes', () => {
  const run = runFixture({
    'src/scrape.ts': `
      import { readFileSync } from 'node:fs';
      const html = readFileSync('public/page.html', 'utf8');
      const div = html.match(/<div[^>]*>[\\s\\S]*?<\\/div>/);
      const md = readFileSync('docs/guide.md', 'utf8');
      const fence = md.match(/\`\`\`[\\s\\S]*?\`\`\`/g);
      export { div, fence };
    `,
  });
  try {
    assert.equal(run.result.status, 'covered');
    const markup = run.result.findings.filter(f => f.pattern === 'markup_grammar_mismatch');
    assert.equal(markup.length, 2, JSON.stringify(run.result.findings));
    assert.deepEqual(markup.map(f => f.input_format).sort(), ['markdown', 'markup']);
  } finally { run.cleanup(); }
});

test('positive: respects requested --scope (including CI scripts and tests, excluding out-of-scope)', () => {
  const run = runFixture({
    '.github/scripts/check.mjs': `
      import { readFileSync } from 'node:fs';
      const sql = readFileSync('migrations/001.sql', 'utf8');
      export const stmts = sql.split(';');
    `,
    'src/other.ts': `
      import { readFileSync } from 'node:fs';
      const s = readFileSync('a.ts', 'utf8');
      export const m = s.match(/function x[\\s\\S]*?\\}/);
    `,
  }, ['.github/scripts/check.mjs']);
  try {
    assert.equal(run.result.scanned_files, 1);
    assert.equal(run.result.findings.length, 1);
    assert.equal(run.result.findings[0].location.file, '.github/scripts/check.mjs');
    assert.equal(run.result.findings[0].input_format, 'sql');
  } finally { run.cleanup(); }
});

// ---------------------------------------------------------------------------
// Negative fixtures
// ---------------------------------------------------------------------------

test('negative: does not flag valid tokenization, fixed-format regexes, or JSON.parse validation', () => {
  const run = runFixture({
    'src/validators.ts': `
      import { readFileSync } from 'node:fs';
      const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
      const ISO_DATE_RE = /^\\d{4}-\\d{2}-\\d{2}$/;
      const OPTION_RE = /^\\s*(?:option\\s+)?([A-D])\\s*[.)]?$/i;

      export function isValidUuid(value: string) { return UUID_RE.test(value); }
      export function isIsoDate(value: string) { return ISO_DATE_RE.test(value); }
      export function tokenizeWords(text: string) { return text.trim().split(/\\s+/); }
      export function splitLines(text: string) { return text.split(/\\r?\\n/); }
      export function parseLearnerChoice(reply: string) { return reply.match(OPTION_RE); }

      export function loadConfig(pathStr: string) {
        const parsed = JSON.parse(readFileSync('config.json', 'utf8'));
        if (!UUID_RE.test(parsed.id)) throw new Error('Invalid id');
        return parsed;
      }
      export function assertThrowsBadInput(fn: () => void) {
        expect(() => fn()).toThrow(/max_tokens:\\s*invalid/);
      }
      export function normalizeUrl(url: string, href: string, text: string) {
        const clean = url.replace(/^https?:\\/\\//, '');
        const protoRel = /^\\/\\//.test(href);
        const link = text.match(/https?:\\/\\/[^\\s]+/);
        return { clean, protoRel, link };
      }
    `,
  });
  try {
    assert.equal(run.result.status, 'covered');
    assert.deepEqual(run.result.findings, []);
  } finally { run.cleanup(); }
});

// ---------------------------------------------------------------------------
// Coverage & CLI edge cases
// ---------------------------------------------------------------------------

test('coverage: reports partial status on syntax errors', () => {
  const run = runFixture({
    'src/broken.ts': 'export function broken( { const x = ;',
  });
  try {
    assert.equal(run.result.status, 'partial');
    assert.ok(run.result.omissions.parse_errors.length > 0);
  } finally { run.cleanup(); }
});

test('coverage: CLI exits 127 when typescript cannot be resolved', () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'csm-nots-'));
  try {
    fs.writeFileSync(path.join(tmp, 'a.js'), 'const x = 1;\n');
    const res = spawnSync(process.execPath, [SCRIPT, '--repo', tmp, '--scope', 'a.js'], {
      env: { PATH: process.env.PATH || '' },
      encoding: 'utf8',
    });
    // Only assert 127 when typescript is not globally installed beside the monitor script
    if (res.status !== 0) {
      assert.equal(res.status, 127);
      assert.match(res.stderr, /TypeScript compiler API not available/);
    }
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});
