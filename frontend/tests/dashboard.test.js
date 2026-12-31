import assert from "node:assert/strict";
import { test } from "node:test";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { transformWithEsbuild } from "vite";

const require = createRequire(import.meta.url);

async function loadDashboardComponents() {
  const source = await readFile(new URL("../src/App.jsx", import.meta.url), "utf8");
  const { code } = await transformWithEsbuild(source, "App.jsx", {
    loader: "jsx",
    format: "cjs",
    jsx: "automatic",
  });
  const module = { exports: {} };
  const api = {
    beginLoginAttempt() {}, deleteContent() {}, getContent() {}, getCurrentUserIfCurrent() {},
    isLoginAttemptCurrent() {}, isLogoutRequested() {}, login() {}, LOGOUT_INTENT_KEY: "logout",
    logoutSession() {}, resolveMediaUrl(value) { return value; }, saveContent() {},
    storeLoginTokensIfCurrent() {}, uploadImage() {}, uploadPdf() {}, getContentPage() {},
    getAdminResume() { return Promise.resolve(null); }, saveAdminResume() {}, removeAdminResume() {},
  };
  const localRequire = (name) => {
    if (name === "./api") return api;
    if (name === "./pagination") return require("../src/pagination.js");
    return require(name);
  };
  new Function("require", "module", "exports", code)(localRequire, module, module.exports);
  return module.exports;
}

test("Resume is a first-class dashboard section and Overview card", async () => {
  const { Dashboard } = await loadDashboardComponents();
  const props = { user: { username: "admin", full_name: "CMS Admin" }, token: "test-token", onLogout() {} };
  const resumeMarkup = renderToStaticMarkup(
    React.createElement(Dashboard, { ...props, initialSection: "Resume" }),
  );
  assert.match(resumeMarkup, /aria-label="Resume" aria-current="page"/);
  assert.match(resumeMarkup, /<h1>Resume<\/h1>/);
  assert.match(resumeMarkup, /Loading resume settings/);

  const overview = renderToStaticMarkup(
    React.createElement(Dashboard, { ...props, initialSection: "Overview" }),
  );
  assert.match(overview, /<span class="count-badge">12 areas<\/span>/);
  assert.match(overview, /<h3>Resume<\/h3>/);
  assert.match(overview, /Manage your public resume/);
});

test("Resume upload form reset uses its ref safely after an asynchronous upload", async () => {
  const { resetResumeUploadForm } = await loadDashboardComponents();
  const source = await readFile(new URL("../src/App.jsx", import.meta.url), "utf8");
  assert.match(source, /<form ref={uploadFormRef} className="resume-upload-form"/);
  assert.match(source, /resetResumeUploadForm\(uploadFormRef\)/);
  assert.doesNotMatch(source, /event\.currentTarget\.reset\(\)/);

  let resetCount = 0;
  const formRef = { current: { reset() { resetCount += 1; } } };
  resetResumeUploadForm(formRef);
  assert.equal(resetCount, 1);

  // React clears a DOM ref when the form unmounts while the upload is pending.
  formRef.current = null;
  assert.doesNotThrow(() => resetResumeUploadForm(formRef));
  assert.equal(resetCount, 1);
});

