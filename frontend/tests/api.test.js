import assert from "node:assert/strict";
import { test } from "node:test";

import * as api from "../src/api.js";
import { getPortfolioContent } from "../../portfolio/src/api.js";

const TOKEN_KEY = "portfolio_cms_tokens";
const LOGOUT_INTENT_KEY = "portfolio_cms_logout_intent";

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

function response(status, payload = {}) {
  return {
    status,
    ok: status >= 200 && status < 300,
    json: async () => payload,
  };
}

function serialLocks() {
  let tail = Promise.resolve();
  return {
    async request(_name, _options, callback) {
      const previous = tail;
      let release;
      tail = new Promise((resolve) => {
        release = resolve;
      });
      await previous;
      try {
        return await callback();
      } finally {
        release();
      }
    },
  };
}

function setup(options = {}) {
  const locks = Object.hasOwn(options, "locks")
    ? options.locks
    : {
        request: async (_name, optionsOrCallback, callback) =>
          typeof optionsOrCallback === "function" ? optionsOrCallback() : callback(),
      };
  const previous = {
    fetch: globalThis.fetch,
    localStorage: Object.getOwnPropertyDescriptor(globalThis, "localStorage"),
    navigator: Object.getOwnPropertyDescriptor(globalThis, "navigator"),
    window: Object.getOwnPropertyDescriptor(globalThis, "window"),
    CustomEvent: Object.getOwnPropertyDescriptor(globalThis, "CustomEvent"),
  };
  const values = new Map();
  const events = [];
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true,
    value: {
      getItem: (key) => values.get(key) ?? null,
      setItem: (key, value) => values.set(key, String(value)),
      removeItem: (key) => values.delete(key),
    },
  });
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { locks } });
  Object.defineProperty(globalThis, "window", {
    configurable: true,
    value: { dispatchEvent: (event) => events.push(event) },
  });
  Object.defineProperty(globalThis, "CustomEvent", {
    configurable: true,
    value: class CustomEvent extends Event {
      constructor(name, options = {}) {
        super(name);
        this.detail = options.detail;
      }
    },
  });

  return {
    values,
    events,
    setTokens(tokens) {
      values.set(TOKEN_KEY, JSON.stringify(tokens));
    },
    restore() {
      globalThis.fetch = previous.fetch;
      for (const key of ["localStorage", "navigator", "window", "CustomEvent"]) {
        if (previous[key]) Object.defineProperty(globalThis, key, previous[key]);
        else delete globalThis[key];
      }
    },
  };
}

function tokens(access = "access-old", refresh = "refresh-old") {
  return { access_token: access, refresh_token: refresh, token_type: "bearer" };
}

test("simultaneous unauthorized requests share one refresh and retry with its access token", async () => {
  const state = setup();
  const started = deferred();
  const finishRefresh = deferred();
  state.setTokens(tokens());
  let refreshCount = 0;
  const retriedWith = [];
  globalThis.fetch = async (url, options = {}) => {
    if (url.endsWith("/auth/refresh")) {
      refreshCount += 1;
      started.resolve();
      return finishRefresh.promise;
    }
    const authorization = options.headers?.Authorization;
    if (authorization === "Bearer access-new") {
      retriedWith.push(authorization);
      return response(200, { path: url });
    }
    return response(401, { detail: "expired" });
  };

  try {
    const first = api.getContent("/first", "access-old");
    const second = api.getContent("/second", "access-old");
    await started.promise;
    assert.equal(refreshCount, 1);
    finishRefresh.resolve(response(200, tokens("access-new", "refresh-new")));
    const results = await Promise.all([first, second]);
    assert.equal(results.length, 2);
    assert.deepEqual(retriedWith, ["Bearer access-new", "Bearer access-new"]);
    assert.equal(refreshCount, 1);
  } finally {
    state.restore();
  }
});

