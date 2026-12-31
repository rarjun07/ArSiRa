import { useCallback, useEffect, useRef, useState } from "react";
import { beginLoginAttempt, deleteContent, getAdminResume, getContent, getContentPage, getCurrentUserIfCurrent, isLoginAttemptCurrent, isLogoutRequested, login, LOGOUT_INTENT_KEY, logoutSession as revokeServerSession, removeAdminResume, resolveMediaUrl, saveAdminResume, saveContent, storeLoginTokensIfCurrent, uploadImage, uploadPdf } from "./api";
import { createLatestRequestTracker, createPendingOperationTracker, pageAfterRefresh, runAndRefresh, runPendingOperation } from "./pagination";

const TOKEN_KEY = "portfolio_cms_tokens";
const contentAreas = [
  { label: "About", icon: "A", detail: "Profile and introduction" },
  { label: "Projects", icon: "P", detail: "Featured work and case studies" },
  { label: "Skills", icon: "S", detail: "Technical capabilities" },
  { label: "Experience", icon: "E", detail: "Career timeline" },
  { label: "Education", icon: "D", detail: "Academic background" },
  { label: "Certificates", icon: "C", detail: "Courses and credentials" },
  { label: "Blogs", icon: "B", detail: "Published articles" },
  { label: "Services", icon: "V", detail: "What you offer" },
  { label: "Testimonials", icon: "T", detail: "Client feedback" },
  { label: "Resume", icon: "PDF", detail: "Manage your public resume" },
  { label: "Messages", icon: "✉", detail: "Contact form inbox" },
  { label: "Media", icon: "M", detail: "Uploaded images" },
];

function readTokens() {
  try { return JSON.parse(localStorage.getItem(TOKEN_KEY)) || null; } catch { return null; }
}

const DEFAULT_CMS_PAGE_SIZE = 25;
const CMS_PAGE_SIZES = [10, 25, 50, 100];
const EMPTY_PAGE_DATA = {
  items: [], page: 1, page_size: DEFAULT_CMS_PAGE_SIZE, total: 0,
  total_pages: 0, has_next: false, has_previous: false,
};

function useCmsPage(path, token, query = {}) {
  const [data, setData] = useState(EMPTY_PAGE_DATA);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_CMS_PAGE_SIZE);
  const [isInitialLoading, setIsInitialLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [error, setError] = useState("");
  const queryKey = JSON.stringify(query);
  const hasLoadedRef = useRef(false);
  const trackerRef = useRef(null);
  if (trackerRef.current === null) trackerRef.current = createLatestRequestTracker();
  const tracker = trackerRef.current;

  const loadPage = useCallback(async function load(requestedPage, requestedPageSize) {
    const requestId = tracker.begin();
    if (hasLoadedRef.current) setIsRefreshing(true);
    else setIsInitialLoading(true);
    setError("");
    try {
      const result = await getContentPage(path, token, {
        page: requestedPage,
        pageSize: requestedPageSize,
        params: JSON.parse(queryKey),
      });
      if (!tracker.isCurrent(requestId)) return null;
      const validPage = pageAfterRefresh(requestedPage, result.total_pages);
      if (validPage !== requestedPage) return load(validPage, requestedPageSize);
      setData({ ...result, page: validPage, page_size: requestedPageSize });
      setPage(validPage);
      setPageSize(requestedPageSize);
      return result;
    } catch (requestError) {
      if (tracker.isCurrent(requestId)) setError(requestError.message);
      return null;
    } finally {
      if (tracker.isCurrent(requestId)) {
        hasLoadedRef.current = true;
        setIsInitialLoading(false);
        setIsRefreshing(false);
      }
    }
  }, [path, token, queryKey, tracker]);

  useEffect(() => {
    void loadPage(1, pageSize);
    return () => tracker.invalidate();
  }, [loadPage]);

  const refresh = useCallback(() => loadPage(page, pageSize), [loadPage, page, pageSize]);
  const updateItems = useCallback((update) => {
    setData((current) => ({ ...current, items: update(current.items) }));
  }, []);
  return {
    data,
    page,
    pageSize,
    isInitialLoading,
    isRefreshing,
    error,
    setError,
    loadPage,
    refresh,
    updateItems,
  };
}

function usePendingItemOperation() {
  const [pendingIds, setPendingIds] = useState(() => new Set());
  const trackerRef = useRef(null);
  if (trackerRef.current === null) trackerRef.current = createPendingOperationTracker();
  const tracker = trackerRef.current;
  const run = useCallback(
    (id, operation) => runPendingOperation(tracker, id, operation, setPendingIds),
    [tracker],
  );
  return { pendingIds, run };
}

function LoginScreen({ onLogin, notice }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);

  async function handleSubmit(event) {
    event.preventDefault(); setError(""); setIsSubmitting(true);
    const expectedTokens = readTokens();
    const loginGeneration = beginLoginAttempt();
    if (loginGeneration === null) {
      setError("Sign out is still in progress. Please try again.");
      setIsSubmitting(false);
      return;
    }
    try {
      const tokens = await login(username.trim(), password);
      if (!storeLoginTokensIfCurrent(expectedTokens, tokens, loginGeneration)) return;
      await onLogin(tokens);
    }
    catch (requestError) {
      if (isLoginAttemptCurrent(loginGeneration)) setError(requestError.message);
    } finally { setIsSubmitting(false); }
  }

  return <main className="auth-layout">
    <section className="auth-panel"><div className="brand-mark">AR</div><p className="eyebrow">Portfolio CMS</p><h1>Welcome back.</h1><p className="muted">Sign in to manage the content behind your portfolio.</p>
      <form className="login-form" onSubmit={handleSubmit}><label htmlFor="username">Username or email</label><input id="username" autoComplete="username" required value={username} onChange={(event) => setUsername(event.target.value)} /><label htmlFor="password">Password</label><input id="password" type="password" autoComplete="current-password" required value={password} onChange={(event) => setPassword(event.target.value)} />{error && <p className="error-message" role="alert">{error}</p>}{notice && <p className="error-message" role="status">{notice}</p>}<button className="primary-button" disabled={isSubmitting} type="submit">{isSubmitting ? "Signing in..." : "Sign in"}</button></form>
    </section><aside className="auth-aside"><div className="aside-topline"><span className="status-dot" /> Admin workspace</div><h2>Your portfolio, in your hands.</h2><p>Keep your projects, writing, experience, and media ready for the public site.</p><div className="aside-rule" /><span className="aside-caption">FastAPI + React + PostgreSQL</span></aside>
  </main>;
}

const URL_INPUT_PATTERN = "^(https?:\\/\\/[^\\s]+|www\\.[^\\s]+|\\/(?!\\/)[^\\s]*)$";