test("About renders in the dashboard shell with accessible navigation and sign-out", async () => {
  const { Dashboard, DashboardFrame } = await loadDashboardComponents();
  const props = {
    user: { username: "admin", full_name: "CMS Admin" },
    token: "test-access-token",
    onLogout() {},
  };
  const aboutMarkup = renderToStaticMarkup(
    React.createElement(Dashboard, { ...props, initialSection: "About" }),
  );

  assert.match(aboutMarkup, /class="sidebar"/);
  assert.match(aboutMarkup, /aria-label="About" aria-current="page"/);
  assert.match(aboutMarkup, /aria-label="Sign out"/);
  assert.match(aboutMarkup, /aria-label="CMS sections"/);

  const projectsMarkup = renderToStaticMarkup(
    React.createElement(Dashboard, { ...props, initialSection: "Projects" }),
  );
  assert.match(projectsMarkup, /aria-label="Projects" aria-current="page"/);
  assert.doesNotMatch(projectsMarkup, /aria-label="About" aria-current="page"/);

  const selectedSections = [];
  let signOutCalls = 0;
  const shell = DashboardFrame({
    ...props,
    section: "About",
    onSelect: (section) => selectedSections.push(section),
    onLogout: () => { signOutCalls += 1; },
    children: null,
  });
  const sidebar = shell.props.children[0];
  const navigation = sidebar.props.children[1];
  const buttons = navigation.props.children.flat(Infinity)
    .filter((element) => element?.type === "button");
  const byName = (name) => buttons.find((button) => button.props["aria-label"] === name);

  byName("Projects").props.onClick();
  byName("About").props.onClick();
  sidebar.props.children[2].props.onClick();
  assert.deepEqual(selectedSections, ["Projects", "About"]);
  assert.equal(signOutCalls, 1);
});

test("pagination controls expose page counts, page-size changes, and empty-state boundaries", async () => {
  const { PaginationControls } = await loadDashboardComponents();
  const pageChanges = [];
  const sizeChanges = [];
  const pageData = {
    items: [{ id: 1 }], page: 2, page_size: 25, total: 31, total_pages: 2,
    has_next: false, has_previous: true,
  };
  const controls = PaginationControls({
    label: "Projects",
    pageData,
    isLoading: true,
    onPageChange: (page) => pageChanges.push(page),
    onPageSizeChange: (size) => sizeChanges.push(size),
  });
  const markup = renderToStaticMarkup(controls);
  assert.match(markup, /aria-label="Projects pagination"/);
  assert.match(markup, /aria-label="Projects rows per page"/);
  assert.match(markup, /Page 2 of 2 · 31 records/);

  const [sizeLabel, summary, actions] = controls.props.children;
  const select = sizeLabel.props.children[1];
  const [previous, next] = actions.props.children;
  assert.equal(previous.props.disabled, false);
  assert.equal(next.props.disabled, true);
  previous.props.onClick();
  select.props.onChange({ target: { value: "50" } });
  assert.deepEqual(pageChanges, [1]);
  assert.deepEqual(sizeChanges, [50]);
  assert.equal(summary.props["aria-live"], "polite");

  const empty = PaginationControls({
    label: "Contact messages",
    pageData: { ...pageData, items: [], page: 1, total: 0, total_pages: 0, has_previous: false },
    onPageChange() {},
    onPageSizeChange() {},
  });
  assert.match(renderToStaticMarkup(empty), /Page 0 of 0 · 0 records/);
  const emptyActions = empty.props.children[2].props.children;
  assert.equal(emptyActions[0].props.disabled, true);
  assert.equal(emptyActions[1].props.disabled, true);
});

test("loading and refresh states are announced without replacing loaded content", async () => {
  const { Loading, RefreshIndicator } = await loadDashboardComponents();
  assert.match(renderToStaticMarkup(Loading()), /role="status"/);
  assert.match(renderToStaticMarkup(RefreshIndicator({ visible: true })), /Refreshing…/);
  assert.equal(RefreshIndicator({ visible: false }), null);
});

test("form fields expose backend-aligned required, length, numeric, and URL validation", async () => {
  const { TextField } = await loadDashboardComponents();
  const markup = renderToStaticMarkup(TextField({
    label: "Project title", name: "title", value: "", required: true,
    minLength: 2, maxLength: 160, onChange() {},
  }));
  assert.match(markup, /required=""/);
  assert.match(markup, /minLength="2"/);
  assert.match(markup, /maxLength="160"/);

  const numeric = renderToStaticMarkup(TextField({
    label: "Display order", name: "display_order", type: "number", step: 1,
    value: 0, onChange() {},
  }));
  assert.match(numeric, /type="number"/);
  assert.match(numeric, /step="1"/);

  const url = renderToStaticMarkup(TextField({
    label: "Image URL", name: "image_url", value: "", url: true, maxLength: 500,
    onChange() {},
  }));
  assert.match(url, /inputMode="url"/);
  assert.match(url, /pattern=/);
  assert.match(url, /HTTP\(S\) URL/);
});

