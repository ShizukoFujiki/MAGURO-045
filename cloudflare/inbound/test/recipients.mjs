import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import ts from 'typescript';

const source = await readFile(new URL('../src/index.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, {
  compilerOptions: {module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022},
}).outputText;
const {default: handler} = await import('data:text/javascript;base64,' + Buffer.from(compiled).toString('base64'));

for (const user of ['mediaspacedev', 'devops', 'seodev', 'winscpuser', 'robinhood']) {
  const address = `${user}@hymecymeyseh.fun`;
  const raw = new TextEncoder().encode(`From: sender@example.test\r\nTo: ${address}\r\n\r\nTest\r\n`);
  const saved = [];
  await handler.email({
    to: address, from: 'sender@example.test', rawSize: raw.length,
    raw: new Blob([raw]).stream(),
    setReject(reason) { assert.fail(reason); },
  }, {INBOUND_RAW: {async put(key, body, options) { saved.push({key, body, options}); }}});
  assert.equal(saved.length, 1);
  assert.match(saved[0].key, /^pending\/[0-9a-f-]+\.eml$/);
  assert.deepEqual(new Uint8Array(saved[0].body), raw);
  assert.equal(saved[0].options.metadata.envelopeTo, address);
}
for (const address of ['codex@hymecymeyseh.fun', 'unknown@hymecymeyseh.fun']) {
  let rejected = false;
  await handler.email({to: address, setReject() { rejected = true; }}, {
    INBOUND_RAW: {async put() { assert.fail('Inactive recipient was archived'); }},
  });
  assert.equal(rejected, true);
}
console.log('PASS: Four existing Internet recipients and the Robinhood alias archive raw MIME/envelopes; codex and unknown remain inactive.');
