import { FormEvent, useEffect, useRef, useState } from "react";
import * as pdfjsLib from "pdfjs-dist";
import { buildPdfFileUrl, getRelatedPages, getVersionPages } from "../api/client";
import { ExtractedPageContent, RelatedPageItem } from "../types";

pdfjsLib.GlobalWorkerOptions.workerSrc = new URL(
  "pdfjs-dist/build/pdf.worker.min.mjs",
  import.meta.url
).toString();

export interface ViewerTarget {
  documentId: string;
  documentVersionId: string;
  documentTitle: string;
  sourceFormat?: string;
  pageNumber: number;
  pageLabel: string | null;
  excerpt: string;
  headingContext: string | null;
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

  // Lazy-render when page approaches the viewport (supports 400+ page textbooks smoothly)
  useEffect(() => {
    const el = slotRef.current;
    if (!el || !scrollContainer) return;
    const obs = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            setShouldRender(true);
          }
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

      // 1. Draw emerald highlight rectangles for matched query / Cmd+F term
      if (highlightQuery) {
        const terms = extractHighlightTerms(highlightQuery);
        const phrase = highlightQuery.trim().replace(/^"|"$/g, "").trim().toLowerCase();
        if (terms.length > 0 || phrase) {
          ctx.save();
          ctx.fillStyle = "rgba(16, 185, 129, 0.34)";
          ctx.strokeStyle = "rgba(16, 185, 129, 0.75)";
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

      // 2. Render transparent selectable text layer for drag-select & Cmd+C copy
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
          // Ignore cancelled text layer renders on rapid zoom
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
      <div
        className="pdf-page-frame"
        style={{ width: `${dims.w}px`, minHeight: `${dims.h}px` }}
      >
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
  isPinned: boolean;
  onTogglePinCurrent: (pageNumber: number) => void;
  onOpenRelated: (item: RelatedPageItem) => void;
  onClose: () => void;
}

export function PdfViewer({
  target,
  backLabel = "← Back to search",
  isPinned,
  onTogglePinCurrent,
  onOpenRelated,
  onClose,
}: PdfViewerProps) {
  const scrollWrapRef = useRef<HTMLDivElement | null>(null);
  const pageRefs = useRef<Map<number, HTMLDivElement>>(new Map());
  const findInputRef = useRef<HTMLInputElement | null>(null);

  const [pdfDoc, setPdfDoc] = useState<pdfjsLib.PDFDocumentProxy | null>(null);
  const [pageDims, setPageDims] = useState<{ w: number; h: number }>({ w: 826, h: 1069 });
  const [textPages, setTextPages] = useState<ExtractedPageContent[]>([]);
  const [related, setRelated] = useState<RelatedPageItem[]>([]);
  const [currentPage, setCurrentPage] = useState<number>(1);
  const [numPages, setNumPages] = useState<number>(0);
  const [scale, setScale] = useState<number>(1.35);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  // In-document Find (Cmd + F)
  const [findOpen, setFindOpen] = useState(false);
  const [findTerm, setFindTerm] = useState("");
  const [findMatches, setFindMatches] = useState<number[]>([]);
  const [findIdx, setFindIdx] = useState(0);

  const isPdf = !target?.sourceFormat || target.sourceFormat === "pdf";

  const registerPageRef = (pageNum: number, el: HTMLDivElement | null) => {
    if (el) {
      pageRefs.current.set(pageNum, el);
    } else {
      pageRefs.current.delete(pageNum);
    }
  };

  // Intercept Cmd+F / Ctrl+F while viewer is open for instant in-document find
  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "f") {
        e.preventDefault();
        setFindOpen(true);
        window.setTimeout(() => findInputRef.current?.focus(), 20);
      } else if (e.key === "Escape" && findOpen) {
        e.stopPropagation();
        setFindOpen(false);
        setFindTerm("");
        setFindMatches([]);
      }
    }
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [findOpen]);

