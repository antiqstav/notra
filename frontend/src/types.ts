export type ThemeId = "obsidian" | "emerald-night" | "light";

export interface UserProfile {
  id: string;
  email: string;
  display_name: string;
  api_token: string;
}

export interface Course {
  id: string;
  code: string;
  name: string;
  created_at: string;
}

export interface GenerationStatus {
  id: string;
  document_version_id: string;
  generation_number: number;
  status: string;
  total_pages: number;
  processed_pages: number;
  poor_extraction_pages: number;
  total_chunks: number;
  processed_chunks: number;
  error_message: string | null;
  created_at: string;
  activated_at: string | null;
}

export interface DocumentItem {
  id: string;
  course_id: string;
  title: string;
  active_version_id: string | null;
  active_generation_id: string | null;
  source_format: string;
  latest_version_number: number;
  latest_generation: GenerationStatus | null;
  active_generation: GenerationStatus | null;
  topics: string[];
  created_at: string;
  updated_at: string;
}

export interface PageWarning {
  page_index: number;
  page_number: number;
  page_label: string | null;
  extraction_status: string;
  extraction_warning: string | null;
}

export interface DocumentDetail {
  document: DocumentItem;
  page_warnings: PageWarning[];
}

export type SearchMode = "smart" | "exact_phrase" | "lexical_only" | "semantic_only";

export interface SupportingSpan {
  chunk_id: string;
  char_start: number;
  char_end: number;
  excerpt: string;
  heading_context: string | null;
}

export interface SearchResultItem {
  document_id: string;
  document_version_id: string;
  generation_id: string;
  chunk_id: string;
  document_title: string;
  course_id: string;
  source_format?: string;
  page_index: number;
  page_number: number;
  page_label: string | null;
  heading_context: string | null;
  excerpt: string;
  char_start: number;
  char_end: number;
  viewer_url: string;
  relevance_label: "relevant" | "potentially_related";
  supporting_span: SupportingSpan | null;
  debug_scores: Record<string, number | null> | null;
}

export interface PipelineTimingsMs {
  lexical_ms: number;
  query_embedding_ms: number;
  semantic_ms: number;
  fusion_ms: number;
  rerank_ms: number;
  exact_phrase_ms: number;
  total_ms: number;
}

export interface SearchResponse {
  query: string;
  mode: SearchMode;
  results: SearchResultItem[];
  degraded_mode: boolean;
  degraded_reason: string | null;
  cache_hit: boolean;
  timings_ms: PipelineTimingsMs | null;
  debug_metadata: Record<string, unknown> | null;
}

export interface BookmarkItem {
  id: string;
  course_id: string;
  document_id: string;
  document_version_id: string;
  document_title: string;
  source_format: string;
  page_index: number;
  page_number: number;
  page_label: string | null;
  heading_context: string | null;
  excerpt: string;
  prompt_question: string | null;
  created_at: string;
}

export interface RelatedPageItem {
  document_id: string;
  document_version_id: string;
  document_title: string;
  course_id: string;
  source_format: string;
  page_index: number;
  page_number: number;
  page_label: string | null;
  heading_context: string | null;
  excerpt: string;
  similarity: number;
}

export interface ExtractedPageContent {
  page_index: number;
  page_number: number;
  page_label: string | null;
  canonical_text: string;
  extraction_status: string;
}

export interface MockExamItem {
  id: string;
  course_id: string;
  course_code: string;
  course_name: string;
  exam_type: "midterm" | "final";
  question_count: number;
  source_files: string[];
  created_at: string;
  exam_pdf_url: string;
  key_pdf_url: string;
}