test("media library provides accessible previews and explicit image selection", async () => {
  const { Dashboard, ImageUrlField, MediaAssetCard, PdfMediaAssetCard } = await loadDashboardComponents();
  const mediaMarkup = renderToStaticMarkup(React.createElement(Dashboard, {
    user: { username: "admin", full_name: "CMS Admin" }, token: "test-access-token",
    onLogout() {}, initialSection: "Media",
  }));
  assert.match(mediaMarkup, /Image library/);
  assert.match(mediaMarkup, /role="status"/);
  assert.match(mediaMarkup, /Upload an image/);

  const fieldMarkup = renderToStaticMarkup(React.createElement(ImageUrlField, {
    label: "Project image URL", name: "image_url", value: "/uploads/manual.webp",
    onChange() {}, token: "test-access-token",
  }));
  assert.match(fieldMarkup, /Choose from library/);
  assert.match(fieldMarkup, /value="\/uploads\/manual.webp"/);
  assert.match(fieldMarkup, /Preview for Project image URL/);

  const item = {
    id: 3, original_name: "cover.png", content_type: "image/png", file_size: 3000,
    public_url: "/uploads/cover.png", created_at: "2025-02-01T00:00:00Z",
  };
  const events = [];
  let fieldUrl = "/uploads/manually-entered.webp";
  const card = MediaAssetCard({
    item,
    onPreview: (asset) => events.push(["preview", asset.id]),
    onSelect: (publicUrl) => { fieldUrl = publicUrl; events.push(["select", publicUrl]); },
  });
  const [previewThumbnail, , actions] = card.props.children;
  assert.equal(previewThumbnail.props["aria-label"], "Preview cover.png");
  assert.equal(fieldUrl, "/uploads/manually-entered.webp");
  actions.props.children[0].props.onClick();
  actions.props.children[1].props.onClick();
  assert.equal(typeof fieldUrl, "string");
  assert.equal(fieldUrl, item.public_url);
  assert.deepEqual(events, [["preview", 3], ["select", "/uploads/cover.png"]]);

  const pdf = { ...item, id: 4, original_name: "resume.pdf", content_type: "application/pdf", public_url: "/uploads/resume.pdf" };
  let selectedPdf;
  const pdfCard = PdfMediaAssetCard({
    item: pdf, onPreview() {}, onSelect(media) { selectedPdf = media; },
  });
  const pdfMarkup = renderToStaticMarkup(React.createElement(PdfMediaAssetCard, {
    item: pdf, onPreview() {}, onSelect(media) { selectedPdf = media; },
  }));
  assert.match(pdfMarkup, /Select PDF/);
  assert.match(pdfMarkup, /application\/pdf/);
  pdfCard.props.children[2].props.children[1].props.onClick();
  assert.equal(selectedPdf.id, 4);

  const selectedField = renderToStaticMarkup(React.createElement(ImageUrlField, {
    label: "Certificate image URL", name: "image_url", value: fieldUrl,
    onChange() {}, token: "test-access-token",
  }));
  assert.match(selectedField, /value="\/uploads\/cover\.png"/);
  assert.match(selectedField, /src="\/uploads\/cover\.png"/);
  for (const [label, name] of [["Project image URL", "image_url"], ["Profile image URL", "profile_image_url"], ["Service icon URL", "icon_url"], ["Blog cover image URL", "cover_image_url"]]) {
    const field = renderToStaticMarkup(React.createElement(ImageUrlField, {
      label, name, value: fieldUrl, onChange() {}, token: "test-access-token",
    }));
    assert.match(field, new RegExp(`name="${name}"`));
    assert.match(field, /src="\/uploads\/cover\.png"/);
  }
});
