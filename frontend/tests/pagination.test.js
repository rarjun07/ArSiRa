import assert from "node:assert/strict";
import { test } from "node:test";

import { getContentPage } from "../src/api.js";
import { createLatestRequestTracker, createPendingOperationTracker, pageAfterRefresh, runAndRefresh, runPendingOperation } from "../src/pagination.js";

test("CMS page helper requests one authenticated backend page with the selected size", async () => {
  const previousFetch = globalThis.fetch;
  const requests = [];
  globalThis.fetch = async (url, options) => {
    requests.push({ url: new URL(url), options });
    return { ok: true, status: 200, json: async () => ({ items: [], page: 3, page_size: 50 }) };
  };
  try {
    const result = await getContentPage("/contact", "admin-token", { page: 3, pageSize: 50 });
    assert.equal(requests.length, 1);
    assert.equal(requests[0].url.pathname, "/api/v1/contact");
    assert.equal(requests[0].url.searchParams.get("page"), "3");
    assert.equal(requests[0].url.searchParams.get("page_size"), "50");
    assert.equal(requests[0].options.headers.Authorization, "Bearer admin-token");
    assert.equal(result.page, 3);
  } finally {
    globalThis.fetch = previousFetch;
  }
});

test("contact page helper sends debounced inbox filters with pagination", async () => {
  const previousFetch = globalThis.fetch;
  let requestedUrl;
  globalThis.fetch = async (url) => {
    requestedUrl = new URL(url);
    return { ok: true, status: 200, json: async () => ({ items: [], page: 1, page_size: 25 }) };
  };
  try {
    await getContentPage("/contact", "admin-token", {
      page: 1, pageSize: 25, params: { unread_only: true, q: "Ada" },
    });
    assert.equal(requestedUrl.searchParams.get("unread_only"), "true");
    assert.equal(requestedUrl.searchParams.get("q"), "Ada");
  } finally {
    globalThis.fetch = previousFetch;
  }
});

test("last-page deletion clamps to the previous valid page and empty results to page one", () => {
  assert.equal(pageAfterRefresh(4, 3), 3);
  assert.equal(pageAfterRefresh(1, 0), 1);
});

test("create and update mutations refresh the current page after the write succeeds", async () => {
  const events = [];
  for (const operation of ["create", "update"]) {
    await runAndRefresh(
      async () => { events.push(`${operation}:write`); },
      async () => { events.push(`${operation}:refresh-page-2-size-50`); },
    );
  }
  assert.deepEqual(events, [
    "create:write", "create:refresh-page-2-size-50",
    "update:write", "update:refresh-page-2-size-50",
  ]);
});

test("a failed save reports failure to the caller and does not refresh the list", async () => {
  let refreshCalls = 0;
  await assert.rejects(
    runAndRefresh(
      async () => { throw new Error("save failed"); },
      async () => { refreshCalls += 1; },
    ),
    /save failed/,
  );
  assert.equal(refreshCalls, 0);
});

test("a stale page response is rejected after a newer request starts", async () => {
  const tracker = createLatestRequestTracker();
  let resolveOld;
  let resolveNew;
  const oldResponse = new Promise((resolve) => { resolveOld = resolve; });
  const newResponse = new Promise((resolve) => { resolveNew = resolve; });
  const oldRequest = tracker.begin();
  const newRequest = tracker.begin();
  const applyIfCurrent = async (requestId, response) => {
    const value = await response;
    return tracker.isCurrent(requestId) ? value : null;
  };
  const oldResult = applyIfCurrent(oldRequest, oldResponse);
  const newResult = applyIfCurrent(newRequest, newResponse);

  resolveNew("page-two");
  assert.equal(await newResult, "page-two");
  resolveOld("page-one");
  assert.equal(await oldResult, null);
});

test("delete operations block duplicate requests and clear pending state after failure", async () => {
  const tracker = createPendingOperationTracker();
  const pendingSnapshots = [];
  let finishFirst;
  let deleteCalls = 0;
  const first = runPendingOperation(
    tracker,
    17,
    () => new Promise((resolve) => { deleteCalls += 1; finishFirst = resolve; }),
    (ids) => pendingSnapshots.push(ids),
  );
  const duplicate = await runPendingOperation(tracker, 17, async () => { deleteCalls += 1; });
  assert.equal(duplicate, false);
  assert.equal(deleteCalls, 1);
  assert.equal(tracker.snapshot().has(17), true);
  finishFirst();
  assert.equal(await first, true);
  assert.equal(tracker.snapshot().has(17), false);

  await assert.rejects(
    runPendingOperation(tracker, 17, async () => { throw new Error("delete failed"); }),
    /delete failed/,
  );
  assert.equal(tracker.snapshot().has(17), false);
  assert.deepEqual(pendingSnapshots.map((ids) => ids.has(17)), [true, false]);
});
