import { DragEvent, useEffect, useMemo, useRef, useState } from "react";
import {
  buildDownloadUrl,
  buildPdfFileUrl,
  createStudyGuide,
  deleteDocument,
  deleteMockExam,
  deleteStudyGuide,
  generateMockExams,
  listMockExams,
  listStudyGuides,
  renameDocument,
  retryDocument,
  uploadDocument,
  uploadZipBundle,
} from "../api/client";
import { Course, DocumentItem, MockExamItem, StudyGuideItem } from "../types";

const SORT_KEY_STORAGE = "notra_notes_sort_key";
const SORT_DIR_STORAGE = "notra_notes_sort_dir";

type NoteSortKey = "title" | "topics" | "created_at";
type SortDir = "asc" | "desc";

interface CourseNotesetViewProps {
  course: Course;
  documents: DocumentItem[];
  subTab: "notes" | "exam";
  onChangeSubTab: (tab: "notes" | "exam") => void;
  onRefresh: () => Promise<void>;
  onOpenDocumentPage: (doc: DocumentItem) => void;
  onOpenDirectPdf: (title: string, url: string) => void;
  onSearchInCourse: (courseId: string) => void;
  onNotify?: (msg: string) => void;
}

function formatDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

function sendDesktopNotification(title: string, body: string) {
  if (window.notraDesktop?.notify) {
    window.notraDesktop.notify(title, body);
    return;
  }
  if (typeof window !== "undefined" && "Notification" in window) {
    if (Notification.permission === "granted") {
      new Notification(title, { body });
    } else if (Notification.permission !== "denied") {
      Notification.requestPermission().then((perm) => {
        if (perm === "granted") {
          new Notification(title, { body });
        }
      });
    }
  }
}

