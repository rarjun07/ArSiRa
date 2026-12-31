import { useEffect, useRef, useState } from "react";
import * as pdfjs from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { getPdfCanvasMetrics, getPdfPageNumbers } from "./resumePdfLayout";

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

function PdfPage({ pdf, pageNumber, pageSize, onError }) {
  const pageRef = useRef(null);
  const canvasRef = useRef(null);
  const [pageWidth, setPageWidth] = useState(0);
  const [isNearViewport, setIsNearViewport] = useState(false);
  const [isRendered, setIsRendered] = useState(false);

  useEffect(() => {
    const element = pageRef.current;
    if (!element) return undefined;
    const updateWidth = () => setPageWidth(element.clientWidth);
    updateWidth();
    if (typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", updateWidth);
      return () => window.removeEventListener("resize", updateWidth);
    }
    const observer = new ResizeObserver(updateWidth);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const element = pageRef.current;
    if (!element) return undefined;
    if (typeof IntersectionObserver === "undefined") {
      setIsNearViewport(true);
      return undefined;
    }
    const observer = new IntersectionObserver(([entry]) => setIsNearViewport(entry.isIntersecting), { rootMargin: "800px 0px" });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!isNearViewport || pageWidth <= 0) return undefined;
    let cancelled = false;
    let page;
    let renderTask;
    const canvas = canvasRef.current;
    setIsRendered(false);

    async function renderPage() {
      try {
        page = await pdf.getPage(pageNumber);
        if (cancelled) return;
        const metrics = getPdfCanvasMetrics(pageSize.width, pageSize.height, pageWidth, window.devicePixelRatio);
        if (!metrics || !canvas) return;
        const viewport = page.getViewport({ scale: metrics.scale });
        canvas.width = metrics.canvasWidth;
        canvas.height = metrics.canvasHeight;
        canvas.style.width = `${metrics.cssWidth}px`;
        canvas.style.height = `${metrics.cssHeight}px`;
        renderTask = page.render({
          canvas,
          viewport,
          transform: metrics.outputScale === 1 ? null : [metrics.outputScale, 0, 0, metrics.outputScale, 0, 0],
        });
        await renderTask.promise;
        if (!cancelled) setIsRendered(true);
      } catch (error) {
        if (!cancelled && error?.name !== "RenderingCancelledException") onError(error);
      }
    }

    void renderPage();
    return () => {
      cancelled = true;
      renderTask?.cancel();
      page?.cleanup();
      if (canvas) {
        canvas.width = 0;
        canvas.height = 0;
      }
    };
  }, [isNearViewport, pageNumber, pageSize, pageWidth, pdf, onError]);

  return <article className="resume-pdf-page" ref={pageRef} style={{ aspectRatio: `${pageSize.width} / ${pageSize.height}` }} aria-label={`Resume page ${pageNumber}`}>
    {!isRendered && isNearViewport && <span className="resume-page-render-status" role="status">Rendering page {pageNumber}…</span>}
    <canvas className="resume-pdf-canvas" ref={canvasRef} aria-label={`Resume page ${pageNumber}`} role="img" />
  </article>;
}

export default function ResumePdfViewer({ url, onError }) {
  const stackRef = useRef(null);
  const [availableWidth, setAvailableWidth] = useState(0);
  const [pdf, setPdf] = useState(null);
  const [pageSizes, setPageSizes] = useState([]);
  const [isLoading, setIsLoading] = useState(true);

  useEffect(() => {
    const element = stackRef.current;
    if (!element) return undefined;
    const updateWidth = () => setAvailableWidth(element.clientWidth);
    updateWidth();
    if (typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", updateWidth);
      return () => window.removeEventListener("resize", updateWidth);
    }
    const observer = new ResizeObserver(updateWidth);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    let cancelled = false;
    let loadingTask;
    setPdf(null);
    setPageSizes([]);
    setIsLoading(true);
    async function loadDocument() {
      try {
        loadingTask = pdfjs.getDocument({ url });
        const document = await loadingTask.promise;
        const sizes = [];
        for (const pageNumber of getPdfPageNumbers(document.numPages)) {
          const page = await document.getPage(pageNumber);
          const viewport = page.getViewport({ scale: 1 });
          sizes.push({ width: viewport.width, height: viewport.height });
          page.cleanup();
        }
        if (!cancelled) {
          setPdf(document);
          setPageSizes(sizes);
          setIsLoading(false);
        }
      } catch (error) {
        if (!cancelled) onError(error);
      }
    }
    void loadDocument();
    return () => {
      cancelled = true;
      if (loadingTask) void loadingTask.destroy();
    };
  }, [onError, url]);

  return <div className="resume-document-stack" ref={stackRef}>
    {isLoading && <p className="resume-pdf-loading" role="status">Loading resume pages…</p>}
    {!isLoading && pdf && pageSizes.map((pageSize, index) => <PdfPage key={index + 1} pdf={pdf} pageNumber={index + 1} pageSize={pageSize} onError={onError} />)}
    {availableWidth === 0 && !isLoading && <p className="resume-pdf-loading" role="status">Preparing resume pages…</p>}
  </div>;
}
