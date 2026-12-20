import { FormEvent, useEffect, useState } from "react";
import { searchNotes } from "../api/client";
import { BookmarkItem, Course, DocumentItem, SearchMode, SearchResponse, SearchResultItem } from "../types";

interface SearchViewProps {
  courses: Course[];
  documents: DocumentItem[];
  bookmarks: BookmarkItem[];
  initialCourseFilter: string;
  devMode: boolean;
  onSelectResult: (item: SearchResultItem, query: string) => void;
  onTogglePin: (item: SearchResultItem) => Promise<void>;
  onSearchSubmitted?: () => void;
  hasViewerOpen: boolean;
}

const HIGHLIGHT_STOPWORDS = new Set([
  "a", "an", "and", "are", "as", "at", "be", "by", "did", "do", "does", "explain",
  "find", "for", "from", "how", "i", "in", "is", "it", "me", "my", "of", "on", "or",
  "show", "that", "the", "this", "to", "was", "we", "what", "when", "where", "which",
  "who", "why", "with", "about", "lecture", "notes", "page",
]);

function escapeRegExp(str: string): string {
  return str.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function renderHighlighted(text: string, query: string, caseSensitive = false) {
  const cleaned = query.trim().replace(/^"|"$/g, "").trim();
  if (!cleaned || !text) return text;

  const flags = caseSensitive ? "g" : "gi";
  // Prefer exact phrase if present; otherwise highlight meaningful keywords
  const phraseRe = new RegExp(`(${escapeRegExp(cleaned)})`, flags);
  if (phraseRe.test(text)) {
    return text.split(phraseRe).map((part, i) =>
      i % 2 === 1 ? (
        <mark key={i} className="match-highlight">
          {part}
        </mark>
      ) : (
        part
      )
    );
  }

  const rawTerms = cleaned.match(/[A-Za-z0-9_]+(?:\([^)]*\))?|[A-Za-z0-9_]+/g) || [];
  const terms = rawTerms.filter((t) => t.length >= 2 && !HIGHLIGHT_STOPWORDS.has(t.toLowerCase()));
  const finalTerms = terms.length > 0 ? terms : rawTerms.filter((t) => t.length >= 2);
  if (finalTerms.length === 0) return text;

  const unique = Array.from(new Set(finalTerms)).sort((a, b) => b.length - a.length);
  const pattern = unique
    .map((t) => (/^[A-Za-z0-9_]+$/.test(t) ? `\\b${escapeRegExp(t)}\\b` : escapeRegExp(t)))
    .join("|");
  const termRe = new RegExp(`(${pattern})`, flags);
  if (!termRe.test(text)) return text;

  return text.split(termRe).map((part, i) =>
    i % 2 === 1 ? (
      <mark key={i} className="match-highlight">
        {part}
      </mark>
    ) : (
      part
    )
  );
}