  useEffect(() => {
    if (!target) {
      setPdfDoc(null);
      setTextPages([]);
      setRelated([]);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    setCurrentPage(target.pageNumber);
    setFindMatches([]);
    pageRefs.current.clear();

    // Always fetch extracted text pages in background so Cmd+F is instant even on 300-page PDFs
    getVersionPages(target.documentId, target.documentVersionId)
      .then((pages) => {
        if (!cancelled) {
          setTextPages(pages);
          if (!isPdf) {
            setNumPages(pages.length);
            setLoading(false);
          }
        }
      })
      .catch(() => {
        if (!cancelled && !isPdf) {
          setError("Failed to load note content.");
          setLoading(false);
        }
      });

    if (isPdf) {
      const url = buildPdfFileUrl(target.documentId, target.documentVersionId);
      const loadingTask = pdfjsLib.getDocument({ url });
      loadingTask.promise
        .then(async (doc) => {
          if (cancelled) return;
          try {
            const first = await doc.getPage(1);
            const vp = first.getViewport({ scale });
            if (!cancelled) setPageDims({ w: Math.round(vp.width), h: Math.round(vp.height) });
          } catch {
            // fallback to US Letter default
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
    } else {
      setPdfDoc(null);
      return () => {
        cancelled = true;
      };
    }
  }, [target?.documentId, target?.documentVersionId, isPdf]);

  // Smoothly scroll to the cited target page once loaded
  useEffect(() => {
    if (!target || loading || numPages === 0) return;
    const clamped = Math.min(Math.max(1, target.pageNumber), numPages);
    setCurrentPage(clamped);

    const timer = window.setTimeout(() => {
      const el = pageRefs.current.get(clamped);
      if (el) {
        el.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    }, 100);
    return () => window.clearTimeout(timer);
  }, [target?.documentVersionId, target?.pageNumber, loading, numPages]);

  // Update active page indicator as user scrolls smoothly through the document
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
        if (bestRatio > 0) {
          setCurrentPage(bestPage);
        }
      },
      { root: container, threshold: [0.25, 0.5, 0.75] }
    );

    for (const el of pageRefs.current.values()) {
      observer.observe(el);
    }

    return () => observer.disconnect();
  }, [numPages, loading, isPdf]);

  // Fetch semantically related pages for the currently visible page
  useEffect(() => {
    if (!target) return;
    let cancelled = false;
    getRelatedPages(target.documentId, target.documentVersionId, Math.max(0, currentPage - 1))
      .then((items) => {
        if (!cancelled) setRelated(items);
      })
      .catch(() => {
        if (!cancelled) setRelated([]);
      });
    return () => {
      cancelled = true;
    };
  }, [target?.documentId, target?.documentVersionId, currentPage]);

  function scrollToPage(pageNum: number) {
    const el = pageRefs.current.get(pageNum);
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "start" });
      setCurrentPage(pageNum);
    }
  }

  function runInDocFind(term: string) {
    const needle = term.trim().toLowerCase();
    if (!needle) {
      setFindMatches([]);
      setFindIdx(0);
      return;
    }
    const matchedPages = textPages
      .filter((p) => p.canonical_text.toLowerCase().includes(needle))
      .map((p) => p.page_number);
    setFindMatches(matchedPages);
    setFindIdx(0);
    if (matchedPages.length > 0) {
      scrollToPage(matchedPages[0]);
    }
  }

  function handleFindSubmit(e: FormEvent) {
    e.preventDefault();
    if (findMatches.length > 0 && findTerm.trim()) {
      const next = (findIdx + 1) % findMatches.length;
      setFindIdx(next);
      scrollToPage(findMatches[next]);
    } else {
      runInDocFind(findTerm);
    }
  }

  if (!target) return null;

  const labelDiffers =
    target.pageLabel &&
    target.pageLabel !== String(target.pageNumber) &&
    currentPage === target.pageNumber;

  const activeHighlight = findOpen && findTerm.trim() ? findTerm.trim() : target.highlightQuery;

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
              {isPdf ? "Page" : target.sourceFormat === "pptx" ? "Slide" : "Section"} {currentPage} of{" "}
              {numPages || "—"}
              {labelDiffers ? ` (${target.pageLabel})` : ""}
            </div>
          </div>
        </div>
        <div className="viewer-controls">
          <button
            type="button"
            className={`btn-ghost-sm ${findOpen ? "active-ghost" : ""}`}
            onClick={() => {
              setFindOpen((v) => !v);
              window.setTimeout(() => findInputRef.current?.focus(), 20);
            }}
            title="Find in document (⌘F)"
          >
            ⌘F
          </button>
          <button
            type="button"
            className={`pin-btn ${isPinned ? "pinned" : ""}`}
            onClick={() => onTogglePinCurrent(currentPage)}
            title={isPinned ? "Pinned" : "Pin page"}
          >
            {isPinned ? "★ Pinned" : "☆ Pin"}
          </button>
          {isPdf && (
            <>
              <button
                type="button"
                className="btn-ghost-sm"
                onClick={() => setScale((s) => Math.max(0.75, +(s - 0.15).toFixed(2)))}
                aria-label="Zoom out"
              >
                −
              </button>
              <button
                type="button"
                className="btn-ghost-sm zoom-readout"
                onClick={() => setScale(1.35)}
                title="Reset zoom"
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
            </>
          )}
        </div>
      </div>

      {findOpen && (
        <form className="in-doc-find-bar" onSubmit={handleFindSubmit}>
          <input
            ref={findInputRef}
            placeholder="Find in this document..."
            value={findTerm}
            onChange={(e) => {
              setFindTerm(e.target.value);
              runInDocFind(e.target.value);
            }}
          />
          <span className="find-count">
            {findTerm.trim()
              ? findMatches.length > 0
                ? `${findIdx + 1} / ${findMatches.length} pages`
                : "No matches"
              : ""}
          </span>
          <button
            type="button"
            className="btn-ghost-sm"
            disabled={findMatches.length === 0}
            onClick={() => {
              const prev = (findIdx - 1 + findMatches.length) % findMatches.length;
              setFindIdx(prev);
              scrollToPage(findMatches[prev]);
            }}
          >
            ‹
          </button>
          <button
            type="button"
            className="btn-ghost-sm"
            disabled={findMatches.length === 0}
            onClick={() => {
              const next = (findIdx + 1) % findMatches.length;
              setFindIdx(next);
              scrollToPage(findMatches[next]);
            }}
          >
            ›
          </button>
          <button
            type="button"
            className="btn-ghost-sm"
            onClick={() => {
              setFindOpen(false);
              setFindTerm("");
              setFindMatches([]);
            }}
          >
            ✕
          </button>
        </form>
      )}

      <div className="viewer-canvas-wrap" ref={scrollWrapRef}>
        {loading && <div className="muted">Loading document...</div>}
        {error && <div className="error-banner">{error}</div>}
        {isPdf && pdfDoc ? (
          <div className="pdf-scroll-stack">
            {Array.from({ length: numPages }, (_, i) => i + 1).map((pageNum) => (
              <PdfPageCanvas
                key={`${target.documentVersionId}-${pageNum}`}
                pdfDoc={pdfDoc}
                pageNum={pageNum}
                scale={scale}
                defaultWidth={pageDims.w}
                defaultHeight={pageDims.h}
                forceRender={
                  Math.abs(pageNum - target.pageNumber) <= 1 ||
                  Math.abs(pageNum - currentPage) <= 1
                }
                highlightQuery={
                  findOpen && findTerm.trim()
                    ? findMatches.includes(pageNum)
                      ? findTerm.trim()
                      : undefined
                    : pageNum === target.pageNumber
                      ? activeHighlight
                      : undefined
                }
                scrollContainer={scrollWrapRef.current}
                registerPageRef={registerPageRef}
              />
            ))}
          </div>
        ) : (
          <div className="pdf-scroll-stack">
            {textPages.map((pg) => (
              <div
                key={pg.page_index}
                className="text-slide-sheet"
                data-page-num={pg.page_number}
                ref={(el) => registerPageRef(pg.page_number, el)}
              >
                <div className="text-slide-label">
                  {pg.page_label || `Page ${pg.page_number}`}
                </div>
                <pre className="text-slide-body">{pg.canonical_text}</pre>
              </div>
            ))}
          </div>
        )}
      </div>

      {related.length > 0 && (
        <div className="related-strip">
          <div className="related-strip-title">Related across your notes</div>
          <div className="related-chips">
            {related.map((r) => (
              <button
                key={`${r.document_version_id}-${r.page_index}`}
                type="button"
                className="related-chip"
                onClick={() => onOpenRelated(r)}
              >
                <span className="related-chip-doc">{r.document_title}</span>
                <span className="related-chip-page">p. {r.page_number}</span>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
