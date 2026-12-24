// Restricted installer downloads: encrypted parts from the download catalog, each checked with SHA-256, then the
// whole file checked before it is decrypted in the browser. Nothing is stored in plain text anywhere.
// 2026-12-22 (TD 0.5.7.6): a failed or stalled part is fetched again (up to 3 more times, after 1, 2 and 4 seconds)
// while the finished parts are kept; up to 5 parts at a time; speed and time left are reported; every download
// records its timing. The storage format, the encryption and the integrity checks are unchanged.

export const PART_RETRIES = 3;
export const PARALLEL_PARTS = 5;

export async function fetchRestrictedPart(url, target, onProgress, idleMs = 30000, signal) {
  const controller = new AbortController();
  const cancel = () => controller.abort();
  signal?.addEventListener('abort', cancel, {once: true});
  if (signal?.aborted) cancel();
  let timer;
  const resetTimer = () => {
    clearTimeout(timer);
    timer = setTimeout(() => controller.abort(), idleMs);
  };
  resetTimer();
  try {
    // The catalog address names a fixed commit, so a part never changes: the browser may reuse what it already has.
    const response = await fetch(url, {cache: 'default', signal: controller.signal});
    if (!response.ok) throw Error('Download storage not ready (HTTP ' + response.status + ')');
    const reader = response.body.getReader();
    let received = 0;
    try {
      for (;;) {
        const {done, value} = await reader.read();
        if (done) break;
        resetTimer();
        if (received + value.length > target.length) throw Error('Download integrity check failed');
        target.set(value, received);
        received += value.length;
        onProgress(received);
      }
    } finally {
      reader.releaseLock();
    }
    if (received !== target.length) throw Error('Download integrity check failed');
  } catch (error) {
    if (controller.signal.aborted && !signal?.aborted) throw Error('The connection stopped sending data. Try again.');
    throw error;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener('abort', cancel);
    controller.abort();
  }
}

/** Speed over the last few seconds and the time left, from (time, bytes) samples. */
export function rate(samples, received, total, now = Date.now()) {
  samples.push([now, received]);
  while (samples.length > 2 && now - samples[0][0] > 8000) samples.shift();
  const [t0, b0] = samples[0], seconds = (now - t0) / 1000;
  const bytesPerSecond = seconds >= 1 ? (received - b0) / seconds : 0;
  return {bytesPerSecond, secondsLeft: bytesPerSecond > 0 ? Math.max(0, (total - received) / bytesPerSecond) : null};
}

export async function fetchRestrictedFile(base, file, onProgress, checkAccess, concurrency = PARALLEL_PARTS, options = {}) {
  const retries = options.retries ?? PART_RETRIES, wait = options.wait ?? (attempt => 1000 * 2 ** (attempt - 1));
  const data = new Uint8Array(file.bytes + 412);
  const controller = new AbortController();
  let offset = 0;
  let received = 0;
  const parts = file.parts.map(part => {
    // TD 0.5.7.7: Linux package names carry a '+' (TD-Server_0.5.7+7_amd64.deb); the address encodes it.
    if (!/^[a-zA-Z0-9._+-]+$/.test(part.path)) throw Error('Invalid file path');
    if (!Number.isSafeInteger(part.bytes) || part.bytes <= 0 || offset + part.bytes > data.length)
      throw Error('Invalid part size');
    const target = data.subarray(offset, offset + part.bytes);
    offset += part.bytes;
    return {part, target};
  });
  if (offset !== data.length) throw Error('Download integrity check failed');

  const digest = async bytes => Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
    byte => byte.toString(16).padStart(2, '0')).join('');
  const timing = {name: file.name, bytes: data.length, parts: parts.length, parallel: Math.min(concurrency, parts.length), started: Date.now(), retries: 0, perPart: []};
  const samples = [];
  const report = () => onProgress(received, data.length, rate(samples, received, data.length));
  let next = 0;
  const worker = async () => {
    while (!controller.signal.aborted && next < parts.length) {
      const {part, target} = parts[next++];
      const begun = Date.now();
      for (let attempt = 0; ; attempt++) {
        checkAccess();
        let counted = 0;
        try {
          await fetchRestrictedPart(base + encodeURIComponent(part.path), target, count => {
            received += count - counted;
            counted = count;
            report();
          }, 30000, controller.signal);
          if (await digest(target) !== part.sha256) throw Error('Download integrity check failed');
          break;
        } catch (error) {
          // Only this part starts again; finished parts are kept.
          received -= counted;
          report();
          if (controller.signal.aborted || attempt >= retries || /Publish was locked|Unlock Publish/.test(error.message)) throw error;
          timing.retries++;
          options.onRetry?.(part.path, attempt + 1, error);
          await new Promise(resolve => setTimeout(resolve, wait(attempt + 1)));
        }
      }
      timing.perPart.push({path: part.path, bytes: part.bytes, ms: Date.now() - begun});
    }
  };
  const workers = Array.from({length: Math.min(concurrency, parts.length)}, worker);
  try {
    await Promise.all(workers);
  } catch (error) {
    controller.abort();
    await Promise.allSettled(workers);
    throw error;
  }
  if (await digest(data) !== file.encryptedSha256) throw Error('Download integrity check failed');
  timing.ms = Date.now() - timing.started;
  timing.megabytesPerSecond = Math.round(data.length / 1048576 / (timing.ms / 1000) * 100) / 100;
  // The timing of every download stays in the browser console (no telemetry is sent anywhere).
  try { console.info('[TD download timing]', JSON.stringify(timing)); } catch {}
  options.onTiming?.(timing);
  return data;
}