export function TextField({ label, name, value, onChange, multiline = false, required = false, placeholder = "", type = "text", min, max, minLength, maxLength, step, url = false, title }) {
  const id = `field-${name}`;
  const inputProps = {
    id, name, required, value: value ?? "", onChange, placeholder, min, max, minLength, maxLength, step,
  };
  return <label className="field" htmlFor={id}>
    <span>{label}</span>
    {multiline
      ? <textarea {...inputProps} />
      : <input
          {...inputProps}
          type={url ? "text" : type}
          inputMode={url ? "url" : undefined}
          pattern={url ? URL_INPUT_PATTERN : undefined}
          title={url ? title || "Enter an HTTP(S) URL, a www address, or a path beginning with /." : title}
        />}
    {url && <small className="field-hint">Use an HTTP(S) URL, a www address, or a path beginning with /.</small>}
  </label>;
}

function EditorHeader({ title, description, onBack }) {
  return <div className="editor-header"><button className="back-button" type="button" onClick={onBack}>← Back</button><p className="eyebrow">Content editor</p><h1>{title}</h1><p className="muted">{description}</p></div>;
}

function AboutEditor({ token, onBack }) {
  const blank = { headline: "", summary: "", bio: "", profile_image_url: "", resume_url: "", location: "", email: "", phone_number: "", whatsapp_number: "", github_url: "", linkedin_url: "" };
  const [form, setForm] = useState(blank); const [isLoading, setIsLoading] = useState(true); const [isSaving, setIsSaving] = useState(false); const [message, setMessage] = useState(""); const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    setIsLoading(true);
    setError("");
    getContent("/about", token)
      .then((data) => { if (active && data) setForm(data); })
      .catch((e) => { if (active) setError(e.message); })
      .finally(() => { if (active) setIsLoading(false); });
    return () => { active = false; };
  }, [token]);
  const update = (event) => setForm({ ...form, [event.target.name]: event.target.value });
  async function submit(event) { event.preventDefault(); setIsSaving(true); setMessage(""); setError(""); try { await saveContent("/about", "PUT", form, token); setMessage("About content saved."); } catch (e) { setError(e.message); } finally { setIsSaving(false); } }
  if (isLoading) return <EditorLayout title="About" description="Loading your profile content..."><Loading /></EditorLayout>;
  return <EditorLayout title="About" description="Keep the introduction on your portfolio current." onBack={onBack}><form className="editor-form" onSubmit={submit}><div className="form-section"><h2>Profile</h2><div className="form-grid"><TextField label="Headline" name="headline" value={form.headline} onChange={update} required minLength={2} maxLength={160} /><TextField label="Location" name="location" value={form.location} onChange={update} maxLength={120} /><TextField label="Summary" name="summary" value={form.summary} onChange={update} required minLength={2} multiline /><TextField label="Bio" name="bio" value={form.bio} onChange={update} multiline /></div></div><div className="form-section"><h2>Links and contact</h2><div className="form-grid"><TextField label="Email" name="email" value={form.email} onChange={update} type="email" maxLength={255} /><TextField label="Phone number" name="phone_number" value={form.phone_number} onChange={update} type="tel" maxLength={40} /><TextField label="WhatsApp number" name="whatsapp_number" value={form.whatsapp_number} onChange={update} type="tel" maxLength={40} /><ImageUrlField label="Profile image URL" name="profile_image_url" value={form.profile_image_url} onChange={update} token={token} placeholder="Upload in Media, then paste the public image URL" /><TextField label="GitHub URL" name="github_url" value={form.github_url} onChange={update} url maxLength={500} /><TextField label="LinkedIn URL" name="linkedin_url" value={form.linkedin_url} onChange={update} url maxLength={500} /></div></div><FormStatus message={message} error={error} /><FormActions isSaving={isSaving} /></form></EditorLayout>;
}

function resumeMediaFromRecord(record) {
  if (!record?.media_id || !record.public_url) return null;
  return {
    id: record.media_id,
    file_name: record.file_name,
    original_name: record.original_name,
    content_type: record.content_type,
    file_size: record.file_size,
    public_url: record.public_url,
  };
}

export function resetResumeUploadForm(formRef) {
  const form = formRef.current;
  if (form) form.reset();
}

