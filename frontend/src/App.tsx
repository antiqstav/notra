import { useCallback, useEffect, useRef, useState } from "react";
import { getMe, listCourses, listDocuments } from "./api/client";
import { CourseNotesetView } from "./components/CourseNotesetView";
import { PdfViewer, ViewerTarget } from "./components/PdfViewer";
import { SearchView } from "./components/SearchView";
import { SettingsModal } from "./components/SettingsModal";
import { Sidebar } from "./components/Sidebar";
import { Course, DocumentItem, SearchResultItem, ThemeId, UserProfile } from "./types";

const THEME_STORAGE_KEY = "notra_theme";
const CONTRAST_STORAGE_KEY = "notra_high_contrast";

const VALID_THEMES: ReadonlySet<ThemeId> = new Set<ThemeId>([
  "obsidian",
  "emerald-night",
  "sage",
  "orange",
  "purple",
  "blue",
  "red",
  "mono",
  "light",
]);

interface ToastState {
  message: string;
  actionLabel?: string;
  onAction?: () => void;
}

export function App() {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [courses, setCourses] = useState<Course[]>([]);
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [activeCourseId, setActiveCourseId] = useState<string | null>(null);
  const [courseSubTabs, setCourseSubTabs] = useState<Record<string, "notes" | "exam">>({});
  const [returnToCourseId, setReturnToCourseId] = useState<string | null>(null);
  const [searchCourseFilter, setSearchCourseFilter] = useState<string>("");
  const [viewerTarget, setViewerTarget] = useState<ViewerTarget | null>(null);
  const [previousViewer, setPreviousViewer] = useState<{
    target: ViewerTarget;
    returnToCourseId: string | null;
  } | null>(null);
  const currentViewerPageRef = useRef<number>(1);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [toast, setToast] = useState<ToastState | null>(null);
  const toastTimerRef = useRef<number | null>(null);
  const [theme, setTheme] = useState<ThemeId>(() => {
    const saved = localStorage.getItem(THEME_STORAGE_KEY) as ThemeId | null;
    return saved && VALID_THEMES.has(saved) ? saved : "obsidian";
  });
  const [highContrast, setHighContrast] = useState<boolean>(() => {
    return localStorage.getItem(CONTRAST_STORAGE_KEY) === "true";
  });

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem(THEME_STORAGE_KEY, theme);
  }, [theme]);

  useEffect(() => {
    document.documentElement.setAttribute("data-contrast", highContrast ? "high" : "normal");
    localStorage.setItem(CONTRAST_STORAGE_KEY, String(highContrast));
  }, [highContrast]);

  const showToast = useCallback(
    (msg: string, action?: { label: string; onClick: () => void }) => {
      if (toastTimerRef.current) {
        window.clearTimeout(toastTimerRef.current);
      }
      setToast({
        message: msg,
        actionLabel: action?.label,
        onAction: action?.onClick,
      });
      toastTimerRef.current = window.setTimeout(() => {
        setToast(null);
        toastTimerRef.current = null;
      }, action ? 5200 : 2800);
    },
    []
  );

  useEffect(() => {
    if (!window.notraDesktop?.onDownloadDone) return;
    const unsubscribe = window.notraDesktop.onDownloadDone(({ filename, savePath }) => {
      showToast(`Saved ${filename}`, {
        label: "Show in Finder",
        onClick: () => {
          window.notraDesktop?.revealFile?.(savePath);
          setToast(null);
        },
      });
    });
    return () => {
      unsubscribe?.();
    };
  }, [showToast]);

  const handleCloseViewer = useCallback(() => {
    setViewerTarget(null);
    setPreviousViewer(null);
    if (returnToCourseId) {
      setActiveCourseId(returnToCourseId);
      setReturnToCourseId(null);
    }
  }, [returnToCourseId]);

  const handleReturnToPreviousViewer = useCallback(() => {
    if (!previousViewer) return;
    setViewerTarget(previousViewer.target);
    setReturnToCourseId(previousViewer.returnToCourseId);
    setPreviousViewer(null);
  }, [previousViewer]);

  const handleReturnToCourse = useCallback(() => {
    if (!returnToCourseId) return;
    setPreviousViewer(null);
    setViewerTarget(null);
    setActiveCourseId(returnToCourseId);
    setReturnToCourseId(null);
  }, [returnToCourseId]);

  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        if (settingsOpen) setSettingsOpen(false);
        else if (viewerTarget) handleCloseViewer();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [settingsOpen, viewerTarget, handleCloseViewer]);

  const refreshAll = useCallback(async () => {
    try {
      const [me, c, d] = await Promise.all([getMe(), listCourses(), listDocuments()]);
      setUser(me);
      setCourses(c);
      setDocuments(d);
    } catch {
      // Backend may still be starting up
    }
  }, []);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  function handleSelectResult(item: SearchResultItem, query: string) {
    setPreviousViewer(null);
    setReturnToCourseId(null);
    setActiveCourseId(null);
    currentViewerPageRef.current = item.page_number;
    setViewerTarget({
      documentId: item.document_id,
      documentVersionId: item.document_version_id,
      documentTitle: item.document_title,
      pageNumber: item.page_number,
      pageLabel: item.page_label,
      highlightQuery: query,
    });
  }

  function handleOpenDoc(doc: DocumentItem) {
    if (!doc.active_version_id) return;
    setPreviousViewer(null);
    setReturnToCourseId(activeCourseId || doc.course_id);
    currentViewerPageRef.current = 1;
    setViewerTarget({
      documentId: doc.id,
      documentVersionId: doc.active_version_id,
      documentTitle: doc.title,
      pageNumber: 1,
      pageLabel: null,
    });
    setActiveCourseId(null);
  }

  function handleOpenDirectPdf(title: string, url: string, courseId: string) {
    setPreviousViewer(null);
    setReturnToCourseId(courseId);
    currentViewerPageRef.current = 1;
    setViewerTarget({
      directUrl: url,
      downloadUrl: url,
      documentTitle: title,
      pageNumber: 1,
      pageLabel: null,
    });
    setActiveCourseId(null);
  }

  function handleSearchInCourse(courseId: string) {
    setPreviousViewer(null);
    setReturnToCourseId(courseId);
    setSearchCourseFilter(courseId);
    setActiveCourseId(null);
    setViewerTarget(null);
  }

  function handleGoHomeSearch() {
    setPreviousViewer(null);
    setReturnToCourseId(null);
    setActiveCourseId(null);
    setViewerTarget(null);
  }

  const activeCourse = activeCourseId ? courses.find((c) => c.id === activeCourseId) || null : null;
  const activeCourseDocs = activeCourse
    ? documents.filter((d) => d.course_id === activeCourse.id)
    : [];
  const returnCourse = returnToCourseId
    ? courses.find((c) => c.id === returnToCourseId) || null
    : null;

  const viewerKey = viewerTarget
    ? `${viewerTarget.directUrl || viewerTarget.documentVersionId}-${viewerTarget.pageNumber}`
    : "";

  return (
    <div className="app-shell">
      <Sidebar
        courses={courses}
        documents={documents}
        activeCourseId={activeCourseId}
        onGoHomeSearch={handleGoHomeSearch}
        onSelectCourse={(id) => {
          setPreviousViewer(null);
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
              subTab={courseSubTabs[activeCourse.id] || "notes"}
              onChangeSubTab={(tab) =>
                setCourseSubTabs((prev) => ({ ...prev, [activeCourse.id]: tab }))
              }
              onRefresh={refreshAll}
              onOpenDocumentPage={handleOpenDoc}
              onOpenDirectPdf={(title, url) => handleOpenDirectPdf(title, url, activeCourse.id)}
              onSearchInCourse={handleSearchInCourse}
              onNotify={showToast}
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
            initialCourseFilter={searchCourseFilter}
            onSelectResult={handleSelectResult}
            onSearchSubmitted={() => {
              if (viewerTarget) {
                setPreviousViewer({
                  target: {
                    ...viewerTarget,
                    pageNumber: currentViewerPageRef.current || viewerTarget.pageNumber,
                  },
                  returnToCourseId,
                });
                setViewerTarget(null);
              }
            }}
            hasViewerOpen={Boolean(viewerTarget)}
            isHidden={Boolean(activeCourse) || settingsOpen}
            returnToNoteTitle={previousViewer ? previousViewer.target.documentTitle : null}
            onReturnToNote={previousViewer ? handleReturnToPreviousViewer : undefined}
            returnToCourseName={!previousViewer && returnCourse ? returnCourse.name : null}
            onReturnToCourse={!previousViewer && returnCourse ? handleReturnToCourse : undefined}
          />
          {viewerTarget && (
            <div key={viewerKey} className="viewer-transition">
              <PdfViewer
                target={viewerTarget}
                backLabel={returnCourse ? `← Back to ${returnCourse.name}` : "← Back to search"}
                onClose={handleCloseViewer}
                onPageChange={(page) => {
                  currentViewerPageRef.current = page;
                }}
              />
            </div>
          )}
        </div>
      </main>

      {toast && (
        <div className="toast-pill">
          <span>{toast.message}</span>
          {toast.actionLabel && toast.onAction && (
            <button type="button" className="toast-action-btn" onClick={toast.onAction}>
              {toast.actionLabel}
            </button>
          )}
        </div>
      )}

      <SettingsModal
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        user={user}
        theme={theme}
        onChangeTheme={setTheme}
        highContrast={highContrast}
        onToggleHighContrast={() => setHighContrast((v) => !v)}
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
