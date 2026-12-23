// Restricted download (TD 0.5.7.6 download fixes): retry of a failed or stalled part keeping finished parts,
// parallel parts, speed/time-left reporting and integrity checks. Runs with Node (node tests/restricted-download.test.mjs).
import assert from 'node:assert/strict';
import {webcrypto, createHash, randomBytes} from 'node:crypto';
import {fetchRestrictedFile, rate} from '../assets/js/restricted-download.js';
if (!globalThis.crypto) globalThis.crypto = webcrypto;
const sha = b => createHash('sha256').update(b).digest('hex');
const total = randomBytes(5 * 1024 * 1024 + 412), size = 1024 * 1024;
const parts = []; for (let o = 0, i = 0; o < total.length; o += size, i++) parts.push({path: 'p' + i, bytes: Math.min(size, total.length - o), sha256: sha(total.subarray(o, o + size)), data: total.subarray(o, o + size)});
const file = {name: 'x.zip', bytes: total.length - 412, encryptedSha256: sha(total), parts: parts.map(({path, bytes, sha256}) => ({path, bytes, sha256}))};
function server(fail = {}) {
  const calls = {}; let active = 0, maxActive = 0;
  globalThis.fetch = async (url, opts) => {
    const path = url.split('/').pop(), n = calls[path] = (calls[path] || 0) + 1, part = parts.find(p => p.path === path);
    const mode = fail[path]?.[n - 1];
    if (mode === 404) return {ok: false, status: 404};
    active++; maxActive = Math.max(maxActive, active);
    const body = mode === 'corrupt' ? Buffer.from(part.data).fill(0, 0, 10) : part.data;
    let sent = 0;
    return {ok: true, status: 200, body: {getReader: () => ({
      async read() {
        if (opts.signal?.aborted) { active--; throw Error('aborted'); }
        if (mode === 'cut' && sent >= body.length / 2) { active--; throw Error('network reset'); }
        if (sent >= body.length) { active--; return {done: true}; }
        await new Promise(r => setTimeout(r, 2));
        const chunk = body.subarray(sent, sent + 65536); sent += chunk.length; return {done: false, value: chunk};
      }, releaseLock() {}})}};
  };
  return {calls, max: () => maxActive};
}
const quick = {wait: () => 10};
// 1. Clean download: 5 parts at a time, progress reaches the total, speed reported.
let s = server(), last, speeds = [];
let data = await fetchRestrictedFile('https://x/', file, (r, t, sp) => { last = [r, t]; speeds.push(sp); }, () => {}, 5, quick);
assert.deepEqual(Buffer.from(data), total); assert.deepEqual(last, [total.length, total.length]); assert.equal(s.max(), 5);
assert(speeds.some(sp => sp && sp.bytesPerSecond >= 0));
console.log('PASS clean download with 5 parts at a time, full progress, checked file');
// 2. A part cut in the middle, a missing part (HTTP 404) and a corrupted part are fetched again; finished parts are kept.
s = server({p1: ['cut'], p3: [404, 'cut'], p4: ['corrupt']});
const retries = [];
data = await fetchRestrictedFile('https://x/', file, (r, t) => { assert(r <= t && r >= 0); }, () => {}, 5, {...quick, onRetry: (p, a) => retries.push(p + ':' + a)});
assert.deepEqual(Buffer.from(data), total);
assert.equal(s.calls.p0, 1, 'a finished part is never fetched again'); assert.equal(s.calls.p1, 2); assert.equal(s.calls.p3, 3); assert.equal(s.calls.p4, 2);
assert.deepEqual(retries.sort(), ['p1:1', 'p3:1', 'p3:2', 'p4:1']);
console.log('PASS failed, missing and corrupted parts are fetched again (up to 3 more times); finished parts are kept');
// 3. After 3 failed retries the download stops with a plain message; nothing is returned.
s = server({p2: ['cut', 'cut', 'cut', 'cut']});
await assert.rejects(fetchRestrictedFile('https://x/', file, () => {}, () => {}, 5, quick), /network reset/);
assert.equal(s.calls.p2, 4);
console.log('PASS a part that keeps failing stops the download after 1 + 3 tries with a message');
// 4. Locking Publish during a download stops it at once (no retry).
s = server(); let n = 0;
await assert.rejects(fetchRestrictedFile('https://x/', file, () => {}, () => { if (++n > 2) throw Error('Publish was locked.'); }, 5, quick), /Publish was locked/);
console.log('PASS locking Publish stops the download without retrying');
// 5. Time left.
const samples = []; rate(samples, 0, 100, 0); const r = rate(samples, 50, 100, 2000);
assert.equal(r.bytesPerSecond, 25); assert.equal(r.secondsLeft, 2);
console.log('PASS speed and time left');
