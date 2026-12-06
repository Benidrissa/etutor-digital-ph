/**
 * Shared API wrappers for admin course operations.
 * Used by both the Legacy wizard (CourseWizardClient) and the AI-Assisted wizard (AICourseWizard).
 */
import { apiFetch, ApiError, API_BASE } from "@/lib/api";
import { authClient } from "@/lib/auth";
import { errorDetailMessage } from "@/lib/error-detail";

// ── Shared types ──────────────────────────────────────────────────────

export type ExtractionStatus = "pending" | "extracting" | "done" | "failed";

export interface UploadedFile {
  name: string;
  size_bytes: number;
  // queued = picked locally, no HTTP upload attempted yet (no courseId yet).
  // uploading = HTTP POST in flight.
  // uploaded = backend persisted (2xx).
  // error = upload failed; user must remove or retry before advancing.
  // Wizards must NEVER mark a file "uploaded" optimistically — silent
  // failures + force-marked success was the root cause behind ungrounded
  // course generation (#2017, #2023).
  status: "queued" | "uploading" | "uploaded" | "error";
  error?: string;
  extraction_status?: ExtractionStatus;
  // Count of DocumentChunk rows tied to this resource — the definitive
  // "this source is actually used in RAG" signal (>0 used, 0 not used).
  chunks_indexed?: number;
  // false = extracted but no page text found (scanned PDF): unusable (#2787).
  has_text?: boolean;
}

// Per-source status as returned by GET /admin/courses/{id}/resources. The
// endpoint is DB-driven, so failed / deduped / missing-on-disk sources all
// appear here (they were previously invisible).
export interface CourseResourceStatus {
  resource_id: string;
  name: string;
  size_bytes: number | null;
  uploaded_at: string;
  extraction_status: ExtractionStatus;
  char_count: number | null;
  chunks_indexed: number;
  // Whether the extracted text reached the RAG. Unlike chunks_indexed, counts
  // split parts whose shared file's chunks were credited to a sibling part.
  // null = nothing to index, or can't tell (legacy chunks without a source). #2663
  indexed?: boolean | null;
  // false = extracted but no page text found (scanned PDF): unusable (#2787).
  has_text?: boolean;
  on_disk: boolean;
}

export interface CourseInfo {
  title_fr: string;
  title_en: string;
  description_fr: string;
  description_en: string;
  course_domain: string[];
  course_level: string[];
  audience_type: string[];
  estimated_hours: number;
}

export interface GeneratedModule {
  id: string;
  module_number: number;
  title_fr: string;
  title_en: string;
}

export interface TaskProgress {
  state: string;
  step?: string;
  step_label?: string;
  progress: number;
  files_total: number;
  files_processed: number;
  current_file?: string;
  chunks_processed: number;
  estimated_seconds_remaining?: number;
  // Set when indexation stopped at its time budget (#2659): the run still
  // succeeded, but these source files need a re-index.
  partial?: boolean;
  text_incomplete?: string[];
  images_incomplete?: string[];
}

export interface IndexStatus {
  indexed: boolean;
  chunks_indexed: number;
  images_indexed?: number;
  // Live count of `source_image_chunks` rows for this course's rag
  // collection. Surfaced in the wizard recap so the linker phase is
  // visible — silent linker failures used to ship lessons with empty
  // source_image_refs (#2035).
  links_indexed?: number;
  // Source files whose text has no chunks; publish refuses on these (#2663).
  unindexed_sources?: string[];
  task?: TaskProgress;
}

// ── Auth helper ───────────────────────────────────────────────────────

export async function getAuthHeaders(): Promise<Record<string, string>> {
  const token = await authClient.getValidToken();
  return { Authorization: `Bearer ${token}` };
}

// ── Course CRUD ───────────────────────────────────────────────────────