export function SearchView({
  courses,
  documents,
  bookmarks,
  initialCourseFilter,
  devMode,
  onSelectResult,
  onTogglePin,
  onSearchSubmitted,
  hasViewerOpen,
}: SearchViewProps) {
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<SearchMode>("smart");
  const [caseSensitive, setCaseSensitive] = useState(false);
  const [selectedCourseId, setSelectedCourseId] = useState<string>(initialCourseFilter);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [response, setResponse] = useState<SearchResponse | null>(null);

  useEffect(() => {
    setSelectedCourseId(initialCourseFilter);
  }, [initialCourseFilter]);

  useEffect(() => {
    if (!devMode && (mode === "lexical_only" || mode === "semantic_only")) {
      setMode("smart");
    }
  }, [devMode, mode]);

  async function runQuery(q: string) {
    if (!q.trim()) return;
    onSearchSubmitted?.();
    setLoading(true);
    setError(null);
    try {
      const res = await searchNotes({
        query: q.trim(),
        mode,
        course_ids: selectedCourseId ? [selectedCourseId] : undefined,
        case_sensitive: mode === "exact_phrase" ? caseSensitive : false,
        limit: 3,
        include_debug: devMode,
      });
      setResponse(res);
    } catch (err: any) {
      setError(err.message || "Search failed.");
    } finally {
      setLoading(false);
    }
  }

  async function handleSearch(e: FormEvent) {
    e.preventDefault();
    await runQuery(query);
  }

  const isHeroCentered = !response && !hasViewerOpen && !loading;

  return (
    <div className={`search-pane ${isHeroCentered ? "hero-centered" : ""}`}>
      <div className={`search-box-wrap ${isHeroCentered ? "hero-box" : ""}`}>
        {isHeroCentered && (
          <div className="hero-heading">
            <h1>What are you looking for?</h1>
          </div>
        )}

        <form className="search-form" onSubmit={handleSearch}>
          <div className="search-bar-shell">
            <svg className="search-icon" width="19" height="19" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <circle cx="11" cy="11" r="7" stroke="currentColor" strokeWidth="2" />
              <path d="m20 20-3.5-3.5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
            </svg>
            <input
              className="search-input"
              placeholder="Search your notes..."
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              autoFocus
            />
            {query && (
              <button
                type="button"
                className="search-clear-btn"
                onClick={() => {
                  setQuery("");
                  setResponse(null);
                  setError(null);
                }}
                aria-label="Clear search"
                title="Clear"
              >
                ✕
              </button>
            )}
            <button type="submit" className="search-submit-btn" disabled={loading || !query.trim()}>
              {loading ? "..." : "Search"}
            </button>
          </div>

          <div className="search-controls">
            <div className="mode-pills">
              <button
                type="button"
                className={`mode-pill ${mode === "smart" ? "active" : ""}`}
                onClick={() => setMode("smart")}
              >
                Smart
              </button>
              <button
                type="button"
                className={`mode-pill ${mode === "exact_phrase" ? "active" : ""}`}
                onClick={() => setMode("exact_phrase")}
              >
                Exact phrase
              </button>
              {devMode && (
                <>
                  <button
                    type="button"
                    className={`mode-pill ${mode === "lexical_only" ? "active" : ""}`}
                    onClick={() => setMode("lexical_only")}
                  >
                    Lexical
                  </button>
                  <button
                    type="button"
                    className={`mode-pill ${mode === "semantic_only" ? "active" : ""}`}
                    onClick={() => setMode("semantic_only")}
                  >
                    Semantic
                  </button>
                </>
              )}
              {mode === "exact_phrase" && (
                <label className="checkbox-inline exact-case-toggle">
                  <input
                    type="checkbox"
                    checked={caseSensitive}
                    onChange={(e) => setCaseSensitive(e.target.checked)}
                  />
                  Match case
                </label>
              )}
            </div>

            {courses.length > 0 && (
              <select
                className="course-filter-select"
                value={selectedCourseId}
                onChange={(e) => setSelectedCourseId(e.target.value)}
                aria-label="Filter by course"
              >
                <option value="">All courses</option>
                {courses.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
            )}
          </div>
        </form>

        {isHeroCentered && documents.length > 0 && (
          <div className="quick-prompts">
            {[
              "Why does BFS find shortest paths?",
              "Integration over a sphere",
              "Opportunity cost",
            ].map((sample) => (
              <button
                key={sample}
                type="button"
                className="quick-chip"
                onClick={() => {
                  setQuery(sample);
                  runQuery(sample);
                }}
              >
                {sample}
              </button>
            ))}
          </div>
        )}
      </div>

      {!hasViewerOpen && error && <div className="error-banner">{error}</div>}

      {!hasViewerOpen && devMode && response?.timings_ms && (
        <div className="dev-timings">
          <span>{response.mode}</span>
          <span>{response.timings_ms.total_ms} ms</span>
          {response.timings_ms.lexical_ms > 0 && <span>lex {response.timings_ms.lexical_ms}ms</span>}
          {response.timings_ms.semantic_ms > 0 && <span>sem {response.timings_ms.semantic_ms}ms</span>}
          {response.timings_ms.rerank_ms > 0 && <span>rerank {response.timings_ms.rerank_ms}ms</span>}
        </div>
      )}

      {!hasViewerOpen && response && response.results.length === 0 && (
        <div className="empty-state">No matching notes found.</div>
      )}

      {!hasViewerOpen && response && response.results.length > 0 && (
        <div className="results-list">
          {response.results.map((item, idx) => {
            const labelDiffers = item.page_label && item.page_label !== String(item.page_number);
            return (
              <div
                key={`${item.document_version_id}-${item.page_index}`}
                className="card result-card result-card-animate clickable-card"
                style={{ animationDelay: `${idx * 45}ms` }}
                onClick={() => onSelectResult(item, response.query)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onSelectResult(item, response.query);
                  }
                }}
              >
                <div className="result-header">
                  <div className="result-meta-line">
                    <strong className="result-title">{item.document_title}</strong>
                    <span className="pill">
                      p. {item.page_number}
                      {labelDiffers ? ` (${item.page_label})` : ""}
                    </span>
                    {item.relevance_label === "potentially_related" && (
                      <span className="pill muted-pill">Related</span>
                    )}
                  </div>
                  <div className="result-card-right">
                    {(() => {
                      const isPinned = bookmarks.some(
                        (b) => b.document_version_id === item.document_version_id && b.page_index === item.page_index
                      );
                      return (
                        <button
                          type="button"
                          className={`pin-btn ${isPinned ? "pinned" : ""}`}
                          onClick={(e) => {
                            e.stopPropagation();
                            onTogglePin(item);
                          }}
                          title={isPinned ? "Unpin from Exam Review" : "Pin to Exam Review"}
                        >
                          {isPinned ? "★ Pinned" : "☆ Pin"}
                        </button>
                      );
                    })()}
                    <span className="open-hint">Open →</span>
                  </div>
                </div>

                {item.heading_context && (
                  <div className="result-heading">
                    {renderHighlighted(item.heading_context, response.query, mode === "exact_phrase" && caseSensitive)}
                  </div>
                )}
                <p className="result-excerpt-clean">
                  {renderHighlighted(item.excerpt, response.query, mode === "exact_phrase" && caseSensitive)}
                </p>

                {devMode && item.debug_scores && (
                  <div className="debug-scores">
                    lex:{item.debug_scores.lexical_rank ?? "—"} · sem:{item.debug_scores.semantic_rank ?? "—"} ·
                    rrf:{item.debug_scores.rrf_score != null ? item.debug_scores.rrf_score.toFixed(4) : "—"} ·
                    rerank:{item.debug_scores.rerank_score != null ? item.debug_scores.rerank_score.toFixed(3) : "—"}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