export function CourseNotesetView({
  course,
  documents,
  subTab,
  onChangeSubTab,
  onRefresh,
  onOpenDocumentPage,
  onOpenDirectPdf,
  onSearchInCourse,
  onNotify,
}: CourseNotesetViewProps) {
  const [sortKey, setSortKey] = useState<NoteSortKey>(() => {
    const saved = localStorage.getItem(SORT_KEY_STORAGE);
    return saved === "title" || saved === "topics" || saved === "created_at" ? saved : "created_at";
  });
  const [sortDir, setSortDir] = useState<SortDir>(() => {
    const saved = localStorage.getItem(SORT_DIR_STORAGE);
    return saved === "asc" || saved === "desc" ? saved : "desc";
  });
  const [filterQuery, setFilterQuery] = useState("");
  const [selectedTopic, setSelectedTopic] = useState<string | null>(null);
  const [editingDocId, setEditingDocId] = useState<string | null>(null);
  const [editingTitle, setEditingTitle] = useState("");
  const [confirmDeleteKey, setConfirmDeleteKey] = useState<string | null>(null);
  const confirmTimerRef = useRef<number | null>(null);

  const [busy, setBusy] = useState(false);
  const [uploadStatus, setUploadStatus] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Step 2 & 3: Study Guide / Cheat Sheet + Extra Professor Sheets
  const [examName, setExamName] = useState("Final Exam");
  const [guideFormat, setGuideFormat] = useState<"study_guide" | "cheat_sheet">("study_guide");
  const [extraSheets, setExtraSheets] = useState<File[]>([]);
  const [creatingGuide, setCreatingGuide] = useState(false);
  const [studyGuides, setStudyGuides] = useState<StudyGuideItem[]>([]);
  const [selectedGuideId, setSelectedGuideId] = useState<string>("");

  // Step 4: 1 Mock Exam (requires >= 2 previous exams)
  const [pastExamFiles, setPastExamFiles] = useState<File[]>([]);
  const [examType, setExamType] = useState<"midterm" | "final">("final");
  const [questionCount, setQuestionCount] = useState<number>(8);
  const [examDragging, setExamDragging] = useState(false);
  const [generatingExams, setGeneratingExams] = useState(false);
  const [mockExams, setMockExams] = useState<MockExamItem[]>([]);

  useEffect(() => {
    localStorage.setItem(SORT_KEY_STORAGE, sortKey);
    localStorage.setItem(SORT_DIR_STORAGE, sortDir);
  }, [sortKey, sortDir]);

  useEffect(() => {
    setFilterQuery("");
    setSelectedTopic(null);
    setEditingDocId(null);
    setConfirmDeleteKey(null);
    Promise.all([listStudyGuides(course.id), listMockExams(course.id)])
      .then(([guides, exams]) => {
        setStudyGuides(guides);
        setMockExams(exams);
        if (guides.length > 0) setSelectedGuideId(guides[0].id);
      })
      .catch(() => {
        setStudyGuides([]);
        setMockExams([]);
      });
  }, [course.id]);

  useEffect(() => {
    return () => {
      if (confirmTimerRef.current) window.clearTimeout(confirmTimerRef.current);
    };
  }, []);

  useEffect(() => {
    const hasPending = documents.some((d) => {
      const st = d.latest_generation?.status;
      return st && ["pending", "extracting", "chunking", "embedding", "publishing"].includes(st);
    });
    if (!hasPending) return;
    const timer = window.setInterval(() => {
      onRefresh();
    }, 2000);
    return () => window.clearInterval(timer);
  }, [documents, onRefresh]);

  function armDeleteConfirm(key: string) {
    if (confirmTimerRef.current) window.clearTimeout(confirmTimerRef.current);
    setConfirmDeleteKey(key);
    confirmTimerRef.current = window.setTimeout(() => {
      setConfirmDeleteKey((curr) => (curr === key ? null : curr));
      confirmTimerRef.current = null;
    }, 3200);
  }

  async function handleNoteFiles(files: FileList | null) {
    if (!files || files.length === 0) return;
    const fileArr = Array.from(files);
    setBusy(true);
    setError(null);
    let totalNotes = 0;
    let skippedCount = 0;
    try {
      for (let i = 0; i < fileArr.length; i++) {
        const file = fileArr[i];
        const isZip = file.name.toLowerCase().endsWith(".zip");
        setUploadStatus(
          isZip
            ? `Unpacking ${file.name}${fileArr.length > 1 ? ` (${i + 1}/${fileArr.length})` : ""}...`
            : fileArr.length > 1
              ? `Uploading ${i + 1}/${fileArr.length}...`
              : `Uploading ${file.name}...`
        );
        if (isZip) {
          const res = await uploadZipBundle(course.id, file);
          totalNotes += res.uploaded_count;
          skippedCount += res.skipped?.length || 0;
        } else {
          await uploadDocument(course.id, file);
          totalNotes += 1;
        }
      }
      await onRefresh();
      const suffix = skippedCount > 0 ? ` · ${skippedCount} skipped` : "";
      onNotify?.(`Added ${totalNotes} note(s)${suffix}`);
    } catch (err: any) {
      setError(err.message || "Upload failed.");
    } finally {
      setBusy(false);
      setUploadStatus(null);
    }
  }

  async function handleDeleteDoc(docId: string) {
    const key = `doc:${docId}`;
    if (confirmDeleteKey !== key) {
      armDeleteConfirm(key);
      return;
    }
    setConfirmDeleteKey(null);
    setBusy(true);
    setError(null);
    try {
      await deleteDocument(docId);
      await onRefresh();
      onNotify?.("Deleted note");
    } catch (err: any) {
      setError(err.message || "Could not remove note.");
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveRename(doc: DocumentItem) {
    const trimmed = editingTitle.trim();
    setEditingDocId(null);
    if (!trimmed || trimmed === doc.title) return;
    setError(null);
    try {
      await renameDocument(doc.id, trimmed);
      await onRefresh();
      onNotify?.("Renamed note");
    } catch (err: any) {
      setError(err.message || "Could not rename note.");
    }
  }

  async function handleRetryDoc(docId: string) {
    setError(null);
    try {
      await retryDocument(docId);
      await onRefresh();
      onNotify?.("Retrying indexing...");
    } catch (err: any) {
      setError(err.message || "Could not retry indexing.");
    }
  }

  async function handleCreateStudyGuide() {
    if (!window.notraDesktop?.notify && "Notification" in window && Notification.permission === "default") {
      Notification.requestPermission().catch(() => {});
    }
    setCreatingGuide(true);
    setError(null);
    const label = guideFormat === "cheat_sheet" ? "Cheat Sheet" : "Study Guide";
    const titleStr = examName.trim() || "Final Exam";
    try {
      const created = await createStudyGuide({
        courseId: course.id,
        examName: titleStr,
        guideFormat,
        extraFiles: extraSheets,
      });
      setStudyGuides((prev) => [created, ...prev]);
      setSelectedGuideId(created.id);
      setExtraSheets([]);
      const msg = `${course.code} ${titleStr} ${label} is ready to download.`;
      onNotify?.(`${label} ready!`);
      sendDesktopNotification(`Notra — ${label} Ready`, msg);
    } catch (err: any) {
      setError(err.message || "Could not create study guide.");
    } finally {
      setCreatingGuide(false);
    }
  }

  async function handleDeleteGuide(guideId: string) {
    const key = `guide:${guideId}`;
    if (confirmDeleteKey !== key) {
      armDeleteConfirm(key);
      return;
    }
    setConfirmDeleteKey(null);
    try {
      await deleteStudyGuide(guideId);
      setStudyGuides((prev) => prev.filter((g) => g.id !== guideId));
      if (selectedGuideId === guideId) setSelectedGuideId("");
      onNotify?.("Deleted study guide");
    } catch (err: any) {
      setError(err.message || "Could not delete study guide.");
    }
  }

  function addPastExamFiles(files: FileList | null) {
    if (!files || files.length === 0) return;
    const all = Array.from(files);
    const allowed = all.filter((f) => /\.(pdf|png|jpe?g|webp|heic)$/i.test(f.name));
    const rejected = all.length - allowed.length;
    if (allowed.length > 0) {
      setPastExamFiles((prev) => [...prev, ...allowed]);
    }
    if (rejected > 0) {
      onNotify?.(`Skipped ${rejected} unsupported file(s) — use PDF or PNG/JPG/WEBP/HEIC`);
    }
  }

  async function handleGenerateMockExams() {
    if (pastExamFiles.length < 2) return;
    setGeneratingExams(true);
    setError(null);
    try {
      const created = await generateMockExams({
        courseId: course.id,
        examType,
        numExams: 1,
        questionCount,
        studyGuideId: selectedGuideId || studyGuides[0]?.id,
        files: pastExamFiles,
      });
      setMockExams((prev) => [...created, ...prev]);
      setPastExamFiles([]);
      const label = examType === "final" ? "Mock Final" : "Mock Midterm";
      onNotify?.(`${label} + Answer Key ready`);
      sendDesktopNotification(
        `Notra — ${label} Ready`,
        `${course.code} ${label} & Answer Key PDFs are ready to download.`
      );
    } catch (err: any) {
      setError(err.message || "Failed to generate mock exams.");
    } finally {
      setGeneratingExams(false);
    }
  }

  async function handleDeleteMockExam(examId: string) {
    const key = `exam:${examId}`;
    if (confirmDeleteKey !== key) {
      armDeleteConfirm(key);
      return;
    }
    setConfirmDeleteKey(null);
    try {
      await deleteMockExam(examId);
      setMockExams((prev) => prev.filter((e) => e.id !== examId));
      onNotify?.("Deleted mock exam");
    } catch (err: any) {
      setError(err.message || "Could not delete mock exam.");
    }
  }

  const needsMoreExams = pastExamFiles.length < 2;

  function handleSort(key: NoteSortKey) {
    if (sortKey === key) {
      setSortDir((prev) => (prev === "asc" ? "desc" : "asc"));
    } else {
      setSortKey(key);
      setSortDir(key === "created_at" ? "desc" : "asc");
    }
  }

  const filteredAndSortedDocuments = useMemo(() => {
    const q = filterQuery.trim().toLowerCase();
    const list = documents.filter((doc) => {
      if (selectedTopic) {
        const hasTopic = (doc.topics || []).some(
          (t) => t.toLowerCase() === selectedTopic.toLowerCase()
        );
        if (!hasTopic) return false;
      }
      if (!q) return true;
      const inTitle = (doc.title || "").toLowerCase().includes(q);
      const inTopics = (doc.topics || []).some((t) => t.toLowerCase().includes(q));
      return inTitle || inTopics;
    });

    const dir = sortDir === "asc" ? 1 : -1;
    const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

    list.sort((a, b) => {
      if (sortKey === "title") {
        return collator.compare(a.title || "", b.title || "") * dir;
      }
      if (sortKey === "topics") {
        const aTopics = (a.topics || []).join(", ").trim();
        const bTopics = (b.topics || []).join(", ").trim();
        if (!aTopics && !bTopics) return collator.compare(a.title || "", b.title || "");
        if (!aTopics) return 1;
        if (!bTopics) return -1;
        const cmp = collator.compare(aTopics, bTopics);
        return cmp !== 0 ? cmp * dir : collator.compare(a.title || "", b.title || "");
      }
      const aTime = new Date(a.created_at).getTime() || 0;
      const bTime = new Date(b.created_at).getTime() || 0;
      if (aTime !== bTime) return (aTime - bTime) * dir;
      return collator.compare(a.title || "", b.title || "");
    });

    return list;
  }, [documents, filterQuery, selectedTopic, sortKey, sortDir]);

  function renderSortIndicator(key: NoteSortKey) {
    if (sortKey !== key) {
      return (
        <span className="sort-indicator inactive" aria-hidden="true">
          ↕
        </span>
      );
    }
    return (
      <span className="sort-indicator active" aria-hidden="true">
        {sortDir === "asc" ? "↑" : "↓"}
      </span>
    );
  }

  const isFiltered = Boolean(filterQuery.trim() || selectedTopic);

  return (
    <div className="noteset-view">
      <div className="noteset-header">
        <div className="noteset-title-group">
          <h1 className="noteset-title">{course.name}</h1>
          <div className="mode-pills">
            <button
              type="button"
              className={`mode-pill ${subTab === "notes" ? "active" : ""}`}
              onClick={() => onChangeSubTab("notes")}
            >
              Notes ({documents.length})
            </button>
            <button
              type="button"
              className={`mode-pill ${subTab === "exam" ? "active" : ""}`}
              onClick={() => onChangeSubTab("exam")}
            >
              Exam Prep
            </button>
          </div>
        </div>
        <button type="button" className="secondary" onClick={() => onSearchInCourse(course.id)}>
          Ask about this course
        </button>
      </div>

      {error && <div className="error-banner">{error}</div>}

      {subTab === "notes" ? (
        <>
          <label
            className={`upload-dropzone ${dragging ? "dragging" : ""} ${busy ? "busy" : ""}`}
            onDragOver={(e: DragEvent<HTMLLabelElement>) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e: DragEvent<HTMLLabelElement>) => {
              e.preventDefault();
              setDragging(false);
              handleNoteFiles(e.dataTransfer.files);
            }}
          >
            <input
              type="file"
              accept="application/pdf,.pdf,application/zip,.zip,image/png,image/jpeg,image/webp,image/heic,.png,.jpg,.jpeg,.webp,.heic"
              multiple
              hidden
              disabled={busy}
              onChange={(e) => {
                handleNoteFiles(e.target.files);
                e.currentTarget.value = "";
              }}
            />
            <span className="upload-dropzone-icon" aria-hidden="true">
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
                <path
                  d="M12 16V4m0 0-4 4m4-4 4 4M4 17v2a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-2"
                  stroke="currentColor"
                  strokeWidth="1.9"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </span>
            <span className="upload-dropzone-text">
              {busy
                ? uploadStatus || "Uploading..."
                : "Drop PDFs, photos (.png, .jpg, .heic), or a .zip bundle here"}
            </span>
          </label>

          {documents.length > 0 && (
            <div className="notes-filter-bar">
              <div className="notes-filter-input-wrap">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                  <circle cx="11" cy="11" r="7" stroke="currentColor" strokeWidth="2" />
                  <path d="m20 20-3.5-3.5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
                </svg>
                <input
                  className="notes-filter-input"
                  placeholder="Filter notes by title or topic..."
                  value={filterQuery}
                  onChange={(e) => setFilterQuery(e.target.value)}
                />
                {filterQuery && (
                  <button
                    type="button"
                    className="notes-filter-clear"
                    onClick={() => setFilterQuery("")}
                    aria-label="Clear filter"
                  >
                    ✕
                  </button>
                )}
              </div>

              {selectedTopic && (
                <button
                  type="button"
                  className="topic-filter-pill"
                  onClick={() => setSelectedTopic(null)}
                  title="Clear topic filter"
                >
                  Topic: {selectedTopic} ✕
                </button>
              )}

              {isFiltered && (
                <span className="notes-filter-count">
                  Showing {filteredAndSortedDocuments.length} of {documents.length}
                </span>
              )}
            </div>
          )}

          <div className="notes-table-wrap">
            <table className="notes-table">
              <thead>
                <tr>
                  <th aria-sort={sortKey === "title" ? (sortDir === "asc" ? "ascending" : "descending") : "none"}>
                    <button
                      type="button"
                      className={`sort-header-btn ${sortKey === "title" ? "active" : ""}`}
                      onClick={() => handleSort("title")}
                    >
                      <span>Note</span>
                      {renderSortIndicator("title")}
                    </button>
                  </th>
                  <th aria-sort={sortKey === "topics" ? (sortDir === "asc" ? "ascending" : "descending") : "none"}>
                    <button
                      type="button"
                      className={`sort-header-btn ${sortKey === "topics" ? "active" : ""}`}
                      onClick={() => handleSort("topics")}
                    >
                      <span>Topics covered</span>
                      {renderSortIndicator("topics")}
                    </button>
                  </th>
                  <th aria-sort={sortKey === "created_at" ? (sortDir === "asc" ? "ascending" : "descending") : "none"}>
                    <button
                      type="button"
                      className={`sort-header-btn ${sortKey === "created_at" ? "active" : ""}`}
                      onClick={() => handleSort("created_at")}
                    >
                      <span>Uploaded</span>
                      {renderSortIndicator("created_at")}
                    </button>
                  </th>
                  <th className="col-right">Download</th>
                </tr>
              </thead>
              <tbody>
                {filteredAndSortedDocuments.length === 0 ? (
                  <tr>
                    <td colSpan={4} className="table-empty">
                      {documents.length === 0
                        ? "No notes uploaded yet."
                        : "No notes match that filter."}
                    </td>
                  </tr>
                ) : (
                  filteredAndSortedDocuments.map((doc) => {
                    const gen = doc.latest_generation;
                    const isReady = gen?.status === "active";
                    const isFailed = gen?.status === "failed";
                    const versionId = doc.active_version_id || gen?.document_version_id || null;
                    const isEditing = editingDocId === doc.id;
                    const isConfirmingDelete = confirmDeleteKey === `doc:${doc.id}`;

                    return (
                      <tr key={doc.id}>
                        <td>
                          {isEditing ? (
                            <form
                              className="inline-rename-form"
                              onSubmit={(e) => {
                                e.preventDefault();
                                handleSaveRename(doc);
                              }}
                            >
                              <input
                                className="inline-rename-input"
                                value={editingTitle}
                                onChange={(e) => setEditingTitle(e.target.value)}
                                onBlur={() => handleSaveRename(doc)}
                                onKeyDown={(e) => {
                                  if (e.key === "Escape") {
                                    e.stopPropagation();
                                    setEditingDocId(null);
                                  }
                                }}
                                autoFocus
                              />
                            </form>
                          ) : (
                            <div className="note-title-cell">
                              <button
                                type="button"
                                className="table-note-link"
                                disabled={!doc.active_version_id}
                                onClick={() => onOpenDocumentPage(doc)}
                              >
                                <span
                                  className={`status-dot ${isReady ? "ready" : isFailed ? "failed" : "working"}`}
                                />
                                <span>{doc.title}</span>
                              </button>
                              <button
                                type="button"
                                className="inline-rename-btn"
                                onClick={() => {
                                  setEditingDocId(doc.id);
                                  setEditingTitle(doc.title);
                                }}
                                title="Rename note"
                                aria-label={`Rename ${doc.title}`}
                              >
                                ✎
                              </button>
                            </div>
                          )}
                        </td>
                        <td>
                          {doc.topics && doc.topics.length > 0 ? (
                            <div className="topic-chips">
                              {doc.topics.map((topic) => {
                                const isActiveTopic =
                                  selectedTopic?.toLowerCase() === topic.toLowerCase();
                                return (
                                  <button
                                    key={topic}
                                    type="button"
                                    className={`topic-chip clickable ${isActiveTopic ? "active-filter" : ""}`}
                                    onClick={() =>
                                      setSelectedTopic((curr) =>
                                        curr?.toLowerCase() === topic.toLowerCase() ? null : topic
                                      )
                                    }
                                    title={
                                      isActiveTopic
                                        ? "Clear topic filter"
                                        : `Filter notes by "${topic}"`
                                    }
                                  >
                                    {topic}
                                  </button>
                                );
                              })}
                            </div>
                          ) : (
                            <div className="index-progress-cell">
                              <div className="index-status-line">
                                <span className="muted">
                                  {isFailed
                                    ? "Failed"
                                    : isReady
                                      ? "—"
                                      : gen?.total_chunks
                                        ? `Indexing (${gen.processed_chunks}/${gen.total_chunks})...`
                                        : `Indexing (${gen?.status || "queued"})...`}
                                </span>
                                {isFailed && (
                                  <button
                                    type="button"
                                    className="retry-pill-btn"
                                    onClick={() => handleRetryDoc(doc.id)}
                                  >
                                    Retry
                                  </button>
                                )}
                              </div>
                              {!isReady && !isFailed && (
                                <div className="index-progress-track">
                                  <div
                                    className="index-progress-fill"
                                    style={{
                                      width: `${
                                        gen?.total_chunks
                                          ? Math.max(
                                              18,
                                              Math.round((gen.processed_chunks / gen.total_chunks) * 100)
                                            )
                                          : gen?.status === "chunking"
                                            ? 40
                                            : gen?.status === "extracting"
                                              ? 22
                                              : 12
                                      }%`,
                                    }}
                                  />
                                </div>
                              )}
                            </div>
                          )}
                        </td>
                        <td className="table-date">{formatDate(doc.created_at)}</td>
                        <td className="col-right">
                          <div className="table-actions">
                            {isConfirmingDelete ? (
                              <>
                                <button
                                  type="button"
                                  className="confirm-delete-btn"
                                  onClick={() => handleDeleteDoc(doc.id)}
                                  title="Click to permanently delete this note"
                                >
                                  Confirm?
                                </button>
                                <button
                                  type="button"
                                  className="btn-ghost-sm"
                                  onClick={() => setConfirmDeleteKey(null)}
                                >
                                  Cancel
                                </button>
                              </>
                            ) : (
                              <>
                                {versionId ? (
                                  <a
                                    className="download-link"
                                    href={buildPdfFileUrl(doc.id, versionId, true)}
                                    download
                                  >
                                    Download
                                  </a>
                                ) : (
                                  <span className="muted">—</span>
                                )}
                                <button
                                  type="button"
                                  className="icon-delete-btn"
                                  onClick={() => handleDeleteDoc(doc.id)}
                                  title="Delete"
                                >
                                  ✕
                                </button>
                              </>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </>
      ) : (
        <div className="exam-prep-flow">
          {/* STEP 1: Study Guide / Cheat Sheet + Professor Study Sheets */}
          <div className="card exam-step-card">
            <div className="exam-step-header">
              <span className="step-badge">1</span>
              <div>
                <h3>Build Study Guide or Cheat Sheet</h3>
                <p className="muted">
                  Uses your uploaded course notes plus any extra midterm/final study sheets from your professor.
                </p>
              </div>
            </div>

            <div className="exam-controls-row">
              <input
                value={examName}
                onChange={(e) => setExamName(e.target.value)}
                placeholder="Exam name (e.g. Final Exam)"
              />
              <div className="mode-pills">
                <button
                  type="button"
                  className={`mode-pill ${guideFormat === "study_guide" ? "active" : ""}`}
                  onClick={() => setGuideFormat("study_guide")}
                >
                  Study Guide
                </button>
                <button
                  type="button"
                  className={`mode-pill ${guideFormat === "cheat_sheet" ? "active" : ""}`}
                  onClick={() => setGuideFormat("cheat_sheet")}
                >
                  Cheat Sheet
                </button>
              </div>
              <label className="btn-like secondary">
                + Add professor study sheets
                <input
                  type="file"
                  accept="application/pdf,.pdf,image/png,image/jpeg,image/webp,image/heic,.png,.jpg,.jpeg,.webp,.heic"
                  multiple
                  hidden
                  onChange={(e) => {
                    if (e.target.files) {
                      setExtraSheets((prev) => [...prev, ...Array.from(e.target.files!)]);
                    }
                    e.currentTarget.value = "";
                  }}
                />
              </label>
              <button
                type="button"
                disabled={creatingGuide || (documents.length === 0 && extraSheets.length === 0)}
                onClick={handleCreateStudyGuide}
              >
                {creatingGuide ? "Generating..." : "Generate PDF"}
              </button>
            </div>

            {extraSheets.length > 0 && (
              <div className="staged-chips" style={{ marginTop: 12 }}>
                {extraSheets.map((f, idx) => (
                  <span key={`${f.name}-${idx}`} className="staged-chip">
                    <span>{f.name}</span>
                    <button
                      type="button"
                      className="staged-remove"
                      onClick={() => setExtraSheets((prev) => prev.filter((_, i) => i !== idx))}
                    >
                      ✕
                    </button>
                  </span>
                ))}
              </div>
            )}

            {studyGuides.length > 0 && (
              <div className="generated-guides-list">
                {studyGuides.map((g) => {
                  const title = `${g.exam_name} — ${g.guide_format === "cheat_sheet" ? "Cheat Sheet" : "Study Guide"}`;
                  const isConfirming = confirmDeleteKey === `guide:${g.id}`;
                  return (
                    <div
                      key={g.id}
                      className={`guide-row ${selectedGuideId === g.id ? "selected" : ""}`}
                      onClick={() => setSelectedGuideId(g.id)}
                    >
                      <div>
                        <strong>{title}</strong>
                        <div className="muted" style={{ fontSize: "0.78rem" }}>
                          {formatDate(g.created_at)}
                          {g.extra_files.length > 0 ? ` · +${g.extra_files.length} professor sheet(s)` : ""}
                        </div>
                      </div>
                      <div className="table-actions">
                        {isConfirming ? (
                          <>
                            <button
                              type="button"
                              className="confirm-delete-btn"
                              onClick={(e) => {
                                e.stopPropagation();
                                handleDeleteGuide(g.id);
                              }}
                              title="Click to permanently delete this guide"
                            >
                              Confirm?
                            </button>
                            <button
                              type="button"
                              className="btn-ghost-sm"
                              onClick={(e) => {
                                e.stopPropagation();
                                setConfirmDeleteKey(null);
                              }}
                            >
                              Cancel
                            </button>
                          </>
                        ) : (
                          <>
                            <button
                              type="button"
                              className="view-pdf-btn"
                              onClick={(e) => {
                                e.stopPropagation();
                                onOpenDirectPdf(`${course.code} ${title}`, buildDownloadUrl(g.pdf_url));
                              }}
                            >
                              View
                            </button>
                            <a
                              className="download-link"
                              href={buildDownloadUrl(g.pdf_url)}
                              download
                              onClick={(e) => e.stopPropagation()}
                            >
                              Download PDF
                            </a>
                            <button
                              type="button"
                              className="icon-delete-btn"
                              onClick={(e) => {
                                e.stopPropagation();
                                handleDeleteGuide(g.id);
                              }}
                              title="Delete"
                            >
                              ✕
                            </button>
                          </>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* STEP 2: Generate 1 Mock Exam (requires >= 2 previous exams) */}
          <div className="card exam-step-card">
            <div className="exam-step-header">
              <span className="step-badge">2</span>
              <div>
                <h3>Generate Mock Exam</h3>
                <p className="muted">
                  Submit <strong>at least 2 previous exams</strong> so Notra can generate a mock exam PDF and separate answer key matching your professor’s style.
                </p>
              </div>
            </div>

            <label
              className={`upload-dropzone ${examDragging ? "dragging" : ""}`}
              onDragOver={(e) => {
                e.preventDefault();
                setExamDragging(true);
              }}
              onDragLeave={() => setExamDragging(false)}
              onDrop={(e) => {
                e.preventDefault();
                setExamDragging(false);
                addPastExamFiles(e.dataTransfer.files);
              }}
            >
              <input
                type="file"
                accept="application/pdf,.pdf,image/png,image/jpeg,image/webp,image/heic,.png,.jpg,.jpeg,.webp,.heic"
                multiple
                hidden
                onChange={(e) => {
                  addPastExamFiles(e.target.files);
                  e.currentTarget.value = "";
                }}
              />
              <span className="upload-dropzone-text">
                Drop at least 2 previous midterms or finals (PDFs or photos) here —{" "}
                <strong>{pastExamFiles.length} added</strong>
                {needsMoreExams ? ` (need ${2 - pastExamFiles.length} more)` : " ✓"}
              </span>
            </label>

            {pastExamFiles.length > 0 && (
              <div className="staged-files-box">
                <div className="staged-chips">
                  {pastExamFiles.map((f, idx) => (
                    <span key={`${f.name}-${idx}`} className="staged-chip">
                      <span>{f.name}</span>
                      <button
                        type="button"
                        className="staged-remove"
                        onClick={() => setPastExamFiles((prev) => prev.filter((_, i) => i !== idx))}
                      >
                        ✕
                      </button>
                    </span>
                  ))}
                </div>

                <div className="exam-controls-row">
                  <div className="mode-pills">
                    <button
                      type="button"
                      className={`mode-pill ${examType === "midterm" ? "active" : ""}`}
                      onClick={() => setExamType("midterm")}
                    >
                      Midterm
                    </button>
                    <button
                      type="button"
                      className={`mode-pill ${examType === "final" ? "active" : ""}`}
                      onClick={() => setExamType("final")}
                    >
                      Final
                    </button>
                  </div>

                  <select
                    className="course-filter-select"
                    value={questionCount}
                    onChange={(e) => setQuestionCount(Number(e.target.value))}
                  >
                    {[6, 8, 10, 12].map((n) => (
                      <option key={n} value={n}>
                        {n} questions
                      </option>
                    ))}
                  </select>

                  <button
                    type="button"
                    disabled={generatingExams || needsMoreExams}
                    onClick={handleGenerateMockExams}
                  >
                    {generatingExams
                      ? "Generating exam..."
                      : needsMoreExams
                        ? `Add ${2 - pastExamFiles.length} more past exam(s)`
                        : `Generate Mock ${examType === "final" ? "Final" : "Midterm"}`}
                  </button>
                </div>
              </div>
            )}

            {mockExams.length > 0 && (
              <div className="notes-table-wrap">
                <table className="notes-table">
                  <thead>
                    <tr>
                      <th>Mock Exam</th>
                      <th>Questions</th>
                      <th>Created</th>
                      <th className="col-right">Open / Download</th>
                    </tr>
                  </thead>
                  <tbody>
                    {mockExams.map((ex) => {
                      const examLabel = `${ex.course_code} Mock ${ex.exam_type === "final" ? "Final" : "Midterm"} #${ex.exam_number}`;
                      const isConfirming = confirmDeleteKey === `exam:${ex.id}`;
                      return (
                        <tr key={ex.id}>
                          <td>
                            <strong>{examLabel}</strong>
                          </td>
                          <td>{ex.question_count}</td>
                          <td className="table-date">{formatDate(ex.created_at)}</td>
                          <td className="col-right">
                            <div className="table-actions">
                              {isConfirming ? (
                                <>
                                  <button
                                    type="button"
                                    className="confirm-delete-btn"
                                    onClick={() => handleDeleteMockExam(ex.id)}
                                    title="Click to permanently delete this mock exam"
                                  >
                                    Confirm?
                                  </button>
                                  <button
                                    type="button"
                                    className="btn-ghost-sm"
                                    onClick={() => setConfirmDeleteKey(null)}
                                  >
                                    Cancel
                                  </button>
                                </>
                              ) : (
                                <>
                                  <button
                                    type="button"
                                    className="view-pdf-btn"
                                    onClick={() =>
                                      onOpenDirectPdf(examLabel, buildDownloadUrl(ex.exam_pdf_url))
                                    }
                                  >
                                    View Exam
                                  </button>
                                  <a
                                    className="download-link"
                                    href={buildDownloadUrl(ex.exam_pdf_url)}
                                    download
                                  >
                                    Exam PDF
                                  </a>
                                  <button
                                    type="button"
                                    className="view-pdf-btn"
                                    onClick={() =>
                                      onOpenDirectPdf(
                                        `${examLabel} — Answer Key`,
                                        buildDownloadUrl(ex.key_pdf_url)
                                      )
                                    }
                                  >
                                    View Key
                                  </button>
                                  <a
                                    className="download-link key-link"
                                    href={buildDownloadUrl(ex.key_pdf_url)}
                                    download
                                  >
                                    Key PDF
                                  </a>
                                  <button
                                    type="button"
                                    className="icon-delete-btn"
                                    onClick={() => handleDeleteMockExam(ex.id)}
                                    title="Delete"
                                  >
                                    ✕
                                  </button>
                                </>
                              )}
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