test("CMS collection helper preserves the array shape while loading bounded pages", async () => {
  const state = setup();
  const requestedPages = [];
  globalThis.fetch = async (url) => {
    const parsed = new URL(url);
    requestedPages.push(parsed.searchParams.get("page"));
    return response(200, {
      items: [{ id: Number(parsed.searchParams.get("page")) }],
      page: Number(parsed.searchParams.get("page")),
      page_size: 100,
      total: 2,
      total_pages: 2,
      has_next: parsed.searchParams.get("page") === "1",
      has_previous: parsed.searchParams.get("page") === "2",
    });
  };
  try {
    assert.deepEqual(await api.getContent("/skills", "admin-access"), [{ id: 1 }, { id: 2 }]);
    assert.deepEqual(requestedPages, ["1", "2"]);
  } finally {
    state.restore();
  }
});

test("public portfolio client retains array values while loading each bounded page", async () => {
  const state = setup();
  const requestedPages = new Map();
  globalThis.fetch = async (url) => {
    const parsed = new URL(url);
    const path = parsed.pathname;
    const page = Number(parsed.searchParams.get("page"));
    if (path.endsWith("/about")) return response(200, { headline: "About" });
    if (path.endsWith("/resume/active")) return response(200, { configured: false, is_published: false, file_url: null });
    requestedPages.set(path, [...(requestedPages.get(path) || []), page]);
    return response(200, {
      items: [{ id: page }],
      page,
      page_size: 100,
      total: 2,
      total_pages: 2,
      has_next: page === 1,
      has_previous: page === 2,
    });
  };
  try {
    const { content, failedSections } = await getPortfolioContent();
    const { about, resume, skills, projects, blogs, testimonials, experience, education, certificates, services } = content;
    assert.deepEqual(failedSections, []);
    assert.equal(about.headline, "About");
    assert.equal(resume.configured, false);
    for (const collection of [skills, projects, blogs, testimonials, experience, education, certificates, services]) {
      assert.deepEqual(collection, [{ id: 1 }, { id: 2 }]);
    }
    assert.equal(requestedPages.size, 8);
    for (const pages of requestedPages.values()) assert.deepEqual(pages, [1, 2]);
  } finally {
    state.restore();
  }
});

test("media URL resolver accepts trimmed string URLs and safely rejects invalid values", () => {
  assert.equal(api.resolveMediaUrl(" /uploads/certificate.jpg "), "http://localhost:8000/uploads/certificate.jpg");
  assert.equal(api.resolveMediaUrl("https://cdn.example.test/image.jpg"), "https://cdn.example.test/image.jpg");
  for (const invalid of [null, undefined, 42, {}, [], { public_url: "/uploads/image.jpg" }, "", "   "]) {
    assert.equal(api.resolveMediaUrl(invalid), "");
  }
});

test("separate tab modules serialize refresh through Web Locks and read the latest stored pair", async () => {
  const state = setup({ locks: serialLocks() });
  const started = deferred();
  const finishRefresh = deferred();
  state.setTokens(tokens());
  const tabOne = await import("../src/api.js?tab=one");
  const tabTwo = await import("../src/api.js?tab=two");
  let refreshCount = 0;
  const retriedWith = [];
  globalThis.fetch = async (url, options = {}) => {
    if (url.endsWith("/auth/refresh")) {
      refreshCount += 1;
      started.resolve();
      return finishRefresh.promise;
    }
    const authorization = options.headers?.Authorization;
    if (authorization === "Bearer access-cross-tab") {
      retriedWith.push(authorization);
      return response(200, { ok: true });
    }
    return response(401, { detail: "expired" });
  };

  try {
    const first = tabOne.getCurrentUser("access-old");
    const second = tabTwo.getCurrentUser("access-old");
    await started.promise;
    assert.equal(refreshCount, 1);
    finishRefresh.resolve(response(200, tokens("access-cross-tab", "refresh-cross-tab")));
    await Promise.all([first, second]);
    assert.equal(refreshCount, 1);
    assert.deepEqual(retriedWith, ["Bearer access-cross-tab", "Bearer access-cross-tab"]);
  } finally {
    state.restore();
  }
});

