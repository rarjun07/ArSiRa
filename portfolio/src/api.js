const API_BASE_URL = import.meta.env?.VITE_API_BASE_URL || "http://localhost:8000/api/v1";

export const RESUME_PDF_URL = `${API_BASE_URL}/about/resume.pdf`;
export const RESUME_PDF_DOWNLOAD_URL = `${RESUME_PDF_URL}?download=true`;

export function resolveMediaUrl(value) {
  if (!value || /^https?:\/\//i.test(value)) return value;
  const apiOrigin = API_BASE_URL.replace(/\/api\/v1\/?$/, "");
  return `${apiOrigin}${value.startsWith("/") ? value : `/${value}`}`;
}

async function get(path) {
  const response = await fetch(`${API_BASE_URL}${path}`);
  if (!response.ok) throw new Error(`Unable to load ${path}.`);
  return response.json();
}

export function getAboutContent() {
  return get("/about");
}

export function getActiveResume() {
  return fetch(`${API_BASE_URL}/resume/active`).then(async (response) => {
    if (response.status === 404) {
      return { configured: false, is_published: false, file_url: null, legacy_unsupported: true };
    }
    if (!response.ok) throw new Error("Unable to load the active resume.");
    return response.json();
  });
}

async function getAll(path) {
  const items = [];
  let totalPages = 1;
  for (let page = 1; page <= totalPages; page += 1) {
    const response = await get(`${path}?page=${page}&page_size=100`);
    if (!response || !Array.isArray(response.items) || !Number.isInteger(response.total_pages)) {
      throw new Error(`Unable to load paginated ${path}.`);
    }
    items.push(...response.items);
    totalPages = response.total_pages;
  }
  return items;
}

export function getPortfolioContent() {
  const sectionNames = ["about", "resume", "skills", "projects", "blogs", "testimonials", "experience", "education", "certificates", "services"];
  const requests = [
    get("/about"),
    getActiveResume(),
    getAll("/skills"),
    getAll("/projects"),
    getAll("/blogs"),
    getAll("/testimonials"),
    getAll("/experience"),
    getAll("/education"),
    getAll("/certificates"),
    getAll("/services"),
  ];
  return Promise.allSettled(requests).then((results) => {
    const content = {};
    const failedSections = [];
    results.forEach((result, index) => {
      const section = sectionNames[index];
      if (result.status === "fulfilled") content[section] = result.value;
      else {
        failedSections.push(section);
        content[section] = section === "about" || section === "resume" ? null : [];
      }
    });
    return { content, failedSections };
  });
}

export async function submitContact(payload, { timeoutMs = 30_000 } = {}) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  try {
    let response;
    try {
      response = await fetch(`${API_BASE_URL}/contact`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        signal: controller.signal,
      });
    } catch {
      if (controller.signal.aborted) {
        throw new Error("The request timed out. Please try again.");
      }
      throw new Error("Unable to reach the portfolio service. Please try again.");
    }

    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || "Unable to send your message.");
    return data;
  } finally {
    clearTimeout(timeout);
  }
}
