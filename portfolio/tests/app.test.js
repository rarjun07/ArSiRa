import assert from "node:assert/strict";
import { test } from "node:test";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { transformWithEsbuild } from "vite";

const require = createRequire(import.meta.url);

async function loadApp() {
  const source = await readFile(new URL("../src/App.jsx", import.meta.url), "utf8");
  const { code } = await transformWithEsbuild(source, "App.jsx", { loader: "jsx", format: "cjs", jsx: "automatic" });
  const module = { exports: {} };
  const api = { RESUME_PDF_URL: "https://api.example.test/api/v1/about/resume.pdf", RESUME_PDF_DOWNLOAD_URL: "https://api.example.test/api/v1/about/resume.pdf?download=true", getAboutContent() { return Promise.resolve({}); }, getPortfolioContent() { return new Promise(() => {}); }, resolveMediaUrl(value) { return value; }, submitContact() {} };
  const resumePdf = { __esModule: true, default: ({ url }) => React.createElement("div", { className: "resume-document-stack", "data-resume-url": url }) };
  const localRequire = (name) => name === "./api" ? api : name === "./ResumePdfViewer" ? resumePdf : require(name);
  new Function("require", "module", "exports", code)(localRequire, module, module.exports);
  return module.exports;
}

test("portfolio renders section landmarks, matching navigation targets, and fallback content", async () => {
  const { default: App } = await loadApp();
  const markup = renderToStaticMarkup(React.createElement(App));
  for (const id of ["top", "work", "about", "skills", "services", "journal", "experience", "education", "certificates", "contact"]) {
    assert.match(markup, new RegExp(`id="${id}"`));
    assert.match(markup, new RegExp(`href="#${id}"`));
  }
  assert.match(markup, /Quiz Management Platform/);
  assert.match(markup, /Python/);
  assert.match(markup, /Education details can be added from Portfolio CMS/);
});

test("resume actions use the configured URL and open the dedicated resume route", async () => {
  const { HeroResumeActions, getResumeDocumentUrls } = await loadApp();
  const configuredUrl = "/uploads/current-resume.pdf";
  const actions = renderToStaticMarkup(React.createElement(HeroResumeActions, { resumeUrl: configuredUrl }));
  assert.match(actions, /href="http:\/\/localhost\/uploads\/current-resume\.pdf" download="resume\.pdf">Download Resume/);
  assert.match(actions, /href="\/resume">View Resume/);

  const urls = getResumeDocumentUrls(configuredUrl);
  assert.equal(urls.viewerUrl, "http://localhost/uploads/current-resume.pdf");
  assert.equal(urls.downloadUrl, urls.viewerUrl);
  const googleDrive = getResumeDocumentUrls("https://drive.google.com/file/d/abc_123/view?usp=sharing");
  assert.equal(googleDrive.viewerUrl, "https://api.example.test/api/v1/about/resume.pdf");
  assert.equal(googleDrive.downloadUrl, "https://api.example.test/api/v1/about/resume.pdf?download=true");
  assert.equal(googleDrive.fallbackUrl, "https://drive.google.com/file/d/abc_123/view");
  const driveActions = renderToStaticMarkup(React.createElement(HeroResumeActions, { resumeUrl: "https://drive.google.com/file/d/abc_123/view" }));
  assert.match(driveActions, /href="https:\/\/api\.example\.test\/api\/v1\/about\/resume\.pdf\?download=true"/);
});

