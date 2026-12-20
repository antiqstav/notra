import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import * as pdfjsLib from "pdfjs-dist";
import { buildPdfFileUrl } from "../api/client";

pdfjsLib.GlobalWorkerOptions.workerSrc = new URL(
  "pdfjs-dist/build/pdf.worker.min.mjs",
  import.meta.url
).toString();

export interface ViewerTarget {
  documentId?: string;
  documentVersionId?: string;
  directUrl?: string;
  downloadUrl?: string;
  documentTitle: string;
  pageNumber: number;
  pageLabel: string | null;
  highlightQuery?: string;
}

const PDF_STOPWORDS = new Set([
  "a", "an", "and", "are", "as", "at", "be", "by", "did", "do", "does", "explain",
  "find", "for", "from", "how", "i", "in", "is", "it", "me", "my", "of", "on", "or",
  "show", "that", "the", "this", "to", "was", "we", "what", "when", "where", "which",
  "who", "why", "with", "about", "lecture", "notes", "page",
]);

function extractHighlightTerms(query?: string): string[] {
  if (!query) return [];
  const cleaned = query.trim().replace(/^"|"$/g, "").trim().toLowerCase();
  if (!cleaned) return [];
  const raw = cleaned.match(/[a-z0-9_]+(?:\([^)]*\))?|[a-z0-9_]+/g) || [];
  const filtered = raw.filter((t) => t.length >= 2 && !PDF_STOPWORDS.has(t));
  return Array.from(new Set(filtered.length > 0 ? filtered : [cleaned]));
}

interface PdfPageCanvasProps {
  pdfDoc: pdfjsLib.PDFDocumentProxy;
  pageNum: number;
  scale: number;
  defaultWidth: number;
  defaultHeight: number;
  forceRender: boolean;
  highlightQuery?: string;
  scrollContainer: HTMLDivElement | null;
  registerPageRef: (pageNum: number, el: HTMLDivElement | null) => void;
}

