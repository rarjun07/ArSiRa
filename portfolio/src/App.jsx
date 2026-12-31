import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { getAboutContent, getActiveResume, getPortfolioContent, resolveMediaUrl, RESUME_PDF_DOWNLOAD_URL, RESUME_PDF_URL, submitContact } from "./api";

const ResumePdfViewer = lazy(() => import("./ResumePdfViewer"));

const fallbackProjects = [
  { title: "Quiz Management Platform", type: "Product engineering", description: "A focused assessment workflow that keeps authoring, attempts, and results in one place.", color: "coral" },
  { title: "Insurance Management Platform", type: "Operations software", description: "A structured workspace for policies, claims, and the people responsible for them.", color: "blue" },
  { title: "AI Code Review Assistant", type: "Developer tooling", description: "Actionable review context for teams that want to move quickly without losing quality.", color: "gold" },
];

const fallbackSkills = [{ name: "Python", proficiency: 90 }, { name: "FastAPI", proficiency: 85 }, { name: "React", proficiency: 75 }, { name: "PostgreSQL", proficiency: 80 }, { name: "SQLAlchemy", proficiency: 82 }, { name: "Docker", proficiency: 70 }];
const fallbackBlogs = [{ title: "Building a CMS from first principles", excerpt: "A practical look at designing content models, APIs, and a calm admin workflow.", content: "A portfolio CMS becomes easier to maintain when content models, API contracts, and the admin workflow are designed together." }, { title: "Why small interfaces feel faster", excerpt: "A few notes on hierarchy, defaults, and making repeated work feel lighter.", content: "Clear hierarchy, sensible defaults, and fewer unnecessary decisions make repeated work feel faster and more focused." }];
const fallbackTestimonials = [{ name: "A thoughtful collaborator", quote: "The best technical work makes the next decision easier." }];
const fallbackExperience = [{ title: "Python Fullstack Developer Intern", company: "Independent project studio", start_date: "2026", end_date: "Present", description: "Building a CMS-powered portfolio with FastAPI, React, and PostgreSQL." }];
const fallbackCertificates = [
  { title: "iOS Mobile App Development", issuer: "MLSU Career Incubation Centre & Technical Solutions Hub (RUSA)", issue_date: "2025" },
  { title: "Python Programming", issuer: "Infosys", issue_date: "June 2025" },
  { title: "Database Management System", issuer: "Infosys", issue_date: "June 2025" },
  { title: "Python Using AI Workshop", issuer: "AI FOR TECHIES", issue_date: "May 2025" },
];

function Arrow() { return <span aria-hidden="true">↗</span>; }

export function HeroStatusCard({ isLoading }) {
  return <div className="visual-card visual-card-side"><span className="side-dot" /><span>{isLoading ? <>API<br />loading</> : <>Open to meaningful<br />opportunities</>}</span></div>;
}

export function PortfolioHeader({ isResumePage = false }) {
  const sectionHref = (section) => `${isResumePage ? "/" : ""}#${section}`;
  return <header className="site-header"><div className="site-header-inner"><a className="wordmark" href={sectionHref("top")}>AR<span>.</span></a><nav aria-label="Primary navigation"><a href={sectionHref("top")}>Home</a><a href={sectionHref("about")}>About</a><a href={sectionHref("skills")}>Skills</a><a href={sectionHref("services")}>Services</a><a href={sectionHref("journal")}>Journal</a><a href={sectionHref("experience")}>Experience</a><a href={sectionHref("education")}>Education</a><a href={sectionHref("certificates")}>Certificates</a><a href={sectionHref("work")}>Work</a><a href={sectionHref("contact")}>Contact</a></nav><a className="header-link" href={sectionHref("contact")}>Let&apos;s talk <Arrow /></a></div></header>;
}