test("a stale refresh response cannot overwrite credentials written while it is pending", async () => {
  const state = setup();
  const started = deferred();
  const finishRefresh = deferred();
  state.setTokens(tokens());
  let retriedWith;
  globalThis.fetch = async (url, options = {}) => {
    if (url.endsWith("/auth/refresh")) {
      started.resolve();
      return finishRefresh.promise;
    }
    retriedWith = options.headers?.Authorization;
    return retriedWith === "Bearer access-newer"
      ? response(200, { ok: true })
      : response(401, { detail: "expired" });
  };

  try {
    const pending = api.getCurrentUser("access-old");
    await started.promise;
    const newerTokens = tokens("access-newer", "refresh-newer");
    state.setTokens(newerTokens);
    finishRefresh.resolve(response(200, tokens("access-stale", "refresh-stale")));
    await pending;
    assert.equal(retriedWith, "Bearer access-newer");
    assert.deepEqual(JSON.parse(state.values.get(TOKEN_KEY)), newerTokens);
  } finally {
    state.restore();
  }
});

test("401, 503, and network refresh failures clear current auth without retrying the refresh token", async (context) => {
  for (const failure of ["401", "503", "network"]) {
    await context.test(failure, async () => {
      const state = setup();
      state.setTokens(tokens());
      let refreshCount = 0;
      globalThis.fetch = async (url) => {
        if (url.endsWith("/auth/refresh")) {
          refreshCount += 1;
          if (failure === "network") throw new TypeError("network unavailable");
          return response(Number(failure), { detail: "refresh failed" });
        }
        return response(401, { detail: "expired" });
      };
      try {
        await assert.rejects(api.getCurrentUser("access-old"));
        assert.equal(refreshCount, 1);
        assert.equal(state.values.has(TOKEN_KEY), false);
        assert.equal(state.events.filter((event) => event.type === "portfolio-cms-auth-expired").length, 1);
      } finally {
        state.restore();
      }
    });
  }
});

test("without Web Locks the client fails closed without sending a refresh request", async () => {
  const state = setup({ locks: undefined });
  state.setTokens(tokens());
  let refreshCount = 0;
  globalThis.fetch = async (url) => {
    if (url.endsWith("/auth/refresh")) refreshCount += 1;
    return response(401, { detail: "expired" });
  };
  try {
    await assert.rejects(api.getCurrentUser("access-old"));
    assert.equal(refreshCount, 0);
    assert.equal(state.values.has(TOKEN_KEY), false);
  } finally {
    state.restore();
  }
});

test("a Web Locks coordination error fails closed without an uncoordinated refresh", async () => {
  const state = setup({ locks: { request: async () => { throw new Error("lock unavailable"); } } });
  state.setTokens(tokens());
  let refreshCount = 0;
  globalThis.fetch = async (url) => {
    if (url.endsWith("/auth/refresh")) refreshCount += 1;
    return response(401, { detail: "expired" });
  };
  try {
    await assert.rejects(api.getCurrentUser("access-old"));
    assert.equal(refreshCount, 0);
    assert.equal(state.values.has(TOKEN_KEY), false);
  } finally {
    state.restore();
  }
});

test("same-tab logout waits for refresh and revokes with the rotated access token", async () => {
  const state = setup();
  const started = deferred();
  const finishRefresh = deferred();
  state.setTokens(tokens());
  const requests = [];
  globalThis.fetch = async (url, options = {}) => {
    requests.push({ url, options });
    if (url.endsWith("/auth/refresh")) {
      started.resolve();
      return finishRefresh.promise;
    }
    if (url.endsWith("/auth/logout")) return response(204);
    return response(401, { detail: "expired" });
  };

  try {
    const protectedRequest = api.getCurrentUser("access-old");
    await started.promise;
    const logoutRequest = api.logoutSession("access-old");
    assert.equal(state.values.has(TOKEN_KEY), true);
    finishRefresh.resolve(response(200, tokens("access-refreshed", "refresh-refreshed")));
    await assert.rejects(protectedRequest);
    assert.equal(await logoutRequest, true);
    assert.equal(state.values.has(TOKEN_KEY), false);
    const logoutCall = requests.find(({ url }) => url.endsWith("/auth/logout"));
    assert.equal(logoutCall.options.headers.Authorization, "Bearer access-refreshed");
    assert.equal(
      requests.filter(({ url, options }) => !url.endsWith("/auth/refresh") && options.headers?.Authorization === "Bearer access-refreshed").length,
      1,
    );
  } finally {
    state.restore();
  }
});

