// Timing of the real restricted download path against the published catalog (encrypted parts only; nothing is
// decrypted). Usage: node tests/restricted-download-timing.mjs <commit> <file-name> <parallel parts>
import {webcrypto} from 'node:crypto';
import {fetchRestrictedFile} from '../assets/js/restricted-download.js';
if (!globalThis.crypto) globalThis.crypto = webcrypto;
const [commit, name, parallel] = process.argv.slice(2);
const base = `https://raw.githubusercontent.com/willyros01/cuberoot/${commit}/`;
const manifest = await (await fetch(base + 'manifest.json')).json();
const file = manifest.files.find(f => f.name === name);
let timing;
await fetchRestrictedFile(base, file, () => {}, () => {}, Number(parallel), {onTiming: t => { timing = t; }});
console.log(JSON.stringify({file: name, megabytes: Math.round(timing.bytes / 1048576), parts: timing.parts, parallel: timing.parallel, seconds: Math.round(timing.ms / 100) / 10, megabytesPerSecond: timing.megabytesPerSecond, retries: timing.retries}));
