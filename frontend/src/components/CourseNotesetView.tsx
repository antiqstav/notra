import { DragEvent, useEffect, useState } from "react";
import {
  buildMockExamDownloadUrl,
  buildPdfFileUrl,
  deleteBookmark,
  deleteDocument,
  deleteMockExam,
  generateMockExam,
  listMockExams,
  uploadDocument,
} from "../api/client";
import { BookmarkItem, Course, DocumentItem, MockExamItem } from "../types";

interface CourseNotesetViewProps {
  course: Course;
  documents: DocumentItem[];
  bookmarks: BookmarkItem[];
  onRefresh: () => Promise<void>;
  onOpenDocumentPage: (doc: DocumentItem) => void;
  onOpenBookmark: (bm: BookmarkItem) => void;
  onSearchInCourse: (courseId: string) => void;
}

function formatDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

export function CourseNotesetView({
  course,
  documents,
  bookmarks,
  onRefresh,
  onOpenDocumentPage,
  onOpenBookmark,
  onSearchInCourse,
}: CourseNotesetViewProps) {
  const [subTab, setSubTab] = useState<"notes" | "pinned" | "exam">("notes");
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Mock Exam Generator state
  const [pastExamFiles, setPastExamFiles] = useState<File[]>([]);
  const [examType, setExamType] = useState<"midterm" | "final">("final");
  const [questionCount, setQuestionCount] = useState<number>(8);
  const [examDragging, setExamDragging] = useState(false);
  const [generatingExam, setGeneratingExam] = useState(false);
  const [mockExams, setMockExams] = useState<MockExamItem[]>([]);

  useEffect(() => {
    listMockExams(course.id)
      .then(setMockExams)
      .catch(() => setMockExams([]));
  }, [course.id]);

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

  async function handleFiles(files: FileList | null) {
    if (!files || files.length === 0) return;
    setBusy(true);
    setError(null);
    try {
      for (const file of Array.from(files)) {
        await uploadDocument(course.id, file);
      }
      await onRefresh();
    } catch (err: any) {
      setError(err.message || "Upload failed.");
    } finally {
      setBusy(false);
    }
  }

  function handleDrop(e: DragEvent<HTMLLabelElement>) {
    e.preventDefault();
    setDragging(false);
    handleFiles(e.dataTransfer.files);
  }

  async function handleDelete(docId: string) {
    setBusy(true);
    setError(null);
    try {
      await deleteDocument(docId);
      await onRefresh();
    } catch (err: any) {
      setError(err.message || "Could not remove note.");
    } finally {
      setBusy(false);
    }
  }

  async function handleRemoveBookmark(bookmarkId: string) {
    try {
      await deleteBookmark(bookmarkId);
      await onRefresh();
    } catch (err: any) {
      setError(err.message || "Could not unpin item.");
    }
  }

  function addPastExamFiles(files: FileList | null) {
    if (!files || files.length === 0) return;
    const incoming = Array.from(files).filter((f) => f.name.toLowerCase().endsWith(".pdf"));
    if (incoming.length === 0) return;
    setPastExamFiles((prev) => [...prev, ...incoming]);
  }

  async function handleGenerateExam() {
    if (pastExamFiles.length === 0) return;
    setGeneratingExam(true);
    setError(null);
    try {
      const created = await generateMockExam({
        courseId: course.id,
        examType,
        questionCount,
        files: pastExamFiles,
      });
      setMockExams((prev) => [created, ...prev]);
      setPastExamFiles([]);
    } catch (err: any) {
      setError(err.message || "Failed to generate mock exam.");
    } finally {
      setGeneratingExam(false);
    }
  }

  async function handleDeleteMockExam(examId: string) {
    try {
      await deleteMockExam(examId);
      setMockExams((prev) => prev.filter((e) => e.id !== examId));
    } catch (err: any) {
      setError(err.message || "Could not delete mock exam.");
    }
  }

  return (
    <div className="noteset-view">
      <div className="noteset-header">
        <div className="noteset-title-group">
          <h1 className="noteset-title">{course.name}</h1>
          <div className="mode-pills">
            <button
              type="button"
              className={`mode-pill ${subTab === "notes" ? "active" : ""}`}
              onClick={() => setSubTab("notes")}
            >
              Notes ({documents.length})
            </button>
            <button
              type="button"
              className={`mode-pill ${subTab === "pinned" ? "active" : ""}`}
              onClick={() => setSubTab("pinned")}
            >
              Pinned ({bookmarks.length})
            </button>
            <button
              type="button"
              className={`mode-pill ${subTab === "exam" ? "active" : ""}`}
              onClick={() => setSubTab("exam")}
            >
              Mock Exam
            </button>
          </div>
        </div>
        <button type="button" className="secondary" onClick={() => onSearchInCourse(course.id)}>
          Search course
        </button>
      </div>

      {error && <div className="error-banner">{error}</div>}

      {subTab === "notes" ? (
        <>
          <label
            className={`upload-dropzone ${dragging ? "dragging" : ""} ${busy ? "busy" : ""}`}
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={handleDrop}
          >
            <input
              type="file"
              accept=".pdf,.pptx,.md,.txt,application/pdf,application/vnd.openxmlformats-officedocument.presentationml.presentation,text/markdown,text/plain"
              multiple
              hidden
              disabled={busy}
              onChange={(e) => {
                handleFiles(e.target.files);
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
              {busy ? "Uploading..." : "Drop PDF, PowerPoint (.pptx), or Markdown (.md) notes here"}
            </span>
          </label>

          <div className="notes-table-wrap">
            <table className="notes-table">
              <thead>
                <tr>
                  <th>Note</th>
                  <th>Topics covered</th>
                  <th>Uploaded</th>
                  <th className="col-right">Download</th>
                </tr>
              </thead>
              <tbody>
                {documents.length === 0 ? (
                  <tr>
                    <td colSpan={4} className="table-empty">
                      No notes uploaded yet.
                    </td>
                  </tr>
                ) : (
                  documents.map((doc) => {
                    const gen = doc.latest_generation;
                    const isReady = gen?.status === "active";
                    const isFailed = gen?.status === "failed";
                    const versionId = doc.active_version_id || gen?.document_version_id || null;

                    return (
                      <tr key={doc.id}>
                        <td>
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
                            {doc.source_format && doc.source_format !== "pdf" && (
                              <span className="pill muted-pill">{doc.source_format.toUpperCase()}</span>
                            )}
                          </button>
                        </td>
                        <td>
                          {doc.topics && doc.topics.length > 0 ? (
                            <div className="topic-chips">
                              {doc.topics.map((topic) => (
                                <span key={topic} className="topic-chip">
                                  {topic}
                                </span>
                              ))}
                            </div>
                          ) : (
                            <div className="index-progress-cell">
                              <span className="muted">
                                {isFailed
                                  ? "Failed"
                                  : isReady
                                    ? "—"
                                    : gen?.total_chunks
                                      ? `Indexing (${gen.processed_chunks}/${gen.total_chunks})...`
                                      : `Indexing (${gen?.status || "queued"})...`}
                              </span>
                              {!isReady && !isFailed && (
                                <div className="index-progress-track">
                                  <div
                                    className="index-progress-fill"
                                    style={{
                                      width: `${
                                        gen?.total_chunks
                                          ? Math.max(18, Math.round((gen.processed_chunks / gen.total_chunks) * 100))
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
                              onClick={() => handleDelete(doc.id)}
                              aria-label={`Delete ${doc.title}`}
                              title="Delete"
                            >
                              ✕
                            </button>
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
      ) : subTab === "pinned" ? (
        <div className="pinboard-section">
          {bookmarks.length === 0 ? (
            <div className="empty-state">
              No pinned notes for {course.name} yet. Click <strong>Pin</strong> on any search result or page to save it here.
            </div>
          ) : (
            <div className="pinboard-grid">
              {bookmarks.map((bm) => (
                <div
                  key={bm.id}
                  className="card result-card clickable-card"
                  onClick={() => onOpenBookmark(bm)}
                  role="button"
                  tabIndex={0}
                >
                  <div className="result-header">
                    <div className="result-meta-line">
                      <strong>{bm.document_title}</strong>
                      <span className="pill">p. {bm.page_number}</span>
                    </div>
                    <button
                      type="button"
                      className="icon-delete-btn"
                      onClick={(e) => {
                        e.stopPropagation();
                        handleRemoveBookmark(bm.id);
                      }}
                      title="Unpin"
                    >
                      ✕
                    </button>
                  </div>
                  {bm.heading_context && <div className="result-heading">{bm.heading_context}</div>}
                  <p className="result-excerpt-clean">{bm.excerpt}</p>
                </div>
              ))}
            </div>
          )}
        </div>
      ) : (
        <div className="mock-exam-section">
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
              accept="application/pdf,.pdf"
              multiple
              hidden
              onChange={(e) => {
                addPastExamFiles(e.target.files);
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
              Drop as many past midterms or finals (PDFs) as you want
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
                  aria-label="Number of questions"
                >
                  {[5, 8, 10, 12, 15].map((n) => (
                    <option key={n} value={n}>
                      {n} questions
                    </option>
                  ))}
                </select>

                <button type="button" disabled={generatingExam} onClick={handleGenerateExam}>
                  {generatingExam ? "Generating PDFs..." : "Generate Mock Exam"}
                </button>
              </div>
            </div>
          )}

          {mockExams.length > 0 && (
            <div className="notes-table-wrap">
              <table className="notes-table">
                <thead>
                  <tr>
                    <th>Generated Exam</th>
                    <th>Questions</th>
                    <th>Created</th>
                    <th className="col-right">Files</th>
                  </tr>
                </thead>
                <tbody>
                  {mockExams.map((ex) => (
                    <tr key={ex.id}>
                      <td>
                        <strong>
                          {ex.course_code} Mock {ex.exam_type === "final" ? "Final" : "Midterm"}
                        </strong>
                        <div className="muted" style={{ fontSize: "0.76rem", marginTop: 2 }}>
                          From {ex.source_files.length} past exam(s)
                        </div>
                      </td>
                      <td>{ex.question_count}</td>
                      <td className="table-date">{formatDate(ex.created_at)}</td>
                      <td className="col-right">
                        <div className="table-actions">
                          <a
                            className="download-link"
                            href={buildMockExamDownloadUrl(ex.exam_pdf_url)}
                            download
                          >
                            Exam PDF
                          </a>
                          <a
                            className="download-link key-link"
                            href={buildMockExamDownloadUrl(ex.key_pdf_url)}
                            download
                          >
                            Answer Key PDF
                          </a>
                          <button
                            type="button"
                            className="icon-delete-btn"
                            onClick={() => handleDeleteMockExam(ex.id)}
                            title="Delete"
                          >
                            ✕
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
