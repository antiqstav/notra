from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, Field


class UserProfileResponse(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    api_token: str

    model_config = {"from_attributes": True}


class CourseCreate(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)


class CourseResponse(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    created_at: datetime

    model_config = {"from_attributes": True}


class GenerationStatusResponse(BaseModel):
    id: uuid.UUID
    document_version_id: uuid.UUID
    generation_number: int
    status: str
    total_pages: int
    processed_pages: int
    poor_extraction_pages: int
    total_chunks: int
    processed_chunks: int
    error_message: str | None = None
    created_at: datetime
    activated_at: datetime | None = None

    model_config = {"from_attributes": True}


class DocumentResponse(BaseModel):
    id: uuid.UUID
    course_id: uuid.UUID
    title: str
    active_version_id: uuid.UUID | None = None
    active_generation_id: uuid.UUID | None = None
    source_format: str = "pdf"
    latest_version_number: int = 1
    latest_generation: GenerationStatusResponse | None = None
    active_generation: GenerationStatusResponse | None = None
    topics: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class DocumentUploadResponse(BaseModel):
    document: DocumentResponse
    job_id: uuid.UUID
    generation_id: uuid.UUID


class DocumentRenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=255)


class PageWarningResponse(BaseModel):
    page_index: int
    page_number: int
    page_label: str | None
    extraction_status: str
    extraction_warning: str | None


class DocumentDetailResponse(BaseModel):
    document: DocumentResponse
    page_warnings: list[PageWarningResponse]


SearchMode = Literal["smart", "exact_phrase", "lexical_only", "semantic_only"]


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    mode: SearchMode = "smart"
    course_ids: list[uuid.UUID] | None = None
    document_ids: list[uuid.UUID] | None = None
    case_sensitive: bool = False
    limit: int = Field(default=5, ge=1, le=10)
    include_debug: bool = False


class SupportingSpan(BaseModel):
    chunk_id: uuid.UUID
    char_start: int
    char_end: int
    excerpt: str
    heading_context: str | None = None


class SearchResultItem(BaseModel):
    document_id: uuid.UUID
    document_version_id: uuid.UUID
    generation_id: uuid.UUID
    chunk_id: uuid.UUID
    document_title: str
    course_id: uuid.UUID
    source_format: str = "pdf"
    page_index: int
    page_number: int
    page_label: str | None = None
    heading_context: str | None = None
    excerpt: str
    char_start: int
    char_end: int
    viewer_url: str
    relevance_label: Literal["relevant", "potentially_related"] = "relevant"
    supporting_span: SupportingSpan | None = None
    debug_scores: dict[str, float | int | None] | None = None


class PipelineTimingsMs(BaseModel):
    lexical_ms: float = 0.0
    query_embedding_ms: float = 0.0
    semantic_ms: float = 0.0
    fusion_ms: float = 0.0
    rerank_ms: float = 0.0
    exact_phrase_ms: float = 0.0
    total_ms: float = 0.0


class SearchResponse(BaseModel):
    query: str
    mode: SearchMode
    results: list[SearchResultItem]
    degraded_mode: bool = False
    degraded_reason: str | None = None
    cache_hit: bool = False
    timings_ms: PipelineTimingsMs | None = None
    debug_metadata: dict | None = None


class TutorSearchRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    student_answer: str | None = Field(default=None, max_length=4000)
    course_ids: list[uuid.UUID] | None = None
    limit: int = Field(default=3, ge=1, le=5)


class TutorSearchResponse(BaseModel):
    question: str
    results: list[SearchResultItem]
    answer: str | None = None
    student_answer_feedback: str | None = None
    model_used: str | None = None
    vision_used: bool = False
    verified_math: str | None = None
    tutor_warning: str | None = None


class FollowupTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)


class FollowupSourceRef(BaseModel):
    document_id: uuid.UUID
    document_version_id: uuid.UUID
    generation_id: uuid.UUID
    document_title: str
    page_index: int
    page_number: int


class TutorFollowupRequest(BaseModel):
    followup_question: str = Field(min_length=1, max_length=2000)
    history: list[FollowupTurn] = Field(default_factory=list, max_length=12)
    sources: list[FollowupSourceRef] = Field(default_factory=list, max_length=5)


class HealthResponse(BaseModel):
    status: str
    database: str
    embedding_model: dict
    reranker_model: dict


class BookmarkCreate(BaseModel):
    document_id: uuid.UUID
    document_version_id: uuid.UUID
    page_index: int = Field(ge=0)
    page_number: int = Field(ge=1)
    page_label: str | None = None
    heading_context: str | None = None
    excerpt: str = Field(min_length=1)
    prompt_question: str | None = None


class BookmarkResponse(BaseModel):
    id: uuid.UUID
    course_id: uuid.UUID
    document_id: uuid.UUID
    document_version_id: uuid.UUID
    document_title: str
    source_format: str = "pdf"
    page_index: int
    page_number: int
    page_label: str | None = None
    heading_context: str | None = None
    excerpt: str
    prompt_question: str | None = None
    created_at: datetime


class RelatedPageResponse(BaseModel):
    document_id: uuid.UUID
    document_version_id: uuid.UUID
    document_title: str
    course_id: uuid.UUID
    source_format: str = "pdf"
    page_index: int
    page_number: int
    page_label: str | None = None
    heading_context: str | None = None
    excerpt: str
    similarity: float


class ExtractedPageContentResponse(BaseModel):
    page_index: int
    page_number: int
    page_label: str | None = None
    canonical_text: str
    extraction_status: str