test("Tab B logout waits for Tab A refresh and uses its rotated access token under the lock", async () => {
  const state = setup({ locks: serialLocks() });
  const started = deferred();
  const finishRefresh = deferred();
  state.setTokens(tokens());
  const tabA = await import("../src/api.js?logout-refresh-tab-a");
  const tabB = await import("../src/api.js?logout-refresh-tab-b");
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url, options });
    if (url.endsWith("/auth/refresh")) {
      started.resolve();
      return finishRefresh.promise;
    }
    if (url.endsWith("/auth/logout")) return response(204);
    return response(401, { detail: "expired" });
  };

  try {
    const protectedRequest = tabA.getCurrentUser("access-old");
    await started.promise;
    const logout = tabB.logoutSession("access-old");
    assert.ok(state.values.has(LOGOUT_INTENT_KEY));
    finishRefresh.resolve(response(200, tokens("access-rotated", "refresh-rotated")));
    await assert.rejects(protectedRequest);
    assert.equal(await logout, true);
    const logoutCalls = calls.filter(({ url }) => url.endsWith("/auth/logout"));
    assert.equal(logoutCalls.length, 1);
    assert.equal(logoutCalls[0].options.headers.Authorization, "Bearer access-rotated");
    assert.equal(state.values.has(TOKEN_KEY), false);
    assert.equal(state.values.has(LOGOUT_INTENT_KEY), false);
  } finally {
    state.restore();
  }
});

test("logout after refresh completion reads the newest stored access token", async () => {
  const state = setup({ locks: serialLocks() });
  state.setTokens(tokens());
  const tabA = await import("../src/api.js?refresh-before-logout-tab-a");
  const tabB = await import("../src/api.js?refresh-before-logout-tab-b");
  let logoutAuthorization;
  globalThis.fetch = async (url, options = {}) => {
    if (url.endsWith("/auth/refresh")) return response(200, tokens("access-latest", "refresh-latest"));
    if (url.endsWith("/auth/logout")) {
      logoutAuthorization = options.headers.Authorization;
      return response(204);
    }
    if (options.headers?.Authorization === "Bearer access-latest") return response(200, { ok: true });
    return response(401, { detail: "expired" });
  };

  try {
    await tabA.getCurrentUser("access-old");
    assert.deepEqual(JSON.parse(state.values.get(TOKEN_KEY)), tokens("access-latest", "refresh-latest"));
    assert.equal(await tabB.logoutSession("access-old"), true);
    assert.equal(logoutAuthorization, "Bearer access-latest");
  } finally {
    state.restore();
  }
});

test("logout that acquires the lock first prevents a later refresh", async () => {
  const state = setup({ locks: serialLocks() });
  state.setTokens(tokens());
  const tabA = await import("../src/api.js?logout-first-tab-a");
  const tabB = await import("../src/api.js?logout-first-tab-b");
  const logoutStarted = deferred();
  let refreshCount = 0;
  globalThis.fetch = async (url) => {
    if (url.endsWith("/auth/logout")) {
      logoutStarted.resolve();
      return response(204);
    }
    if (url.endsWith("/auth/refresh")) refreshCount += 1;
    return response(401, { detail: "expired" });
  };

  try {
    const logout = tabB.logoutSession("access-old");
    await logoutStarted.promise;
    await assert.rejects(tabA.getCurrentUser("access-old"));
    assert.equal(await logout, true);
    assert.equal(refreshCount, 0);
    assert.equal(state.values.has(TOKEN_KEY), false);
  } finally {
    state.restore();
  }
});

