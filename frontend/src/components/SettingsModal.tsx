import { FormEvent, useState } from "react";
import { createCourse, deleteCourse } from "../api/client";
import { Course, ThemeId, UserProfile } from "../types";

interface SettingsModalProps {
  open: boolean;
  onClose: () => void;
  user: UserProfile | null;
  theme: ThemeId;
  onChangeTheme: (theme: ThemeId) => void;
  devMode: boolean;
  onToggleDevMode: (enabled: boolean) => void;
  courses: Course[];
  onRefresh: () => Promise<void>;
  onCourseDeleted: (courseId: string) => void;
}

type SettingsTab = "profile" | "appearance" | "courses";

const THEMES: { id: ThemeId; name: string; swatchBg: string; swatchAccent: string }[] = [
  { id: "obsidian", name: "Obsidian Green", swatchBg: "#07090b", swatchAccent: "#10b981" },
  { id: "emerald-night", name: "Emerald Night", swatchBg: "#0a1210", swatchAccent: "#34d399" },
  { id: "light", name: "Paper Light", swatchBg: "#f8faf9", swatchAccent: "#059669" },
];

export function SettingsModal({
  open,
  onClose,
  user,
  theme,
  onChangeTheme,
  devMode,
  onToggleDevMode,
  courses,
  onRefresh,
  onCourseDeleted,
}: SettingsModalProps) {
  const [tab, setTab] = useState<SettingsTab>("appearance");
  const [newCode, setNewCode] = useState("");
  const [newName, setNewName] = useState("");
  const [busy, setBusy] = useState(false);
  const [courseErr, setCourseErr] = useState<string | null>(null);

  if (!open) return null;

  async function handleAddCourse(e: FormEvent) {
    e.preventDefault();
    if (!newCode.trim() || !newName.trim()) return;
    setBusy(true);
    setCourseErr(null);
    try {
      await createCourse(newCode.trim(), newName.trim());
      setNewCode("");
      setNewName("");
      await onRefresh();
    } catch (err: any) {
      setCourseErr(err.message || "Could not add course.");
    } finally {
      setBusy(false);
    }
  }

  async function handleDeleteCourse(course: Course) {
    setBusy(true);
    setCourseErr(null);
    try {
      await deleteCourse(course.id);
      onCourseDeleted(course.id);
      await onRefresh();
    } catch (err: any) {
      setCourseErr(err.message || "Could not delete course.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-panel" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h2>Settings</h2>
          <button type="button" className="btn-ghost-sm" onClick={onClose} aria-label="Close">
            ✕
          </button>
        </div>

        <div className="modal-tabs">
          <button
            type="button"
            className={tab === "appearance" ? "active" : ""}
            onClick={() => setTab("appearance")}
          >
            Appearance
          </button>
          <button
            type="button"
            className={tab === "courses" ? "active" : ""}
            onClick={() => setTab("courses")}
          >
            Courses
          </button>
          <button
            type="button"
            className={tab === "profile" ? "active" : ""}
            onClick={() => setTab("profile")}
          >
            Storage
          </button>
        </div>

        <div className="modal-body">
          <div key={tab} className="tab-transition">
            {tab === "appearance" && (
              <div className="settings-section">
                <div className="theme-grid">
                  {THEMES.map((t) => (
                    <button
                      key={t.id}
                      type="button"
                      className={`theme-card ${theme === t.id ? "selected" : ""}`}
                      onClick={() => onChangeTheme(t.id)}
                    >
                      <div className="theme-swatch" style={{ background: t.swatchBg }}>
                        <span className="theme-swatch-dot" style={{ background: t.swatchAccent }} />
                      </div>
                      <div className="theme-card-name">{t.name}</div>
                    </button>
                  ))}
                </div>

                <label className="checkbox-inline settings-dev-row">
                  <input
                    type="checkbox"
                    checked={devMode}
                    onChange={(e) => onToggleDevMode(e.target.checked)}
                  />
                  Show developer search metrics
                </label>
              </div>
            )}

            {tab === "courses" && (
              <div className="settings-section">
                <form className="form-row" onSubmit={handleAddCourse}>
                  <input
                    placeholder="Code (e.g. CS301)"
                    value={newCode}
                    onChange={(e) => setNewCode(e.target.value)}
                    required
                  />
                  <input
                    placeholder="Course name"
                    value={newName}
                    onChange={(e) => setNewName(e.target.value)}
                    required
                  />
                  <button type="submit" disabled={busy}>
                    Add
                  </button>
                </form>

                {courseErr && <div className="error-banner">{courseErr}</div>}

                <div className="settings-course-list">
                  {courses.length === 0 ? (
                    <p className="muted">No courses yet.</p>
                  ) : (
                    courses.map((c) => (
                      <div key={c.id} className="settings-course-row">
                        <div>
                          <strong>{c.name}</strong>
                          <span className="pill">{c.code}</span>
                        </div>
                        <button
                          type="button"
                          className="btn-ghost-sm danger-ghost"
                          disabled={busy}
                          onClick={() => handleDeleteCourse(c)}
                        >
                          Delete
                        </button>
                      </div>
                    ))
                  )}
                </div>
              </div>
            )}

            {tab === "profile" && (
              <div className="settings-section">
                <div className="detail-grid">
                  <div className="detail-row">
                    <span className="detail-label">Workspace</span>
                    <span className="detail-value">{user?.display_name || "This Mac"}</span>
                  </div>
                  <div className="detail-row">
                    <span className="detail-label">Storage mode</span>
                    <span className="detail-value">100% Local (Offline-ready)</span>
                  </div>
                  <div className="detail-row">
                    <span className="detail-label">AI Models</span>
                    <span className="detail-value">Local CPU (BGE + MiniLM)</span>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
