import assert from "node:assert/strict";
import { test } from "node:test";
import { readFile } from "node:fs/promises";
import { getPdfCanvasMetrics, getPdfPageNumbers } from "../src/resumePdfLayout.js";

test("PDF pages are numbered in source order", () => {
  assert.deepEqual(getPdfPageNumbers(4), [1, 2, 3, 4]);
  assert.deepEqual(getPdfPageNumbers(0), []);
  assert.deepEqual(getPdfPageNumbers(-2), []);
});

test("PDF canvas dimensions keep the original aspect ratio at desktop, tablet, and mobile widths", () => {
  const pageWidth = 612;
  const pageHeight = 792;
  for (const availableWidth of [1100, 700, 340]) {
    const metrics = getPdfCanvasMetrics(pageWidth, pageHeight, availableWidth, 3);
    assert.equal(metrics.cssWidth, Math.min(900, availableWidth));
    assert.ok(Math.abs(metrics.cssWidth / metrics.cssHeight - pageWidth / pageHeight) < 1e-12);
    assert.equal(metrics.outputScale, 2);
    assert.ok(metrics.canvasWidth >= metrics.cssWidth);
    assert.ok(metrics.canvasHeight >= metrics.cssHeight);
  }
  assert.equal(getPdfCanvasMetrics(0, pageHeight, 340), null);
});

test("PDF page canvases render only near the viewport and release render resources", async () => {
  const source = await readFile(new URL("../src/ResumePdfViewer.jsx", import.meta.url), "utf8");
  const styles = await readFile(new URL("../src/styles.css", import.meta.url), "utf8");
  assert.match(source, /new IntersectionObserver\(.*rootMargin: "800px 0px"/);
  assert.match(source, /pageSizes\.map\(\(pageSize, index\)/);
  assert.match(source, /renderTask\?\.cancel\(\)/);
  assert.match(source, /canvas\.width = 0;\s*canvas\.height = 0;/);
  assert.match(source, /loadingTask\.destroy\(\)/);
  assert.match(styles, /\.resume-document-stack\s*\{[^}]*display:\s*grid/);
  assert.doesNotMatch(styles.match(/\.resume-viewer\s*\{([^}]*)\}/)?.[1] ?? "", /overflow|height/);
  assert.doesNotMatch(styles.match(/\.resume-pdf-page\s*\{([^}]*)\}/)?.[1] ?? "", /overflow/);
});
