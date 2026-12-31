import assert from "node:assert/strict";
import { test } from "node:test";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";

import { transformWithEsbuild } from "vite";

const require = createRequire(import.meta.url);

async function loadApi() {
  const source = await readFile(new URL("../src/api.js", import.meta.url), "utf8");
  const { code } = await transformWithEsbuild(source, "api.js", { format: "cjs" });
  const module = { exports: {} };
  new Function("module", "exports", code)(module, module.exports);
  return module.exports;
}

async function withFetch(handler, run) {
  const previous = globalThis.fetch;
  globalThis.fetch = handler;
  try { await run(); } finally { globalThis.fetch = previous; }
}

test("resume route can load the existing About record without changing its resume URL", async () => {
  const api = await loadApi();
  const about = { headline: "Public profile", resume_url: "/uploads/current-resume.pdf" };
  await withFetch(async (url) => {
    assert.equal(new URL(url).pathname, "/api/v1/about");
    return response(about);
  }, async () => {
    assert.deepEqual(await api.getAboutContent(), about);
  });
});

test("portfolio content loads all sections and collects every bounded page", async () => {
  const api = await loadApi();
  const requests = [];
  await withFetch(async (url) => {
    const parsed = new URL(url);
    requests.push(parsed);
    if (parsed.pathname.endsWith("/about")) return response({ headline: "Public profile" });
    if (parsed.pathname.endsWith("/resume/active")) {
      return response({ configured: false, is_published: false, file_url: null });
    }
    const page = Number(parsed.searchParams.get("page"));
    return response({ items: [{ id: `${parsed.pathname}-${page}` }], total_pages: parsed.pathname.endsWith("/projects") ? 2 : 1 });
  }, async () => {
    const { content, failedSections } = await api.getPortfolioContent();
    const { about, resume, skills, projects, blogs, testimonials, experience, education, certificates, services } = content;
    assert.deepEqual(failedSections, []);
    assert.equal(about.headline, "Public profile");
    assert.equal(resume.configured, false);
    assert.equal(skills.length, 1);
    assert.equal(projects.length, 2);
    assert.equal(blogs.length, 1);
    assert.equal(testimonials.length, 1);
    assert.equal(experience.length, 1);
    assert.equal(education.length, 1);
    assert.equal(certificates.length, 1);
    assert.equal(services.length, 1);
    assert.equal(requests.filter((url) => url.pathname.endsWith("/projects")).length, 2);
    assert.ok(requests.every((url) => url.searchParams.get("page_size") === "100" || url.pathname.endsWith("/about") || url.pathname.endsWith("/resume/active")));
  });
});

test("services API collects all pages and keeps empty response empty", async () => {
  const api = await loadApi();
  let servicesPageRequests = 0;
  await withFetch(async (url) => {
    const parsed = new URL(url);
    if (parsed.pathname.endsWith("/about")) return response({});
    if (parsed.pathname.endsWith("/services")) {
      servicesPageRequests += 1;
      return parsed.searchParams.get("page") === "1"
        ? response({ items: [{ id: 1, title: "API design", summary: "Design and deliver APIs." }], total_pages: 2 })
        : response({ items: [{ id: 2, title: "Python delivery", summary: "Build Python services." }], total_pages: 2 });
    }
    return response({ items: [], total_pages: 0 });
  }, async () => {
    const result = await api.getPortfolioContent();
    assert.equal(result.content.services.length, 2);
    assert.equal(servicesPageRequests, 2);
  });

  await withFetch(async (url) => {
    const parsed = new URL(url);
    if (parsed.pathname.endsWith("/about")) return response({});
    if (parsed.pathname.endsWith("/resume/active")) return response({ configured: false, is_published: false, file_url: null });
    return response({ items: [], total_pages: 0 });
  }, async () => {
    const result = await api.getPortfolioContent();
    assert.deepEqual(result.content.services, []);
    assert.ok(!result.failedSections.includes("services"));
  });
});

test("services endpoint failure remains isolated from the other sections", async () => {
  const api = await loadApi();
  await withFetch(async (url) => {
    const parsed = new URL(url);
    if (parsed.pathname.endsWith("/about")) return response({ headline: "Available About" });
    if (parsed.pathname.endsWith("/services")) return { ok: false, json: async () => ({}) };
    return response({ items: [{ id: 7 }], total_pages: 1 });
  }, async () => {
    const result = await api.getPortfolioContent();
    assert.ok(result.failedSections.includes("services"));
    assert.deepEqual(result.content.services, []);
    assert.equal(result.content.about.headline, "Available About");
    assert.equal(result.content.projects[0].id, 7);
  });
});

