import { FormEvent, useEffect, useRef, useState } from "react";
import {
  createCourse,
  deleteCourse,
  getAiSettings,
  pullAiModelStream,
  selectAiModel,
} from "../api/client";
import { AiSettingsStatus, Course, ThemeId, UserProfile } from "../types";

interface SettingsModalProps {
  open: boolean;
  onClose: () => void;
  user: UserProfile | null;
  theme: ThemeId;
  onChangeTheme: (theme: ThemeId) => void;
  highContrast: boolean;
  onToggleHighContrast: () => void;
  courses: Course[];
  onRefresh: () => Promise<void>;
  onCourseDeleted: (courseId: string) => void;
}

type SettingsTab = "appearance" | "courses" | "storage";

const THEMES: {
  id: ThemeId;
  name: string;
  swatchBg: string;
  swatchSurface: string;
  swatchAccent: string;
}[] = [
  { id: "obsidian", name: "Obsidian Green", swatchBg: "#050708", swatchSurface: "#0e1317", swatchAccent: "#10b981" },
  { id: "emerald-night", name: "Emerald Night", swatchBg: "#060d0a", swatchSurface: "#0c1b15", swatchAccent: "#34d399" },
  { id: "sage", name: "Sage Green", swatchBg: "#070a08", swatchSurface: "#101713", swatchAccent: "#84ae8e" },
  { id: "orange", name: "Amber Orange", swatchBg: "#090705", swatchSurface: "#16110c", swatchAccent: "#f97316" },
  { id: "purple", name: "Violet Purple", swatchBg: "#07060b", swatchSurface: "#120f1c", swatchAccent: "#a855f7" },
  { id: "blue", name: "Cobalt Blue", swatchBg: "#05080d", swatchSurface: "#0d1522", swatchAccent: "#3b82f6" },
  { id: "red", name: "Crimson Red", swatchBg: "#0a0607", swatchSurface: "#170e10", swatchAccent: "#ef4444" },
  { id: "mono", name: "White on Black", swatchBg: "#000000", swatchSurface: "#121212", swatchAccent: "#ffffff" },
  { id: "light", name: "Paper Light", swatchBg: "#f6f8f7", swatchSurface: "#e7efeb", swatchAccent: "#059669" },
];

function modelMatches(a: string, b: string): boolean {
  const x = a.trim().toLowerCase();
  const y = b.trim().toLowerCase();
  if (x === y) return true;
  if (!y.includes(":") && x === `${y}:latest`) return true;
  if (!x.includes(":") && y === `${x}:latest`) return true;
  return false;
}

