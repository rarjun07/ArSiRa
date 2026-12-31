const API_BASE_URL = import.meta.env?.VITE_API_BASE_URL || "http://localhost:8000/api/v1";
const TOKEN_KEY = "portfolio_cms_tokens";
const REFRESH_LOCK_NAME = "portfolio-cms-auth-refresh";
const REFRESH_COORDINATION_TIMEOUT_MS = 15_000;
export const LOGOUT_INTENT_KEY = "portfolio_cms_logout_intent";
const LOGOUT_RESULT_KEY = "portfolio_cms_logout_result";
const LOGIN_GENERATION_KEY = "portfolio_cms_login_generation";

let refreshPromise = null;
let logoutPromise = null;
let logoutRequested = false;
let fallbackLoginGeneration = "initial";

export function resolveMediaUrl(value) {
  if (typeof value !== "string") return "";
  const mediaUrl = value.trim();
  if (!mediaUrl) return "";
  if (/^https?:\/\//i.test(mediaUrl)) return mediaUrl;
  const apiOrigin = API_BASE_URL.replace(/\/api\/v1\/?$/, "");
  return `${apiOrigin}${mediaUrl.startsWith("/") ? mediaUrl : `/${mediaUrl}`}`;
}

function formatApiError(detail, fallback) {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (typeof item === "string") return item;
        const location = Array.isArray(item.loc) ? `${item.loc.join(".")}: ` : "";
        return `${location}${item.msg || "Validation error"}`;
      })
      .join(" ");
  }
  if (detail && typeof detail === "object") return detail.message || JSON.stringify(detail);
  return fallback;
}

function readStoredTokens() {
  try {
    return JSON.parse(localStorage.getItem(TOKEN_KEY));
  } catch {
    return null;
  }
}

function sameTokenPair(left, right) {
  return Boolean(
    left?.access_token &&
      left?.refresh_token &&
      right?.access_token &&
      right?.refresh_token &&
      left.access_token === right.access_token &&
      left.refresh_token === right.refresh_token,
  );
}

function readLogoutIntent() {
  try {
    return localStorage.getItem(LOGOUT_INTENT_KEY);
  } catch {
    return null;
  }
}

export function isLogoutRequested() {
  return logoutRequested || Boolean(readLogoutIntent());
}

function tokenPairIsCurrent(tokens) {
  return sameTokenPair(readStoredTokens(), tokens) && !isLogoutRequested();
}

function currentLoginGeneration() {
  try {
    return localStorage.getItem(LOGIN_GENERATION_KEY) || fallbackLoginGeneration;
  } catch {
    return fallbackLoginGeneration;
  }
}

export function beginLoginAttempt() {
  const generation = currentLoginGeneration();
  if (isLogoutRequested()) return null;
  return generation;
}

export function isLoginAttemptCurrent(generation) {
  return generation !== null && generation !== undefined &&
    generation === currentLoginGeneration() && !isLogoutRequested();
}

function invalidateLoginAttempts() {
  fallbackLoginGeneration = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
  try {
    localStorage.setItem(LOGIN_GENERATION_KEY, fallbackLoginGeneration);
  } catch {
    // The in-memory generation still invalidates attempts in this tab.
  }
}

export function storeLoginTokensIfCurrent(expectedTokens, nextTokens, generation) {
  const currentTokens = readStoredTokens();
  const expectedStillCurrent = expectedTokens
    ? sameTokenPair(currentTokens, expectedTokens)
    : currentTokens === null;
  if (!isLoginAttemptCurrent(generation) || !expectedStillCurrent) return false;
  try {
    localStorage.setItem(TOKEN_KEY, JSON.stringify(nextTokens));
    return true;
  } catch {
    return false;
  }
}

export async function getCurrentUserIfCurrent(tokens, isActive) {
  const user = await getCurrentUser(tokens.access_token);
  if (!isActive() || !tokenPairIsCurrent(tokens)) return null;
  return user;
}

function announceTokens(tokens) {
  window.dispatchEvent(
    new CustomEvent("portfolio-cms-token-refreshed", { detail: tokens }),
  );
}