function ResumeEditor({ token, onBack }) {
  const uploadFormRef = useRef(null);
  const [selectedMedia, setSelectedMedia] = useState(null);
  const [isPublished, setIsPublished] = useState(false);
  const [isConfigured, setIsConfigured] = useState(false);
  const [maxUploadSizeBytes, setMaxUploadSizeBytes] = useState(10 * 1024 * 1024);
  const [isLoading, setIsLoading] = useState(true);
  const [isUploading, setIsUploading] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [isRemoving, setIsRemoving] = useState(false);
  const [isPickerOpen, setIsPickerOpen] = useState(false);
  const [file, setFile] = useState(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    getAdminResume(token)
      .then((record) => {
        if (!active) return;
        setIsConfigured(Boolean(record?.configured));
        setMaxUploadSizeBytes(record?.max_upload_size_bytes || 10 * 1024 * 1024);
        setSelectedMedia(resumeMediaFromRecord(record));
        setIsPublished(Boolean(record?.is_published));
      })
      .catch((requestError) => { if (active) setError(requestError.message); })
      .finally(() => { if (active) setIsLoading(false); });
    return () => { active = false; };
  }, [token]);

  async function upload(event) {
    event.preventDefault();
    if (!file) return;
    setError(""); setMessage(""); setIsUploading(true);
    try {
      const media = await uploadPdf(file, token);
      setSelectedMedia(media);
      setFile(null);
      resetResumeUploadForm(uploadFormRef);
      setMessage("PDF uploaded. Save the resume to associate this document.");
    } catch (uploadError) { setError(uploadError.message); }
    finally { setIsUploading(false); }
  }

  async function save() {
    setError(""); setMessage(""); setIsSaving(true);
    try {
      const result = await saveAdminResume(
        { media_id: selectedMedia?.id ?? null, is_published: Boolean(selectedMedia && isPublished) },
        token,
      );
      setIsConfigured(Boolean(result.configured));
      setSelectedMedia(resumeMediaFromRecord(result));
      setIsPublished(Boolean(result.is_published));
      setMessage(result.is_published ? "Resume saved and published." : "Resume saved as unpublished.");
    } catch (saveError) { setError(saveError.message); }
    finally { setIsSaving(false); }
  }

  async function remove() {
    if (!window.confirm("Remove the active resume association? The uploaded PDF will remain in Media.")) return;
    setError(""); setMessage(""); setIsRemoving(true);
    try {
      await removeAdminResume(token);
      setSelectedMedia(null); setIsPublished(false); setIsConfigured(true);
      setMessage("Resume association removed. The PDF remains in Media.");
    } catch (removeError) { setError(removeError.message); }
    finally { setIsRemoving(false); }
  }

  function selectMedia(media) {
    setSelectedMedia(media);
    setIsPickerOpen(false);
    setMessage("PDF selected. Save the resume to apply this document.");
    setError("");
  }

  if (isLoading) return <EditorLayout title="Resume" description="Loading resume settings…"><Loading /></EditorLayout>;
  return <EditorLayout title="Resume" description="Upload and publish the document visitors can read on your portfolio." onBack={onBack}>
    <div className="resume-admin-layout">
      <section className="form-section resume-admin-controls" aria-labelledby="resume-document-title">
        <h2 id="resume-document-title">Resume document</h2>
        {selectedMedia ? <div className="resume-admin-file"><strong>{selectedMedia.original_name}</strong><span>{selectedMedia.content_type} · {formatFileSize(selectedMedia.file_size)}</span><span>{isPublished ? "Published" : "Unpublished"}</span></div> : <p className="empty-state">{isConfigured ? "No resume is currently associated." : "No dedicated resume is configured yet."}</p>}
        {!isConfigured && <p className="muted">The existing About resume remains in use until you save a dedicated Resume configuration.</p>}
        <form ref={uploadFormRef} className="resume-upload-form" onSubmit={upload}>
          <label className="field"><span>Upload Resume PDF</span><input type="file" accept=".pdf,application/pdf" onChange={(event) => setFile(event.target.files?.[0] || null)} /></label>
          <p className="muted">PDF only · maximum {formatFileSize(maxUploadSizeBytes)}</p>
          <button className="secondary-button" type="submit" disabled={!file || isUploading}>{isUploading ? "Uploading PDF…" : selectedMedia ? "Upload replacement PDF" : "Upload PDF"}</button>
        </form>
        <div className="resume-admin-actions">
          <button className="secondary-button" type="button" onClick={() => setIsPickerOpen((open) => !open)} aria-expanded={isPickerOpen}>{isPickerOpen ? "Close PDF library" : "Choose PDF from Media Library"}</button>
          <label className="check-field"><input type="checkbox" checked={isPublished} disabled={!selectedMedia} onChange={(event) => setIsPublished(event.target.checked)} /> Publish this resume</label>
          <button className="primary-button" type="button" disabled={isSaving || isUploading} onClick={() => void save()}>{isSaving ? "Saving…" : "Save Resume"}</button>
          {selectedMedia && <button className="danger-button" type="button" disabled={isRemoving || isSaving} onClick={() => void remove()}>{isRemoving ? "Removing…" : "Remove Resume"}</button>}
        </div>
        <FormStatus message={message} error={error} />
      </section>
      {selectedMedia && <section className="resume-admin-preview" aria-label="Selected resume preview">
        <div className="list-heading"><h2>Preview</h2><a href={resolveMediaUrl(selectedMedia.public_url)} target="_blank" rel="noopener noreferrer">Download PDF</a></div>
        <object className="resume-admin-pdf-preview" data={resolveMediaUrl(selectedMedia.public_url)} type="application/pdf" aria-label={`Preview of ${selectedMedia.original_name}`}><p>PDF preview is not available in this browser. <a href={resolveMediaUrl(selectedMedia.public_url)} target="_blank" rel="noopener noreferrer">Open the PDF</a>.</p></object>
      </section>}
      {isPickerOpen && <section className="resume-admin-library"><MediaLibrary token={token} mediaType="pdf" onSelect={selectMedia} /></section>}
    </div>
  </EditorLayout>;
}

const blankSkill = { name: "", category: "", icon_url: "", proficiency: "", display_order: 0, is_featured: false };
function SkillsEditor({ token, onBack }) {
  const [form, setForm] = useState(blankSkill); const [editingId, setEditingId] = useState(null); const [message, setMessage] = useState(""); const [isSaving, setIsSaving] = useState(false);
  const paginated = useCmsPage("/skills", token);
  const deletions = usePendingItemOperation();
  const { items } = paginated.data;
  const update = (event) => setForm({ ...form, [event.target.name]: event.target.type === "checkbox" ? event.target.checked : event.target.value });
  function edit(item) { setEditingId(item.id); setForm({ ...item, proficiency: item.proficiency ?? "" }); setMessage(""); paginated.setError(""); }
  function reset() { setEditingId(null); setForm(blankSkill); setMessage(""); paginated.setError(""); }
  async function submit(event) { event.preventDefault(); setIsSaving(true); paginated.setError(""); setMessage(""); const payload = { ...form, proficiency: form.proficiency === "" ? null : Number(form.proficiency), display_order: Number(form.display_order) }; try { await runAndRefresh(() => saveContent(editingId ? `/skills/${editingId}` : "/skills", editingId ? "PUT" : "POST", payload, token), paginated.refresh); reset(); setMessage(editingId ? "Skill updated." : "Skill created."); } catch (e) { paginated.setError(e.message); } finally { setIsSaving(false); } }
  async function remove(item) { if (!window.confirm(`Delete ${item.name}?`)) return; paginated.setError(""); setMessage(""); try { const completed = await deletions.run(item.id, () => runAndRefresh(() => deleteContent(`/skills/${item.id}`, token), paginated.refresh)); if (completed) setMessage("Skill deleted."); } catch (e) { paginated.setError(e.message); } }
  return <EditorLayout title="Skills" description="Organize the technologies and strengths you want to highlight." onBack={onBack}><div className="split-editor"><form className="editor-form compact-form" onSubmit={submit}><div className="form-section"><h2>{editingId ? "Edit skill" : "Add skill"}</h2><TextField label="Name" name="name" value={form.name} onChange={update} required minLength={2} maxLength={100} /><TextField label="Category" name="category" value={form.category} onChange={update} required minLength={2} maxLength={100} /><ImageUrlField label="Icon URL" name="icon_url" value={form.icon_url} onChange={update} token={token} /><div className="inline-fields"><TextField label="Proficiency (0-100)" name="proficiency" type="number" min="0" max="100" step="1" value={form.proficiency} onChange={update} /><TextField label="Display order" name="display_order" type="number" step="1" value={form.display_order} onChange={update} /></div><label className="check-field"><input type="checkbox" name="is_featured" checked={form.is_featured} onChange={update} /> Feature this skill</label><FormActions isSaving={isSaving} editing={Boolean(editingId)} onCancel={editingId ? reset : undefined} /></div></form><div className="list-panel"><div className="list-heading"><h2>Current skills</h2><span>{paginated.data.total}</span></div><RefreshIndicator visible={paginated.isRefreshing} />{paginated.isInitialLoading ? <Loading /> : items.length === 0 ? <EmptyState text="No skills yet. Add your first one." /> : items.map((item) => <div className="list-row" key={item.id}><div><strong>{item.name}</strong><span>{item.category}{item.proficiency !== null ? ` · ${item.proficiency}%` : ""}</span></div><div className="row-actions"><button type="button" onClick={() => edit(item)}>Edit</button><button className="danger-link" type="button" disabled={deletions.pendingIds.has(item.id)} onClick={() => remove(item)}>{deletions.pendingIds.has(item.id) ? "Deleting…" : "Delete"}</button></div></div>)}<FormStatus message={message} error={paginated.error} /><PaginationControls label="Skills" pageData={paginated.data} isLoading={paginated.isRefreshing} onPageChange={(next) => void paginated.loadPage(next, paginated.pageSize)} onPageSizeChange={(size) => void paginated.loadPage(1, size)} /></div></div></EditorLayout>;
}

