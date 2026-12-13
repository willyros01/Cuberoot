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
    const response = await fetch(url, {cache: 'no-store', signal: controller.signal});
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

export async function fetchRestrictedFile(base, file, onProgress, checkAccess, concurrency = 3) {
  const data = new Uint8Array(file.bytes + 412);
  const controller = new AbortController();
  let offset = 0;
  let received = 0;
  const parts = file.parts.map(part => {
    if (!/^[a-zA-Z0-9._-]+$/.test(part.path)) throw Error('Invalid file path');
    if (!Number.isSafeInteger(part.bytes) || part.bytes <= 0 || offset + part.bytes > data.length)
      throw Error('Invalid part size');
    const target = data.subarray(offset, offset + part.bytes);
    offset += part.bytes;
    return {part, target};
  });
  if (offset !== data.length) throw Error('Download integrity check failed');

  const digest = async bytes => Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
    byte => byte.toString(16).padStart(2, '0')).join('');
  let next = 0;
  const worker = async () => {
    while (!controller.signal.aborted && next < parts.length) {
      const {part, target} = parts[next++];
      checkAccess();
      let previous = 0;
      await fetchRestrictedPart(base + part.path, target, count => {
        received += count - previous;
        previous = count;
        onProgress(received, data.length);
      }, 30000, controller.signal);
      if (await digest(target) !== part.sha256) throw Error('Download integrity check failed');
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
  return data;
}
