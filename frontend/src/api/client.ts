import {
  AiSettingsStatus,
  Course,
  DocumentItem,
  FollowupTurn,
  MockExamItem,
  SearchResultItem,
  StudyGuideItem,
  TutorSearchResponse,
  UserProfile,
} from "../types";

const API_BASE = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, init);
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      if (body?.detail) detail = body.detail;
    } catch {
      // ignore non-JSON body
    }
    throw new Error(detail);
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return res.json() as Promise<T>;
}

export function getMe(): Promise<UserProfile> {
  return request<UserProfile>("/api/me");
}

export function listCourses(): Promise<Course[]> {
  return request<Course[]>("/api/courses");
}

export function createCourse(code: string, name: string): Promise<Course> {
  return request<Course>("/api/courses", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code, name }),
  });
}

export function deleteCourse(courseId: string): Promise<void> {
  return request<void>(`/api/courses/${courseId}`, { method: "DELETE" });
}

export function listDocuments(courseId?: string): Promise<DocumentItem[]> {
  const qs = courseId ? `?course_id=${encodeURIComponent(courseId)}` : "";
  return request<DocumentItem[]>(`/api/documents${qs}`);
}

export function uploadDocument(courseId: string, file: File, title?: string): Promise<{ document: DocumentItem }> {
  const form = new FormData();
  form.append("course_id", courseId);
  if (title && title.trim()) form.append("title", title.trim());
  form.append("file", file);
  return request<{ document: DocumentItem }>("/api/documents", { method: "POST", body: form });
}

export function uploadZipBundle(
  courseId: string,
  file: File
): Promise<{ uploaded_count: number; uploaded: { title: string }[]; skipped: string[] }> {
  const form = new FormData();
  form.append("course_id", courseId);
  form.append("file", file);
  return request<{ uploaded_count: number; uploaded: { title: string }[]; skipped: string[] }>(
    "/api/documents/upload-zip",
    { method: "POST", body: form }
  );
}

export function deleteDocument(documentId: string): Promise<void> {
  return request<void>(`/api/documents/${documentId}`, { method: "DELETE" });
}