export async function createAdminCourse(data: {
  title_fr: string;
  title_en: string;
  description_fr?: string | null;
  description_en?: string | null;
  course_domain?: string[];
  course_level?: string[];
  audience_type?: string[];
  estimated_hours?: number;
  creation_mode?: string;
  organization_id?: string;
}): Promise<{ id: string; creation_step: string }> {
  return apiFetch("/api/v1/admin/courses", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export async function updateAdminCourse(
  courseId: string,
  data: Record<string, unknown>
): Promise<void> {
  await apiFetch(`/api/v1/admin/courses/${courseId}`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export async function getAdminCourse(courseId: string) {
  return apiFetch<{
    title_fr: string;
    title_en: string;
    description_fr: string | null;
    description_en: string | null;
    course_domain: string[];
    course_level: string[];
    audience_type: string[];
    estimated_hours: number;
    creation_mode: string;
  }>(`/api/v1/admin/courses/${courseId}`);
}

// ── Resource upload ───────────────────────────────────────────────────

export async function uploadCourseResource(
  courseId: string,
  file: File
): Promise<{
  ok: boolean;
  error?: string;
  // Sanitized filename as stored by the backend (special chars → "_").
  // Callers must adopt it: the resources list endpoint keys statuses by this
  // name, so keeping the raw browser filename breaks reconciliation (#2645).
  name?: string;
  // "done" straight away when the upload was file_hash-deduped from an
  // already-extracted resource; "pending" when extraction was enqueued.
  extraction_status?: ExtractionStatus;
}> {
  const headers = await getAuthHeaders();
  const formData = new FormData();
  formData.append("file", file);

  const res = await fetch(
    `${API_BASE}/api/v1/admin/courses/${courseId}/resources`,
    { method: "POST", headers, body: formData }
  );

  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    return { ok: false, error: errorDetailMessage(body?.detail, "Upload failed") };
  }
  const body = await res.json().catch(() => ({}));
  return {
    ok: true,
    name: typeof body?.name === "string" ? body.name : undefined,
    extraction_status:
      typeof body?.extraction_status === "string"
        ? (body.extraction_status as ExtractionStatus)
        : undefined,
  };
}

export async function deleteCourseResource(
  courseId: string,
  filename: string
): Promise<void> {
  const headers = await getAuthHeaders();
  await fetch(
    `${API_BASE}/api/v1/admin/courses/${courseId}/resources/${encodeURIComponent(filename)}`,
    { method: "DELETE", headers }
  ).catch(() => {});
}

export async function getCourseResources(
  courseId: string
): Promise<{ course_id: string; files: CourseResourceStatus[] }> {
  return apiFetch(`/api/v1/admin/courses/${courseId}/resources`);
}

// ── Syllabus generation ───────────────────────────────────────────────

export async function triggerSyllabusGeneration(
  courseId: string,
  estimatedHours: number,
  force?: boolean
): Promise<{ task_id: string; status: string }> {
  const url = `/api/v1/admin/courses/${courseId}/generate-structure${force ? "?force=true" : ""}`;
  return apiFetch(url, {
    method: "POST",
    body: JSON.stringify({ estimated_hours: estimatedHours }),
  });
}

export async function regenerateSyllabusApi(
  courseId: string,
  mode: "reuse" | "fresh"
): Promise<{ task_id: string; status: string }> {
  return apiFetch(
    `/api/v1/admin/courses/${courseId}/regenerate-syllabus?mode=${mode}`,
    { method: "POST" }
  );
}

export async function getGenerationStatus(courseId: string, taskId?: string) {
  const params = taskId ? `?task_id=${taskId}` : "";
  return apiFetch<{
    has_modules: boolean;
    modules_count: number;
    creation_step?: string;
    modules?: GeneratedModule[];
    task?: { id?: string; state: string; meta?: Record<string, unknown> };
  }>(`/api/v1/admin/courses/${courseId}/generate-status${params}`);
}

// ── RAG indexation ────────────────────────────────────────────────────

export async function triggerIndexation(
  courseId: string
): Promise<{ task_id: string; status: string }> {
  return apiFetch(`/api/v1/admin/courses/${courseId}/index-resources`, {
    method: "POST",
  });
}

export async function getIndexStatusApi(courseId: string, taskId?: string) {
  const params = taskId ? `?task_id=${taskId}` : "";
  return apiFetch<{
    indexed: boolean;
    chunks_indexed: number;
    images_indexed?: number;
    links_indexed?: number;
    unindexed_sources?: string[];
    creation_step?: string;
    task?: TaskProgress & { id?: string; state: string };
  }>(`/api/v1/admin/courses/${courseId}/index-status${params}`);
}

export async function cancelIndexationApi(courseId: string): Promise<void> {
  await apiFetch(`/api/v1/admin/courses/${courseId}/cancel-indexation`, {
    method: "POST",
  });
}

export async function reindexImagesApi(
  courseId: string
): Promise<{ task_id: string; status: string }> {
  return apiFetch(`/api/v1/admin/courses/${courseId}/reindex-images`, {
    method: "POST",
  });
}

/** Re-run the chunk↔image linker without re-embedding text or re-extracting
 *  images. Inline async on the backend; ~1s for typical collections.
 *  Powers the wizard's Linker-step "Relancer le linker" button (#2044).
 */
export async function relinkImagesApi(
  courseId: string,
  clearOld = false,
): Promise<{ links_added: number; cleared: number }> {
  const params = clearOld ? "?clear_old=true" : "";
  return apiFetch(
    `/api/v1/admin/courses/${courseId}/relink-images${params}`,
    { method: "POST" },
  );
}

// ── Syllabus ──────────────────────────────────────────────────────────

export interface SyllabusUnit {
  title_fr: string;
  title_en: string;
  unit_type: string;
  description_fr: string;
  description_en: string;
}

export interface SyllabusModule {
  id?: string;
  module_number: number;
  title_fr: string;
  title_en: string;
  description_fr: string;
  description_en: string;
  estimated_hours: number;
  bloom_level: string;
  units: SyllabusUnit[];
}

export async function getCourseSyllabus(
  courseId: string
): Promise<{ modules: SyllabusModule[] }> {
  return apiFetch(`/api/v1/admin/courses/${courseId}/syllabus`);
}

// ── AI metadata suggestion ────────────────────────────────────────────

export interface SuggestedMetadata {
  title_fr: string;
  title_en: string;
  description_fr: string;
  description_en: string;
}

export async function suggestCourseMetadata(
  courseId: string
): Promise<SuggestedMetadata> {
  return apiFetch(`/api/v1/admin/courses/${courseId}/suggest-metadata`, {
    method: "POST",
  });
}

// ── Lesson preview & editing ──────────────────────────────────────────

export interface LessonContent {
  introduction: string;
  concepts: string[];
  aof_example: string;
  synthesis: string;
  key_points: string[];
  sources_cited: string[];
}

export interface LessonPreviewResponse {
  id: string;
  module_id: string;
  unit_id: string;
  language: string;
  level: number;
  country_context: string;
  content: LessonContent;
  cached: boolean;
  country_fallback?: boolean;
}

export async function previewLesson(
  courseId: string,
  moduleId: string,
  unitId: string,
  language: string = "fr",
  country: string = "SN",
  level: number = 1
): Promise<LessonPreviewResponse> {
  return apiFetch(
    `/api/v1/admin/courses/${courseId}/modules/${moduleId}/units/${unitId}/preview-lesson`,
    {
      method: "POST",
      body: JSON.stringify({ language, country, level }),
    }
  );
}

export async function editContent(
  courseId: string,
  contentId: string,
  content: LessonContent
): Promise<{ id: string; is_manually_edited: boolean; validated: boolean }> {
  return apiFetch(`/api/v1/admin/courses/${courseId}/content/${contentId}`, {
    method: "PUT",
    body: JSON.stringify({ content }),
  });
}

// ── Publishing ────────────────────────────────────────────────────────

// `force` publishes despite sources with no indexed text, once the admin has
// seen them (#2663).
export async function publishAdminCourse(courseId: string, force = false): Promise<void> {
  await apiFetch(`/api/v1/admin/courses/${courseId}/publish${force ? "?force=true" : ""}`, {
    method: "POST",
  });
}

// The source files a 409 UNINDEXED_SOURCES publish refusal names, else null.
export function unindexedSourcesFromError(err: unknown): string[] | null {
  if (!(err instanceof ApiError) || err.code !== "UNINDEXED_SOURCES") return null;
  const sources = (err.detail as { sources?: unknown } | undefined)?.sources;
  return Array.isArray(sources) ? sources.map(String) : [];
}

// ── Utilities ─────────────────────────────────────────────────────────

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
