import { DragEvent, FormEvent, useState } from "react";
import { createCourse, uploadDocument, uploadZipBundle } from "../api/client";
import { Course, DocumentItem } from "../types";

interface SidebarProps {
  courses: Course[];
  documents: DocumentItem[];
  activeCourseId: string | null;
  onGoHomeSearch: () => void;
  onSelectCourse: (courseId: string) => void;
  onOpenSettings: () => void;
  onRefresh: () => Promise<void>;
  onNotify?: (msg: string) => void;
}

export function Sidebar({
  courses,
  documents,
  activeCourseId,
  onGoHomeSearch,
  onSelectCourse,
  onOpenSettings,
  onRefresh,
  onNotify,
}: SidebarProps) {
  const [creating, setCreating] = useState(false);
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [dragOverCourseId, setDragOverCourseId] = useState<string | null>(null);

  async function handleDropOnCourse(e: DragEvent<HTMLButtonElement>, course: Course) {
    e.preventDefault();
    setDragOverCourseId(null);
    const files = e.dataTransfer.files;
    if (!files || files.length === 0) return;
    let uploaded = 0;
    let skipped = 0;
    for (const file of Array.from(files)) {
      try {
        if (file.name.toLowerCase().endsWith(".zip")) {
          const res = await uploadZipBundle(course.id, file);
          uploaded += res.uploaded_count;
          skipped += res.skipped?.length || 0;
        } else {
          await uploadDocument(course.id, file);
          uploaded += 1;
        }
      } catch {
        skipped += 1;
      }
    }
    if (uploaded > 0) {
      await onRefresh();
      const suffix = skipped > 0 ? ` · ${skipped} skipped` : "";
      onNotify?.(`Uploaded ${uploaded} note(s) to ${course.code}${suffix}`);
    } else if (skipped > 0) {
      onNotify?.("Skipped unsupported file(s) — drop PDFs, photos, or .zip");
    }
  }

  const docCounts = new Map<string, number>();
  for (const d of documents) {
    docCounts.set(d.course_id, (docCounts.get(d.course_id) || 0) + 1);
  }

  async function handleCreateCourse(e: FormEvent) {
    e.preventDefault();
    if (!code.trim() || !name.trim()) return;
    setBusy(true);
    setErr(null);
    try {
      const created = await createCourse(code.trim(), name.trim());
      setCode("");
      setName("");
      setCreating(false);
      await onRefresh();
      onSelectCourse(created.id);
    } catch (error: any) {
      setErr(error.message || "Could not create course.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <aside className="sidebar">
      <div className="sidebar-top">
        <button
          type="button"
          className="logo-btn"
          onClick={onGoHomeSearch}
          title="Back to Search"
        >
          <span className="logo-icon" aria-hidden="true">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none">
              <rect
                x="3"
                y="2.5"
                width="18"
                height="19"
                rx="4.5"
                stroke="currentColor"
                strokeWidth="1.75"
              />
              <path
                d="M7.5 16V8L13.5 16V8"
                stroke="currentColor"
                strokeWidth="1.9"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
              <circle cx="16.8" cy="15.8" r="1.7" fill="currentColor" />
            </svg>
          </span>
          <span className="logo-wordmark">Notra</span>
        </button>

        <button
          type="button"
          className={`sidebar-search-btn ${activeCourseId === null ? "active" : ""}`}
          onClick={onGoHomeSearch}
        >
          <span className="sidebar-search-left">
            <svg width="17" height="17" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <circle cx="11" cy="11" r="7" stroke="currentColor" strokeWidth="2.1" />
              <path d="m20 20-3.5-3.5" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" />
            </svg>
            <span>Search</span>
          </span>
        </button>

        <button
          type="button"
          className="new-course-btn"
          onClick={() => {
            setCreating((v) => !v);
            setErr(null);
          }}
        >
          <span className="plus-glyph">+</span>
          New course
        </button>

        {creating && (
          <form className="sidebar-create-form" onSubmit={handleCreateCourse}>
            <input
              placeholder="Code (e.g. CS301)"
              value={code}
              onChange={(e) => setCode(e.target.value)}
              required
              autoFocus
            />
            <input
              placeholder="Course name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              required
            />
            {err && <div className="sidebar-error">{err}</div>}
            <div className="sidebar-create-actions">
              <button type="submit" className="btn-primary-sm" disabled={busy}>
                {busy ? "Adding..." : "Add"}
              </button>
              <button
                type="button"
                className="btn-ghost-sm"
                onClick={() => {
                  setCreating(false);
                  setErr(null);
                }}
              >
                Cancel
              </button>
            </div>
          </form>
        )}
      </div>

      <div className="sidebar-section-label">Courses</div>

      <nav className="course-list" aria-label="Course library">
        {courses.length === 0 ? (
          <div className="sidebar-empty">No courses yet. Create one above to upload notes.</div>
        ) : (
          courses.map((course) => {
            const count = docCounts.get(course.id) || 0;
            const isActive = activeCourseId === course.id;
            return (
              <button
                key={course.id}
                type="button"
                className={`course-item ${isActive ? "active" : ""} ${
                  dragOverCourseId === course.id ? "drop-target" : ""
                }`}
                onClick={() => onSelectCourse(course.id)}
                onDragOver={(e) => {
                  e.preventDefault();
                  setDragOverCourseId(course.id);
                }}
                onDragLeave={() => {
                  if (dragOverCourseId === course.id) setDragOverCourseId(null);
                }}
                onDrop={(e) => handleDropOnCourse(e, course)}
              >
                <span className="course-item-main">
                  <span className="course-item-name">{course.name}</span>
                  <span className="course-item-code">{course.code}</span>
                </span>
                <span className="course-count">{count}</span>
              </button>
            );
          })
        )}
      </nav>

      <div className="sidebar-footer">
        <button type="button" className="settings-btn" onClick={onOpenSettings}>
          <svg width="17" height="17" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path
              d="M12 15.5A3.5 3.5 0 1 0 12 8.5a3.5 3.5 0 0 0 0 7Z"
              stroke="currentColor"
              strokeWidth="1.8"
            />
            <path
              d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1Z"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
          <span>Settings</span>
        </button>
      </div>
    </aside>
  );
}