test("invalid page envelopes and failed requests are isolated without exposing diagnostics", async () => {
  const api = await loadApi();
  await withFetch(async () => response({ items: "invalid", total_pages: 1 }), async () => {
    const result = await api.getPortfolioContent();
    assert.ok(result.failedSections.includes("skills"));
    assert.deepEqual(result.content.skills, []);
  });
  await withFetch(async () => ({ ok: false, json: async () => ({}) }), async () => {
    const result = await api.getPortfolioContent();
    assert.ok(result.failedSections.includes("about"));
    assert.equal(result.content.about, null);
  });
});

test("one failed endpoint is isolated while successful sections keep their data", async () => {
  const api = await loadApi();
  await withFetch(async (url) => {
    const parsed = new URL(url);
    if (parsed.pathname.endsWith("/blogs")) return { ok: false, json: async () => ({}) };
    if (parsed.pathname.endsWith("/about")) return response({ headline: "Loaded About" });
    return response({ items: [{ name: parsed.pathname }], total_pages: 1 });
  }, async () => {
    const result = await api.getPortfolioContent();
    assert.deepEqual(result.failedSections, ["blogs"]);
    assert.equal(result.content.about.headline, "Loaded About");
    assert.deepEqual(result.content.blogs, []);
    assert.equal(result.content.skills.length, 1);
  });
});

test("multiple failed endpoints are reported independently without rejecting other sections", async () => {
  const api = await loadApi();
  await withFetch(async (url) => {
    const parsed = new URL(url);
    if (["/about", "/education"].some((path) => parsed.pathname.endsWith(path))) {
      throw new Error("private diagnostic detail");
    }
    return response({ items: [{ name: parsed.pathname }], total_pages: 1 });
  }, async () => {
    const result = await api.getPortfolioContent();
    assert.deepEqual(result.failedSections, ["about", "education"]);
    assert.equal(result.content.about, null);
    assert.deepEqual(result.content.education, []);
    assert.equal(result.content.projects.length, 1);
  });
});

test("a successful subsequent content load replaces prior failed section results", async () => {
  const api = await loadApi();
  let failBlogs = true;
  await withFetch(async (url) => {
    const parsed = new URL(url);
    if (parsed.pathname.endsWith("/blogs") && failBlogs) return { ok: false, json: async () => ({}) };
    if (parsed.pathname.endsWith("/about")) return response({ headline: "Recovered About" });
    return response({ items: [{ title: "Recovered content" }], total_pages: 1 });
  }, async () => {
    const failed = await api.getPortfolioContent();
    assert.deepEqual(failed.content.blogs, []);
    assert.ok(failed.failedSections.includes("blogs"));
    failBlogs = false;
    const recovered = await api.getPortfolioContent();
    assert.deepEqual(recovered.failedSections, []);
    assert.equal(recovered.content.blogs[0].title, "Recovered content");
  });
});

test("contact submission sends the supplied isolated payload and handles success and API failure", async () => {
  const api = await loadApi();
  const payload = { name: "Test Visitor", email: "visitor@example.test", subject: "Question", message: "A test message only." };
  let request;
  await withFetch(async (url, options) => {
    request = { url, options };
    return response({ detail: "Your message has been received. Thank you." });
  }, async () => {
    const result = await api.submitContact(payload);
    assert.match(request.url, /\/contact$/);
    assert.equal(request.options.method, "POST");
    assert.deepEqual(JSON.parse(request.options.body), payload);
    assert.match(result.detail, /received/);
  });
  await withFetch(async () => ({ ok: false, json: async () => ({ detail: "Please try again." }) }), async () => {
    await assert.rejects(api.submitContact(payload), /Please try again\./);
  });
});

test("contact submission converts network failures into a useful message", async () => {
  const api = await loadApi();
  await withFetch(async () => { throw new TypeError("private network diagnostic"); }, async () => {
    await assert.rejects(api.submitContact({}), /Unable to reach the portfolio service\. Please try again\./);
  });
});

test("contact submission times out and aborts a request that never settles", async () => {
  const api = await loadApi();
  let receivedSignal;
  await withFetch((_url, options) => {
    receivedSignal = options.signal;
    return new Promise((_resolve, reject) => {
      options.signal.addEventListener("abort", () => reject(new Error("aborted")), { once: true });
    });
  }, async () => {
    await assert.rejects(api.submitContact({}, { timeoutMs: 5 }), /request timed out/i);
  });
  assert.equal(receivedSignal.aborted, true);
});

function response(body) {
  return { ok: true, status: 200, json: async () => body };
}