const blankProject = { title: "", slug: "", summary: "", description: "", image_url: "", live_url: "", repo_url: "", tech_stack: "", display_order: 0, is_featured: false, is_published: true };
function ProjectsEditor({ token, onBack }) {
  const [form, setForm] = useState(blankProject); const [editingId, setEditingId] = useState(null); const [message, setMessage] = useState(""); const [isSaving, setIsSaving] = useState(false);
  const paginated = useCmsPage("/projects", token);
  const deletions = usePendingItemOperation();
  const { items } = paginated.data;
  const update = (event) => setForm({ ...form, [event.target.name]: event.target.type === "checkbox" ? event.target.checked : event.target.value });
  function edit(item) { setEditingId(item.id); setForm({ ...item, tech_stack: item.tech_stack.join(", ") }); setMessage(""); paginated.setError(""); }
  function reset() { setEditingId(null); setForm(blankProject); setMessage(""); paginated.setError(""); }
  async function submit(event) { event.preventDefault(); setIsSaving(true); paginated.setError(""); setMessage(""); const payload = { ...form, tech_stack: form.tech_stack.split(",").map((value) => value.trim()).filter(Boolean), display_order: Number(form.display_order) }; try { await runAndRefresh(() => saveContent(editingId ? `/projects/${editingId}` : "/projects", editingId ? "PUT" : "POST", payload, token), paginated.refresh); reset(); setMessage(editingId ? "Project updated." : "Project created."); } catch (e) { paginated.setError(e.message); } finally { setIsSaving(false); } }
  async function remove(item) { if (!window.confirm(`Delete ${item.title}?`)) return; paginated.setError(""); setMessage(""); try { const completed = await deletions.run(item.id, () => runAndRefresh(() => deleteContent(`/projects/${item.id}`, token), paginated.refresh)); if (completed) setMessage("Project deleted."); } catch (e) { paginated.setError(e.message); } }
  return <EditorLayout title="Projects" description="Present your best work with clear summaries and links." onBack={onBack}><div className="split-editor"><form className="editor-form project-form" onSubmit={submit}><div className="form-section"><h2>{editingId ? "Edit project" : "Add project"}</h2><div className="form-grid"><TextField label="Title" name="title" value={form.title} onChange={update} required minLength={2} maxLength={160} /><TextField label="Slug" name="slug" value={form.slug} onChange={update} required minLength={2} maxLength={180} /><TextField label="Summary" name="summary" value={form.summary} onChange={update} required minLength={2} multiline /><TextField label="Description" name="description" value={form.description} onChange={update} multiline /><TextField label="Tech stack (comma separated)" name="tech_stack" value={form.tech_stack} onChange={update} /><ImageUrlField label="Image URL" name="image_url" value={form.image_url} onChange={update} token={token} /><TextField label="Live URL" name="live_url" value={form.live_url} onChange={update} url maxLength={500} /><TextField label="Repository URL" name="repo_url" value={form.repo_url} onChange={update} url maxLength={500} /></div><label className="check-field"><input type="checkbox" name="is_featured" checked={form.is_featured} onChange={update} /> Featured project</label><label className="check-field"><input type="checkbox" name="is_published" checked={form.is_published} onChange={update} /> Published</label><FormActions isSaving={isSaving} editing={Boolean(editingId)} onCancel={editingId ? reset : undefined} /></div></form><div className="list-panel"><div className="list-heading"><h2>Current projects</h2><span>{paginated.data.total}</span></div><RefreshIndicator visible={paginated.isRefreshing} />{paginated.isInitialLoading ? <Loading /> : items.length === 0 ? <EmptyState text="No projects yet. Add your first one." /> : items.map((item) => <div className="list-row" key={item.id}><div><strong>{item.title}</strong><span>{item.is_published ? "Published" : "Draft"}{item.is_featured ? " · Featured" : ""}</span></div><div className="row-actions"><button type="button" onClick={() => edit(item)}>Edit</button><button className="danger-link" type="button" disabled={deletions.pendingIds.has(item.id)} onClick={() => remove(item)}>{deletions.pendingIds.has(item.id) ? "Deleting…" : "Delete"}</button></div></div>)}<FormStatus message={message} error={paginated.error} /><PaginationControls label="Projects" pageData={paginated.data} isLoading={paginated.isRefreshing} onPageChange={(next) => void paginated.loadPage(next, paginated.pageSize)} onPageSizeChange={(size) => void paginated.loadPage(1, size)} /></div></div></EditorLayout>;
}

