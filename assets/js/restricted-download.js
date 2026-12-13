export async function fetchRestrictedPart(url, target, onProgress, idleMs = 30000) {
  const controller = new AbortController();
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
    if (controller.signal.aborted) throw Error('The connection stopped sending data. Try again.');
    throw error;
  } finally {
    clearTimeout(timer);
    controller.abort();
  }
}
