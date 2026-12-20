import {
  FormEvent,
  KeyboardEvent as ReactKeyboardEvent,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import { tutorFollowupStream, tutorSearchStream } from "../api/client";
import {
  Course,
  FollowupMessage,
  FollowupTurn,
  SearchResultItem,
  TutorSearchResponse,
} from "../types";
import { MathText } from "./MathText";

interface SearchViewProps {
  courses: Course[];
  initialCourseFilter: string;
  onSelectResult: (item: SearchResultItem, query: string) => void;
  onSearchSubmitted?: () => void;
  hasViewerOpen: boolean;
  isHidden?: boolean;
  returnToNoteTitle?: string | null;
  onReturnToNote?: () => void;
  returnToCourseName?: string | null;
  onReturnToCourse?: () => void;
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

function renderHighlighted(text: string, query: string) {
  const cleaned = query.trim().replace(/^"|"$/g, "").trim();
  if (!cleaned || !text) return text;

  const phraseRe = new RegExp(`(${escapeRegExp(cleaned)})`, "gi");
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
  const termRe = new RegExp(`(${pattern})`, "gi");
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

function splitLiveStreamBuffer(
  raw: string,
  hasAttempt: boolean
): { answer: string; feedback: string | null } {
  if (!hasAttempt) {
    return { answer: raw, feedback: null };
  }
  const m = raw.match(/ANSWER:\s*([\s\S]*?)\s*YOUR ANSWER:\s*([\s\S]*)/i);
  if (m) {
    return { answer: m[1].trimStart(), feedback: m[2].trimStart() };
  }
  const stripped = raw.replace(/^ANSWER:\s*/i, "");
  return { answer: stripped, feedback: null };
}

export function SearchView({
  courses,
  initialCourseFilter,
  onSelectResult,
  onSearchSubmitted,
  hasViewerOpen,
  isHidden = false,
  returnToNoteTitle,
  onReturnToNote,
  returnToCourseName,
  onReturnToCourse,
}: SearchViewProps) {
  const [question, setQuestion] = useState("");
  const [studentAnswer, setStudentAnswer] = useState("");
  const [showAttemptBox, setShowAttemptBox] = useState(false);
  const [selectedCourseId, setSelectedCourseId] = useState<string>(initialCourseFilter);
  const [loading, setLoading] = useState(false);
  const [streaming, setStreaming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [response, setResponse] = useState<TutorSearchResponse | null>(null);
  const [followups, setFollowups] = useState<FollowupMessage[]>([]);
  const [followupInput, setFollowupInput] = useState("");
  const [followupBusy, setFollowupBusy] = useState(false);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const requestIdRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const followupAbortRef = useRef<AbortController | null>(null);
  const questionInputRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    setSelectedCourseId(initialCourseFilter);
  }, [initialCourseFilter]);

  useEffect(() => {
    const el = questionInputRef.current;
    if (!el) return;
    el.style.height = "0px";
    const nextHeight = Math.min(168, Math.max(36, el.scrollHeight));
    el.style.height = `${nextHeight}px`;
  }, [question, hasViewerOpen]);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
      followupAbortRef.current?.abort();
    };
  }, []);

  const cancelAllStreams = useCallback(() => {
    requestIdRef.current += 1;
    abortRef.current?.abort();
    abortRef.current = null;
    followupAbortRef.current?.abort();
    followupAbortRef.current = null;
    setLoading(false);
    setStreaming(false);
    setFollowupBusy(false);
  }, []);

  const handleDismissToSearch = useCallback(() => {
    cancelAllStreams();
    setResponse(null);
    setFollowups([]);
    setFollowupInput("");
    setError(null);
    setQuestion("");
    setStudentAnswer("");
    setShowAttemptBox(false);
  }, [cancelAllStreams]);

  const handleReturnToNote = useCallback(() => {
    cancelAllStreams();
    setError(null);
    onReturnToNote?.();
  }, [cancelAllStreams, onReturnToNote]);

  const handleReturnToCourse = useCallback(() => {
    cancelAllStreams();
    setError(null);
    onReturnToCourse?.();
  }, [cancelAllStreams, onReturnToCourse]);

  useEffect(() => {
    if (isHidden || hasViewerOpen) return;
    if (!loading && !streaming && !response && !error) return;
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        if (returnToNoteTitle && onReturnToNote) {
          handleReturnToNote();
        } else {
          handleDismissToSearch();
        }
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    isHidden,
    hasViewerOpen,
    loading,
    streaming,
    response,
    error,
    returnToNoteTitle,
    onReturnToNote,
    handleReturnToNote,
    handleDismissToSearch,
  ]);

  const submitQuestion = useCallback(async () => {
    const qText = question.trim();
    if (!qText || loading) return;

    cancelAllStreams();
    const reqId = ++requestIdRef.current;
    const ctrl = new AbortController();
    abortRef.current = ctrl;

    const attemptText = studentAnswer.trim();
    const hasAttempt = Boolean(attemptText);

    onSearchSubmitted?.();
    setLoading(true);
    setStreaming(false);
    setError(null);
    setResponse(null);
    setFollowups([]);
    setFollowupInput("");

    let rawStream = "";

    try {
      await tutorSearchStream(
        {
          question: qText,
          student_answer: attemptText || undefined,
          course_ids: selectedCourseId ? [selectedCourseId] : undefined,
          limit: 3,
        },
        {
          onMeta: (meta) => {
            if (requestIdRef.current !== reqId) return;
            setLoading(false);
            setStreaming(true);
            setResponse({
              question: meta.question,
              results: meta.results,
              answer: "",
              student_answer_feedback: null,
              model_used: meta.model_used,
              vision_used: meta.vision_used,
              verified_math: meta.verified_math,
              tutor_warning: null,
            });
          },
          onToken: (token) => {
            if (requestIdRef.current !== reqId) return;
            rawStream += token;
            const split = splitLiveStreamBuffer(rawStream, hasAttempt);
            setResponse((prev) =>
              prev
                ? {
                    ...prev,
                    answer: split.answer,
                    student_answer_feedback: split.feedback,
                  }
                : prev
            );
          },
          onDone: (done) => {
            if (requestIdRef.current !== reqId) return;
            setStreaming(false);
            setLoading(false);
            setResponse((prev) =>
              prev
                ? {
                    ...prev,
                    answer: done.answer,
                    student_answer_feedback: done.student_answer_feedback,
                    model_used: done.model_used,
                    vision_used: done.vision_used,
                    verified_math: done.verified_math,
                  }
                : prev
            );
          },
          onWarning: (msg) => {
            if (requestIdRef.current !== reqId) return;
            setStreaming(false);
            setLoading(false);
            setResponse((prev) =>
              prev
                ? {
                    ...prev,
                    answer: prev.answer || null,
                    tutor_warning: msg,
                  }
                : prev
            );
          },
        },
        ctrl.signal
      );
    } catch (err: any) {
      if (err?.name === "AbortError" || requestIdRef.current !== reqId) return;
      setError(err.message || "Search failed.");
    } finally {
      if (requestIdRef.current === reqId) {
        setLoading(false);
        setStreaming(false);
      }
    }
  }, [question, studentAnswer, selectedCourseId, loading, cancelAllStreams, onSearchSubmitted]);

  const submitFollowup = useCallback(
    async (e?: FormEvent) => {
      e?.preventDefault();
      const fq = followupInput.trim();
      if (!fq || !response || followupBusy || streaming) return;

      followupAbortRef.current?.abort();
      const ctrl = new AbortController();
      followupAbortRef.current = ctrl;

      const msgId = `fu-${Date.now()}`;
      setFollowupInput("");
      setFollowupBusy(true);

      const history: FollowupTurn[] = [
        { role: "user", content: response.question },
        ...(response.answer
          ? [
              {
                role: "assistant" as const,
                content: response.student_answer_feedback
                  ? `${response.answer}\n\nYOUR ANSWER:\n${response.student_answer_feedback}`
                  : response.answer,
              },
            ]
          : []),
      ];
      for (const prev of followups) {
        history.push({ role: "user", content: prev.question });
        if (prev.answer) {
          history.push({ role: "assistant", content: prev.answer });
        }
      }

      const sources = response.results.map((r) => ({
        document_id: r.document_id,
        document_version_id: r.document_version_id,
        generation_id: r.generation_id,
        document_title: r.document_title,
        page_index: r.page_index,
        page_number: r.page_number,
      }));

      setFollowups((prev) => [
        ...prev,
        {
          id: msgId,
          question: fq,
          answer: "",
          streaming: true,
        },
      ]);

      try {
        await tutorFollowupStream(
          { followup_question: fq, history, sources },
          {
            onMeta: (meta) => {
              setFollowups((prev) =>
                prev.map((m) =>
                  m.id === msgId
                    ? {
                        ...m,
                        model_used: meta.model_used,
                        vision_used: meta.vision_used,
                        verified_math: meta.verified_math,
                      }
                    : m
                )
              );
            },
            onToken: (tok) => {
              setFollowups((prev) =>
                prev.map((m) => (m.id === msgId ? { ...m, answer: m.answer + tok } : m))
              );
            },
            onDone: (done) => {
              setFollowups((prev) =>
                prev.map((m) =>
                  m.id === msgId
                    ? {
                        ...m,
                        answer: done.answer,
                        streaming: false,
                        model_used: done.model_used,
                        vision_used: done.vision_used,
                        verified_math: done.verified_math,
                      }
                    : m
                )
              );
            },
            onWarning: (msg) => {
              setFollowups((prev) =>
                prev.map((m) => (m.id === msgId ? { ...m, streaming: false, warning: msg } : m))
              );
            },
          },
          ctrl.signal
        );
      } catch (err: any) {
        if (err?.name !== "AbortError") {
          setFollowups((prev) =>
            prev.map((m) =>
              m.id === msgId
                ? { ...m, streaming: false, warning: err.message || "Follow-up failed." }
                : m
            )
          );
        }
      } finally {
        setFollowupBusy(false);
      }
    },
    [followupInput, response, followupBusy, streaming, followups]
  );

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    submitQuestion();
  }

  function handleQuestionKeyDown(e: ReactKeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submitQuestion();
    }
  }

  function handleAttemptKeyDown(e: ReactKeyboardEvent<HTMLTextAreaElement>) {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      submitQuestion();
    }
  }

  async function handleCopy(key: string, text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      window.setTimeout(() => {
        setCopiedKey((curr) => (curr === key ? null : curr));
      }, 1600);
    } catch {
      // clipboard unavailable
    }
  }

  const hasActiveSearchOutput = Boolean(response || loading || streaming || error);
  const isHeroCentered = !hasActiveSearchOutput && !hasViewerOpen;

  return (
    <div className={`search-pane ${isHeroCentered ? "hero-centered" : ""}`}>
      <div className={`search-box-wrap ${isHeroCentered ? "hero-box" : ""}`}>
        {isHeroCentered && returnToCourseName && onReturnToCourse && (
          <div className="hero-return-wrap">
            <button type="button" className="back-pill-btn" onClick={handleReturnToCourse}>
              ← Return to {returnToCourseName}
            </button>
          </div>
        )}

        {isHeroCentered && (
          <div className="hero-heading">
            <h1>Stuck on a question?</h1>
            <p>Paste a problem to find it in your notes, get the answer, and check your attempt.</p>
          </div>
        )}

        <form className="search-form" onSubmit={handleSubmit}>
          <div className="search-bar-shell">
            <svg className="search-icon" width="19" height="19" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <circle cx="11" cy="11" r="7" stroke="currentColor" strokeWidth="2" />
              <path d="m20 20-3.5-3.5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
            </svg>
            <textarea
              ref={questionInputRef}
              rows={1}
              className="search-input search-textarea"
              placeholder="Paste an exam question or search a concept..."
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={handleQuestionKeyDown}
              autoFocus
            />
            {question && (
              <button
                type="button"
                className="search-clear-btn"
                onClick={() => {
                  cancelAllStreams();
                  setQuestion("");
                  setStudentAnswer("");
                  setResponse(null);
                  setFollowups([]);
                  setFollowupInput("");
                  setError(null);
                }}
                aria-label="Clear"
              >
                ✕
              </button>
            )}
            <button
              type="submit"
              className="search-submit-btn"
              disabled={loading || streaming || !question.trim()}
            >
              {loading ? "Searching..." : streaming ? "Writing..." : "Ask"}
            </button>
          </div>

          {(showAttemptBox || studentAnswer) && (
            <textarea
              className="attempt-textarea"
              rows={hasViewerOpen ? 2 : 3}
              placeholder="Paste your own answer or attempt here (optional, ⌘↵ to submit) — Notra will explain how it works or where it breaks..."
              value={studentAnswer}
              onChange={(e) => setStudentAnswer(e.target.value)}
              onKeyDown={handleAttemptKeyDown}
            />
          )}

          <div className="search-controls">
            <button
              type="button"
              className={`mode-pill ${showAttemptBox || studentAnswer ? "active" : ""}`}
              onClick={() => setShowAttemptBox((v) => !v)}
            >
              {showAttemptBox || studentAnswer ? "✓ Checking my answer" : "+ Check my answer"}
            </button>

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
      </div>

      {!hasViewerOpen && hasActiveSearchOutput && (
        <div className="search-return-bar">
          {returnToNoteTitle && onReturnToNote ? (
            <button type="button" className="back-pill-btn" onClick={handleReturnToNote}>
              ← Return to {returnToNoteTitle}
            </button>
          ) : returnToCourseName && onReturnToCourse ? (
            <button type="button" className="back-pill-btn" onClick={handleReturnToCourse}>
              ← Return to {returnToCourseName}
            </button>
          ) : (
            <button type="button" className="back-pill-btn" onClick={handleDismissToSearch}>
              ← Back to search
            </button>
          )}
          <button
            type="button"
            className="search-dismiss-btn"
            onClick={
              returnToNoteTitle && onReturnToNote
                ? handleReturnToNote
                : handleDismissToSearch
            }
            aria-label={returnToNoteTitle ? `Return to ${returnToNoteTitle}` : "Close search results"}
            title={returnToNoteTitle ? `Return to ${returnToNoteTitle}` : "Close results"}
          >
            ✕
          </button>
        </div>
      )}

      {!hasViewerOpen && error && <div className="error-banner">{error}</div>}

      {!hasViewerOpen && loading && !response && (
        <div className="tutor-loading-card">
          Searching your lecture notes and checking math...
        </div>
      )}

      {!hasViewerOpen && response && (
        <div className="tutor-response-stack">
          {response.tutor_warning && (
            <div className="warning-banner">{response.tutor_warning}</div>
          )}

          {(streaming || response.answer) && (
            <div className="card tutor-answer-card result-card-animate">
              <div className="tutor-card-header">
                <div className="tutor-header-badges">
                  <div className="tutor-card-label">Answer</div>
                  {response.verified_math && (
                    <span
                      className="tutor-badge verified"
                      title={`SymPy verified result: ${response.verified_math}`}
                    >
                      ✓ Math verified
                    </span>
                  )}
                  {response.vision_used && (
                    <span
                      className="tutor-badge vision"
                      title="Inspected the rendered PDF page image"
                    >
                      Vision
                    </span>
                  )}
                </div>
                <div className="tutor-header-actions">
                  {response.model_used && (
                    <span className="tutor-model-tag">{response.model_used}</span>
                  )}
                  {response.answer && !streaming && (
                    <button
                      type="button"
                      className={`copy-chip-btn ${copiedKey === "answer" ? "copied" : ""}`}
                      onClick={() => handleCopy("answer", response.answer!)}
                    >
                      {copiedKey === "answer" ? "Copied ✓" : "Copy"}
                    </button>
                  )}
                </div>
              </div>
              {response.answer ? (
                <div className={streaming ? "streaming-body" : ""}>
                  <MathText text={response.answer} />
                  {streaming && <span className="stream-cursor" aria-hidden="true" />}
                </div>
              ) : (
                <div className="muted streaming-wait">
                  Reading full note pages and writing answer
                  <span className="stream-cursor" aria-hidden="true" />
                </div>
              )}
            </div>
          )}

          {response.student_answer_feedback && (
            <div className="card tutor-feedback-card result-card-animate">
              <div className="tutor-card-header">
                <div className="tutor-card-label">Your Answer</div>
                {!streaming && (
                  <button
                    type="button"
                    className={`copy-chip-btn ${copiedKey === "feedback" ? "copied" : ""}`}
                    onClick={() => handleCopy("feedback", response.student_answer_feedback!)}
                  >
                    {copiedKey === "feedback" ? "Copied ✓" : "Copy"}
                  </button>
                )}
              </div>
              <MathText text={response.student_answer_feedback} />
            </div>
          )}

          {/* Follow-up conversation thread */}
          {followups.length > 0 && (
            <div className="followup-thread">
              {followups.map((fu) => (
                <div key={fu.id} className="followup-turn">
                  <div className="followup-user-bubble">{fu.question}</div>
                  <div className="card tutor-answer-card followup-answer-card">
                    <div className="tutor-card-header">
                      <div className="tutor-header-badges">
                        <div className="tutor-card-label">Follow-up</div>
                        {fu.verified_math && (
                          <span
                            className="tutor-badge verified"
                            title={`SymPy verified: ${fu.verified_math}`}
                          >
                            ✓ Math verified
                          </span>
                        )}
                      </div>
                      {fu.answer && !fu.streaming && (
                        <button
                          type="button"
                          className={`copy-chip-btn ${copiedKey === fu.id ? "copied" : ""}`}
                          onClick={() => handleCopy(fu.id, fu.answer)}
                        >
                          {copiedKey === fu.id ? "Copied ✓" : "Copy"}
                        </button>
                      )}
                    </div>
                    {fu.warning && <div className="warning-banner">{fu.warning}</div>}
                    {fu.answer ? (
                      <div className={fu.streaming ? "streaming-body" : ""}>
                        <MathText text={fu.answer} />
                        {fu.streaming && <span className="stream-cursor" aria-hidden="true" />}
                      </div>
                    ) : fu.streaming ? (
                      <div className="muted streaming-wait">
                        Thinking
                        <span className="stream-cursor" aria-hidden="true" />
                      </div>
                    ) : null}
                  </div>
                </div>
              ))}
            </div>
          )}

          {!streaming && !response.tutor_warning && (
            <form className="followup-form" onSubmit={submitFollowup}>
              <input
                className="followup-input"
                placeholder="Ask a follow-up (e.g. explain step 2 slower, or give me a similar problem)..."
                value={followupInput}
                onChange={(e) => setFollowupInput(e.target.value)}
                disabled={followupBusy}
              />
              <button
                type="submit"
                className="btn-primary-sm"
                disabled={followupBusy || !followupInput.trim()}
              >
                {followupBusy ? "Writing..." : "Follow up"}
              </button>
            </form>
          )}

          <div className="sources-section">
            <div className="sources-section-label">
              {response.results.length > 0
                ? "Where it's explained in your notes"
                : "No matching passages found in your notes"}
            </div>
            <div className="results-list">
              {response.results.map((item, idx) => {
                const labelDiffers = item.page_label && item.page_label !== String(item.page_number);
                return (
                  <div
                    key={`${item.document_version_id}-${item.page_index}`}
                    className="card result-card result-card-animate clickable-card"
                    style={{ animationDelay: `${idx * 45}ms` }}
                    onClick={() => onSelectResult(item, response.question)}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        onSelectResult(item, response.question);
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
                      </div>
                      <span className="open-hint">Open →</span>
                    </div>

                    {item.heading_context && (
                      <div className="result-heading">
                        {renderHighlighted(item.heading_context, response.question)}
                      </div>
                    )}
                    <p className="result-excerpt-clean">
                      {renderHighlighted(item.excerpt, response.question)}
                    </p>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