test("failed server logout leaves credentials cleared and reports unconfirmed revocation", async () => {
  const state = setup({ locks: serialLocks() });
  state.setTokens(tokens());
  let logoutCount = 0;
  globalThis.fetch = async (url) => {
    if (url.endsWith("/auth/logout")) {
      logoutCount += 1;
      return response(503, { detail: "unavailable" });
    }
    if (url.endsWith("/auth/refresh")) return response(503, { detail: "unavailable" });
    return response(401, { detail: "expired" });
  };
  try {
    assert.equal(await api.logoutSession("access-old"), false);
    assert.equal(logoutCount, 1);
    assert.equal(state.values.has(TOKEN_KEY), false);
  } finally {
    state.restore();
  }
});

test("delayed current-user success after logout cannot produce a user result", async () => {
  const state = setup();
  const started = deferred();
  const finishLookup = deferred();
  const pair = tokens();
  state.setTokens(pair);
  globalThis.fetch = async () => {
    started.resolve();
    return finishLookup.promise;
  };
  let active = true;
  try {
    const lookup = api.getCurrentUserIfCurrent(pair, () => active);
    await started.promise;
    active = false;
    state.values.set(LOGOUT_INTENT_KEY, "logout-requested");
    finishLookup.resolve(response(200, { username: "old-admin" }));
    assert.equal(await lookup, null);
    assert.deepEqual(JSON.parse(state.values.get(TOKEN_KEY)), pair);
  } finally {
    state.restore();
  }
});

test("delayed login cannot replace a newer token pair or clear it after a stale failure", async () => {
  const state = setup();
  const newer = tokens("access-newer", "refresh-newer");
  globalThis.fetch = async () => response(401, { detail: "expired" });
  try {
    const initialAttempt = api.beginLoginAttempt();
    assert.equal(api.storeLoginTokensIfCurrent(null, tokens("access-delayed", "refresh-delayed"), initialAttempt), true);
    const delayedPair = tokens("access-delayed", "refresh-delayed");
    state.setTokens(newer);
    assert.equal(api.storeLoginTokensIfCurrent(delayedPair, tokens("access-stale", "refresh-stale"), initialAttempt), false);
    assert.deepEqual(JSON.parse(state.values.get(TOKEN_KEY)), newer);

    await assert.rejects(api.getCurrentUserIfCurrent(delayedPair, () => true));
    assert.deepEqual(JSON.parse(state.values.get(TOKEN_KEY)), newer);
  } finally {
    state.restore();
  }
});

test("login response after logout completed remains invalidated", async () => {
  const state = setup();
  globalThis.fetch = async () => response(204);
  try {
    const oldAttempt = api.beginLoginAttempt();
    assert.notEqual(oldAttempt, null);
    await api.logoutSession(null);
    assert.equal(api.storeLoginTokensIfCurrent(null, tokens("access-old-login", "refresh-old-login"), oldAttempt), false);
    assert.equal(state.values.has(TOKEN_KEY), false);
  } finally {
    state.restore();
  }
});

test("a login attempt in another tab is invalidated after logout clears its intent marker", async () => {
  const state = setup({ locks: serialLocks() });
  globalThis.fetch = async () => response(204);
  const tabA = await import("../src/api.js?generation-logout-tab-a");
  const tabB = await import("../src/api.js?generation-login-tab-b");
  try {
    const tabBAttempt = tabB.beginLoginAttempt();
    assert.notEqual(tabBAttempt, null);

    await tabA.logoutSession(null);
    assert.equal(state.values.has(LOGOUT_INTENT_KEY), false);
    assert.notEqual(tabB.isLoginAttemptCurrent(tabBAttempt), true);
    assert.equal(
      tabB.storeLoginTokensIfCurrent(null, tokens("access-late-login", "refresh-late-login"), tabBAttempt),
      false,
    );
    assert.equal(state.values.has(TOKEN_KEY), false);
  } finally {
    state.restore();
  }
});