const collectionDefinitions = {
  Blogs: { endpoint: "blogs", title: "Blogs", description: "Publish useful writing and keep your articles organized.", blank: { title: "", slug: "", excerpt: "", content: "", cover_image_url: "", tags: "", is_published: false, published_at: "" }, fields: [{ label: "Title", name: "title", required: true }, { label: "Slug", name: "slug", required: true }, { label: "Excerpt", name: "excerpt", required: true, multiline: true }, { label: "Content", name: "content", required: true, multiline: true }, { label: "Cover image URL", name: "cover_image_url" }, { label: "Tags (comma separated)", name: "tags", kind: "tags" }, { label: "Published at", name: "published_at", kind: "datetime", placeholder: "Choose a publication date and time" }, { label: "Published", name: "is_published", kind: "checkbox" }], listTitle: (item) => item.title, listMeta: (item) => item.is_published ? "Published" : "Draft" },
  Testimonials: { endpoint: "testimonials", title: "Testimonials", description: "Collect the words that make your work credible.", blank: { name: "", role: "", company: "", quote: "", avatar_url: "", display_order: 0, is_published: true }, fields: [{ label: "Name", name: "name", required: true }, { label: "Role", name: "role" }, { label: "Company", name: "company" }, { label: "Quote", name: "quote", required: true, multiline: true }, { label: "Avatar URL", name: "avatar_url" }, { label: "Display order", name: "display_order", kind: "number" }, { label: "Published", name: "is_published", kind: "checkbox" }], listTitle: (item) => item.name, listMeta: (item) => [item.role, item.company].filter(Boolean).join(" · ") || "Testimonial" },
  Experience: { endpoint: "experience", title: "Experience", description: "Build a clear timeline of the work behind your portfolio.", blank: { title: "", company: "", location: "", start_date: "", end_date: "", description: "", highlights: "", display_order: 0, is_current: false }, fields: [{ label: "Title", name: "title", required: true }, { label: "Company", name: "company", required: true }, { label: "Location", name: "location" }, { label: "Start date", name: "start_date", required: true, placeholder: "January 2024" }, { label: "End date", name: "end_date", placeholder: "Present" }, { label: "Description", name: "description", multiline: true }, { label: "Highlights (comma separated)", name: "highlights", kind: "tags" }, { label: "Display order", name: "display_order", kind: "number" }, { label: "Current role", name: "is_current", kind: "checkbox" }], listTitle: (item) => item.title, listMeta: (item) => `${item.company} · ${item.start_date}${item.end_date ? ` - ${item.end_date}` : ""}` },
  Education: { endpoint: "education", title: "Education", description: "Keep the academic background behind your work easy to understand.", blank: { degree: "", institution: "", field_of_study: "", location: "", start_date: "", end_date: "", description: "", display_order: 0 }, fields: [{ label: "Degree", name: "degree", required: true }, { label: "Institution", name: "institution", required: true }, { label: "Field of study", name: "field_of_study" }, { label: "Location", name: "location" }, { label: "Start date", name: "start_date", required: true, placeholder: "2020" }, { label: "End date", name: "end_date", placeholder: "2024" }, { label: "Description", name: "description", multiline: true }, { label: "Display order", name: "display_order", kind: "number" }], listTitle: (item) => item.degree, listMeta: (item) => `${item.institution} · ${item.start_date}${item.end_date ? ` - ${item.end_date}` : ""}` },
  Certificates: { endpoint: "certificates", title: "Certificates", description: "Highlight courses, workshops, and credentials on the public portfolio.", blank: { title: "", issuer: "", issue_date: "", description: "", image_url: "", credential_url: "", display_order: 0, is_published: true }, fields: [{ label: "Title", name: "title", required: true }, { label: "Issuer", name: "issuer", required: true }, { label: "Issue date", name: "issue_date", required: true, placeholder: "June 2025" }, { label: "Description", name: "description", multiline: true }, { label: "Certificate image URL", name: "image_url", placeholder: "Upload in Media, then paste the public image URL" }, { label: "Credential URL", name: "credential_url" }, { label: "Display order", name: "display_order", kind: "number" }, { label: "Published", name: "is_published", kind: "checkbox" }], listTitle: (item) => item.title, listMeta: (item) => `${item.issuer} · ${item.issue_date}${item.is_published ? "" : " · Draft"}` },
  Services: { endpoint: "services", title: "Services", description: "Explain the work people can hire you to do.", blank: { title: "", slug: "", summary: "", description: "", icon_url: "", display_order: 0, is_published: true }, fields: [{ label: "Title", name: "title", required: true }, { label: "Slug", name: "slug", required: true }, { label: "Summary", name: "summary", required: true, multiline: true }, { label: "Description", name: "description", multiline: true }, { label: "Icon URL", name: "icon_url" }, { label: "Display order", name: "display_order", kind: "number" }, { label: "Published", name: "is_published", kind: "checkbox" }], listTitle: (item) => item.title, listMeta: (item) => item.is_published ? "Published" : "Draft" },
};

function CollectionEditor({ token, type, onBack }) {
  const definition = collectionDefinitions[type];
  const singularType = type === "Education" ? type : type.slice(0, -1);
  const [form, setForm] = useState(definition.blank); const [editingId, setEditingId] = useState(null); const [message, setMessage] = useState(""); const [isSaving, setIsSaving] = useState(false);
  const paginated = useCmsPage(`/${definition.endpoint}`, token);
  const deletions = usePendingItemOperation();
  const { items } = paginated.data;
  function update(event) { const { name, value, type: inputType, checked } = event.target; setForm({ ...form, [name]: inputType === "checkbox" ? checked : value }); }
  function edit(item) { const next = { ...definition.blank, ...item }; for (const field of definition.fields) if (field.kind === "tags") next[field.name] = (item[field.name] || []).join(", "); if (item.published_at) next.published_at = item.published_at.slice(0, 16); setEditingId(item.id); setForm(next); setMessage(""); paginated.setError(""); }
  function reset() { setEditingId(null); setForm({ ...definition.blank }); setMessage(""); paginated.setError(""); }
  function payload() { const next = { ...form }; for (const field of definition.fields) { if (field.kind === "tags") next[field.name] = next[field.name].split(",").map((value) => value.trim()).filter(Boolean); if (field.kind === "number") next[field.name] = Number(next[field.name]); if (field.name === "published_at" && !next[field.name]) next[field.name] = null; } return next; }
  async function submit(event) { event.preventDefault(); setIsSaving(true); paginated.setError(""); setMessage(""); try { await runAndRefresh(() => saveContent(editingId ? `/${definition.endpoint}/${editingId}` : `/${definition.endpoint}`, editingId ? "PUT" : "POST", payload(), token), paginated.refresh); reset(); setMessage(editingId ? `${singularType} updated.` : `${singularType} created.`); } catch (e) { paginated.setError(e.message); } finally { setIsSaving(false); } }
  async function remove(item) { if (!window.confirm(`Delete ${definition.listTitle(item)}?`)) return; paginated.setError(""); setMessage(""); try { const completed = await deletions.run(item.id, () => runAndRefresh(() => deleteContent(`/${definition.endpoint}/${item.id}`, token), paginated.refresh)); if (completed) setMessage(`${singularType} deleted.`); } catch (e) { paginated.setError(e.message); } }
  return <EditorLayout title={definition.title} description={definition.description} onBack={onBack}><div className="split-editor"><form className="editor-form collection-form" onSubmit={submit}><div className="form-section"><h2>{editingId ? `Edit ${singularType.toLowerCase()}` : `Add ${singularType.toLowerCase()}`}</h2><div className="form-grid">{definition.fields.map((field) => <CollectionField key={field.name} field={field} collection={type} value={form[field.name]} onChange={update} token={token} />)}</div><FormActions isSaving={isSaving} editing={Boolean(editingId)} onCancel={editingId ? reset : undefined} /></div><FormStatus message={message} error={paginated.error} /></form><div className="list-panel"><div className="list-heading"><h2>Current {type.toLowerCase()}</h2><span>{paginated.data.total}</span></div><RefreshIndicator visible={paginated.isRefreshing} />{paginated.isInitialLoading ? <Loading /> : items.length === 0 ? <EmptyState text={`No ${type.toLowerCase()} yet. Add the first one.`} /> : items.map((item) => <div className="list-row" key={item.id}><div><strong>{definition.listTitle(item)}</strong><span>{definition.listMeta(item)}</span></div><div className="row-actions"><button type="button" onClick={() => edit(item)}>Edit</button><button className="danger-link" type="button" disabled={deletions.pendingIds.has(item.id)} onClick={() => remove(item)}>{deletions.pendingIds.has(item.id) ? "Deleting…" : "Delete"}</button></div></div>)}<PaginationControls label={definition.title} pageData={paginated.data} isLoading={paginated.isRefreshing} onPageChange={(next) => void paginated.loadPage(next, paginated.pageSize)} onPageSizeChange={(size) => void paginated.loadPage(1, size)} /></div></div></EditorLayout>;
}

