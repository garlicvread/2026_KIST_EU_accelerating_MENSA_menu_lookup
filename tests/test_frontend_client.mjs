import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { createDataClient } from '../dist/frontend/data_client.js';
import { createMenuController } from '../dist/frontend/controller.js';

const A = 'a'.repeat(64), B = 'b'.repeat(64);
const fixture = name => JSON.parse(readFileSync(new URL(`./fixtures/menu-data/${name}.json`, import.meta.url), 'utf8'));
const response = value => ({ ok: true, json: async () => value });
function menu(id = A) { const value = fixture('menu'); value.source.sha256 = id; return value; }
function cache(name = 'Translated A') {
  const value = fixture('translations'); const key = Object.keys(value.entries)[0];
  value.entries[key].en.name = name; return value;
}
function publication(id = A) { return { schema_version: 1, release_id: id, menu: menu(id),
  translations: cache(id === A ? 'Translated A' : 'Translated B') }; }
function translatedName(state) { const entries = state.translations.value.entries; return entries[Object.keys(entries)[0]].en.name; }
function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}
const clock = () => new Date('2026-09-28T12:00:00Z');

test('a cached publication stays usable after its separate release files disappear', async () => {
  let published = A;
  const paths = [], states = [];
  const client = createDataClient(async path => {
    paths.push(path);
    if (path === 'data/current.json') return response({ schema_version: 1, release_id: A });
    if (path === 'data/publication.json') return response(publication(published));
    return { ok: false, status: 404 };
  });
  const controller = createMenuController({ client, clock, onChange: state => states.push(state) });
  await controller.load();
  assert.equal(controller.getState().menu.status, 'ready');
  assert.equal(controller.getState().menu.value.source.sha256, A);
  assert.equal(translatedName(controller.getState()), 'Translated A');
  published = B;
  await controller.load();
  assert.equal(controller.getState().menu.value.source.sha256, B);
  assert.equal(translatedName(controller.getState()), 'Translated B');
  assert.deepEqual(paths, ['data/publication.json', 'data/publication.json']);
  for (const state of states.filter(state => state.menu.status === 'ready' && state.translations.status === 'ready')) {
    assert.equal(translatedName(state), state.menu.value.source.sha256 === A ? 'Translated A' : 'Translated B');
  }
});

test('a load waits for one complete response before displaying its menu and translations', async () => {
  const body = deferred(), started = deferred(); const paths = [];
  const controller = createMenuController({ clock, onChange: () => {}, client: createDataClient(async path => {
    paths.push(path); started.resolve(); return { ok: true, json: () => body.promise };
  }) });
  assert.deepEqual(paths, []);
  const loading = controller.load(); await started.promise;
  assert.equal(controller.getState().menu.status, 'loading');
  assert.equal(controller.getState().translations.status, 'loading');
  body.resolve(publication()); await loading;
  assert.equal(controller.getState().menu.value.source.sha256, A);
  assert.equal(translatedName(controller.getState()), 'Translated A');
  assert.deepEqual(paths, ['data/publication.json']);
});

test('invalid envelopes and transport failures fail the load without following release paths', async () => {
  const valid = publication();
  const invalid = [null, [], {}, { ...valid, schema_version: 2 }, { ...valid, release_id: '../bad' },
    { ...valid, unexpected: true }, { schema_version: 1, release_id: A, menu: valid.menu }];
  const responses = invalid.map(value => async () => response(value));
  responses.push(async () => ({ ok: false, status: 404, json: async () => { assert.fail('Failed HTTP must not be parsed'); } }),
    async () => ({ ok: true, json: async () => { throw new Error('invalid JSON'); } }),
    async () => { throw new Error('network failure'); });
  for (const fetchResponse of responses) {
    const paths = [];
    const controller = createMenuController({ clock, onChange: () => {}, client: createDataClient(async path => {
      paths.push(path); return fetchResponse();
    }) });
    await controller.load();
    assert.equal(controller.getState().menu.status, 'failed');
    assert.equal(controller.getState().translations.status, 'failed');
    assert.deepEqual(paths, ['data/publication.json']);
  }
});

test('malformed menu and translation branches are validated independently', async () => {
  for (const branch of ['menu', 'translations']) {
    const value = { ...publication(), [branch]: null };
    const controller = createMenuController({ clock, onChange: () => {}, client: createDataClient(async () => response(value)) });
    await controller.load(); const state = controller.getState();
    assert.equal(state[branch].status, 'failed');
    assert.equal(state[branch === 'menu' ? 'translations' : 'menu'].status, 'ready');
    if (branch === 'translations') assert.equal(state.menu.value.days[0].meals[0].name_de, menu().days[0].meals[0].name_de);
  }
});

test('older responses finishing last cannot replace current data or report obsolete failures', async () => {
  for (const oldFails of [false, true]) {
    const oldBody = deferred(), oldStarted = deferred(); let count = 0;
    const controller = createMenuController({ clock, onChange: () => {}, client: createDataClient(async () => {
      if (++count === 1) { oldStarted.resolve(); return { ok: true, json: () => oldBody.promise }; }
      return response(publication(B));
    }) });
    const first = controller.load(); await oldStarted.promise;
    await controller.load(); const current = controller.getState();
    assert.equal(current.menu.value.source.sha256, B); assert.equal(translatedName(current), 'Translated B');
    if (oldFails) oldBody.reject(new Error('obsolete failure')); else oldBody.resolve(publication(A));
    await first; assert.equal(controller.getState(), current);
  }
});

test('a load started during a state callback suppresses remaining work from the previous load', async () => {
  for (const phase of ['load-start', 'menu-ready']) {
    const nextBody = deferred(), nextStarted = deferred(); let requested = 0, nested;
    let controller;
    controller = createMenuController({ clock, client: createDataClient(async () => {
      requested++;
      if (phase === 'menu-ready' && requested === 1) return response(publication(A));
      nextStarted.resolve(); return { ok: true, json: () => nextBody.promise };
    }), onChange: state => {
      if (!nested && (phase === 'load-start' ? state.menu.status === 'loading' : state.menu.status === 'ready')) {
        // Set a sentinel before re-entering load so the new loading callback cannot recurse.
        nested = true; nested = controller.load();
      }
    } });
    const first = controller.load(); await nextStarted.promise;
    assert.equal(controller.getState().menu.status, 'loading');
    assert.equal(controller.getState().translations.status, 'loading');
    nextBody.resolve(publication(B)); await Promise.all([first, nested]);
    assert.equal(controller.getState().menu.value.source.sha256, B);
    assert.equal(translatedName(controller.getState()), 'Translated B');
    assert.equal(requested, phase === 'load-start' ? 1 : 2);
  }
});