export function getResumeDocumentUrls(value) {
  if (typeof value !== "string" || !value.trim()) return null;
  const source = value.trim();
  if (/^[a-z][a-z\d+.-]*:/i.test(source) && !/^https?:\/\//i.test(source)) return null;
  try {
    const url = new URL(resolveMediaUrl(source), typeof window === "undefined" ? "http://localhost" : window.location.origin);
    if (url.protocol !== "http:" && url.protocol !== "https:") return null;
    const driveId = url.hostname === "drive.google.com"
      ? url.pathname.match(/^\/file\/d\/([^/]+)/)?.[1] || url.searchParams.get("id")
      : null;
    if (driveId) {
      const id = encodeURIComponent(driveId);
      return {
        viewerUrl: RESUME_PDF_URL,
        downloadUrl: RESUME_PDF_DOWNLOAD_URL,
        fallbackUrl: `https://drive.google.com/file/d/${id}/view`,
      };
    }
    const activeResumePdf = url.pathname.endsWith("/resume/active.pdf");
    return {
      viewerUrl: url.href,
      downloadUrl: activeResumePdf ? `${url.href}?download=true` : url.href,
    };
  } catch {
    return null;
  }
}

export function HeroResumeActions({ resumeUrl }) {
  const urls = getResumeDocumentUrls(resumeUrl);
  return <div className="hero-resume-actions">{urls
    ? <><a className="button button-dark" href={urls.downloadUrl} download="resume.pdf">Download Resume <Arrow /></a><a className="button button-resume-view" href="/resume">View Resume <Arrow /></a></>
    : <a className="button button-dark" href="#contact">Contact me <Arrow /></a>}</div>;
}

export function ResumeViewer({ urls, failed, onError }) {
  if (failed) return <div className="resume-viewer-fallback" role="status"><p>The resume PDF could not be loaded from its configured source. You can open the original file in Google Drive.</p><div><a href={urls.fallbackUrl || urls.viewerUrl} target="_blank" rel="noopener noreferrer">Open PDF in a new tab</a><a href={urls.downloadUrl} download="resume.pdf">Download Resume</a></div></div>;
  return <Suspense fallback={<p className="resume-pdf-loading" role="status">Loading PDF viewer…</p>}><ResumePdfViewer url={urls.viewerUrl} onError={onError} /></Suspense>;
}

export function ResumePage({ resumeUrl, isLoading = false, unavailable = false, notPublished = false }) {
  const [viewerFailed, setViewerFailed] = useState(false);
  const urls = getResumeDocumentUrls(resumeUrl);
  useEffect(() => {
    const previousTitle = document.title;
    const description = document.querySelector('meta[name="description"]');
    const previousDescription = description?.content;
    document.title = "My Resume | Arjun Sair";
    if (description) description.content = "View or download Arjun Sair’s resume and professional experience.";
    return () => {
      document.title = previousTitle;
      if (description && previousDescription !== undefined) description.content = previousDescription;
    };
  }, []);
  return <div className="site-shell resume-site-shell"><PortfolioHeader isResumePage /><main id="resume" className="resume-page"><div className="resume-page-heading"><div><p className="eyebrow">Arjun Sair · Python Fullstack Developer</p><h1>My Resume</h1></div><a className="text-link" href="/">Back to Portfolio <Arrow /></a></div>{isLoading ? <p className="resume-state" role="status">Loading resume…</p> : urls ? <><div className="resume-page-actions"><a className="button button-dark" href={urls.downloadUrl} download="resume.pdf">Download Resume <Arrow /></a><a className="button button-resume-view" href={urls.viewerUrl} target="_blank" rel="noopener noreferrer">Open PDF in a new tab <Arrow /></a></div><div className="resume-viewer" data-resume-url={urls.viewerUrl}><ResumeViewer urls={urls} failed={viewerFailed} onError={() => setViewerFailed(true)} /></div></> : <div className="resume-state" role="status">{unavailable ? "The resume could not be loaded right now. Please return later." : notPublished ? "The resume is not currently published." : typeof resumeUrl === "string" && resumeUrl.trim() ? "The configured resume URL is invalid. Please return to the portfolio." : "A resume PDF has not been added yet."}</div>}</main><footer className="site-footer"><span>© 2026 Arjun Singh</span><span>Content managed with Portfolio CMS.</span><a href="/">Back to Portfolio ↑</a></footer></div>;
}

function ContactIcon({ type }) {
  const symbols = { email: "@", phone: "☎", whatsapp: "◉", linkedin: "in", github: "GH" };
  return <span className={`contact-icon contact-icon-${type}`} aria-hidden="true">{symbols[type]}</span>;
}

export function ContactDetails({ about }) {
  const whatsappDigits = about.whatsapp_number?.replace(/\D/g, "");
  const linkedinUrl = safeHttpsUrl(about.linkedin_url);
  const githubUrl = safeHttpsUrl(about.github_url);
  const hasDetails = about.email || about.phone_number || whatsappDigits || linkedinUrl || githubUrl;
  if (!hasDetails) return null;
  const whatsappHref = whatsappDigits ? `https://wa.me/${whatsappDigits}` : "";
  return <div className="contact-details">
    {about.email && <a href={`mailto:${about.email}`}><ContactIcon type="email" /><span className="contact-value"><span>Email</span>{about.email}</span></a>}
    {about.phone_number && <a href={`tel:${about.phone_number}`}><ContactIcon type="phone" /><span className="contact-value"><span>Phone</span>{about.phone_number}</span></a>}
    {whatsappDigits && <a href={whatsappHref} target="_blank" rel="noopener noreferrer"><ContactIcon type="whatsapp" /><span className="contact-value"><span>WhatsApp</span>{about.whatsapp_number}</span></a>}
    {linkedinUrl && <a href={linkedinUrl} target="_blank" rel="noopener noreferrer"><ContactIcon type="linkedin" /><span className="contact-value"><span>LinkedIn</span>View profile <Arrow /></span></a>}
    {githubUrl && <a href={githubUrl} target="_blank" rel="noopener noreferrer"><ContactIcon type="github" /><span className="contact-value"><span>GitHub</span>View repositories <Arrow /></span></a>}
  </div>;
}

export function HeroContactDetails({ about }) {
  const githubUrl = safeHttpsUrl(about.github_url);
  const linkedinUrl = safeHttpsUrl(about.linkedin_url);
  const resumeUrl = about.resume_url ? resolveMediaUrl(about.resume_url) : "";
  return <div className="hero-contact"><div className="hero-contact-row">{about.location && <span><b aria-hidden="true">⌖</b>{about.location}</span>}{about.email && <a href={`mailto:${about.email}`}><b aria-hidden="true">✉</b>{about.email}</a>}</div><div className="hero-socials">{githubUrl && <a className="hero-social github" href={githubUrl} target="_blank" rel="noopener noreferrer" aria-label="GitHub">GH</a>}{linkedinUrl && <a className="hero-social linkedin" href={linkedinUrl} target="_blank" rel="noopener noreferrer" aria-label="LinkedIn">in</a>}{resumeUrl && <a className="hero-social resume" href={resumeUrl} target="_blank" rel="noopener noreferrer" aria-label="Resume">PDF</a>}{about.email && <a className="hero-social email" href={`mailto:${about.email}`} aria-label="Email">✉</a>}</div></div>;
}

export function ContactForm() {
  const [form, setForm] = useState({ name: "", email: "", subject: "", message: "" });
  const [status, setStatus] = useState({ type: "", text: "" });
  const [isSubmitting, setIsSubmitting] = useState(false);
  const submitAction = useRef(null);
  if (submitAction.current === null) {
    submitAction.current = createContactSubmitAction({
      send: submitContact,
      setForm,
      setStatus,
      setIsSubmitting,
    });
  }
  function update(event) { setForm({ ...form, [event.target.name]: event.target.value }); }
  function submit(event) { event.preventDefault(); void submitAction.current(form); }
  return <form className="contact-form" onSubmit={submit}><div className="contact-fields"><label><span>Name</span><input name="name" required minLength="2" value={form.name} onChange={update} /></label><label><span>Email</span><input name="email" type="email" required value={form.email} onChange={update} /></label></div><label><span>Subject</span><input name="subject" required minLength="2" value={form.subject} onChange={update} /></label><label><span>Message</span><textarea name="message" required minLength="10" rows="5" value={form.message} onChange={update} /></label><div className="contact-form-footer"><button className="button button-dark" disabled={isSubmitting} type="submit">{isSubmitting ? "Sending..." : "Send message"} <Arrow /></button>{status.text && <p className={status.type === "success" ? "form-success" : "form-error"} role="status">{status.text}</p>}</div></form>;
}

export function createContactSubmitAction({ send, setForm, setStatus, setIsSubmitting }) {
  let pending = false;
  return async (payload) => {
    if (pending) return false;
    pending = true;
    setStatus({ type: "", text: "" });
    setIsSubmitting(true);
    try {
      const result = await send(payload);
      setStatus({
        type: "success",
        text: result?.detail || "Your message has been sent. Thank you.",
      });
      setForm({ name: "", email: "", subject: "", message: "" });
      return true;
    } catch (error) {
      setStatus({
        type: "error",
        text: error?.message || "Unable to send your message. Please try again.",
      });
      return false;
    } finally {
      pending = false;
      setIsSubmitting(false);
    }
  };
}

function safeProjectUrl(value) {
  if (typeof value !== "string" || !value.trim()) return null;
  try {
    const url = new URL(value.trim());
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : null;
  } catch {
    return null;
  }
}

function safeHttpsUrl(value) {
  const url = safeProjectUrl(value);
  return url?.startsWith("https://") ? url : null;
}

export function ProjectCard({ project, index }) {
  const [failedImageUrl, setFailedImageUrl] = useState("");
  const liveUrl = safeProjectUrl(project.live_url);
  const repositoryUrl = safeProjectUrl(project.repo_url);
  const imageValue = typeof project.image_url === "string" ? project.image_url.trim() : "";
  const imageUrl = imageValue ? resolveMediaUrl(imageValue) : "";
  return <article className={`project-card ${project.color}`}><div className="project-number">0{index + 1}</div><div className="project-details"><p className="project-type">{project.type}</p><h3>{project.title}</h3><p>{project.description}</p><div className="project-links">{liveUrl && <a href={liveUrl} target="_blank" rel="noopener noreferrer" aria-label={`View live ${project.title}`}>View project <Arrow /></a>}{repositoryUrl && <a className="source-link" href={repositoryUrl} target="_blank" rel="noopener noreferrer" aria-label={`View source code for ${project.title}`}>View source <Arrow /></a>}{!liveUrl && !repositoryUrl && <span className="project-link-muted">Project links are not available.</span>}</div></div><ProjectVisual imageUrl={imageUrl} imageFailed={Boolean(imageUrl) && failedImageUrl === imageUrl} title={project.title} onImageError={() => setFailedImageUrl(imageUrl)} /></article>;
}

export function ProjectVisual({ imageUrl, imageFailed, title, onImageError }) {
  if (!imageUrl || imageFailed) return <div className="project-shape" />;
  return <img className="project-image" src={imageUrl} alt={`${title} image`} loading="lazy" decoding="async" onError={onImageError} />;
}

export function PortfolioFooter() {
  return <footer className="site-footer"><span>© 2026 Arjun Singh</span><span>Content managed with Portfolio CMS.</span><a href="#top">Back to top ↑</a></footer>;
}

export function ContactSection({ about }) {
  return <section className="contact-section" id="contact"><div className="contact-heading"><p className="eyebrow">Have a project in mind?</p><h2>Let&apos;s make<br /><em>something useful.</em></h2><ContactDetails about={about} /></div><ContactForm /></section>;
}

function PortfolioHome() {
  const [content, setContent] = useState({ about: null, skills: [], projects: [], blogs: [], testimonials: [], experience: [], education: [], certificates: [], services: [] });
  const [failedSections, setFailedSections] = useState([]);
  const [isLoading, setIsLoading] = useState(true);
  const [expandedBlog, setExpandedBlog] = useState("");

  useEffect(() => {
    getPortfolioContent()
      .then((result) => {
        setContent(result.content);
        setFailedSections(result.failedSections);
      })
      .finally(() => setIsLoading(false));
  }, []);

  const about = content.about || { headline: "Useful software, carefully built.", summary: "I design and build dependable web products with Python, FastAPI, React, and PostgreSQL.", bio: "Good software should feel considered. I work across backend systems and frontend interfaces, bringing structure to the data and a human rhythm to the experience." };
  const featuredProjects = content.projects.length ? content.projects.map((project, index) => ({ ...project, type: project.tech_stack?.slice(0, 2).join(" / ") || "Product engineering", description: project.summary, color: ["coral", "blue", "gold"][index % 3] })) : fallbackProjects;
  const skills = content.skills.length ? content.skills.map((skill) => ({ name: skill.name, proficiency: skill.proficiency ?? 0 })) : fallbackSkills;
  const blogs = content.blogs.length ? content.blogs : fallbackBlogs;
  const testimonials = content.testimonials.length ? content.testimonials : fallbackTestimonials;
  const experience = content.experience.length ? content.experience : fallbackExperience;
  const education = content.education;
  const certificates = content.certificates.length ? content.certificates.filter((certificate) => certificate.is_published !== false) : fallbackCertificates;
  const services = content.services;
  const resumeUrl = content.resume?.configured
    ? content.resume.is_published ? resolveMediaUrl(content.resume.file_url || "") : ""
    : content.resume && about.resume_url ? resolveMediaUrl(about.resume_url) : "";

  return <div className="site-shell">
    <PortfolioHeader />
    <main id="top">
      <section className="hero-section"><div className="hero-copy"><p className="eyebrow">About me</p><h1>{about.headline || "Useful software, carefully built."}</h1><p className="hero-description">{about.summary}</p><HeroContactDetails about={about} /><div className="hero-actions"><HeroResumeActions resumeUrl={resumeUrl} /><a className="text-link" href="#work">View my work <Arrow /></a></div></div><div className="hero-visual" aria-label="Profile photo and portfolio highlights"><div className="visual-grid" />{about.profile_image_url && <div className="profile-frame"><img className="hero-profile-image" src={resolveMediaUrl(about.profile_image_url)} alt="Arjun Singh" onError={(event) => { event.currentTarget.style.display = "none"; }} /></div>}<div className="visual-card visual-card-main"><span className="card-label">CURRENTLY BUILDING</span><strong>Portfolio CMS</strong></div><HeroStatusCard isLoading={isLoading} /><div className="hero-stats"><div><strong>{Math.max(content.projects.length, 1)}+</strong><span>Projects</span></div><div><strong>{Math.max(experience.length, 1)}</strong><span>Internships</span></div><div><strong>M.Sc</strong><span>IT Graduate</span></div></div><div className="visual-orbit orbit-one" /><div className="visual-orbit orbit-two" /></div></section>
      <section className="signal-bar"><p>Based in India</p><span>✦</span><p>Open to meaningful problems</p><span>✦</span><p>2026 / Present</p></section>
      <section className="work-section" id="work"><div className="section-intro"><p className="eyebrow">Selected work</p><h2>Things I&apos;ve helped<br />make clearer.</h2><p>From internal tools to public-facing products, I like the part where complexity becomes a calm experience.</p></div><div className="project-list">{featuredProjects.map((project, index) => <ProjectCard key={project.id ?? project.slug ?? project.title} project={project} index={index} />)}</div></section>
      <section className="about-section" id="about"><div className="about-heading"><p className="eyebrow">A bit about me</p><h2>Building useful<br /><em>things with care.</em></h2><p className="about-lede">A Python developer focused on thoughtful backend systems, clear interfaces, and software that earns trust through the details.</p></div><div className="about-copy"><p>{about.bio || about.summary}</p><p>Right now, I&apos;m deepening my craft through a Python fullstack developer internship and building this CMS-powered portfolio one day at a time.</p><div className="about-facts"><div><span>Based in</span><strong>{about.location || "India"}</strong></div><div><span>Focus</span><strong>Python · FastAPI · React</strong></div><div><span>Education</span><strong>{education[0]?.degree || "M.Sc. in Information Technology"}</strong></div></div></div></section>
      <section className="skills-section" id="skills"><div className="section-intro"><p className="eyebrow">Skills and tools</p><h2>Built with<br /><em>careful tools.</em></h2></div><div className="skills-content"><p>The technologies I use to turn thoughtful ideas into reliable products.</p><div className="skill-meters">{skills.map((skill) => <div className="skill-meter" key={skill.name}><div className="skill-meter-label"><span>{skill.name}</span><span>{skill.proficiency}%</span></div><div className="skill-meter-track"><span style={{ width: `${skill.proficiency}%` }} /></div></div>)}</div></div></section>
      <ServicesSection services={services} isLoading={isLoading} unavailable={failedSections.includes("services")} />
      <section className="journal-section" id="journal"><div className="section-intro"><p className="eyebrow">From the journal</p><h2>Notes from<br /><em>the work.</em></h2></div><div className="journal-grid">{blogs.slice(0, 3).map((blog) => { const isExpanded = expandedBlog === blog.title; return <article className="journal-card" key={blog.title}><p className="project-type">{blog.tags?.[0] || "Building in public"}</p><h3>{blog.title}</h3><p>{blog.excerpt}</p>{isExpanded && <p className="journal-content">{blog.content || blog.excerpt}</p>}<button className="journal-read-more" type="button" onClick={() => setExpandedBlog(isExpanded ? "" : blog.title)}>{isExpanded ? "Show less" : "Read more"} <Arrow /></button></article>; })}</div></section>
      <section className="timeline-section" id="experience"><div className="section-intro"><p className="eyebrow">Experience</p><h2>A timeline<br /><em>in progress.</em></h2></div><div className="timeline-list">{experience.slice(0, 4).map((item) => <article className="timeline-item" key={`${item.company}-${item.title}`}><div className="timeline-date">{item.start_date}<br />{item.end_date || "Present"}</div><div><h3>{item.title}</h3><p className="timeline-company">{item.company}{item.location ? ` · ${item.location}` : ""}</p><p>{item.description}</p></div></article>)}</div></section>
      <section className="education-section" id="education"><div className="section-intro"><p className="eyebrow">Education</p><h2>The foundation<br /><em>behind the work.</em></h2></div><div className="education-list">{education.length ? education.map((item) => <article className="education-item" key={`${item.institution}-${item.degree}`}><div className="education-date">{item.start_date}<br />{item.end_date || "Present"}</div><div><h3>{item.degree}</h3><p className="education-institution">{item.institution}{item.field_of_study ? ` · ${item.field_of_study}` : ""}{item.location ? ` · ${item.location}` : ""}</p>{item.description && <p>{item.description}</p>}</div></article>) : <p className="education-empty" role={failedSections.includes("education") ? "status" : undefined}>{failedSections.includes("education") ? "Education details are temporarily unavailable." : "Education details can be added from Portfolio CMS."}</p>}</div></section>
      <section className="certificates-section" id="certificates"><div className="section-intro"><p className="eyebrow">Certificates</p><h2>Learning that<br /><em>keeps moving.</em></h2></div><div className="certificate-list">{certificates.map((certificate) => <article className="certificate-item" key={`${certificate.issuer}-${certificate.title}`}>{certificate.image_url && <img className="certificate-image" src={resolveMediaUrl(certificate.image_url)} alt={`${certificate.title} certificate`} onError={(event) => { event.currentTarget.style.display = "none"; }} />}<div className="certificate-date">{certificate.issue_date}</div><div><h3>{certificate.title}</h3><p>{certificate.issuer}</p>{certificate.description && <p className="certificate-description">{certificate.description}</p>}{certificate.credential_url && <a href={certificate.credential_url} target="_blank" rel="noreferrer">View credential <Arrow /></a>}</div></article>)}</div></section>
      <section className="testimonial-section"><p className="eyebrow">A good word</p><blockquote>“{testimonials[0].quote}”</blockquote><p className="quote-author">{testimonials[0].name}{testimonials[0].role ? ` · ${testimonials[0].role}` : ""}</p></section>
      <ContactSection about={about} />
    </main>
    <PortfolioFooter />
  </div>;
}

function ResumeRoute() {
  const [resume, setResume] = useState({ url: "", isLoading: true, unavailable: false, notPublished: false });
  useEffect(() => {
    let active = true;
    async function loadResume() {
      try {
        const dedicated = await getActiveResume();
        if (active && dedicated?.configured) {
          const fileUrl = dedicated.is_published ? dedicated.file_url || "" : "";
          setResume({
            url: fileUrl,
            isLoading: false,
            unavailable: Boolean(dedicated.is_published && !fileUrl),
            notPublished: !dedicated.is_published,
          });
          return;
        }
        if (!dedicated?.legacy_unsupported && dedicated?.configured !== false) {
          if (active) setResume({ url: "", isLoading: false, unavailable: true, notPublished: false });
          return;
        }
      } catch {
        if (active) setResume({ url: "", isLoading: false, unavailable: true, notPublished: false });
        return;
      }
      getAboutContent()
        .then((about) => { if (active) setResume({ url: about?.resume_url || "", isLoading: false, unavailable: false, notPublished: false }); })
        .catch(() => { if (active) setResume({ url: "", isLoading: false, unavailable: true, notPublished: false }); });
    }
    void loadResume();
    return () => { active = false; };
  }, []);
  return <ResumePage resumeUrl={resume.url} isLoading={resume.isLoading} unavailable={resume.unavailable} notPublished={resume.notPublished} />;
}

export default function App() {
  const path = typeof window === "undefined" ? "/" : window.location.pathname.replace(/\/+$/, "") || "/";
  return path === "/resume" ? <ResumeRoute /> : <PortfolioHome />;
}

export function ServicesSection({ services, isLoading, unavailable }) {
  return <section className="services-section" id="services" aria-labelledby="services-heading"><div className="section-intro"><p className="eyebrow">Services</p><h2 id="services-heading">Ways I can<br /><em>help your team.</em></h2></div><div className="services-list">{isLoading ? <p className="services-state" role="status">Loading services…</p> : unavailable ? <p className="services-state" role="status">Services are temporarily unavailable.</p> : services.length === 0 ? <p className="services-state">No published services are available right now.</p> : services.map((service) => <article className="service-card" key={service.id ?? service.slug}>{service.icon_url && <img className="service-icon" src={resolveMediaUrl(service.icon_url)} alt="" loading="lazy" />}<h3>{service.title}</h3>{service.summary && <p className="service-summary">{service.summary}</p>}{service.description && <p className="service-description">{service.description}</p>}</article>)}</div></section>;
}
