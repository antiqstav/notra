import { useCallback, useEffect, useState } from "react";
import { createBookmark, deleteBookmark, getMe, listBookmarks, listCourses, listDocuments } from "./api/client";
import { CourseNotesetView } from "./components/CourseNotesetView";
import { PdfViewer, ViewerTarget } from "./components/PdfViewer";
import { QuickSearchModal } from "./components/QuickSearchModal";
import { SearchView } from "./components/SearchView";
import { SettingsModal } from "./components/SettingsModal";
import { Sidebar } from "./components/Sidebar";
import {
  BookmarkItem,
  Course,
  DocumentItem,
  RelatedPageItem,
  SearchResultItem,
  ThemeId,
  UserProfile,
} from "./types";

const THEME_STORAGE_KEY = "notra_theme";

export function App() {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [courses, setCourses] = useState<Course[]>([]);
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [bookmarks, setBookmarks] = useState<BookmarkItem[]>([]);
  const [activeCourseId, setActiveCourseId] = useState<string | null>(null);
  const [returnToCourseId, setReturnToCourseId] = useState<string | null>(null);
  const [searchCourseFilter, setSearchCourseFilter] = useState<string>("");
  const [viewerTarget, setViewerTarget] = useState<ViewerTarget | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [quickSearchOpen, setQuickSearchOpen] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [devMode, setDevMode] = useState(false);
  const [theme, setTheme] = useState<ThemeId>(() => {
    const saved = localStorage.getItem(THEME_STORAGE_KEY) as ThemeId | null;
    return saved === "obsidian" || saved === "emerald-night" || saved === "light" ? saved : "obsidian";
  });

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem(THEME_STORAGE_KEY, theme);
  }, [theme]);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    window.setTimeout(() => {
      setToast((curr) => (curr === msg ? null : curr));
    }, 2400);
  }, []);

  const handleCloseViewer = useCallback(() => {
    setViewerTarget(null);
    if (returnToCourseId) {
      setActiveCourseId(returnToCourseId);
      setReturnToCourseId(null);
    }
  }, [returnToCourseId]);

  // Global keyboard shortcuts: Cmd+K (quick search), Esc (close modal or return from PDF)
  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setQuickSearchOpen((v) => !v);
      } else if (e.key === "Escape") {
        if (quickSearchOpen) {
          setQuickSearchOpen(false);
        } else if (settingsOpen) {
          setSettingsOpen(false);
        } else if (viewerTarget) {
          handleCloseViewer();
        }
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [quickSearchOpen, settingsOpen, viewerTarget, handleCloseViewer]);

  const refreshAll = useCallback(async () => {
    try {
      const [me, c, d, b] = await Promise.all([
        getMe(),
        listCourses(),
        listDocuments(),
        listBookmarks(),
      ]);
      setUser(me);
      setCourses(c);
      setDocuments(d);
      setBookmarks(b);
    } catch {
      // Backend may still be starting up
    }
  }, []);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  function handleSelectResult(item: SearchResultItem, query: string) {
    setReturnToCourseId(null);
    setActiveCourseId(null);
    setViewerTarget({
      documentId: item.document_id,
      documentVersionId: item.document_version_id,
      documentTitle: item.document_title,
      sourceFormat: item.source_format || "pdf",
      pageNumber: item.page_number,
      pageLabel: item.page_label,
      excerpt: item.excerpt,
      headingContext: item.heading_context,
      highlightQuery: query,
    });
  }

  function handleOpenDoc(doc: DocumentItem) {
    if (!doc.active_version_id) return;
    setReturnToCourseId(activeCourseId || doc.course_id);
    setViewerTarget({
      documentId: doc.id,
      documentVersionId: doc.active_version_id,
      documentTitle: doc.title,
      sourceFormat: doc.source_format || "pdf",
      pageNumber: 1,
      pageLabel: null,
      excerpt: doc.title,
      headingContext: null,
    });
    setActiveCourseId(null);
  }

  function handleOpenBookmark(bm: BookmarkItem) {
    setReturnToCourseId(activeCourseId || bm.course_id);
    setViewerTarget({
      documentId: bm.document_id,
      documentVersionId: bm.document_version_id,
      documentTitle: bm.document_title,
      sourceFormat: bm.source_format || "pdf",
      pageNumber: bm.page_number,
      pageLabel: bm.page_label,
      excerpt: bm.excerpt,
      headingContext: bm.heading_context,
    });
    setActiveCourseId(null);
  }

  function handleOpenRelated(item: RelatedPageItem) {
    setViewerTarget({
      documentId: item.document_id,
      documentVersionId: item.document_version_id,
      documentTitle: item.document_title,
      sourceFormat: item.source_format || "pdf",
      pageNumber: item.page_number,
      pageLabel: item.page_label,
      excerpt: item.excerpt,
      headingContext: item.heading_context,
    });
  }

  async function handleTogglePinResult(item: SearchResultItem) {
    const existing = bookmarks.find(
      (b) => b.document_version_id === item.document_version_id && b.page_index === item.page_index
    );
    if (existing) {
      await deleteBookmark(existing.id);
      showToast("Removed from Pinned");
    } else {
      await createBookmark({
        document_id: item.document_id,
        document_version_id: item.document_version_id,
        page_index: item.page_index,
        page_number: item.page_number,
        page_label: item.page_label,
        heading_context: item.heading_context,
        excerpt: item.excerpt,
      });
      showToast(`Pinned p. ${item.page_number}`);
    }
    await refreshAll();
  }

  async function handleTogglePinViewer(pageNumber: number) {
    if (!viewerTarget) return;
    const pageIndex = Math.max(0, pageNumber - 1);
    const existing = bookmarks.find(
      (b) => b.document_version_id === viewerTarget.documentVersionId && b.page_index === pageIndex
    );
    if (existing) {
      await deleteBookmark(existing.id);
      showToast("Removed from Pinned");
    } else {
      await createBookmark({
        document_id: viewerTarget.documentId,
        document_version_id: viewerTarget.documentVersionId,
        page_index: pageIndex,
        page_number: pageNumber,
        page_label: viewerTarget.pageLabel,
        heading_context: viewerTarget.headingContext,
        excerpt: viewerTarget.excerpt || `${viewerTarget.documentTitle} (p. ${pageNumber})`,
      });
      showToast(`Pinned p. ${pageNumber}`);
    }
    await refreshAll();
  }

  function handleSearchInCourse(courseId: string) {
    setReturnToCourseId(null);
    setSearchCourseFilter(courseId);
    setActiveCourseId(null);
    setViewerTarget(null);
  }

  function handleGoHomeSearch() {
    setReturnToCourseId(null);
    setActiveCourseId(null);
    setViewerTarget(null);
  }

  const activeCourse = activeCourseId ? courses.find((c) => c.id === activeCourseId) || null : null;
  const activeCourseDocs = activeCourse
    ? documents.filter((d) => d.course_id === activeCourse.id)
    : [];
  const activeCourseBookmarks = activeCourse
    ? bookmarks.filter((b) => b.course_id === activeCourse.id)
    : [];

  const viewerIsPinned = Boolean(
    viewerTarget &&
      bookmarks.some(
        (b) =>
          b.document_version_id === viewerTarget.documentVersionId &&
          b.page_index === Math.max(0, viewerTarget.pageNumber - 1)
      )
  );

  const returnCourse = returnToCourseId
    ? courses.find((c) => c.id === returnToCourseId) || null
    : null;

  return (
    <div className="app-shell">
      <Sidebar
        courses={courses}
        documents={documents}
        activeCourseId={activeCourseId}
        onGoHomeSearch={handleGoHomeSearch}
        onSelectCourse={(id) => {
          setReturnToCourseId(null);
          setActiveCourseId(id);
          setViewerTarget(null);
        }}
        onOpenSettings={() => setSettingsOpen(true)}
        onRefresh={refreshAll}
        onNotify={showToast}
      />

      <main className="main-stage">
        {activeCourse && (
          <div key={`course-${activeCourse.id}`} className="view-transition">
            <CourseNotesetView
              course={activeCourse}
              documents={activeCourseDocs}
              bookmarks={activeCourseBookmarks}
              onRefresh={refreshAll}
              onOpenDocumentPage={handleOpenDoc}
              onOpenBookmark={handleOpenBookmark}
              onSearchInCourse={handleSearchInCourse}
            />
          </div>
        )}

        <div
          className={`search-stage view-transition ${viewerTarget ? "with-viewer" : ""} ${
            activeCourse ? "stage-hidden" : ""
          }`}
        >
          <SearchView
            courses={courses}
            documents={documents}
            bookmarks={bookmarks}
            initialCourseFilter={searchCourseFilter}
            devMode={devMode}
            onSelectResult={handleSelectResult}
            onTogglePin={handleTogglePinResult}
            onSearchSubmitted={() => {
              setReturnToCourseId(null);
              setViewerTarget(null);
            }}
            hasViewerOpen={Boolean(viewerTarget)}
          />
          {viewerTarget && (
            <div key={`${viewerTarget.documentVersionId}-${viewerTarget.pageNumber}`} className="viewer-transition">
              <PdfViewer
                target={viewerTarget}
                backLabel={returnCourse ? `← Back to ${returnCourse.name}` : "← Back to search"}
                isPinned={viewerIsPinned}
                onTogglePinCurrent={handleTogglePinViewer}
                onOpenRelated={handleOpenRelated}
                onClose={handleCloseViewer}
              />
            </div>
          )}
        </div>

        <footer className="shortcut-footer">
          <button type="button" className="shortcut-footer-btn" onClick={() => setQuickSearchOpen(true)}>
            <kbd className="kbd-hint">⌘K</kbd>
            <span>Quick search anywhere</span>
          </button>
        </footer>
      </main>

      {toast && <div className="toast-pill">{toast}</div>}

      <QuickSearchModal
        open={quickSearchOpen}
        onClose={() => setQuickSearchOpen(false)}
        onSelectResult={handleSelectResult}
      />

      <SettingsModal
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        user={user}
        theme={theme}
        onChangeTheme={setTheme}
        devMode={devMode}
        onToggleDevMode={setDevMode}
        courses={courses}
        onRefresh={refreshAll}
        onCourseDeleted={(deletedId) => {
          if (activeCourseId === deletedId) setActiveCourseId(null);
          if (searchCourseFilter === deletedId) setSearchCourseFilter("");
        }}
      />
    </div>
  );
}
