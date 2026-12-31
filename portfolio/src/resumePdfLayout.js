export function getPdfPageNumbers(pageCount) {
  if (!Number.isInteger(pageCount) || pageCount < 1) return [];
  return Array.from({ length: pageCount }, (_, index) => index + 1);
}

export function getPdfCanvasMetrics(pageWidth, pageHeight, availableWidth, devicePixelRatio = 1) {
  if (![pageWidth, pageHeight, availableWidth].every(Number.isFinite) || pageWidth <= 0 || pageHeight <= 0 || availableWidth <= 0) {
    return null;
  }
  const cssWidth = Math.min(900, availableWidth);
  const scale = cssWidth / pageWidth;
  const outputScale = Math.min(2, Math.max(1, Number(devicePixelRatio) || 1));
  return {
    cssWidth,
    cssHeight: pageHeight * scale,
    scale,
    outputScale,
    canvasWidth: Math.ceil(cssWidth * outputScale),
    canvasHeight: Math.ceil(pageHeight * scale * outputScale),
  };
}