test("resume page renders the configured PDF and provides loading, unavailable, and viewer-failure fallbacks", async () => {
  const { default: App, ResumePage, ResumeViewer, getResumeDocumentUrls } = await loadApp();
  const resume = renderToStaticMarkup(React.createElement(ResumePage, { resumeUrl: "/uploads/current-resume.pdf" }));
  assert.match(resume, /<h1>My Resume<\/h1>/);
  assert.match(resume, /class="resume-viewer" data-resume-url="http:\/\/localhost\/uploads\/current-resume\.pdf"/);
  assert.doesNotMatch(resume, /<iframe|<embed/);
  assert.match(resume, /href="http:\/\/localhost\/uploads\/current-resume\.pdf" download="resume\.pdf">Download Resume/);
  assert.match(resume, /Open PDF in a new tab/);
  assert.match(resume, /href="\/">Back to Portfolio/);
  assert.match(resume, /<header class="site-header"><div class="site-header-inner">/);

  const loading = renderToStaticMarkup(React.createElement(ResumePage, { isLoading: true }));
  assert.match(loading, /Loading resume/);
  const unavailable = renderToStaticMarkup(React.createElement(ResumePage, { unavailable: true }));
  assert.match(unavailable, /The resume could not be loaded right now/);
  const invalid = renderToStaticMarkup(React.createElement(ResumePage, { resumeUrl: "javascript:alert(1)" }));
  assert.match(invalid, /configured resume URL is invalid/i);
  assert.doesNotMatch(invalid, /resume-pdf-frame/);

  const fallback = renderToStaticMarkup(React.createElement(ResumeViewer, {
    urls: getResumeDocumentUrls("https://drive.google.com/file/d/current-resume/view"),
    failed: true,
    onError() {},
  }));
  assert.match(fallback, /resume PDF could not be loaded from its configured source/);
  assert.match(fallback, /href="https:\/\/drive\.google\.com\/file\/d\/current-resume\/view" target="_blank"/);
  assert.match(fallback, /Download Resume/);

  const previousWindow = globalThis.window;
  globalThis.window = { location: { pathname: "/resume", origin: "http://localhost" } };
  try {
    assert.match(renderToStaticMarkup(React.createElement(App)), /<h1>My Resume<\/h1>/);
  } finally {
    if (previousWindow === undefined) delete globalThis.window;
    else globalThis.window = previousWindow;
  }
});

test("resume viewer uses responsive dimensions and retains the sticky portfolio header", async () => {
  const styles = await readFile(new URL("../src/styles.css", import.meta.url), "utf8");
  const renderManifest = await readFile(new URL("../../render.yaml", import.meta.url), "utf8");
  assert.match(styles, /\.resume-viewer\s*\{\s*width:\s*100%;\s*padding:\s*24px;\s*border-top:\s*2px solid #d85b4d;\s*background:\s*#eeeee8;\s*\}/);
  assert.match(styles, /\.resume-document-stack\s*\{[^}]*display:\s*grid;[^}]*gap:\s*24px/);
  assert.match(styles, /\.resume-pdf-page\s*\{[^}]*width:\s*min\(100%, 900px\)/);
  assert.doesNotMatch(styles.match(/\.resume-viewer\s*\{([^}]*)\}/)?.[1] ?? "", /height|overflow/);
  assert.ok(styles.includes("@media (max-width: 820px) { .resume-page { padding: 48px 24px 72px; }.resume-document-stack { gap: 20px; } }"));
  assert.ok(styles.includes(".resume-document-stack { gap: 16px; }.resume-viewer-fallback"));
  assert.match(styles, /\.site-header\s*\{\s*position:\s*sticky;\s*top:\s*0;\s*z-index:\s*20;\s*width:\s*100%;\s*background:\s*#f7f6f2/);
  assert.match(renderManifest, /name: portfolio-cms-site[\s\S]*?routes:\s*\n\s*- type: rewrite\s*\n\s*source: \/resume\s*\n\s*destination: \/index\.html/);
});

test("hero visual restores both upper cards and keeps the profile composition and statistics", async () => {
  const { default: App, HeroStatusCard } = await loadApp();
  const markup = renderToStaticMarkup(React.createElement(App));
  const heroVisual = markup.slice(markup.indexOf("class=\"hero-visual\""), markup.indexOf("</section>", markup.indexOf("class=\"hero-visual\"")));
  assert.match(heroVisual, /class="visual-grid"/);
  assert.match(heroVisual, /class="visual-card visual-card-main"/);
  assert.match(heroVisual, /CURRENTLY BUILDING/);
  assert.match(heroVisual, /Portfolio CMS/);
  assert.match(heroVisual, /class="visual-card visual-card-side"/);
  assert.match(heroVisual, /class="side-dot"/);
  assert.match(heroVisual, /class="hero-stats"/);
  assert.match(heroVisual, /Projects/);
  assert.match(heroVisual, /Internships/);
  assert.match(heroVisual, /M\.Sc/);
  assert.match(heroVisual, /orbit-one/);
  assert.match(heroVisual, /orbit-two/);

  const readyStatus = renderToStaticMarkup(React.createElement(HeroStatusCard, { isLoading: false }));
  assert.match(readyStatus, /Open to meaningful<br\/>opportunities/);
  assert.match(readyStatus, /class="side-dot"/);
});

test("hero outer rings retain the original proportions and share the photo center at each breakpoint", async () => {
  const styles = await readFile(new URL("../src/styles.css", import.meta.url), "utf8");
  assert.match(styles, /\.visual-orbit\s*\{[^}]*position:\s*absolute;[^}]*z-index:\s*1;[^}]*border:\s*1px solid #a9c6c1;[^}]*border-radius:\s*50%/);
  assert.match(styles, /\.orbit-one\s*\{[^}]*width:\s*min\(260px, 50cqw\);[^}]*left:\s*50%;\s*top:\s*calc\(16% \+ 24\.5cqw\)/);
  assert.match(styles, /\.orbit-two\s*\{[^}]*width:\s*min\(390px, 75cqw\);[^}]*left:\s*50%;\s*top:\s*calc\(16% \+ 24\.5cqw\)/);
  assert.match(styles, /\.hero-visual\s*\{[^}]*container-type:\s*inline-size/);
  assert.match(styles, /@media \(max-width: 820px\)\s*\{[^\n]*\.profile-frame\s*\{\s*top:\s*16%;\s*right:\s*33%;\s*width:\s*34%;\s*\}[^\n]*\.orbit-one\s*\{\s*width:\s*min\(213px, 50cqw\);\s*top:\s*calc\(16% \+ 17cqw\);\s*\}[^\n]*\.orbit-two\s*\{\s*width:\s*min\(320px, 75cqw\);\s*top:\s*calc\(16% \+ 17cqw\)/);
  assert.ok(styles.includes("@media (max-width: 520px) { .visual-card { height: 46px; }.visual-card-main"));
  assert.ok(styles.includes(".profile-frame { top: 20%; right: 27%; width: 46%; }.orbit-one { width: min(173px, 53cqw); top: calc(20% + 23cqw); }.orbit-two { width: min(260px, 80cqw); top: calc(20% + 23cqw); }"));
});

test("hero status cards share panel corner offsets and matching heights without overlap", async () => {
  const styles = await readFile(new URL("../src/styles.css", import.meta.url), "utf8");
  assert.match(styles, /\.hero-visual\s*\{[^}]*position:\s*relative/);
  assert.ok(styles.includes(".visual-card { position: absolute; z-index: 4; top: 3%; height: 52px;"));
  assert.ok(styles.includes(".visual-card-main { left: 2%; width: 40%;"));
  assert.ok(styles.includes(".visual-card-side { right: 2%; width: 43%;"));
  assert.doesNotMatch(styles.match(/\.visual-card-main\s*\{([^}]*)\}/)?.[1] ?? "", /transform|margin|top:/);
  assert.ok(styles.includes("@media (max-width: 520px) { .visual-card { height: 46px; }.visual-card-main { width: 43%;"));
  assert.ok(styles.includes(".visual-card-side { width: 43%; padding: 7px 8px; font-size: 9px; }"));
});