test("login response arriving while logout is pending is rejected", async () => {
  const state = setup();
  const finishLogout = deferred();
  const locks = {
    request: async (_name, _options, callback) => {
      await finishLogout.promise;
      return callback();
    },
  };
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { locks } });
  globalThis.fetch = async () => response(204);
  try {
    const oldAttempt = api.beginLoginAttempt();
    const logout = api.logoutSession(null);
    assert.equal(api.beginLoginAttempt(), null);
    assert.equal(api.storeLoginTokensIfCurrent(null, tokens("access-old-login", "refresh-old-login"), oldAttempt), false);
    finishLogout.resolve();
    await logout;
    assert.equal(state.values.has(TOKEN_KEY), false);
  } finally {
    state.restore();
  }
});

test("a new login after logout completion uses the new generation", async () => {
  const state = setup();
  globalThis.fetch = async () => response(204);
  try {
    await api.logoutSession(null);
    const newAttempt = api.beginLoginAttempt();
    assert.notEqual(newAttempt, null);
    const nextPair = tokens("access-new-login", "refresh-new-login");
    assert.equal(api.storeLoginTokensIfCurrent(null, nextPair, newAttempt), true);
    assert.deepEqual(JSON.parse(state.values.get(TOKEN_KEY)), nextPair);
  } finally {
    state.restore();
  }
});

test("stale login failure cannot clear credentials from a newer login", async () => {
  const state = setup();
  globalThis.fetch = async () => response(204);
  try {
    const staleAttempt = api.beginLoginAttempt();
    await api.logoutSession(null);
    const currentAttempt = api.beginLoginAttempt();
    const currentPair = tokens("access-current-login", "refresh-current-login");
    assert.equal(api.storeLoginTokensIfCurrent(null, currentPair, currentAttempt), true);

    // LoginScreen only applies an error while this captured attempt is current.
    assert.equal(api.isLoginAttemptCurrent(staleAttempt), false);
    assert.deepEqual(JSON.parse(state.values.get(TOKEN_KEY)), currentPair);
  } finally {
    state.restore();
  }
});

test("API methods preserve HTTP methods, JSON bodies, authorization, and FormData uploads", async () => {
  const state = setup();
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url, options });
    return response(200, { ok: true });
  };
  try {
    await api.login("admin", "secret");
    await api.getContent("/content", "access");
    await api.saveContent("/content", "POST", { value: 1 }, "access");
    await api.saveContent("/content/1", "PUT", { value: 2 }, "access");
    await api.saveContent("/content/1", "PATCH", { value: 3 }, "access");
    await api.deleteContent("/content/1", "access");
    await api.uploadImage(new Blob(["image-data"], { type: "image/png" }), "access");
    await api.uploadPdf(new Blob(["pdf-data"], { type: "application/pdf" }), "access");
    await api.getAdminResume("access");
    await api.saveAdminResume({ media_id: 7, is_published: true }, "access");
    await api.removeAdminResume("access");

    assert.deepEqual(calls.map(({ options }) => options.method || "GET"), [
      "POST", "GET", "POST", "PUT", "PATCH", "DELETE", "POST", "POST", "GET", "PUT", "DELETE",
    ]);
    assert.deepEqual(JSON.parse(calls[0].options.body), { username: "admin", password: "secret" });
    assert.deepEqual(JSON.parse(calls[2].options.body), { value: 1 });
    assert.equal(calls[1].options.headers.Authorization, "Bearer access");
    assert.equal(calls[6].options.headers.Authorization, "Bearer access");
    assert.equal(calls[6].options.headers["Content-Type"], undefined);
    assert.ok(calls[6].options.body instanceof FormData);
    assert.equal(calls[6].options.body.get("file").type, "image/png");
    assert.equal(calls[7].url.endsWith("/upload/pdf"), true);
    assert.equal(calls[7].options.headers.Authorization, "Bearer access");
    assert.equal(calls[7].options.headers["Content-Type"], undefined);
    assert.ok(calls[7].options.body instanceof FormData);
    assert.equal(calls[7].options.body.get("file").type, "application/pdf");
    assert.equal(calls[8].url.endsWith("/resume/admin"), true);
    assert.equal(calls[8].options.headers.Authorization, "Bearer access");
    assert.deepEqual(JSON.parse(calls[9].options.body), { media_id: 7, is_published: true });
    assert.equal(calls[10].options.method, "DELETE");
  } finally {
    state.restore();
  }
});