function clearTokensIfCurrent(expectedTokens) {
  if (!sameTokenPair(readStoredTokens(), expectedTokens)) return false;
  localStorage.removeItem(TOKEN_KEY);
  window.dispatchEvent(new Event("portfolio-cms-auth-expired"));
  return true;
}

async function refreshUnderLock(failedAccessToken) {
  if (isLogoutRequested()) return null;
  const startingTokens = readStoredTokens();
  if (!startingTokens?.access_token || !startingTokens?.refresh_token) {
    window.dispatchEvent(new Event("portfolio-cms-auth-expired"));
    return null;
  }

  // A different tab may already have rotated the failed request's token.
  if (startingTokens.access_token !== failedAccessToken) {
    announceTokens(startingTokens);
    return startingTokens;
  }

  const locks = globalThis.navigator?.locks;
  if (!locks?.request) {
    clearTokensIfCurrent(startingTokens);
    return null;
  }

  try {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), REFRESH_COORDINATION_TIMEOUT_MS);
    try {
      return await locks.request(REFRESH_LOCK_NAME, { signal: controller.signal }, async () => {
        if (isLogoutRequested()) return null;
        const currentTokens = readStoredTokens();
        if (!currentTokens?.access_token || !currentTokens?.refresh_token) return null;
        if (currentTokens.access_token !== failedAccessToken) {
          announceTokens(currentTokens);
          return currentTokens;
        }

        let refreshedTokens;
        try {
          const response = await fetch(`${API_BASE_URL}/auth/refresh`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ refresh_token: currentTokens.refresh_token }),
            signal: controller.signal,
          });
          if (!response.ok) {
            const latestTokens = readStoredTokens();
            if (
              latestTokens?.access_token &&
              latestTokens?.refresh_token &&
              !sameTokenPair(latestTokens, currentTokens)
            ) {
              announceTokens(latestTokens);
              return latestTokens;
            }
            clearTokensIfCurrent(currentTokens);
            return null;
          }
          refreshedTokens = await response.json();
          if (!refreshedTokens?.access_token || !refreshedTokens?.refresh_token) {
            clearTokensIfCurrent(currentTokens);
            return null;
          }
        } catch {
          // A network error can follow a committed rotation. Never retry that token.
          const latestTokens = readStoredTokens();
          if (
            latestTokens?.access_token &&
            latestTokens?.refresh_token &&
            !sameTokenPair(latestTokens, currentTokens)
          ) {
            announceTokens(latestTokens);
            return latestTokens;
          }
          clearTokensIfCurrent(currentTokens);
          return null;
        }

        const latestTokens = readStoredTokens();
        const logoutIntent = readLogoutIntent();
        if (logoutIntent || logoutRequested) {
          const logoutAccessToken = refreshedTokens.access_token;
          try {
            const response = await fetch(`${API_BASE_URL}/auth/logout`, {
              method: "POST",
              headers: { Authorization: `Bearer ${logoutAccessToken}` },
              signal: controller.signal,
            });
            writeLogoutResult(logoutIntent, response.ok);
          } catch {
            writeLogoutResult(logoutIntent, false);
          } finally {
            clearTokensIfCurrent(currentTokens);
          }
          return null;
        }
        if (!sameTokenPair(latestTokens, currentTokens)) {
          if (latestTokens?.access_token && latestTokens?.refresh_token) {
            announceTokens(latestTokens);
            return latestTokens;
          }
          return null;
        }

        localStorage.setItem(TOKEN_KEY, JSON.stringify(refreshedTokens));
        announceTokens(refreshedTokens);
        return refreshedTokens;
      });
    } finally {
      clearTimeout(timeout);
    }
  } catch {
    // Lock coordination failure is not permission to send an uncoordinated refresh.
    const latestTokens = readStoredTokens();
    if (latestTokens?.access_token && latestTokens?.refresh_token && !sameTokenPair(latestTokens, startingTokens)) {
      announceTokens(latestTokens);
      return latestTokens;
    }
    clearTokensIfCurrent(startingTokens);
    return null;
  }
}

