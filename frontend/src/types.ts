export type ThemeId =
  | "obsidian"
  | "emerald-night"
  | "sage"
  | "orange"
  | "purple"
  | "blue"
  | "red"
  | "mono"
  | "light";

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

export interface SearchResultItem {
  document_id: string;
  document_version_id: string;
  generation_id: string;
  chunk_id: string;
  document_title: string;
  course_id: string;
  page_index: number;
  page_number: number;
  page_label: string | null;
  heading_context: string | null;
  excerpt: string;
  char_start: int_or_number;
  char_end: int_or_number;
  viewer_url: string;
  relevance_label: "relevant" | "potentially_related";
}

type int_or_number = number;

export interface TutorSearchResponse {
  question: string;
  results: SearchResultItem[];
  answer: string | null;
  student_answer_feedback: string | null;
  model_used: string | null;
  vision_used?: boolean;
  verified_math?: string | null;
  tutor_warning: string | null;
}

export interface FollowupTurn {
  role: "user" | "assistant";
  content: string;
}

export interface FollowupMessage {
  id: string;
  question: string;
  answer: string;
  streaming: boolean;
  model_used?: string | null;
  vision_used?: boolean;
  verified_math?: string | null;
  warning?: string | null;
}

export interface RecommendedAiModel {
  id: string;
  label: string;
  size_label: string;
  description: string;
  vision: boolean;
  installed: boolean;
}

export interface AiSettingsStatus {
  running: boolean;
  active_model: string;
  model_ready: boolean;
  is_vision: boolean;
  recommended_models: RecommendedAiModel[];
  installed_models: string[];
  error?: string;
}

export interface StudyGuideItem {
  id: string;
  course_id: string;
  course_code: string;
  course_name: string;
  exam_name: string;
  guide_format: "study_guide" | "cheat_sheet";
  extra_files: string[];
  preview_text: string;
  created_at: string;
  pdf_url: string;
}

export interface MockExamItem {
  id: string;
  course_id: string;
  course_code: string;
  course_name: string;
  exam_type: "midterm" | "final";
  exam_number: number;
  study_guide_id: string | null;
  question_count: number;
  source_files: string[];
  created_at: string;
  exam_pdf_url: string;
  key_pdf_url: string;
}