const COLLECTION_FIELD_LIMITS = {
  Blogs: { title: [2, 180], slug: [2, 200], excerpt: [2], content: [2], cover_image_url: [undefined, 500] },
  Testimonials: { name: [2, 120], role: [undefined, 160], company: [undefined, 160], quote: [2], avatar_url: [undefined, 500] },
  Experience: { title: [2, 160], company: [2, 160], location: [undefined, 120], start_date: [2, 40], end_date: [undefined, 40] },
  Education: { degree: [2, 160], institution: [2, 180], field_of_study: [undefined, 160], location: [undefined, 120], start_date: [2, 40], end_date: [undefined, 40] },
  Certificates: { title: [2, 160], issuer: [2, 180], issue_date: [2, 40], image_url: [undefined, 500], credential_url: [undefined, 500] },
  Services: { title: [2, 160], slug: [2, 180], summary: [2], icon_url: [undefined, 500] },
};

function CollectionField({ field, value, onChange, collection, token }) {
  if (field.kind === "checkbox") return <label className="check-field"><input type="checkbox" name={field.name} checked={Boolean(value)} onChange={onChange} /> {field.label}</label>;
  const [minLength, maxLength] = COLLECTION_FIELD_LIMITS[collection]?.[field.name] || [];
  const isUrl = field.name.endsWith("_url") && field.name !== "credential_url";
  if (isUrl) return <ImageUrlField label={field.label} name={field.name} value={value} onChange={onChange} token={token} placeholder={field.placeholder} maxLength={maxLength} />;
  return <TextField label={field.label} name={field.name} value={value} onChange={onChange} multiline={field.multiline} required={field.required} placeholder={field.placeholder} type={field.kind === "number" ? "number" : field.kind === "datetime" ? "datetime-local" : "text"} minLength={minLength} maxLength={maxLength} step={field.kind === "number" ? 1 : undefined} />;
}

export function ImageUrlField({ label, name, value, onChange, token, placeholder = "", maxLength = 500 }) {
  const [isPickerOpen, setIsPickerOpen] = useState(false);
  function selectAsset(publicUrl) {
    if (typeof publicUrl !== "string" || !publicUrl.trim()) return;
    onChange({ target: { name, value: publicUrl.trim(), type: "text" } });
    setIsPickerOpen(false);
  }
  return <div className="image-url-field">
    <TextField label={label} name={name} value={value} onChange={onChange} url maxLength={maxLength} placeholder={placeholder} />
    <button className="secondary-button" type="button" aria-haspopup="true" aria-expanded={isPickerOpen} onClick={() => setIsPickerOpen((open) => !open)}>
      {isPickerOpen ? "Close image library" : "Choose from library"}
    </button>
    {value && <img className="field-image-preview" src={resolveMediaUrl(value)} alt={`Preview for ${label}`} loading="lazy" />}
    {isPickerOpen && <div className="media-picker-panel"><div className="media-picker-heading"><h3>Choose an image</h3><button type="button" aria-label="Close image library" onClick={() => setIsPickerOpen(false)}>Close</button></div><MediaLibrary token={token} onSelect={selectAsset} /></div>}
  </div>;
}

export function MediaAssetCard({ item, onPreview, onSelect }) {
  const imageUrl = resolveMediaUrl(item.public_url);
  return <article className="media-asset-card">
    <button className="media-thumbnail-button" type="button" aria-label={`Preview ${item.original_name}`} onClick={() => onPreview(item)}>
      <img src={imageUrl} alt={`${item.original_name} thumbnail`} loading="lazy" />
    </button>
    <div className="media-asset-details"><strong>{item.original_name}</strong><span>{item.content_type} · {formatFileSize(item.file_size)}</span><span>{new Date(item.created_at).toLocaleDateString()}</span></div>
    <div className="media-asset-actions"><button type="button" onClick={() => onPreview(item)}>Preview</button>{onSelect && <button type="button" onClick={() => onSelect(item.public_url)}>Select image</button>}</div>
  </article>;
}

export function PdfMediaAssetCard({ item, onPreview, onSelect }) {
  return <article className="media-asset-card pdf-media-asset-card">
    <button className="pdf-media-icon" type="button" aria-label={`Preview ${item.original_name}`} onClick={() => onPreview(item)}>PDF</button>
    <div className="media-asset-details"><strong>{item.original_name}</strong><span>{item.content_type} · {formatFileSize(item.file_size)}</span><span>{new Date(item.created_at).toLocaleDateString()}</span></div>
    <div className="media-asset-actions"><button type="button" onClick={() => onPreview(item)}>Preview</button>{onSelect && <button type="button" onClick={() => onSelect(item)}>Select PDF</button>}</div>
  </article>;
}

function MediaLibrary({ token, onSelect, mediaType = "image" }) {
  const paginated = useCmsPage("/media", token, { media_type: mediaType });
  const [preview, setPreview] = useState(null);
  const { items } = paginated.data;
  const isPdfLibrary = mediaType === "pdf";
  return <section className="media-library" aria-label={isPdfLibrary ? "Uploaded PDF documents" : "Uploaded images"}>
    <RefreshIndicator visible={paginated.isRefreshing} />
    {paginated.isInitialLoading ? <Loading /> : items.length === 0 ? <EmptyState text={isPdfLibrary ? "No uploaded PDFs yet. Upload a resume PDF to get started." : "No uploaded images yet. Upload an image to get started."} /> : <div className="media-grid">{items.map((item) => isPdfLibrary ? <PdfMediaAssetCard key={item.id} item={item} onPreview={setPreview} onSelect={onSelect} /> : <MediaAssetCard key={item.id} item={item} onPreview={setPreview} onSelect={onSelect} />)}</div>}
    <FormStatus error={paginated.error} />
    <PaginationControls label={isPdfLibrary ? "PDF library" : "Media library"} pageData={paginated.data} isLoading={paginated.isRefreshing} onPageChange={(next) => void paginated.loadPage(next, paginated.pageSize)} onPageSizeChange={(size) => void paginated.loadPage(1, size)} />
    {preview && <div className="media-preview-panel"><div><h3>{preview.original_name}</h3><button type="button" onClick={() => setPreview(null)}>Close preview</button></div>{isPdfLibrary ? <object className="media-pdf-preview" data={resolveMediaUrl(preview.public_url)} type="application/pdf" aria-label={`Preview of ${preview.original_name}`}><a href={resolveMediaUrl(preview.public_url)} target="_blank" rel="noopener noreferrer">Open PDF</a></object> : <img src={resolveMediaUrl(preview.public_url)} alt={preview.original_name} />}<p>{preview.content_type} · {formatFileSize(preview.file_size)}</p></div>}
  </section>;
}