export function renameDocument(documentId: string, title: string): Promise<DocumentItem> {
  return request<DocumentItem>(`/api/documents/${documentId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title }),
  });
}

export function retryDocument(documentId: string): Promise<{ document: DocumentItem }> {
  return request<{ document: DocumentItem }>(`/api/documents/${documentId}/retry`, {
    method: "POST",
  });
}

export function tutorSearch(params: {
  question: string;
  student_answer?: string;
  course_ids?: string[];
  limit?: number;
}): Promise<TutorSearchResponse> {
  return request<TutorSearchResponse>("/api/search/tutor", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
}

async function consumeNdjsonStream(
  res: Response,
  onEvent: (event: any) => void
): Promise<void> {
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      if (body?.detail) detail = body.detail;
    } catch {
      // ignore non-JSON body
    }
    throw new Error(detail);
  }
  const reader = res.body?.getReader();
  if (!reader) {
    throw new Error("Streaming is not supported in this environment.");
  }
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let newlineIdx = buffer.indexOf("\n");
    while (newlineIdx !== -1) {
      const line = buffer.slice(0, newlineIdx).trim();
      buffer = buffer.slice(newlineIdx + 1);
      if (line) {
        try {
          onEvent(JSON.parse(line));
        } catch {
          // ignore malformed chunk
        }
      }
      newlineIdx = buffer.indexOf("\n");
    }
  }
  const trailing = buffer.trim();
  if (trailing) {
    try {
      onEvent(JSON.parse(trailing));
    } catch {
      // ignore
    }
  }
}

export async function tutorSearchStream(
  params: {
    question: string;
    student_answer?: string;
    course_ids?: string[];
    limit?: number;
  },
  handlers: {
    onMeta?: (meta: {
      question: string;
      results: SearchResultItem[];
      model_used: string | null;
      vision_used: boolean;
      verified_math: string | null;
    }) => void;
    onToken?: (text: string) => void;
    onDone?: (payload: {
      answer: string | null;
      student_answer_feedback: string | null;
      model_used: string | null;
      vision_used: boolean;
      verified_math: string | null;
    }) => void;
    onWarning?: (message: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/search/tutor/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
    signal,
  });
  await consumeNdjsonStream(res, (ev) => {
    if (ev.type === "meta") handlers.onMeta?.(ev);
    else if (ev.type === "token" && typeof ev.text === "string") handlers.onToken?.(ev.text);
    else if (ev.type === "done") handlers.onDone?.(ev);
    else if (ev.type === "warning") handlers.onWarning?.(ev.message || "Local tutor unavailable.");
  });
}

export async function tutorFollowupStream(
  params: {
    followup_question: string;
    history: FollowupTurn[];
    sources: {
      document_id: string;
      document_version_id: string;
      generation_id: string;
      document_title: string;
      page_index: number;
      page_number: number;
    }[];
  },
  handlers: {
    onMeta?: (meta: {
      model_used: string | null;
      vision_used: boolean;
      verified_math: string | null;
    }) => void;
    onToken?: (text: string) => void;
    onDone?: (payload: {
      answer: string;
      model_used: string | null;
      vision_used: boolean;
      verified_math: string | null;
    }) => void;
    onWarning?: (message: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/search/tutor/followup/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
    signal,
  });
  await consumeNdjsonStream(res, (ev) => {
    if (ev.type === "meta") handlers.onMeta?.(ev);
    else if (ev.type === "token" && typeof ev.text === "string") handlers.onToken?.(ev.text);
    else if (ev.type === "done") handlers.onDone?.(ev);
    else if (ev.type === "warning") handlers.onWarning?.(ev.message || "Local tutor unavailable.");
  });
}

export function getAiSettings(): Promise<AiSettingsStatus> {
  return request<AiSettingsStatus>("/api/settings/ai");
}

export function selectAiModel(model: string): Promise<AiSettingsStatus> {
  return request<AiSettingsStatus>("/api/settings/ai/model", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model }),
  });
}

export async function pullAiModelStream(
  model: string,
  onProgress: (p: { status: string; percent: number | null }) => void,
  signal?: AbortSignal
): Promise<AiSettingsStatus> {
  const res = await fetch(`${API_BASE}/api/settings/ai/pull`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model }),
    signal,
  });
  let finalSettings: AiSettingsStatus | null = null;
  let streamError: string | null = null;
  await consumeNdjsonStream(res, (ev) => {
    if (ev.type === "progress") {
      onProgress({ status: ev.status || "Downloading...", percent: ev.percent ?? null });
    } else if (ev.type === "done" && ev.settings) {
      finalSettings = ev.settings as AiSettingsStatus;
    } else if (ev.type === "error") {
      streamError = ev.message || "Download failed.";
    }
  });
  if (streamError) throw new Error(streamError);
  if (!finalSettings) return getAiSettings();
  return finalSettings;
}

export function buildPdfFileUrl(documentId: string, versionId: string, download = false): string {
  const qs = download ? "?download=true" : "";
  return `${API_BASE}/api/documents/${documentId}/versions/${versionId}/file${qs}`;
}

export function listStudyGuides(courseId: string): Promise<StudyGuideItem[]> {
  return request<StudyGuideItem[]>(`/api/exams/study-guides?course_id=${encodeURIComponent(courseId)}`);
}

export function createStudyGuide(params: {
  courseId: string;
  examName: string;
  guideFormat: "study_guide" | "cheat_sheet";
  extraFiles: File[];
}): Promise<StudyGuideItem> {
  const form = new FormData();
  form.append("course_id", params.courseId);
  form.append("exam_name", params.examName);
  form.append("guide_format", params.guideFormat);
  for (const f of params.extraFiles) {
    form.append("extra_files", f);
  }
  return request<StudyGuideItem>("/api/exams/study-guide", { method: "POST", body: form });
}

export function deleteStudyGuide(guideId: string): Promise<void> {
  return request<void>(`/api/exams/study-guides/${guideId}`, { method: "DELETE" });
}

export function listMockExams(courseId: string): Promise<MockExamItem[]> {
  return request<MockExamItem[]>(`/api/exams?course_id=${encodeURIComponent(courseId)}`);
}

export function generateMockExams(params: {
  courseId: string;
  examType: "midterm" | "final";
  numExams: number;
  questionCount: number;
  studyGuideId?: string;
  files: File[];
}): Promise<MockExamItem[]> {
  const form = new FormData();
  form.append("course_id", params.courseId);
  form.append("exam_type", params.examType);
  form.append("num_exams", String(params.numExams));
  form.append("question_count", String(params.questionCount));
  if (params.studyGuideId) {
    form.append("study_guide_id", params.studyGuideId);
  }
  for (const f of params.files) {
    form.append("files", f);
  }
  return request<MockExamItem[]>("/api/exams/generate", { method: "POST", body: form });
}

export function deleteMockExam(examId: string): Promise<void> {
  return request<void>(`/api/exams/${examId}`, { method: "DELETE" });
}

export function buildDownloadUrl(relativeUrl: string): string {
  return `${API_BASE}${relativeUrl}`;
}
