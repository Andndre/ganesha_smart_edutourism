import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import test from 'node:test';

function fixture(t) {
  const root = mkdtempSync(join(tmpdir(), 'penglipuran-i18n-'));
  t.after(() => {
    assert.equal(dirname(root), resolve(tmpdir()));
    rmSync(root, { recursive: true, force: true });
  });
  for (const dir of ['scripts', 'lang', 'resources', 'app', 'routes']) {
    mkdirSync(join(root, dir));
  }
  const script = join(root, 'scripts', 'i18n-sync.mjs');
  copyFileSync(new URL('../../scripts/i18n-sync.mjs', import.meta.url), script);
  writeFileSync(join(root, 'resources', 'example.blade.php'), "{{ __('Kunci baru') }}");
  for (const locale of ['id', 'en']) {
    writeFileSync(join(root, 'lang', `${locale}.json`), '{}\n');
  }
  return {
    lang: locale => readFileSync(join(root, 'lang', `${locale}.json`), 'utf8'),
    run: (args, url) => new Promise(resolveResult => {
      execFile(process.execPath, [script, ...args], {
        env: { ...process.env, LIBRETRANSLATE_URL: url },
        timeout: 10000,
      }, (error, stdout, stderr) => resolveResult({ code: error?.code ?? 0, stdout, stderr }));
    }),
  };
}

async function service(t, handler) {
  const server = createServer(handler);
  await new Promise(resolveListening => server.listen(0, '127.0.0.1', resolveListening));
  t.after(() => new Promise(resolveClosed => {
    server.closeAllConnections();
    server.close(resolveClosed);
  }));
  return `http://127.0.0.1:${server.address().port}`;
}

test('dry-run reports missing keys without contacting LibreTranslate or changing files', async t => {
  const project = fixture(t);
  let requests = 0;
  const url = await service(t, (_request, response) => {
    requests++;
    response.writeHead(503).end();
  });
  const result = await project.run([], url);
  assert.equal(result.code, 0);
  assert.match(result.stdout, /Kunci baru/);
  assert.equal(requests, 0);
  assert.equal(project.lang('id'), '{}\n');
  assert.equal(project.lang('en'), '{}\n');
});

test('write fails with an actionable error and preserves files when LibreTranslate is unavailable', async t => {
  const project = fixture(t);
  const url = await service(t, (_request, response) => response.writeHead(503).end());
  const result = await project.run(['--write'], url);
  assert.equal(result.code, 1);
  assert.match(result.stderr, /LIBRETRANSLATE_URL/);
  assert.ok(result.stderr.includes(url));
  assert.equal(project.lang('id'), '{}\n');
  assert.equal(project.lang('en'), '{}\n');
});

test('write uses the configured translation service and keeps it available afterward', async t => {
  const project = fixture(t);
  const translations = [];
  const url = await service(t, (request, response) => {
    response.setHeader('Content-Type', 'application/json');
    if (request.method === 'GET' && request.url === '/languages') {
      response.end('[]');
      return;
    }
    if (request.method === 'POST' && request.url === '/translate') {
      let body = '';
      request.on('data', chunk => { body += chunk; });
      request.on('end', () => {
        translations.push(JSON.parse(body));
        response.end(JSON.stringify({ translatedText: 'New key' }));
      });
      return;
    }
    response.writeHead(404).end();
  });
  const result = await project.run(['--write'], url);
  assert.equal(result.code, 0, result.stderr);
  assert.deepEqual(JSON.parse(project.lang('id')), { 'Kunci baru': 'Kunci baru' });
  assert.deepEqual(JSON.parse(project.lang('en')), { 'Kunci baru': 'New key' });
  assert.deepEqual(translations, [{ q: 'Kunci baru', source: 'id', target: 'en', format: 'text' }]);
  assert.equal((await fetch(`${url}/languages`)).status, 200);
});