function PdfPageCanvas({
  pdfDoc,
  pageNum,
  scale,
  defaultWidth,
  defaultHeight,
  forceRender,
  highlightQuery,
  scrollContainer,
  registerPageRef,
}: PdfPageCanvasProps) {
  const slotRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const textLayerRef = useRef<HTMLDivElement | null>(null);
  const [shouldRender, setShouldRender] = useState<boolean>(forceRender);
  const [dims, setDims] = useState<{ w: number; h: number }>({
    w: defaultWidth,
    h: defaultHeight,
  });

  useEffect(() => {
    if (forceRender) setShouldRender(true);
  }, [forceRender]);

  useEffect(() => {
    const el = slotRef.current;
    if (!el || !scrollContainer) return;
    const obs = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) setShouldRender(true);
        }
      },
      { root: scrollContainer, rootMargin: "900px 0px 900px 0px", threshold: 0.01 }
    );
    obs.observe(el);
    return () => obs.disconnect();
  }, [scrollContainer]);

  useEffect(() => {
    if (!shouldRender) return;
    let cancelled = false;
    let renderTask: pdfjsLib.RenderTask | null = null;
    let textLayerInstance: pdfjsLib.TextLayer | null = null;

    pdfDoc.getPage(pageNum).then(async (page) => {
      if (cancelled || !canvasRef.current) return;
      const viewport = page.getViewport({ scale });
      setDims({ w: Math.round(viewport.width), h: Math.round(viewport.height) });

      const canvas = canvasRef.current;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;

      canvas.height = viewport.height;
      canvas.width = viewport.width;

      renderTask = page.render({ canvasContext: ctx, viewport });
      try {
        await renderTask.promise;
      } catch {
        return;
      }
      if (cancelled) return;

      const textContent = await page.getTextContent();
      if (cancelled) return;

      if (highlightQuery) {
        const terms = extractHighlightTerms(highlightQuery);
        const phrase = highlightQuery.trim().replace(/^"|"$/g, "").trim().toLowerCase();
        if (terms.length > 0 || phrase) {
          const styles = getComputedStyle(document.documentElement);
          const fill = styles.getPropertyValue("--highlight-fill").trim() || "rgba(16, 185, 129, 0.34)";
          const stroke = styles.getPropertyValue("--highlight-stroke").trim() || "rgba(16, 185, 129, 0.75)";
          ctx.save();
          ctx.fillStyle = fill;
          ctx.strokeStyle = stroke;
          ctx.lineWidth = 1.25;

          for (const rawItem of textContent.items) {
            if (!("str" in rawItem) || !rawItem.str) continue;
            const low = rawItem.str.toLowerCase();
            const hit = (phrase && low.includes(phrase)) || terms.some((t) => low.includes(t));
            if (!hit) continue;

            const tx = pdfjsLib.Util.transform(viewport.transform, rawItem.transform);
            const fontHeight = Math.hypot(tx[2], tx[3]) || 12;
            const width = (rawItem.width || 0) * viewport.scale;
            const x = tx[4];
            const y = tx[5] - fontHeight * 0.85;
            if (width > 0) {
              ctx.fillRect(x - 2, y, width + 4, fontHeight * 1.15);
              ctx.strokeRect(x - 2, y, width + 4, fontHeight * 1.15);
            }
          }
          ctx.restore();
        }
      }

      if (textLayerRef.current) {
        textLayerRef.current.innerHTML = "";
        textLayerRef.current.style.setProperty("--scale-factor", String(viewport.scale));
        try {
          textLayerInstance = new pdfjsLib.TextLayer({
            textContentSource: textContent,
            container: textLayerRef.current,
            viewport,
          });
          await textLayerInstance.render();
        } catch {
          // ignore cancelled render
        }
      }
    });

    return () => {
      cancelled = true;
      if (renderTask) renderTask.cancel();
      if (textLayerInstance) textLayerInstance.cancel();
    };
  }, [shouldRender, pdfDoc, pageNum, scale, highlightQuery]);

  return (
    <div
      className="pdf-page-slot"
      data-page-num={pageNum}
      ref={(el) => {
        slotRef.current = el;
        registerPageRef(pageNum, el);
      }}
    >
      <div className="pdf-page-frame" style={{ width: `${dims.w}px`, minHeight: `${dims.h}px` }}>
        <canvas ref={canvasRef} />
        <div ref={textLayerRef} className="pdf-text-layer" />
      </div>
      <div className="pdf-page-caption">Page {pageNum}</div>
    </div>
  );
}

interface PdfViewerProps {
  target: ViewerTarget | null;
  backLabel?: string;
  onClose: () => void;
  onPageChange?: (pageNum: number) => void;
}