export function SettingsModal({
  open,
  onClose,
  user,
  theme,
  onChangeTheme,
  highContrast,
  onToggleHighContrast,
  courses,
  onRefresh,
  onCourseDeleted,
}: SettingsModalProps) {
  const [tab, setTab] = useState<SettingsTab>("appearance");
  const [newCode, setNewCode] = useState("");
  const [newName, setNewName] = useState("");
  const [busy, setBusy] = useState(false);
  const [courseErr, setCourseErr] = useState<string | null>(null);
  const [confirmCourseId, setConfirmCourseId] = useState<string | null>(null);
  const confirmTimerRef = useRef<number | null>(null);

  // Local AI model switcher state
  const [aiStatus, setAiStatus] = useState<AiSettingsStatus | null>(null);
  const [aiLoading, setAiLoading] = useState(false);
  const [aiErr, setAiErr] = useState<string | null>(null);
  const [switchingModel, setSwitchingModel] = useState<string | null>(null);
  const [pullingModel, setPullingModel] = useState<string | null>(null);
  const [pullProgress, setPullProgress] = useState<{ status: string; percent: number | null } | null>(null);
  const pullAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!open) {
      setConfirmCourseId(null);
      return;
    }
    return () => {
      if (confirmTimerRef.current) window.clearTimeout(confirmTimerRef.current);
    };
  }, [open]);

  useEffect(() => {
    if (!open || tab !== "storage") return;
    setAiLoading(true);
    setAiErr(null);
    getAiSettings()
      .then((res) => setAiStatus(res))
      .catch((err: any) => setAiErr(err.message || "Could not load Local AI settings."))
      .finally(() => setAiLoading(false));
  }, [open, tab]);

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
    if (confirmCourseId !== course.id) {
      if (confirmTimerRef.current) window.clearTimeout(confirmTimerRef.current);
      setConfirmCourseId(course.id);
      confirmTimerRef.current = window.setTimeout(() => {
        setConfirmCourseId((curr) => (curr === course.id ? null : curr));
        confirmTimerRef.current = null;
      }, 3500);
      return;
    }
    setConfirmCourseId(null);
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

  async function handleSelectModel(modelId: string) {
    setSwitchingModel(modelId);
    setAiErr(null);
    try {
      const updated = await selectAiModel(modelId);
      setAiStatus(updated);
    } catch (err: any) {
      setAiErr(err.message || "Could not switch model.");
    } finally {
      setSwitchingModel(null);
    }
  }

  async function handlePullAndUse(modelId: string) {
    pullAbortRef.current?.abort();
    const ctrl = new AbortController();
    pullAbortRef.current = ctrl;

    setPullingModel(modelId);
    setPullProgress({ status: "Starting download...", percent: 0 });
    setAiErr(null);
    try {
      const updated = await pullAiModelStream(
        modelId,
        (p) => setPullProgress(p),
        ctrl.signal
      );
      setAiStatus(updated);
    } catch (err: any) {
      if (err?.name !== "AbortError") {
        setAiErr(err.message || `Could not download ${modelId}.`);
      }
    } finally {
      setPullingModel(null);
      setPullProgress(null);
      pullAbortRef.current = null;
    }
  }

  const extraInstalledModels = (aiStatus?.installed_models || []).filter((m) => {
    const recIds = (aiStatus?.recommended_models || []).map((r) => r.id);
    if (recIds.some((id) => modelMatches(m, id))) return false;
    if (modelMatches(m, "qwen2.5:3b")) return false;
    return true;
  });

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
            className={tab === "storage" ? "active" : ""}
            onClick={() => setTab("storage")}
          >
            Local AI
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
                        <span className="theme-swatch-bar" style={{ background: t.swatchSurface }} />
                      </div>
                      <div className="theme-card-name">{t.name}</div>
                    </button>
                  ))}
                </div>

                <div className="contrast-toggle-row">
                  <div className="contrast-toggle-info">
                    <div className="contrast-toggle-title">High Contrast Mode</div>
                    <div className="contrast-toggle-desc">
                      Pure black/white surfaces, sharper borders, and stronger focus outlines for any theme.
                    </div>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={highContrast}
                    className={`toggle-switch ${highContrast ? "on" : ""}`}
                    onClick={onToggleHighContrast}
                    aria-label="Toggle High Contrast Mode"
                  >
                    <span className="toggle-switch-knob" />
                  </button>
                </div>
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
                        <div className="table-actions">
                          {confirmCourseId === c.id ? (
                            <>
                              <button
                                type="button"
                                className="btn-ghost-sm confirm-delete-btn"
                                disabled={busy}
                                onClick={() => handleDeleteCourse(c)}
                              >
                                Confirm?
                              </button>
                              <button
                                type="button"
                                className="btn-ghost-sm"
                                disabled={busy}
                                onClick={() => setConfirmCourseId(null)}
                              >
                                Cancel
                              </button>
                            </>
                          ) : (
                            <button
                              type="button"
                              className="btn-ghost-sm danger-ghost"
                              disabled={busy}
                              onClick={() => handleDeleteCourse(c)}
                            >
                              Delete
                            </button>
                          )}
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </div>
            )}

            {tab === "storage" && (
              <div className="settings-section">
                <div className="detail-grid">
                  <div className="detail-row">
                    <span className="detail-label">Workspace</span>
                    <span className="detail-value">{user?.display_name || "This Mac"}</span>
                  </div>
                  <div className="detail-row">
                    <span className="detail-label">Local Ollama</span>
                    <span className="detail-value ollama-status-val">
                      <span
                        className={`status-dot ${aiStatus?.running ? "ready" : "failed"}`}
                      />
                      {aiLoading
                        ? "Checking..."
                        : aiStatus?.running
                          ? `Running · ${aiStatus.active_model}`
                          : "Offline"}
                    </span>
                  </div>
                  <div className="detail-row">
                    <span className="detail-label">Retrieval, OCR & Math</span>
                    <span className="detail-value">BGE + MiniLM · Apple Vision · SymPy</span>
                  </div>
                </div>

                {aiErr && <div className="error-banner">{aiErr}</div>}

                <div className="ai-models-section">
                  <div className="ai-models-heading">Tutor Model</div>
                  <div className="ai-model-list">
                    {(aiStatus?.recommended_models || []).map((m) => {
                      const isActive = Boolean(
                        aiStatus?.active_model && modelMatches(aiStatus.active_model, m.id)
                      );
                      const isPullingThis = pullingModel === m.id;
                      const isSwitchingThis = switchingModel === m.id;
                      const anotherBusy = Boolean(
                        (pullingModel && !isPullingThis) || switchingModel
                      );

                      return (
                        <div
                          key={m.id}
                          className={`ai-model-card ${isActive ? "active" : ""}`}
                        >
                          <div className="ai-model-info">
                            <div className="ai-model-title-row">
                              <strong>{m.label}</strong>
                              <span className="pill">{m.size_label}</span>
                              {m.vision && (
                                <span className="tutor-badge vision">Vision</span>
                              )}
                            </div>
                            <div className="ai-model-desc">{m.description}</div>
                            {isPullingThis && pullProgress && (
                              <div className="ai-pull-progress">
                                <div className="ai-pull-meta">
                                  <span>{pullProgress.status}</span>
                                  {pullProgress.percent !== null && (
                                    <span>{pullProgress.percent}%</span>
                                  )}
                                </div>
                                <div className="index-progress-track">
                                  <div
                                    className="index-progress-fill"
                                    style={{
                                      width: `${Math.max(8, pullProgress.percent ?? 15)}%`,
                                    }}
                                  />
                                </div>
                              </div>
                            )}
                          </div>

                          <div className="ai-model-action">
                            {isActive ? (
                              <span className="ai-active-pill">Active</span>
                            ) : m.installed ? (
                              <button
                                type="button"
                                className="btn-primary-sm"
                                disabled={!aiStatus?.running || anotherBusy}
                                onClick={() => handleSelectModel(m.id)}
                              >
                                {isSwitchingThis ? "Switching..." : "Use"}
                              </button>
                            ) : isPullingThis ? (
                              <button
                                type="button"
                                className="btn-ghost-sm"
                                onClick={() => pullAbortRef.current?.abort()}
                              >
                                Cancel
                              </button>
                            ) : (
                              <button
                                type="button"
                                className="secondary btn-primary-sm"
                                disabled={!aiStatus?.running || anotherBusy}
                                onClick={() => handlePullAndUse(m.id)}
                              >
                                Download & Use
                              </button>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>

                  {extraInstalledModels.length > 0 && (
                    <div className="extra-models-wrap">
                      <div className="ai-models-subheading">Other installed Ollama models</div>
                      <div className="extra-model-chips">
                        {extraInstalledModels.map((name) => {
                          const isActive = Boolean(
                            aiStatus?.active_model && modelMatches(aiStatus.active_model, name)
                          );
                          return (
                            <button
                              key={name}
                              type="button"
                              className={`mode-pill ${isActive ? "active" : ""}`}
                              disabled={Boolean(pullingModel || switchingModel)}
                              onClick={() => handleSelectModel(name)}
                            >
                              {name}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
