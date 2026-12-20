import {
  BookmarkItem,
  Course,
  DocumentDetail,
  DocumentItem,
  ExtractedPageContent,
  MockExamItem,
  RelatedPageItem,
  SearchMode,
  SearchResponse,
  UserProfile,
} from "../types";

const API_BASE = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");
const TOKEN_STORAGE_KEY = "notra_api_token";

export function getStoredToken(): string {
  return localStorage.getItem(TOKEN_STORAGE_KEY) || "";
}

export function setStoredToken(token: string): void {
  const trimmed = token.trim();
  if (trimmed) {
    localStorage.setItem(TOKEN_STORAGE_KEY, trimmed);
  } else {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  const token = getStoredToken();
  if (token) {
    headers.set("X-API-Token", token);
  }

  const res = await fetch(`${API_BASE}${path}`, { ...init, headers });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      if (body?.detail) detail = body.detail;
    } catch {
      // ignore non-JSON error body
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
  return request<void>(`/api/courses/${courseId}`, {
    method: "DELETE",
  });
}

export function listDocuments(courseId?: string): Promise<DocumentItem[]> {
  const qs = courseId ? `?course_id=${encodeURIComponent(courseId)}` : "";
  return request<DocumentItem[]>(`/api/documents${qs}`);
}

export function getDocumentDetail(documentId: string): Promise<DocumentDetail> {
  return request<DocumentDetail>(`/api/documents/${documentId}`);
}

export function uploadDocument(courseId: string, file: File, title?: string): Promise<{ document: DocumentItem }> {
  const form = new FormData();
  form.append("course_id", courseId);
  if (title && title.trim()) form.append("title", title.trim());
  form.append("file", file);
  return request<{ document: DocumentItem }>("/api/documents", {
    method: "POST",
    body: form,
  });
}

export function replaceDocument(documentId: string, file: File, title?: string): Promise<{ document: DocumentItem }> {
  const form = new FormData();
  if (title && title.trim()) form.append("title", title.trim());
  form.append("file", file);
  return request<{ document: DocumentItem }>(`/api/documents/${documentId}/replace`, {
    method: "POST",
    body: form,
  });
}

export function retryDocument(documentId: string): Promise<{ document: DocumentItem }> {
  return request<{ document: DocumentItem }>(`/api/documents/${documentId}/retry`, {
    method: "POST",
  });
}

export function deleteDocument(documentId: string): Promise<void> {
  return request<void>(`/api/documents/${documentId}`, {
    method: "DELETE",
  });
}

export function searchNotes(params: {
  query: string;
  mode: SearchMode;
  course_ids?: string[];
  document_ids?: string[];
  case_sensitive?: boolean;
  limit?: number;
  include_debug?: boolean;
}): Promise<SearchResponse> {
  return request<SearchResponse>("/api/search", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
}

export function buildPdfFileUrl(documentId: string, versionId: string, download = false): string {
  const token = getStoredToken();
  const params = new URLSearchParams();
  if (token) params.set("token", token);
  if (download) params.set("download", "true");
  const qs = params.toString() ? `?${params.toString()}` : "";
  return `${API_BASE}/api/documents/${documentId}/versions/${versionId}/file${qs}`;
}

export function listBookmarks(courseId?: string): Promise<BookmarkItem[]> {
  const qs = courseId ? `?course_id=${encodeURIComponent(courseId)}` : "";
  return request<BookmarkItem[]>(`/api/bookmarks${qs}`);
}

export function createBookmark(payload: {
  document_id: string;
  document_version_id: string;
  page_index: number;
  page_number: number;
  page_label?: string | null;
  heading_context?: string | null;
  excerpt: string;
  prompt_question?: string | null;
}): Promise<BookmarkItem> {
  return request<BookmarkItem>("/api/bookmarks", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function deleteBookmark(bookmarkId: string): Promise<void> {
  return request<void>(`/api/bookmarks/${bookmarkId}`, { method: "DELETE" });
}

export function getRelatedPages(
  documentId: string,
  versionId: string,
  pageIndex: number
): Promise<RelatedPageItem[]> {
  return request<RelatedPageItem[]>(
    `/api/documents/${documentId}/versions/${versionId}/pages/${pageIndex}/related`
  );
}

export function getVersionPages(
  documentId: string,
  versionId: string
): Promise<ExtractedPageContent[]> {
  return request<ExtractedPageContent[]>(
    `/api/documents/${documentId}/versions/${versionId}/pages`
  );
}

export function listMockExams(courseId: string): Promise<MockExamItem[]> {
  return request<MockExamItem[]>(`/api/exams?course_id=${encodeURIComponent(courseId)}`);
}

export function generateMockExam(params: {
  courseId: string;
  examType: "midterm" | "final";
  questionCount: number;
  files: File[];
}): Promise<MockExamItem> {
  const form = new FormData();
  form.append("course_id", params.courseId);
  form.append("exam_type", params.examType);
  form.append("question_count", String(params.questionCount));
  for (const f of params.files) {
    form.append("files", f);
  }
  return request<MockExamItem>("/api/exams/generate", {
    method: "POST",
    body: form,
  });
}

export function deleteMockExam(examId: string): Promise<void> {
  return request<void>(`/api/exams/${examId}`, { method: "DELETE" });
}

export function buildMockExamDownloadUrl(relativeUrl: string): string {
  const token = getStoredToken();
  const qs = token ? `?token=${encodeURIComponent(token)}` : "";
  return `${API_BASE}${relativeUrl}${qs}`;
}