function formatFileSize(size) {
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

export function PaginationControls({ label, pageData, onPageChange, onPageSizeChange, isLoading = false }) {
  const visiblePage = pageData.total_pages === 0 ? 0 : pageData.page;
  return <nav className="pagination-controls" aria-label={`${label} pagination`} aria-busy={isLoading}>
    <label className="page-size-field" htmlFor={`page-size-${label.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`}>
      Rows per page
      <select
        id={`page-size-${label.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`}
        aria-label={`${label} rows per page`}
        value={pageData.page_size}
        onChange={(event) => onPageSizeChange(Number(event.target.value))}
      >
        {CMS_PAGE_SIZES.map((size) => <option key={size} value={size}>{size}</option>)}
      </select>
    </label>
    <span className="pagination-summary" aria-live="polite">
      Page {visiblePage} of {pageData.total_pages} · {pageData.total} records

    </span>
    <div className="pagination-actions">
      <button type="button" aria-label="Previous page" disabled={!pageData.has_previous} onClick={() => onPageChange(pageData.page - 1)}>Previous</button>
      <button type="button" aria-label="Next page" disabled={!pageData.has_next} onClick={() => onPageChange(pageData.page + 1)}>Next</button>
    </div>
  </nav>;
}

function MediaEditor({ token, onBack }) {
  const [file, setFile] = useState(null); const [uploaded, setUploaded] = useState(null); const [error, setError] = useState(""); const [isUploading, setIsUploading] = useState(false);
  async function submit(event) { event.preventDefault(); if (!file) return; setError(""); setUploaded(null); setIsUploading(true); try { setUploaded(await uploadImage(file, token)); setFile(null); event.target.reset(); } catch (e) { setError(e.message); } finally { setIsUploading(false); } }
  return <EditorLayout title="Media" description="Upload images and reuse them across your portfolio content." onBack={onBack}><div className="media-management"><div className="media-panel"><form className="media-form" onSubmit={submit}><div className="upload-dropzone"><span className="content-icon">M</span><h2>Upload an image</h2><p>JPEG, PNG, WebP, or GIF up to 5 MB.</p><input id="media-file" type="file" accept="image/jpeg,image/png,image/webp,image/gif" required onChange={(event) => setFile(event.target.files?.[0] || null)} /><label htmlFor="media-file" className="secondary-button">Choose image</label>{file && <span className="selected-file">{file.name}</span>}</div><button className="primary-button" disabled={!file || isUploading} type="submit">{isUploading ? "Uploading..." : "Upload image"}</button>{uploaded && <div className="upload-result"><p className="success-message" role="status">Uploaded successfully: {uploaded.original_name}</p><label className="field"><span>Public image URL</span><input readOnly value={resolveMediaUrl(uploaded.public_url)} onFocus={(event) => event.target.select()} /></label><p className="muted">Copy this URL into an image field, or choose it from the library.</p></div>}{error && <p className="error-message" role="alert">{error}</p>}</form></div><section className="media-panel media-library-panel"><div className="list-heading"><h2>Image library</h2></div><MediaLibrary token={token} /></section></div></EditorLayout>;
}

function MessagesEditor({ token, onBack }) {
  const [searchDraft, setSearchDraft] = useState("");
  const [search, setSearch] = useState("");
  const [unreadOnly, setUnreadOnly] = useState(false);
  const pendingReads = usePendingItemOperation();
  useEffect(() => {
    const timer = setTimeout(() => setSearch(searchDraft.trim()), 300);
    return () => clearTimeout(timer);
  }, [searchDraft]);
  const paginated = useCmsPage("/contact", token, { unread_only: unreadOnly, q: search });
  const { items } = paginated.data;
  const hasActiveFilters = Boolean(search || unreadOnly);
  async function markRead(item) {
    paginated.setError("");
    try {
      await pendingReads.run(item.id, async () => {
        await saveContent(`/contact/${item.id}/read`, "PATCH", {}, token);
        await paginated.refresh();
      });
    }
    catch (e) { paginated.setError(e.message); }
  }
  function clearFilters() {
    setSearchDraft("");
    setSearch("");
    setUnreadOnly(false);
    paginated.setError("");
  }
  return <EditorLayout title="Messages" description="Search and review messages sent through your portfolio contact form." onBack={onBack}><div className="messages-panel list-panel"><div className="list-heading"><h2>Inbox</h2><span>{paginated.data.total} · {items.filter((item) => !item.is_read).length} unread on this page</span></div><div className="inbox-filters"><label htmlFor="message-search">Search messages</label><input id="message-search" type="search" value={searchDraft} placeholder="Name, email, subject, or message" onChange={(event) => setSearchDraft(event.target.value)} /><label className="check-field"><input type="checkbox" checked={unreadOnly} onChange={(event) => setUnreadOnly(event.target.checked)} /> Unread only</label>{hasActiveFilters && <button className="secondary-button" type="button" onClick={clearFilters}>Clear filters</button>}</div>{hasActiveFilters && <p className="filter-indicator" role="status">Filters active{search ? ` · Search: “${search}”` : ""}{unreadOnly ? " · Unread only" : ""}</p>}<RefreshIndicator visible={paginated.isRefreshing} />{paginated.isInitialLoading ? <Loading /> : items.length === 0 ? <EmptyState text={hasActiveFilters ? "No messages match these filters." : "No messages yet. New contact form submissions will appear here."} /> : items.map((item) => <article className={`message-card ${item.is_read ? "" : "unread"}`} key={item.id}><header><div><strong>{item.subject}</strong><span>{item.name} · <a href={`mailto:${item.email}`}>{item.email}</a></span></div><time dateTime={item.created_at}>{new Date(item.created_at).toLocaleString()}</time></header><p>{item.message}</p>{!item.is_read && <button type="button" disabled={pendingReads.pendingIds.has(item.id)} onClick={() => markRead(item)}>{pendingReads.pendingIds.has(item.id) ? "Marking read…" : "Mark as read"}</button>}</article>)}<FormStatus error={paginated.error} /><PaginationControls label="Contact messages" pageData={paginated.data} isLoading={paginated.isRefreshing} onPageChange={(next) => void paginated.loadPage(next, paginated.pageSize)} onPageSizeChange={(size) => void paginated.loadPage(1, size)} /></div></EditorLayout>;
}

function EditorLayout({ title, description, onBack, children }) { return <><header className="editor-topbar"><span className="brand-mark small">AR</span><span>Portfolio CMS</span></header><main className="editor-page"><EditorHeader title={title} description={description} onBack={onBack} />{children}</main></>; }
export function Loading() { return <p className="empty-state" role="status">Loading...</p>; }
export function RefreshIndicator({ visible }) { return visible ? <p className="refresh-indicator" role="status">Refreshing…</p> : null; }
function EmptyState({ text }) { return <p className="empty-state">{text}</p>; }
function FormStatus({ message, error }) { return <>{message && <p className="success-message" role="status">{message}</p>}{error && <p className="error-message" role="alert">{error}</p>}</>; }
function FormActions({ isSaving, editing = false, onCancel }) { return <div className="form-actions"><button className="primary-button" disabled={isSaving} type="submit">{isSaving ? "Saving..." : editing ? "Save changes" : "Save"}</button>{onCancel && <button className="secondary-button" type="button" onClick={onCancel}>Cancel</button>}</div>; }

export function Dashboard({ user, token, onLogout, initialSection = "Overview" }) {
  const [section, setSection] = useState(initialSection);
  if (section === "About") return <DashboardFrame user={user} section={section} onSelect={setSection} onLogout={onLogout}><AboutEditor token={token} onBack={() => setSection("Overview")} /></DashboardFrame>;
  if (section === "Resume") return <DashboardFrame user={user} section={section} onSelect={setSection} onLogout={onLogout}><ResumeEditor token={token} onBack={() => setSection("Overview")} /></DashboardFrame>;
  if (section === "Skills") return <DashboardFrame user={user} section={section} onSelect={setSection} onLogout={onLogout}><SkillsEditor token={token} onBack={() => setSection("Overview")} /></DashboardFrame>;
  if (section === "Projects") return <DashboardFrame user={user} section={section} onSelect={setSection} onLogout={onLogout}><ProjectsEditor token={token} onBack={() => setSection("Overview")} /></DashboardFrame>;
  if (collectionDefinitions[section]) return <DashboardFrame user={user} section={section} onSelect={setSection} onLogout={onLogout}><CollectionEditor token={token} type={section} onBack={() => setSection("Overview")} /></DashboardFrame>;
  if (section === "Media") return <DashboardFrame user={user} section={section} onSelect={setSection} onLogout={onLogout}><MediaEditor token={token} onBack={() => setSection("Overview")} /></DashboardFrame>;
  if (section === "Messages") return <DashboardFrame user={user} section={section} onSelect={setSection} onLogout={onLogout}><MessagesEditor token={token} onBack={() => setSection("Overview")} /></DashboardFrame>;
  return <DashboardFrame user={user} section={section} onSelect={setSection} onLogout={onLogout}><Overview onSelect={setSection} /></DashboardFrame>;
}

export function DashboardFrame({ user, section, onSelect, onLogout, children }) { return <main className="dashboard-layout"><aside className="sidebar"><div className="sidebar-brand"><span className="brand-mark small">AR</span><span>Portfolio CMS</span></div><nav aria-label="CMS sections"><p className="nav-label">Workspace</p><button aria-label="Overview" aria-current={section === "Overview" ? "page" : undefined} className={`nav-item ${section === "Overview" ? "active" : ""}`} type="button" onClick={() => onSelect("Overview")}><span aria-hidden="true">▦</span> Overview</button><p className="nav-label">Content</p>{contentAreas.map((area) => <button aria-label={area.label} aria-current={section === area.label ? "page" : undefined} className={`nav-item ${section === area.label ? "active" : ""}`} key={area.label} type="button" onClick={() => onSelect(area.label)}><span aria-hidden="true">{area.icon}</span> {area.label}</button>)}<p className="nav-label">Assets</p><button aria-label="Media" aria-current={section === "Media" ? "page" : undefined} className={`nav-item ${section === "Media" ? "active" : ""}`} type="button" onClick={() => onSelect("Media")}><span aria-hidden="true">M</span> Media</button></nav><button aria-label="Sign out" className="logout-button" onClick={onLogout} type="button">Sign out</button></aside><section className="dashboard-content"><header className="dashboard-header"><div><p className="eyebrow">{section}</p><h1>Good to see you, {user.full_name || user.username}.</h1></div><div className="profile-chip"><span className="avatar">{(user.full_name || user.username).slice(0, 1).toUpperCase()}</span><span>{user.username}</span></div></header>{children}</section></main>; }
function Overview({ onSelect }) { return <><div className="welcome-banner"><div><span className="banner-kicker">CMS is ready</span><h2>Shape the story people find online.</h2><p>Manage your portfolio content from one focused workspace.</p></div><span className="banner-symbol">✦</span></div><section className="section-heading"><div><p className="eyebrow">Content library</p><h2>Manage your portfolio</h2></div><span className="count-badge">{contentAreas.length} areas</span></section><div className="content-grid">{contentAreas.map((area) => <button className="content-card" key={area.label} type="button" onClick={() => onSelect(area.label)}><span className="content-icon">{area.icon}</span><div><h3>{area.label}</h3><p>{area.detail}</p></div><span className="arrow">→</span></button>)}</div></>; }

export default function App() {
  const [tokens, setTokens] = useState(readTokens); const [user, setUser] = useState(null); const [isLoading, setIsLoading] = useState(true); const [logoutNotice, setLogoutNotice] = useState("");
  useEffect(() => {
    const handleTokenRefresh = (event) => setTokens(event.detail);
    const handleAuthExpired = () => { localStorage.removeItem(TOKEN_KEY); setTokens(null); setUser(null); };
    const handleStorage = (event) => {
      if (event.key === LOGOUT_INTENT_KEY && event.newValue) {
        setTokens(null);
        setUser(null);
        setIsLoading(false);
        return;
      }
      if (event.key === TOKEN_KEY && !isLogoutRequested()) {
        const nextTokens = readTokens();
        setTokens(nextTokens);
        if (!nextTokens) setUser(null);
      }
    };
    window.addEventListener("portfolio-cms-token-refreshed", handleTokenRefresh);
    window.addEventListener("portfolio-cms-auth-expired", handleAuthExpired);
    window.addEventListener("storage", handleStorage);
    return () => { window.removeEventListener("portfolio-cms-token-refreshed", handleTokenRefresh); window.removeEventListener("portfolio-cms-auth-expired", handleAuthExpired); window.removeEventListener("storage", handleStorage); };
  }, []);
  useEffect(() => {
    let active = true;
    const isCurrentRequest = () => {
      if (!active || isLogoutRequested()) return false;
      const currentTokens = readTokens();
      return currentTokens?.access_token === tokens?.access_token && currentTokens?.refresh_token === tokens?.refresh_token;
    };

    if (!tokens?.access_token) {
      setIsLoading(false);
      return () => { active = false; };
    }

    getCurrentUserIfCurrent(tokens, () => active && !isLogoutRequested())
      .then((currentUser) => {
        if (currentUser && isCurrentRequest()) setUser(currentUser);
      })
      .catch(() => {
        if (!isCurrentRequest()) return;
        localStorage.removeItem(TOKEN_KEY);
        setTokens(null);
        setUser(null);
      })
      .finally(() => {
        if (isCurrentRequest()) setIsLoading(false);
      });

    return () => { active = false; };
  }, [tokens]);
  function finishLogin(nextTokens) {
    if (isLogoutRequested()) return;
    setLogoutNotice("");
    setUser(null);
    setIsLoading(true);
    setTokens(nextTokens);
  }
  async function logout() {
    setLogoutNotice("");
    setTokens(null);
    setUser(null);
    setIsLoading(false);
    const confirmed = await revokeServerSession(tokens?.access_token);
    if (!confirmed) setLogoutNotice("You are signed out on this device, but the server could not confirm session revocation.");
  }
  if (isLoading) return <div className="loading-screen">Loading workspace...</div>;
  if (!user || !tokens?.access_token) return <LoginScreen onLogin={finishLogin} notice={logoutNotice} />;
  return <Dashboard user={user} token={tokens.access_token} onLogout={logout} />;
}
