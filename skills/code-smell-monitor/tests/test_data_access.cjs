#!/usr/bin/env node
// Tests data_access.cjs against committed positive/negative fixtures, descriptor validation and the CLI contract.
'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const ts = require('typescript');
const { analyze, loadDescriptors } = require('../scripts/data_access.cjs');

const FIXTURES = path.join(__dirname, 'fixtures', 'data_access');
const SCRIPT = path.join(__dirname, '..', 'scripts', 'data_access.cjs');

function sources(repo) {
  return fs.readdirSync(path.join(repo, 'src'), { recursive: true }).map(name => path.join(repo, 'src', name))
    .filter(file => fs.statSync(file).isFile());
}

function run(kind, extra = {}) {
  const repo = path.join(FIXTURES, kind);
  const { apis, observations } = loadDescriptors(path.join(repo, 'query-apis.json'));
  return analyze(ts, repo, sources(repo), { apis, observations, scope: ['src'], ...extra });
}

function expected(kind) {
  return sources(path.join(FIXTURES, kind)).flatMap(file => {
    const header = fs.readFileSync(file, 'utf8').split('\n')[0];
    if (!header.startsWith('// expect:')) return [];
    const list = header.replace('// expect:', '').trim();
    return list === '(none)' ? [] : list.split(',').map(item => item.trim());
  }).sort();
}

test('positive fixtures yield every expected candidate type', () => {
  const result = run('positive');
  assert.equal(result.status, 'covered');
  assert.deepEqual(result.findings.map(f => f.type).sort(), expected('positive'));
  const parallel = result.findings.find(f => f.type === 'n_plus_one' && f.loop.parallel);
  assert.ok(parallel && parallel.via.startsWith('getUser'), 'cross-file N+1 through a resolved call');
  assert.ok(result.findings.some(f => f.resource === 'rest:/assessments'), 'custom function descriptor');
  const gateway = result.findings.find(f => f.resource === 'gateway:process_message');
  assert.equal(gateway.type, 'n_plus_one');
  assert.equal(gateway.operation, 'write', 'write_resources classify gateway operations');
});

test('negative fixtures yield no candidates', () => {
  const result = run('negative');
  assert.equal(result.status, 'covered');
  assert.deepEqual(result.findings, []);
});

test('loop kinds: collection loops are N+1, counter loops page, retries are ignored', () => {
  const paged = run('positive').findings.find(f => f.type === 'loop_read');
  assert.equal(paged.resource, 'supabase:events');
  assert.equal(paged.paged, true);
  assert.ok(run('positive').findings.filter(f => f.type === 'n_plus_one').every(f => f.loop.collection));
});

test('test files are skipped unless requested', () => {
  const included = run('negative', { includeTests: true }).findings;
  assert.deepEqual(included.map(f => [f.type, f.file]), [['unbounded_read', 'src/__tests__/pages.test.ts']]);
});

test('static_risk by default; only a cited observation marks observed', () => {
  const findings = run('positive').findings;
  const observed = findings.filter(f => f.evidence_label === 'observed');
  assert.equal(observed.length, 1);
  assert.equal(observed[0].type, 'unbounded_read');
  assert.equal(observed[0].observations[0].source, 'traces/audit-log.json');
  assert.ok(findings.filter(f => f !== observed[0]).every(f => f.evidence_label === 'static_risk'));
});

test('scope limits reported findings, not call resolution', () => {
  const repo = path.join(FIXTURES, 'positive');
  const { apis } = loadDescriptors(path.join(repo, 'query-apis.json'));
  assert.deepEqual(analyze(ts, repo, sources(repo), { apis, scope: ['src/db.ts'] }).findings, []);
});

test('a descriptor that matches no call is partial coverage, not clean', () => {
  const repo = path.join(FIXTURES, 'negative');
  const { apis } = loadDescriptors(path.join(repo, 'query-apis.json'));
  const result = analyze(ts, repo, sources(repo), { apis: [...apis, { name: 'ghost', entry: { methods: ['neverCalled'] } }], scope: ['src'] });
  assert.equal(result.status, 'partial');
  assert.deepEqual(result.omissions.unmatched_apis, ['ghost']);
  assert.deepEqual(result.findings, []);
});