function writeLogoutResult(intent, ok) {
  if (!intent) return;
  try {
    localStorage.setItem(LOGOUT_RESULT_KEY, JSON.stringify({ intent, ok: Boolean(ok) }));
  } catch {
    // The caller still fails locally closed if this marker cannot be persisted.
  }
}

function readLogoutResult(intent) {
  try {
    const result = JSON.parse(localStorage.getItem(LOGOUT_RESULT_KEY));
    return result?.intent === intent ? Boolean(result.ok) : null;
  } catch {
    return null;
  }
}

function removeLogoutIntentIfCurrent(intent) {
  try {
    if (localStorage.getItem(LOGOUT_INTENT_KEY) === intent) localStorage.removeItem(LOGOUT_INTENT_KEY);
    if (readLogoutResult(intent) !== null) localStorage.removeItem(LOGOUT_RESULT_KEY);
  } catch {
    // Local auth state is cleared independently by the caller.
  }
}

async function postLogout(accessToken, signal) {
  if (!accessToken) return false;
  const response = await fetch(`${API_BASE_URL}/auth/logout`, {
    method: "POST",
    headers: { Authorization: `Bearer ${accessToken}` },
    signal,
  });
  return response.ok;
}

async function logoutUnderLock(intent, fallbackAccessToken, signal) {
  const completed = readLogoutResult(intent);
  if (completed !== null) return completed;

  const currentTokens = readStoredTokens();
  const accessToken = currentTokens?.access_token || fallbackAccessToken;
  let confirmed = false;
  try {
    confirmed = await postLogout(accessToken, signal);
    if (!confirmed && currentTokens?.refresh_token) {
      const response = await fetch(`${API_BASE_URL}/auth/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: currentTokens.refresh_token }),
        signal,
      });
      if (response.ok) {
        const refreshedTokens = await response.json();
        confirmed = await postLogout(refreshedTokens?.access_token, signal);
      }
    }
  } catch {
    // A failed or ambiguous request is reported as unconfirmed; never retry refresh.
    confirmed = false;
  } finally {
    try {
      localStorage.removeItem(TOKEN_KEY);
    } catch {
      // App state is cleared synchronously even if storage is unavailable.
    }
  }
  writeLogoutResult(intent, confirmed);
  return confirmed;
}

function getRefreshedTokens(failedAccessToken) {
  if (isLogoutRequested()) return Promise.resolve(null);
  if (!refreshPromise) {
    let pending;
    pending = refreshUnderLock(failedAccessToken).finally(() => {
      if (refreshPromise === pending) refreshPromise = null;
    });
    refreshPromise = pending;
  }
  return refreshPromise;
}

export function logoutSession(accessToken) {
  if (logoutPromise) return logoutPromise;

  logoutRequested = true;
  const refreshInFlight = refreshPromise;
  const intent = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
  try {
    localStorage.setItem(LOGOUT_INTENT_KEY, intent);
  } catch {
    // Continue with bounded same-tab coordination; local auth still clears in App.
  }
  invalidateLoginAttempts();

  let pending;
  pending = (async () => {
    // Let a same-tab refresh finish its in-lock logout if it already owns the lock.
    if (refreshInFlight) await refreshInFlight.catch(() => null);
    const locks = globalThis.navigator?.locks;
    if (!locks?.request) return false;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), REFRESH_COORDINATION_TIMEOUT_MS);
    try {
      return await locks.request(REFRESH_LOCK_NAME, { signal: controller.signal }, () =>
        logoutUnderLock(intent, accessToken, controller.signal),
      );
    } finally {
      clearTimeout(timeout);
    }
  })().catch(() => false).finally(() => {
    removeLogoutIntentIfCurrent(intent);
    try { localStorage.removeItem(TOKEN_KEY); } catch { /* App state remains signed out. */ }
    if (logoutPromise === pending) logoutPromise = null;
    logoutRequested = false;
  });
  logoutPromise = pending;
  return pending;
}

async function request(path, options = {}, errorFallback = "The request could not be completed.", retried = false) {
  const { headers = {}, ...requestOptions } = options;
  const isFormData =
    typeof FormData !== "undefined" && requestOptions.body instanceof FormData;
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...requestOptions,
    headers: {
      ...(isFormData ? {} : { "Content-Type": "application/json" }),
      ...headers,
    },
  });

  if (
    response.status === 401 &&
    headers.Authorization &&
    path !== "/auth/refresh" &&
    !retried
  ) {
    const failedAccessToken = headers.Authorization.replace(/^Bearer\s+/i, "");
    const refreshedTokens = await getRefreshedTokens(failedAccessToken);
    if (!isLogoutRequested() && refreshedTokens?.access_token) {
      return request(
        path,
        {
          ...requestOptions,
          headers: { ...headers, Authorization: `Bearer ${refreshedTokens.access_token}` },
        },
        errorFallback,
        true,
      );
    }
  }

  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(formatApiError(payload.detail, errorFallback));
  }

  if (response.status === 204) return null;
  return response.json();
}

export function login(username, password) {
  return request("/auth/login", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
}

export function getCurrentUser(accessToken) {
  return request("/auth/me", {
    headers: { Authorization: `Bearer ${accessToken}` },
  });
}

export function getContentPage(path, accessToken, { page = 1, pageSize = 25, params = {} } = {}) {
  const separator = path.includes("?") ? "&" : "?";
  const query = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
  for (const [name, value] of Object.entries(params)) {
    if (value !== undefined && value !== null) query.set(name, String(value));
  }
  return request(`${path}${separator}${query}`, {
    headers: { Authorization: `Bearer ${accessToken}` },
  });
}

export function getContent(path, accessToken) {
  const withPage = (page) => {
    const separator = path.includes("?") ? "&" : "?";
    return `${path}${separator}page=${page}&page_size=100`;
  };
  return request(withPage(1), {
    headers: { Authorization: `Bearer ${accessToken}` },
  }).then(async (result) => {
    if (!result || !Array.isArray(result.items) || !Number.isInteger(result.total_pages)) {
      return result;
    }
    const items = [...result.items];
    for (let page = 2; page <= result.total_pages; page += 1) {
      const next = await request(withPage(page), {
        headers: { Authorization: `Bearer ${accessToken}` },
      });
      if (!next || !Array.isArray(next.items)) {
        throw new Error("The content response used an invalid pagination format.");
      }
      items.push(...next.items);
    }
    return items;
  });
}

export function saveContent(path, method, payload, accessToken) {
  return request(path, {
    method,
    headers: { Authorization: `Bearer ${accessToken}` },
    body: JSON.stringify(payload),
  });
}

export function deleteContent(path, accessToken) {
  return request(path, {
    method: "DELETE",
    headers: { Authorization: `Bearer ${accessToken}` },
  });
}

export function uploadImage(file, accessToken) {
  const body = new FormData();
  body.append("file", file);
  return request(
    "/upload/image",
    {
      method: "POST",
      headers: { Authorization: `Bearer ${accessToken}` },
      body,
    },
    "Unable to upload the image.",
  );
}

export function uploadPdf(file, accessToken) {
  const body = new FormData();
  body.append("file", file);
  return request(
    "/upload/pdf",
    {
      method: "POST",
      headers: { Authorization: `Bearer ${accessToken}` },
      body,
    },
    "Unable to upload the PDF.",
  );
}

export function getAdminResume(accessToken) {
  return request("/resume/admin", {
    headers: { Authorization: `Bearer ${accessToken}` },
  });
}

export function saveAdminResume(payload, accessToken) {
  return request("/resume/admin", {
    method: "PUT",
    headers: { Authorization: `Bearer ${accessToken}` },
    body: JSON.stringify(payload),
  });
}

export function removeAdminResume(accessToken) {
  return request("/resume/admin", {
    method: "DELETE",
    headers: { Authorization: `Bearer ${accessToken}` },
  });
}

export function getActiveResume() {
  return request("/resume/active");
}