test("top navigation stays sticky and section anchors clear its height", async () => {
  const styles = await readFile(new URL("../src/styles.css", import.meta.url), "utf8");
  assert.match(styles, /\.site-shell\s*\{\s*overflow-x:\s*clip;\s*\}/);
  assert.match(styles, /\.site-header\s*\{\s*position:\s*sticky;\s*top:\s*0;\s*z-index:\s*20;/);
  assert.match(styles, /\.site-header\s*\{[^}]*width:\s*100%;\s*background:\s*#f7f6f2/);
  assert.match(styles, /\.site-header-inner\s*\{\s*width:\s*100%;\s*max-width:\s*1280px;\s*margin:\s*auto;\s*padding:\s*26px 52px;\s*display:\s*flex/);
  assert.match(styles, /\.site-header::after\s*\{[^}]*border-bottom:\s*2px solid #d85b4d/);
  assert.ok(styles.includes("main[id], section[id] { scroll-margin-top: 96px; }"));
  assert.ok(styles.includes("@media (max-width: 520px) { main[id], section[id] { scroll-margin-top: 76px; } }"));
  const { default: App } = await loadApp();
  const markup = renderToStaticMarkup(React.createElement(App));
  assert.match(markup, /<header class="site-header"><div class="site-header-inner">/);
  assert.ok(styles.includes("@media (max-width: 820px) { .site-header-inner, .hero-section"));
  assert.ok(styles.includes("@media (max-width: 520px) { .site-header-inner { padding-top: 18px; padding-bottom: 18px; }"));
});

test("project cards render resolved images and retain the decorative fallback", async () => {
  const { ProjectCard, ProjectVisual } = await loadApp();
  const withImage = renderToStaticMarkup(React.createElement(ProjectCard, {
    project: { id: 9, title: "Image project", color: "coral", image_url: "/uploads/project.jpg" },
    index: 0,
  }));
  assert.match(withImage, /class="project-image"/);
  assert.match(withImage, /src="\/uploads\/project\.jpg"/);
  assert.match(withImage, /alt="Image project image"/);
  assert.doesNotMatch(withImage, /class="project-shape"/);

  for (const imageUrl of [null, "", { public_url: "/uploads/project.jpg" }]) {
    const markup = renderToStaticMarkup(React.createElement(ProjectCard, {
      project: { title: "Fallback project", color: "blue", image_url: imageUrl },
      index: 1,
    }));
    assert.match(markup, /class="project-shape"/);
    assert.doesNotMatch(markup, /class="project-image"/);
  }

  let loadFailed = false;
  const image = ProjectVisual({
    imageUrl: "/uploads/broken-project.jpg",
    imageFailed: false,
    title: "Broken project",
    onImageError: () => { loadFailed = true; },
  });
  image.props.onError();
  assert.equal(loadFailed, true);
  const failedMarkup = renderToStaticMarkup(React.createElement(ProjectVisual, {
    imageUrl: "/uploads/broken-project.jpg",
    imageFailed: true,
    title: "Broken project",
    onImageError() {},
  }));
  assert.match(failedMarkup, /class="project-shape"/);
  assert.doesNotMatch(failedMarkup, /class="project-image"/);
});

test("contact form exposes native required and email validation with a disabled pending label", async () => {
  const { ContactForm } = await loadApp();
  const markup = renderToStaticMarkup(React.createElement(ContactForm));
  assert.match(markup, /required="" minLength="2" name="name"/);
  assert.match(markup, /type="email" required="" name="email"/);
  assert.match(markup, /required="" minLength="2" name="subject"/);
  assert.match(markup, /name="message" required="" minLength="10"/);
  assert.match(markup, /Send message/);
});

test("project cards render only valid live and source links", async () => {
  const { ProjectCard } = await loadApp();
  const withLinks = renderToStaticMarkup(React.createElement(ProjectCard, {
    project: {
      title: "AI Code Review Assistant",
      color: "gold",
      live_url: "https://review.example.test/",
      repo_url: "https://github.com/example/review",
    },
    index: 0,
  }));
  assert.match(withLinks, /href="https:\/\/review\.example\.test\/"/);
  assert.match(withLinks, /href="https:\/\/github\.com\/example\/review"/);
  assert.equal((withLinks.match(/rel="noopener noreferrer"/g) || []).length, 2);
  assert.equal((withLinks.match(/target="_blank"/g) || []).length, 2);

  const withoutLinks = renderToStaticMarkup(React.createElement(ProjectCard, {
    project: { title: "Unlinked project", color: "blue", live_url: null, repo_url: "javascript:alert(1)" },
    index: 1,
  }));
  assert.match(withoutLinks, /Project links are not available\./);
  assert.doesNotMatch(withoutLinks, /href="javascript:/);
});

test("public contact and social details render as safe links and optional fields are omitted", async () => {
  const { ContactDetails, ContactSection, HeroContactDetails, PortfolioFooter } = await loadApp();
  const about = {
    email: "arjun@example.test",
    phone_number: "+91 1234567890",
    whatsapp_number: "+91 1234567890",
    github_url: "https://github.com/example",
    linkedin_url: "https://www.linkedin.com/in/example",
    resume_url: "/uploads/resume.pdf",
  };
  const details = renderToStaticMarkup(React.createElement(ContactDetails, { about }));
  assert.match(details, /href="mailto:arjun@example\.test"/);
  assert.match(details, /href="tel:\+91 1234567890"/);
  assert.match(details, /href="https:\/\/wa\.me\/911234567890"/);
  assert.match(details, /href="https:\/\/github\.com\/example"/);
  assert.match(details, /href="https:\/\/www\.linkedin\.com\/in\/example"/);
  assert.equal(renderToStaticMarkup(React.createElement(ContactDetails, { about: {} })), "");
  assert.doesNotMatch(renderToStaticMarkup(React.createElement(ContactDetails, { about: { whatsapp_number: "---" } })), /WhatsApp/);

  const hero = renderToStaticMarkup(React.createElement(HeroContactDetails, { about }));
  assert.match(hero, /aria-label="GitHub"/);
  assert.match(hero, /aria-label="LinkedIn"/);
  assert.match(hero, /aria-label="Resume"/);
  assert.match(hero, /href="\/uploads\/resume\.pdf"/);
  const contactSection = renderToStaticMarkup(React.createElement(ContactSection, { about }));
  for (const expected of [
    /href="mailto:arjun@example\.test"/,
    /href="tel:\+91 1234567890"/,
    /href="https:\/\/wa\.me\/911234567890"/,
    /href="https:\/\/www\.linkedin\.com\/in\/example"/,
    /href="https:\/\/github\.com\/example"/,
  ]) assert.match(contactSection, expected);

  const footer = renderToStaticMarkup(React.createElement(PortfolioFooter));
  for (const duplicate of ["mailto:", "tel:", "wa.me", "linkedin.com", "github.com"]) {
    assert.doesNotMatch(footer, new RegExp(duplicate.replace(".", "\\.")));
  }
  assert.match(footer, /© 2026 Arjun Singh/);
  assert.match(footer, /Content managed with Portfolio CMS\./);
  assert.match(footer, /href="#top"/);
  assert.match(footer, /Back to top/);
});

test("contact submit action reports pending, success, and failure and blocks duplicate sends", async () => {
  const { createContactSubmitAction } = await loadApp();
  let resolveSend;
  let sendCount = 0;
  const state = { form: { name: "Visitor" }, status: { type: "error", text: "Old error" }, pending: false };
  const action = createContactSubmitAction({
    send: () => {
      sendCount += 1;
      return new Promise((resolve) => { resolveSend = resolve; });
    },
    setForm: (form) => { state.form = form; },
    setStatus: (status) => { state.status = status; },
    setIsSubmitting: (pending) => { state.pending = pending; },
  });
  const payload = { name: "Visitor", email: "visitor@example.test", subject: "Question", message: "A test message only." };
  const first = action(payload);
  assert.equal(state.pending, true);
  assert.deepEqual(state.status, { type: "", text: "" });
  assert.equal(await action(payload), false);
  assert.equal(sendCount, 1);
  resolveSend({ detail: "Confirmed by the backend." });
  assert.equal(await first, true);
  assert.equal(state.pending, false);
  assert.deepEqual(state.form, { name: "", email: "", subject: "", message: "" });
  assert.deepEqual(state.status, { type: "success", text: "Confirmed by the backend." });

  const failed = createContactSubmitAction({
    send: async () => { throw new Error("Unable to reach the portfolio service. Please try again."); },
    setForm: (form) => { state.form = form; },
    setStatus: (status) => { state.status = status; },
    setIsSubmitting: (pending) => { state.pending = pending; },
  });
  state.form = payload;
  assert.equal(await failed(payload), false);
  assert.equal(state.pending, false);
  assert.deepEqual(state.form, payload);
  assert.deepEqual(state.status, { type: "error", text: "Unable to reach the portfolio service. Please try again." });
});

test("services section renders published records, optional fields, empty and unavailable states", async () => {
  const { ServicesSection } = await loadApp();
  const services = [
    { id: 1, title: "API design", slug: "api-design", summary: "Design clear APIs.", description: null, icon_url: null, is_published: true },
  ];
  const rendered = renderToStaticMarkup(React.createElement(ServicesSection, {
    services, isLoading: false, unavailable: false,
  }));
  assert.match(rendered, /id="services"/);
  assert.match(rendered, /id="services-heading"/);
  assert.match(rendered, /API design/);
  assert.match(rendered, /Design clear APIs\./);
  assert.doesNotMatch(rendered, /<img/);
  assert.doesNotMatch(rendered, /null/);

  const empty = renderToStaticMarkup(React.createElement(ServicesSection, {
    services: [], isLoading: false, unavailable: false,
  }));
  assert.match(empty, /No published services are available right now\./);
  const unavailable = renderToStaticMarkup(React.createElement(ServicesSection, {
    services: [], isLoading: false, unavailable: true,
  }));
  assert.match(unavailable, /Services are temporarily unavailable\./);
  const loading = renderToStaticMarkup(React.createElement(ServicesSection, {
    services: [], isLoading: true, unavailable: false,
  }));
  assert.match(loading, /Loading services/);
  assert.match(loading, /role="status"/);
});

test("document metadata uses one accurate title and description without unverified URLs or image assets", async () => {
  const html = await readFile(new URL("../index.html", import.meta.url), "utf8");
  assert.equal((html.match(/<title>/g) || []).length, 1);
  assert.equal((html.match(/name="description"/g) || []).length, 1);
  assert.match(html, /<title>Arjun Sair \| Python Fullstack Developer<\/title>/);
  assert.match(html, /property="og:title" content="Arjun Sair \| Python Fullstack Developer"/);
  assert.match(html, /property="og:type" content="website"/);
  assert.match(html, /name="twitter:card" content="summary"/);
  assert.match(html, /name="theme-color" content="#f7f6f2"/);
  assert.doesNotMatch(html, /rel="canonical"|property="og:url"|property="og:image"|name="twitter:image"/);
});
