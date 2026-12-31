export function pageAfterRefresh(requestedPage, totalPages) {
  if (totalPages <= 0) return 1;
  return Math.min(requestedPage, totalPages);
}

export async function runAndRefresh(operation, refresh) {
  const result = await operation();
  await refresh();
  return result;
}

export function createLatestRequestTracker() {
  let latestRequest = 0;
  return {
    begin() {
      latestRequest += 1;
      return latestRequest;
    },
    isCurrent(requestId) {
      return requestId === latestRequest;
    },
    invalidate() {
      latestRequest += 1;
    },
  };
}

export function createPendingOperationTracker() {
  const pending = new Set();
  return {
    begin(key) {
      if (pending.has(key)) return false;
      pending.add(key);
      return true;
    },
    finish(key) {
      pending.delete(key);
    },
    snapshot() {
      return new Set(pending);
    },
  };
}

export async function runPendingOperation(tracker, key, operation, onChange = () => {}) {
  if (!tracker.begin(key)) return false;
  onChange(tracker.snapshot());
  try {
    await operation();
    return true;
  } finally {
    tracker.finish(key);
    onChange(tracker.snapshot());
  }
}
