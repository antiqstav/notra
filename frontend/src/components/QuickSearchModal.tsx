import { FormEvent, useEffect, useState } from "react";
import { searchNotes } from "../api/client";
import { SearchResultItem } from "../types";

interface QuickSearchModalProps {
  open: boolean;
  onClose: () => void;
  onSelectResult: (item: SearchResultItem, query: string) => void;
}

export function QuickSearchModal({ open, onClose, onSelectResult }: QuickSearchModalProps) {
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [results, setResults] = useState<SearchResultItem[]>([]);
  const [searchedQuery, setSearchedQuery] = useState("");

  useEffect(() => {
    if (!open) {
      setQuery("");
      setResults([]);
      setSearchedQuery("");
    }
  }, [open]);

  if (!open) return null;

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!query.trim()) return;
    setLoading(true);
    try {
      const res = await searchNotes({ query: query.trim(), mode: "smart", limit: 3 });
      setResults(res.results);
      setSearchedQuery(res.query);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="quick-modal-panel" onClick={(e) => e.stopPropagation()}>
        <form className="quick-search-form" onSubmit={handleSubmit}>
          <svg className="search-icon" width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <circle cx="11" cy="11" r="7" stroke="currentColor" strokeWidth="2" />
            <path d="m20 20-3.5-3.5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
          </svg>
          <input
            className="quick-search-input"
            placeholder="Quick search across all notes... (Enter to search, Esc to close)"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            autoFocus
          />
          <button type="submit" className="btn-primary-sm" disabled={loading || !query.trim()}>
            {loading ? "..." : "Go"}
          </button>
        </form>

        {results.length > 0 && (
          <div className="quick-results-list">
            {results.map((item) => (
              <button
                key={`${item.document_version_id}-${item.page_index}`}
                type="button"
                className="quick-result-row"
                onClick={() => {
                  onSelectResult(item, searchedQuery);
                  onClose();
                }}
              >
                <div className="quick-result-top">
                  <strong>{item.document_title}</strong>
                  <span className="pill">p. {item.page_number}</span>
                </div>
                <div className="quick-result-excerpt">{item.excerpt}</div>
              </button>
            ))}
          </div>
        )}

        {!loading && searchedQuery && results.length === 0 && (
          <div className="quick-empty">No matching notes found.</div>
        )}
      </div>
    </div>
  );
}