export function PdfViewer({
  target,
  backLabel = "← Back to search",
  onClose,
  onPageChange,
}: PdfViewerProps) {
  const scrollWrapRef = useRef<HTMLDivElement | null>(null);
  const pageRefs = useRef<Map<number, HTMLDivElement>>(new Map());
  const naturalWidthRef = useRef<number>(612);

  const [pdfDoc, setPdfDoc] = useState<pdfjsLib.PDFDocumentProxy | null>(null);
  const [pageDims, setPageDims] = useState<{ w: number; h: number }>({ w: 826, h: 1069 });
  const [currentPage, setCurrentPage] = useState<number>(1);
  const [pageInput, setPageInput] = useState<string>("1");
  const [editingPage, setEditingPage] = useState<boolean>(false);
  const [numPages, setNumPages] = useState<number>(0);
  const [scale, setScale] = useState<number>(1.35);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const sourceKey = target
    ? target.directUrl || `${target.documentId}-${target.documentVersionId}`
    : "";

  const pdfUrl = target
    ? target.directUrl ||
      (target.documentId && target.documentVersionId
        ? buildPdfFileUrl(target.documentId, target.documentVersionId)
        : "")
    : "";

  const downloadHref = target
    ? target.downloadUrl ||
      (target.documentId && target.documentVersionId
        ? buildPdfFileUrl(target.documentId, target.documentVersionId, true)
        : target.directUrl || "")
    : "";

  const registerPageRef = (pageNum: number, el: HTMLDivElement | null) => {
    if (el) pageRefs.current.set(pageNum, el);
    else pageRefs.current.delete(pageNum);
  };

  const scrollToPage = useCallback(
    (pageNum: number) => {
      if (numPages === 0) return;
      const clamped = Math.min(Math.max(1, pageNum), numPages);
      setCurrentPage(clamped);
      setPageInput(String(clamped));
      const el = pageRefs.current.get(clamped);
      if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
    },
    [numPages]
  );

  const handleFitToWidth = useCallback(() => {
    const containerW = scrollWrapRef.current?.clientWidth || 900;
    const natW = naturalWidthRef.current || 612;
    const fit = Math.min(2.2, Math.max(0.65, +((containerW - 56) / natW).toFixed(2)));
    setScale(fit);
  }, []);

  useEffect(() => {
    if (!target || !pdfUrl) {
      setPdfDoc(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    setCurrentPage(target.pageNumber);
    setPageInput(String(target.pageNumber));
    pageRefs.current.clear();

    const loadingTask = pdfjsLib.getDocument({ url: pdfUrl });
    loadingTask.promise
      .then(async (doc) => {
        if (cancelled) return;
        let nextScale = 1.35;
        try {
          const first = await doc.getPage(1);
          const unscaled = first.getViewport({ scale: 1 });
          naturalWidthRef.current = unscaled.width || 612;
          const containerW = scrollWrapRef.current?.clientWidth || 0;
          if (containerW > 200 && unscaled.width * nextScale > containerW - 44) {
            nextScale = Math.min(1.35, Math.max(0.7, +((containerW - 56) / unscaled.width).toFixed(2)));
          }
          const vp = first.getViewport({ scale: nextScale });
          if (!cancelled) {
            setScale(nextScale);
            setPageDims({ w: Math.round(vp.width), h: Math.round(vp.height) });
          }
        } catch {
          // ignore
        }
        if (cancelled) return;
        setPdfDoc(doc);
        setNumPages(doc.numPages);
        setLoading(false);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err?.message || "Failed to load PDF.");
        setLoading(false);
      });

    return () => {
      cancelled = true;
      loadingTask.destroy();
    };
  }, [sourceKey, pdfUrl]);

  useEffect(() => {
    if (!target || loading || numPages === 0) return;
    const clamped = Math.min(Math.max(1, target.pageNumber), numPages);
    setCurrentPage(clamped);
    setPageInput(String(clamped));
    const timer = window.setTimeout(() => {
      const el = pageRefs.current.get(clamped);
      if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
    }, 100);
    return () => window.clearTimeout(timer);
  }, [sourceKey, target?.pageNumber, loading, numPages]);

  useEffect(() => {
    const container = scrollWrapRef.current;
    if (!container || numPages === 0) return;

    const observer = new IntersectionObserver(
      (entries) => {
        let bestPage = currentPage;
        let bestRatio = 0;
        for (const entry of entries) {
          if (entry.isIntersecting && entry.intersectionRatio > bestRatio) {
            bestRatio = entry.intersectionRatio;
            const num = Number((entry.target as HTMLElement).dataset.pageNum);
            if (!Number.isNaN(num)) bestPage = num;
          }
        }
        if (bestRatio > 0) setCurrentPage(bestPage);
      },
      { root: container, threshold: [0.25, 0.5, 0.75] }
    );

    for (const el of pageRefs.current.values()) {
      observer.observe(el);
    }
    return () => observer.disconnect();
  }, [numPages, loading]);

  useEffect(() => {
    if (!editingPage) {
      setPageInput(String(currentPage));
    }
    onPageChange?.(currentPage);
  }, [currentPage, editingPage, onPageChange]);

  function handleJumpSubmit(e: FormEvent) {
    e.preventDefault();
    const parsed = parseInt(pageInput, 10);
    setEditingPage(false);
    if (!Number.isNaN(parsed)) {
      scrollToPage(parsed);
    } else {
      setPageInput(String(currentPage));
    }
  }

  if (!target) return null;

  const labelDiffers =
    target.pageLabel &&
    target.pageLabel !== String(target.pageNumber) &&
    currentPage === target.pageNumber;

  return (
    <div className="viewer-panel">
      <div className="viewer-header">
        <div className="viewer-header-left">
          <button type="button" className="back-pill-btn" onClick={onClose}>
            {backLabel}
          </button>
          <div className="viewer-title-wrap">
            <div className="viewer-title">{target.documentTitle}</div>
            <div className="viewer-meta">
              <form className="page-jump-form" onSubmit={handleJumpSubmit}>
                <button
                  type="button"
                  className="page-step-btn"
                  disabled={numPages === 0 || currentPage <= 1}
                  onClick={() => scrollToPage(currentPage - 1)}
                  aria-label="Previous page"
                  title="Previous page"
                >
                  ‹
                </button>
                <span>Page</span>
                <input
                  className="page-jump-input"
                  value={pageInput}
                  onFocus={(e) => {
                    setEditingPage(true);
                    e.currentTarget.select();
                  }}
                  onChange={(e) => setPageInput(e.target.value.replace(/[^0-9]/g, ""))}
                  onBlur={() => {
                    const parsed = parseInt(pageInput, 10);
                    setEditingPage(false);
                    if (!Number.isNaN(parsed) && parsed !== currentPage) {
                      scrollToPage(parsed);
                    } else {
                      setPageInput(String(currentPage));
                    }
                  }}
                  aria-label="Jump to page number"
                  title="Type a page number and press Enter"
                />
                <span>
                  of {numPages || "—"}
                  {labelDiffers ? ` (${target.pageLabel})` : ""}
                </span>
                <button
                  type="button"
                  className="page-step-btn"
                  disabled={numPages === 0 || currentPage >= numPages}
                  onClick={() => scrollToPage(currentPage + 1)}
                  aria-label="Next page"
                  title="Next page"
                >
                  ›
                </button>
              </form>
            </div>
          </div>
        </div>
        <div className="viewer-controls">
          <button
            type="button"
            className="btn-ghost-sm"
            onClick={() => setScale((s) => Math.max(0.65, +(s - 0.15).toFixed(2)))}
            aria-label="Zoom out"
          >
            −
          </button>
          <button
            type="button"
            className="btn-ghost-sm zoom-readout"
            onClick={() => setScale(1.35)}
            title="Reset zoom to 135%"
          >
            {Math.round(scale * 100)}%
          </button>
          <button
            type="button"
            className="btn-ghost-sm"
            onClick={() => setScale((s) => Math.min(2.2, +(s + 0.15).toFixed(2)))}
            aria-label="Zoom in"
          >
            +
          </button>
          <button
            type="button"
            className="btn-ghost-sm"
            onClick={handleFitToWidth}
            title="Fit page to window width"
          >
            Fit
          </button>
          {downloadHref && (
            <a className="download-link viewer-download-link" href={downloadHref} download>
              Download
            </a>
          )}
        </div>
      </div>

      <div className="viewer-canvas-wrap" ref={scrollWrapRef}>
        {loading && <div className="muted">Loading PDF...</div>}
        {error && <div className="error-banner">{error}</div>}
        {pdfDoc && (
          <div className="pdf-scroll-stack">
            {Array.from({ length: numPages }, (_, i) => i + 1).map((pageNum) => (
              <PdfPageCanvas
                key={`${sourceKey}-${pageNum}`}
                pdfDoc={pdfDoc}
                pageNum={pageNum}
                scale={scale}
                defaultWidth={pageDims.w}
                defaultHeight={pageDims.h}
                forceRender={
                  Math.abs(pageNum - target.pageNumber) <= 1 ||
                  Math.abs(pageNum - currentPage) <= 1
                }
                highlightQuery={pageNum === target.pageNumber ? target.highlightQuery : undefined}
                scrollContainer={scrollWrapRef.current}
                registerPageRef={registerPageRef}
              />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