test('non-JS/TS source in scope is reported as unanalyzed, while stubs, shell helpers and tests stay covered', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'data-access-mixed-'));
  try {
    fs.mkdirSync(path.join(dir, 'src'));
    fs.writeFileSync(path.join(dir, 'src', 'page.ts'), "declare const supabase: any;\nexport const one = () => supabase.from('t').select('*').limit(1);\n");
    fs.writeFileSync(path.join(dir, 'src', 'types.pyi'), "def f() -> int: ...\n");
    fs.writeFileSync(path.join(dir, 'src', 'deploy.sh'), "#!/bin/sh\necho ok\n");
    fs.writeFileSync(path.join(dir, 'src', 'test_aiService.py'), "pass\n");
    // Only JS/TS + .pyi stub + .sh helper + Python test file -> still covered with empty unanalyzed_languages
    const cleanScope = analyze(ts, dir, [path.join(dir, 'src', 'page.ts')], { scope: ['src'] });
    assert.equal(cleanScope.status, 'covered');
    assert.deepEqual(cleanScope.omissions.unanalyzed_languages, {});

    // Add non-test non-JS/TS and component files (.py, .dart, .vue, .svelte, .astro) -> partial
    fs.writeFileSync(path.join(dir, 'src', 'job.py'), "db.table('t').select('*')\n");
    fs.writeFileSync(path.join(dir, 'src', 'repo.dart'), "void main() {}\n");
    fs.writeFileSync(path.join(dir, 'src', 'Rooms.vue'), "<script>supabase.from('rooms').select('*')</script>\n");
    fs.writeFileSync(path.join(dir, 'src', 'Card.svelte'), "<script>supabase.from('cards').select('*')</script>\n");
    fs.writeFileSync(path.join(dir, 'src', 'Layout.astro'), "---\nsupabase.from('nav').select('*')\n---\n");
    fs.mkdirSync(path.join(dir, 'src', 'skills', 'x', 'scripts'), { recursive: true });
    fs.writeFileSync(path.join(dir, 'src', 'skills', 'x', 'SKILL.md'), "---\nname: x\n---\n");
    fs.writeFileSync(path.join(dir, 'src', 'skills', 'x', 'scripts', 'tool.py'), "pass\n");
    const result = analyze(ts, dir, [path.join(dir, 'src', 'page.ts')], { scope: ['src'] });
    assert.equal(result.status, 'partial');
    assert.deepEqual(result.omissions.unanalyzed_languages, { astro: 1, dart: 1, python: 1, svelte: 1, vue: 1 });
    assert.equal(analyze(ts, dir, [path.join(dir, 'src', 'page.ts')], { scope: ['src/page.ts'] }).status, 'covered');
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('descriptor validation and CLI exit codes', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'data-access-'));
  try {
    const bad = path.join(dir, 'bad.json');
    fs.writeFileSync(bad, JSON.stringify({ schema: 'csm-query-apis/1', apis: [{ name: 'x', entry: {} }] }));
    assert.throws(() => loadDescriptors(bad), /entry.methods or entry.functions/);
    const scope = path.join(dir, 'scope.txt');
    fs.writeFileSync(scope, 'src\n');
    const env = { ...process.env };
    const cli = (kind, apis) => spawnSync(process.execPath, [SCRIPT, '--repo', path.join(FIXTURES, kind), '--scope-file', scope,
      '--query-apis', apis || path.join(FIXTURES, kind, 'query-apis.json'), '--out', path.join(dir, `${kind}.json`)], { env });
    assert.equal(cli('positive').status, 1);
    assert.equal(cli('negative').status, 0);
    assert.equal(cli('negative', bad).status, 2);
    assert.equal(JSON.parse(fs.readFileSync(path.join(dir, 'negative.json'), 'utf8')).status, 'failed');
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
