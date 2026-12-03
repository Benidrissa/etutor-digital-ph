"use client";

import { useState, useRef, useCallback, useEffect } from "react";
import { useTranslations, useLocale } from "next-intl";
import { useQueryClient } from "@tanstack/react-query";
import {
  Upload,
  FileText,
  Trash2,
  Sparkles,
  Database,
  Rocket,
  CheckCircle2,
  X,
  ChevronLeft,
  ChevronRight,
  BookOpen,
  AlertCircle,
  Clock,
  ChevronDown,
  StopCircle,
  RotateCcw,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import { Progress } from "@/components/ui/progress";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  AlertDialog,
  AlertDialogContent,
  AlertDialogTitle,
  AlertDialogDescription,
} from "@/components/ui/alert-dialog";
import { apiFetch, ApiError, getCourseTaxonomy, type TaxonomyItem } from "@/lib/api";
import {
  publishAdminCourse,
  unindexedSourcesFromError,
  type UploadedFile,
} from "@/lib/api-course-admin";
import {
  CourseResourceUploadStep,
  useCourseResourceUpload,
} from "@/components/admin/course-resource-upload-step";
import { SourceStatusBadge } from "@/components/admin/source-status-badge";
import { CourseSourcesUsage } from "@/components/admin/course-sources-usage";
import { IndexationPartialNotice } from "@/components/admin/indexation-partial-notice";
import { UnindexedSourcesWarning } from "@/components/admin/unindexed-sources-warning";

type WizardStep = "upload" | "info" | "generate" | "index" | "publish";

const STEPS: WizardStep[] = ["upload", "info", "generate", "index", "publish"];

function mapCreationStepToWizardStep(creationStep: string): WizardStep {
  switch (creationStep) {
    case "upload":
      return "upload";
    case "info":
      return "info";
    case "generating":
    case "generated":
      return "generate";
    case "indexing":
    case "indexed":
      return "index";
    case "published":
      return "index";
    default:
      return "upload";
  }
}

// UploadedFile is exported from lib/api-course-admin.ts (used by both the
// shared upload hook and the API helpers). We import it below; no local
// duplicate is needed.

interface CourseInfo {
  title_fr: string;
  title_en: string;
  description_fr: string;
  description_en: string;
  course_domain: string[];
  course_level: string[];
  audience_type: string[];
  estimated_hours: number;
}

interface GeneratedModule {
  id: string;
  module_number: number;
  title_fr: string;
  title_en: string;
}

interface TaskProgress {
  state: string;
  step?: string;
  step_label?: string;
  progress: number;
  files_total: number;
  files_processed: number;
  current_file?: string;
  chunks_processed: number;
  estimated_seconds_remaining?: number;
  partial?: boolean;
  text_incomplete?: string[];
  images_incomplete?: string[];
}

interface IndexStatus {
  indexed: boolean;
  chunks_indexed: number;
  images_indexed?: number;
  // Live count of source_image_chunks rows for this course's collection.
  // Used by the publish gate to detect linker silent failures (#2035).
  links_indexed?: number;
  unindexed_sources?: string[];
  task?: TaskProgress;
}

interface CourseWizardClientProps {
  onClose: () => void;
  onCourseCreated: () => void;
  resumeCourseId?: string;
  resumeCreationStep?: string;
}

function AttachedResources({
  files,
  t,
}: {
  files: UploadedFile[];
  t: ReturnType<typeof useTranslations>;
}) {
  const [open, setOpen] = useState(true);
  const uploaded = files.filter((f) => f.status === "uploaded");
  if (uploaded.length === 0) return null;
  return (
    <div className="rounded-lg border bg-muted/30">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between px-3 py-2.5 text-sm font-medium min-h-[44px]"
        aria-expanded={open}
      >
        <div className="flex items-center gap-2">
          <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
          <span>{t("attachedResources.title")}</span>
          <span className="rounded-full bg-primary/10 px-1.5 py-0.5 text-xs font-semibold text-primary">
            {uploaded.length}
          </span>
        </div>
        <ChevronDown
          className={`h-4 w-4 shrink-0 text-muted-foreground transition-transform ${open ? "rotate-180" : ""}`}
        />
      </button>
      {open && (
        <div className="border-t px-3 pb-3 pt-2 space-y-1.5">
          {uploaded.map((f) => (
            <div key={f.name} className="flex items-center gap-2.5">
              <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
              <div className="min-w-0 flex-1">
                <p className="truncate text-xs font-medium">{f.name}</p>
                <p className="text-xs text-muted-foreground">{formatBytes(f.size_bytes)}</p>
              </div>
              <SourceStatusBadge
                status={f.extraction_status}
                chunks={f.chunks_indexed}
                hasText={f.has_text}
              />
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function ETALabel({ seconds, t }: { seconds: number | undefined; t: ReturnType<typeof useTranslations> }) {
  if (seconds === undefined || seconds <= 0) return null;
  if (seconds < 60) return <span>{t("index.etaSeconds", { seconds })}</span>;
  return <span>{t("index.etaMinutes", { minutes: Math.ceil(seconds / 60) })}</span>;
}

export function CourseWizardClient({
  onClose,
  onCourseCreated,
  resumeCourseId,
  resumeCreationStep,
}: CourseWizardClientProps) {
  const t = useTranslations("AdminCourses.wizard");
  const locale = useLocale();
  const queryClient = useQueryClient();

  const initialStep = resumeCreationStep
    ? mapCreationStepToWizardStep(resumeCreationStep)
    : "upload";

  const [step, setStep] = useState<WizardStep>(initialStep);
  const [courseId, setCourseId] = useState<string | null>(resumeCourseId ?? null);
  // Upload state machine + dropzone + file list + error banner are owned by
  // the shared hook. See course-resource-upload-step.tsx.
  const upload = useCourseResourceUpload({ courseId });
  const { files, uploadAllPending } = upload;
  const [courseInfo, setCourseInfo] = useState<CourseInfo>({
    title_fr: "",
    title_en: "",
    description_fr: "",
    description_en: "",
    course_domain: [],
    course_level: [],
    audience_type: [],
    estimated_hours: 20,
  });
  const [infoErrors, setInfoErrors] = useState<Partial<CourseInfo>>({});
  const [domainOptions, setDomainOptions] = useState<TaxonomyItem[]>([]);
  const [levelOptions, setLevelOptions] = useState<TaxonomyItem[]>([]);
  const [audienceOptions, setAudienceOptions] = useState<TaxonomyItem[]>([]);
  const [isCreatingCourse, setIsCreatingCourse] = useState(false);
  const [generatedModules, setGeneratedModules] = useState<GeneratedModule[]>([]);
  const [isGenerating, setIsGenerating] = useState(false);
  const [isCheckingGenerateStatus, setIsCheckingGenerateStatus] = useState(
    resumeCreationStep === "generating"
  );
  const [generateError, setGenerateError] = useState<string | null>(null);
  const [shouldForceGenerate, setShouldForceGenerate] = useState(false);
  const [generateTaskId, setGenerateTaskId] = useState<string | null>(null);
  const [generateTaskState, setGenerateTaskState] = useState<string | null>(null);
  const [generationProgress, setGenerationProgress] = useState(0);
  const [generationStep, setGenerationStep] = useState<string | undefined>(undefined);
  const [generationStartTime, setGenerationStartTime] = useState<number | null>(null);
  const [generationElapsed, setGenerationElapsed] = useState(0);
  const [showTimeoutWarning, setShowTimeoutWarning] = useState(false);
  const lastProgressValueRef = useRef(0);
  const lastProgressTimeRef = useRef<number | null>(null);
  const [taskId, setTaskId] = useState<string | null>(null);
  const [indexStatus, setIndexStatus] = useState<IndexStatus | null>(null);
  const [isIndexing, setIsIndexing] = useState(false);
  const [isCheckingIndexStatus, setIsCheckingIndexStatus] = useState(
    resumeCreationStep === "indexing"
  );
  const [indexError, setIndexError] = useState<string | null>(null);
  // 409 INDEX_TASK_ACTIVE / SYLLABUS_GENERATION_ACTIVE detail (#2100). Distinct
  // from indexError so the UI offers reset-and-retry instead of plain retry.
  const [indexConflictDetail, setIndexConflictDetail] = useState<string | null>(null);
  const [isReindexingImages, setIsReindexingImages] = useState(false);
  const [reindexImagesError, setReindexImagesError] = useState<string | null>(null);
  const [isCancellingIndexation, setIsCancellingIndexation] = useState(false);
  const [cancelIndexationError, setCancelIndexationError] = useState<string | null>(null);
  const [indexStaleWarning, setIndexStaleWarning] = useState(false);
  const lastIndexProgressValueRef = useRef(0);
  const lastIndexProgressTimeRef = useRef<number | null>(null);
  const [isPublishing, setIsPublishing] = useState(false);
  const [publishSuccess, setPublishSuccess] = useState(false);
  const [publishError, setPublishError] = useState<string | null>(null);
  const [publishSummaryTitle, setPublishSummaryTitle] = useState<{ title_fr: string; title_en: string } | null>(null);
  const [publishSummaryIndexStatus, setPublishSummaryIndexStatus] = useState<IndexStatus | null>(null);
  // Set when publish is refused for sources added since the summary loaded (#2663).
  const [refusedSources, setRefusedSources] = useState<string[] | null>(null);
  const unindexedSources = refusedSources ?? publishSummaryIndexStatus?.unindexed_sources ?? [];
  const forcePublish = unindexedSources.length > 0;
  const [publishSummaryResources, setPublishSummaryResources] = useState<Array<{ name: string }>>([]);
  const [publishSummaryModuleCount, setPublishSummaryModuleCount] = useState<number>(0);
  const [isFetchingPublishSummary, setIsFetchingPublishSummary] = useState(false);
  const [showCloseConfirm, setShowCloseConfirm] = useState(false);
  const [showFreshConfirm, setShowFreshConfirm] = useState(false);
  const [isRegenerating, setIsRegenerating] = useState(false);
  const [regenerateError, setRegenerateError] = useState<string | null>(null);
  const pollRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const generatePollRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const stepIndex = STEPS.indexOf(step);

  useEffect(() => {
    if (!resumeCourseId) return;

    const hydrateFromBackend = async () => {
      try {
        const courseData = await apiFetch<{
          title_fr: string;
          title_en: string;
          description_fr: string | null;
          description_en: string | null;
          course_domain: string[];
          course_level: string[];
          audience_type: string[];
          estimated_hours: number;
        }>(`/api/v1/admin/courses/${resumeCourseId}`);
        setCourseInfo({
          title_fr: courseData.title_fr,
          title_en: courseData.title_en,
          description_fr: courseData.description_fr ?? "",
          description_en: courseData.description_en ?? "",
          course_domain: courseData.course_domain,
          course_level: courseData.course_level,
          audience_type: courseData.audience_type,
          estimated_hours: courseData.estimated_hours,
        });
      } catch {
        // The shared upload hook handles its own loading indicator for files;
        // failures here just leave the form fields blank for the user.
      }
    };

    hydrateFromBackend();
  }, [resumeCourseId]);

  useEffect(() => {
    if (!resumeCourseId) return;
    const stepsMayHaveModules = ["generated", "indexing", "indexed", "published"];
    if (!resumeCreationStep || !stepsMayHaveModules.includes(resumeCreationStep)) return;

    apiFetch<{ has_modules: boolean; modules_count: number; modules?: GeneratedModule[] }>(
      `/api/v1/admin/courses/${resumeCourseId}/generate-status`
    )
      .then((data) => {
        if (data.modules && data.modules.length > 0) {
          setGeneratedModules(data.modules);
        } else if (data.has_modules) {
          setGeneratedModules([{ id: "resumed", module_number: 1, title_fr: "", title_en: "" }]);
        }
      })
      .catch(() => {});
  }, [resumeCourseId, resumeCreationStep]);

  useEffect(() => {
    if (resumeCreationStep !== "indexing" || !resumeCourseId) return;

    const checkIndexOnResume = async () => {
      try {
        const data = await apiFetch<{
          indexed: boolean;
          chunks_indexed: number;
          images_indexed?: number;
          creation_step?: string;
          task?: { id: string; state: string; progress?: number };
        }>(`/api/v1/admin/courses/${resumeCourseId}/index-status`);

        const activeStates = ["PENDING", "STARTED", "RETRY"];
        if (data.task && activeStates.includes(data.task.state)) {
          setTaskId(data.task.id);
          setIsIndexing(true);
          lastIndexProgressTimeRef.current = Date.now();
        } else if (data.indexed && data.chunks_indexed > 0) {
          setIndexStatus({
            indexed: true,
            chunks_indexed: data.chunks_indexed,
            images_indexed: data.images_indexed,
          });
          setStep("publish");
        } else if (
          data.task &&
          (data.task.state === "FAILURE" || data.task.state === "REVOKED")
        ) {
          setIndexError(t("index.error"));
        } else {
          setIsIndexing(false);
        }
      } catch {
      } finally {
        setIsCheckingIndexStatus(false);
      }
    };

    checkIndexOnResume();
  }, [resumeCourseId, resumeCreationStep, t]);

  useEffect(() => {
    if (resumeCreationStep !== "generating" || !resumeCourseId) return;

    const checkOnResume = async () => {
      try {
        const data = await apiFetch<{
          has_modules: boolean;
          modules_count: number;
          creation_step: string;
          modules?: GeneratedModule[];
          task?: { id: string; state: string; meta?: Record<string, unknown> };
        }>(`/api/v1/admin/courses/${resumeCourseId}/generate-status`);

        if (data.modules && data.modules.length > 0) {
          setGeneratedModules(data.modules);
        } else if (data.has_modules) {
          setGeneratedModules([{ id: "resumed", module_number: 1, title_fr: "", title_en: "" }]);
        }

        const activeStates = ["PENDING", "STARTED", "RETRY"];
        if (data.task && activeStates.includes(data.task.state)) {
          setIsGenerating(true);
          setGenerateTaskId(data.task.id);
          setGenerationStartTime(Date.now());
        } else if (data.creation_step === "generating") {
          setShouldForceGenerate(true);
        }
      } catch {
      } finally {
        setIsCheckingGenerateStatus(false);
      }
    };

    checkOnResume();
  }, [resumeCourseId, resumeCreationStep]);

  useEffect(() => {
    if (resumeCreationStep !== "published" && resumeCreationStep !== "indexed") return;
    if (!resumeCourseId) return;

    apiFetch<{
      indexed: boolean;
      chunks_indexed: number;
      images_indexed?: number;
    }>(`/api/v1/admin/courses/${resumeCourseId}/index-status`)
      .then((data) => {
        setIndexStatus({
          indexed: data.indexed,
          chunks_indexed: data.chunks_indexed,
          images_indexed: data.images_indexed,
        });
      })
      .catch(() => {});
  }, [resumeCourseId, resumeCreationStep]);

  useEffect(() => {
    // When the user reaches the "generate" step we need to know whether
    // sources have already been indexed; the syllabus generator is gated on
    // chunks_indexed > 0 by the backend (#2017). Skip if already indexing
    // (the polling effect keeps indexStatus fresh in that case).
    if (step !== "generate" || !courseId || isIndexing) return;
    if (indexStatus?.indexed) return;

    apiFetch<{
      indexed: boolean;
      chunks_indexed: number;
      images_indexed?: number;
    }>(`/api/v1/admin/courses/${courseId}/index-status`)
      .then((data) => {
        setIndexStatus((prev) => ({
          ...(prev ?? {}),
          indexed: data.indexed,
          chunks_indexed: data.chunks_indexed,
          images_indexed: data.images_indexed,
        }));
      })
      .catch(() => {});
  }, [step, courseId, isIndexing, indexStatus?.indexed]);

  useEffect(() => {
    getCourseTaxonomy().then((tax) => {
      setDomainOptions(tax.domains);
      setLevelOptions(tax.levels);
      setAudienceOptions(tax.audience_types);
    }).catch(() => {});
  }, []);

  // File state, dropzone handlers, and upload state machine live in the
  // shared `useCourseResourceUpload` hook (course-resource-upload-step.tsx).
  // Removed duplicate file-handling code (uploadFile, handleFiles,
  // dropzone state, getAuthHeaders, file-fetch effects) that previously
  // lived here. Auth tokens are attached by the shared upload helper.

  const createCourseAndUploadFiles = useCallback(async () => {
    const errors: Partial<CourseInfo> = {};
    if (!courseInfo.title_fr.trim()) errors.title_fr = t("info.titleFrRequired");
    if (!courseInfo.title_en.trim()) errors.title_en = t("info.titleEnRequired");
    setInfoErrors(errors);
    if (Object.keys(errors).length > 0) return;
    setIsCreatingCourse(true);

    try {
      if (courseId) {
        await apiFetch(`/api/v1/admin/courses/${courseId}`, {
          method: "PATCH",
          body: JSON.stringify({
            title_fr: courseInfo.title_fr,
            title_en: courseInfo.title_en,
            description_fr: courseInfo.description_fr || null,
            description_en: courseInfo.description_en || null,
            course_domain: courseInfo.course_domain,
            course_level: courseInfo.course_level,
            audience_type: courseInfo.audience_type,
            estimated_hours: courseInfo.estimated_hours,
          }),
        });
        setStep("generate");
        return;
      }

      const course = await apiFetch<{ id: string; creation_step: string }>("/api/v1/admin/courses", {
        method: "POST",
        body: JSON.stringify({
          title_fr: courseInfo.title_fr,
          title_en: courseInfo.title_en,
          description_fr: courseInfo.description_fr || null,
          description_en: courseInfo.description_en || null,
          course_domain: courseInfo.course_domain,
          course_level: courseInfo.course_level,
          audience_type: courseInfo.audience_type,
          estimated_hours: courseInfo.estimated_hours,
        }),
      });

      setCourseId(course.id);

      // Flush every locally-queued file via the shared upload helper. If any
      // file fails (e.g. proxy 502), the hook surfaces an error banner and we
      // stay on the info step so the user can fix the failures before the
      // wizard advances. Never force-mark uploads as successful.
      const result = await uploadAllPending(course.id);
      if (!result.ok) {
        // Roll the user back to the upload step so the error banner + per-file
        // status icons are visible. canGoNext on "upload" will keep "Suivant"
        // disabled until the failed files are removed or retried.
        setStep("upload");
        return;
      }

      setStep("generate");
    } catch {
      setInfoErrors({ title_fr: t("info.titleFrRequired") });
    } finally {
      setIsCreatingCourse(false);
    }
  }, [courseInfo, courseId, t, uploadAllPending]);

  const regenerateSyllabus = useCallback(async (mode: "reuse" | "fresh") => {
    if (!courseId || isGenerating || isRegenerating) return;
    setIsRegenerating(true);
    setRegenerateError(null);
    setGenerateError(null);
    setGenerateTaskId(null);
    setGenerateTaskState(null);
    setGenerationProgress(0);
    setGenerationStep(undefined);
    setGenerationStartTime(Date.now());
    setGenerationElapsed(0);
    lastProgressValueRef.current = 0;
    lastProgressTimeRef.current = Date.now();
    setShowTimeoutWarning(false);
    setGeneratedModules([]);

    try {
      const result = await apiFetch<{ task_id: string; status: string }>(
        `/api/v1/admin/courses/${courseId}/regenerate-syllabus?mode=${mode}`,
        { method: "POST" }
      );
      setGenerateTaskId(result.task_id);
      setIsGenerating(true);
    } catch (err) {
      if (err instanceof ApiError && err.code === "no_source_summary") {
        setRegenerateError(t("generate.no_source_summary"));
      } else {
        setRegenerateError(t("generate.regenerateError"));
      }
    } finally {
      setIsRegenerating(false);
    }
  }, [courseId, isGenerating, isRegenerating, t]);

  const generateSyllabus = useCallback(async (force?: boolean) => {
    if (!courseId || isGenerating) return;
    const useForce = force ?? shouldForceGenerate;
    setIsGenerating(true);
    setGenerateError(null);
    setGenerateTaskId(null);
    setGenerateTaskState(null);
    setGenerationProgress(0);
    setGenerationStep(undefined);
    setGenerationStartTime(Date.now());
    setGenerationElapsed(0);
    lastProgressValueRef.current = 0;
    lastProgressTimeRef.current = Date.now();
    setShowTimeoutWarning(false);
    setShouldForceGenerate(false);

    try {
      const url = `/api/v1/admin/courses/${courseId}/generate-structure${useForce ? "?force=true" : ""}`;
      const result = await apiFetch<{ task_id: string; status: string }>(
        url,
        {
          method: "POST",
          body: JSON.stringify({
            estimated_hours: courseInfo.estimated_hours,
          }),
        }
      );
      setGenerateTaskId(result.task_id);
    } catch (err) {
      if (err instanceof ApiError && err.code === "no_source_summary") {
        setGenerateError(t("generate.no_source_summary"));
      } else {
        setGenerateError(t("generate.error"));
      }
      setIsGenerating(false);
    }
  }, [courseId, courseInfo, isGenerating, shouldForceGenerate, t]);

  useEffect(() => {
    if (!courseId || !isGenerating || !generateTaskId) return;

    const poll = async () => {
      try {
        const status = await apiFetch<{
          has_modules: boolean;
          modules_count: number;
          task?: { state: string; meta?: Record<string, unknown> };
        }>(`/api/v1/admin/courses/${courseId}/generate-status?task_id=${generateTaskId}`);

        setGenerateTaskState(status.task?.state ?? null);

        const meta = status.task?.meta ?? {};
        const newProgress = typeof meta.progress === "number" ? meta.progress : 0;
        const newStep = typeof meta.step === "string" ? meta.step : undefined;

        setGenerationProgress(newProgress);
        setGenerationStep(newStep);

        if (newProgress !== lastProgressValueRef.current) {
          lastProgressValueRef.current = newProgress;
          lastProgressTimeRef.current = Date.now();
          setShowTimeoutWarning(false);
        } else if (lastProgressTimeRef.current !== null) {
          const staleSince = Date.now() - lastProgressTimeRef.current;
          if (staleSince > 2 * 60 * 1000) {
            setShowTimeoutWarning(true);
          }
        }

        if (
          status.task?.state === "FAILURE" ||
          status.task?.state === "REVOKED"
        ) {
          setGenerateError(t("generate.error"));
          setIsGenerating(false);
          return;
        }

        if (status.task?.state === "SUCCESS" || status.task?.state === "COMPLETE") {
          const modules = meta.modules;
          if (Array.isArray(modules)) {
            setGeneratedModules(modules as GeneratedModule[]);
          }
          setIsGenerating(false);
          return;
        }

        generatePollRef.current = setTimeout(poll, 3000);
      } catch {
        generatePollRef.current = setTimeout(poll, 5000);
      }
    };

    generatePollRef.current = setTimeout(poll, 2000);
    return () => {
      if (generatePollRef.current) clearTimeout(generatePollRef.current);
    };
  }, [courseId, isGenerating, generateTaskId, t]);

  useEffect(() => {
    if (!isGenerating || generationStartTime === null) return;
    const interval = setInterval(() => {
      setGenerationElapsed(Math.floor((Date.now() - generationStartTime) / 1000));
    }, 1000);
    return () => clearInterval(interval);
  }, [isGenerating, generationStartTime]);

  const reindexImages = useCallback(async () => {
    if (!courseId) return;
    setIsReindexingImages(true);
    setReindexImagesError(null);
    setIndexError(null);
    // Fresh watchdog baseline, as in startIndexation — a stale timestamp from
    // the earlier run would trip the 5-min stall check on the first poll.
    lastIndexProgressValueRef.current = 0;
    lastIndexProgressTimeRef.current = Date.now();

    try {
      const result = await apiFetch<{ task_id: string; status: string }>(
        `/api/v1/admin/courses/${courseId}/reindex-images`,
        { method: "POST" }
      );
      setTaskId(result.task_id);
      setIsIndexing(true);
    } catch {
      setReindexImagesError(t("index.reindexImagesError"));
    } finally {
      setIsReindexingImages(false);
    }
  }, [courseId, t]);

  const cancelIndexation = useCallback(async () => {
    if (!courseId) return;
    setIsCancellingIndexation(true);
    setCancelIndexationError(null);
    if (pollRef.current) clearTimeout(pollRef.current);

    try {
      await apiFetch(`/api/v1/admin/courses/${courseId}/cancel-indexation`, { method: "POST" });
      setIsIndexing(false);
      setIndexStaleWarning(false);
      setTaskId(null);
      setIndexStatus(null);
      lastIndexProgressValueRef.current = 0;
      lastIndexProgressTimeRef.current = null;
    } catch {
      setCancelIndexationError(t("index.cancelError"));
    } finally {
      setIsCancellingIndexation(false);
    }
  }, [courseId, t]);

  const startIndexation = useCallback(async () => {
    if (!courseId) return;
    setIsIndexing(true);
    setIndexError(null);
    setIndexConflictDetail(null);
    setIndexStaleWarning(false);
    setCancelIndexationError(null);
    lastIndexProgressValueRef.current = 0;
    lastIndexProgressTimeRef.current = Date.now();

    try {
      const result = await apiFetch<{ task_id: string; status: string }>(
        `/api/v1/admin/courses/${courseId}/index-resources`,
        { method: "POST" }
      );
      setTaskId(result.task_id);
    } catch (err) {
      setIsIndexing(false);
      if (
        err instanceof ApiError &&
        err.status === 409 &&
        (err.code === "INDEX_TASK_ACTIVE" || err.code === "SYLLABUS_GENERATION_ACTIVE")
      ) {
        setIndexConflictDetail(err.message);
      } else if (err instanceof ApiError) {
        setIndexError(err.message || t("index.error"));
      } else {
        setIndexError(t("index.error"));
      }
    }
  }, [courseId, t]);

  const resetAndRetryIndexation = useCallback(async () => {
    setIndexConflictDetail(null);
    await cancelIndexation();
    await startIndexation();
  }, [cancelIndexation, startIndexation]);

  useEffect(() => {
    if (!courseId || !isIndexing) return;

    const poll = async () => {
      try {
        const params = taskId ? `?task_id=${taskId}` : "";
        const status = await apiFetch<{
          indexed: boolean;
          chunks_indexed: number;
          images_indexed?: number;
          task?: {
            state: string;
            step?: string;
            step_label?: string;
            progress: number;
            files_total: number;
            files_processed: number;
            current_file?: string;
            chunks_processed: number;
            estimated_seconds_remaining?: number;
          };
        }>(`/api/v1/admin/courses/${courseId}/index-status${params}`);

        setIndexStatus({
          indexed: status.indexed,
          chunks_indexed: status.chunks_indexed,
          images_indexed: status.images_indexed,
          task: status.task,
        });

        // Composite activity signal, not just task.progress: during the image
        // phase the rounded integer progress can plateau for minutes while
        // images are still committed one-by-one. images_indexed/chunks_indexed
        // are live DB counts that advance per item, so the stale watchdog
        // won't false-fire on long image-heavy courses.
        const newProgress =
          (status.task?.progress ?? 0) +
          (status.images_indexed ?? 0) +
          (status.chunks_indexed ?? 0) +
          (status.task?.files_processed ?? 0);
        if (newProgress !== lastIndexProgressValueRef.current) {
          lastIndexProgressValueRef.current = newProgress;
          lastIndexProgressTimeRef.current = Date.now();
          setIndexStaleWarning(false);
        } else if (lastIndexProgressTimeRef.current !== null) {
          const staleSince = Date.now() - lastIndexProgressTimeRef.current;
          if (staleSince > 60 * 1000) {
            setIndexStaleWarning(true);
          }
        }

        if (status.task?.state === "SUCCESS" || status.task?.state === "COMPLETE") {
          setIndexStatus({
            indexed: true,
            chunks_indexed: status.chunks_indexed,
            images_indexed: status.images_indexed,
            task: status.task,
          });
          setIsIndexing(false);
          setIndexStaleWarning(false);
          // Clear any error banner left over from a transient stall/timeout
          // earlier in this same run — otherwise the red "Erreur lors de
          // l'indexation." persists until a page refresh even though
          // indexation actually succeeded.
          setIndexError(null);
          queryClient.invalidateQueries({ queryKey: ["admin-courses"] });
          return;
        }

        if (
          status.task?.state === "FAILURE" ||
          status.task?.state === "REVOKED"
        ) {
          setIndexError(t("index.error"));
          setIsIndexing(false);
          setIndexStaleWarning(false);
          return;
        }

        if (lastIndexProgressTimeRef.current !== null) {
          const staleSince = Date.now() - lastIndexProgressTimeRef.current;
          if (staleSince > 5 * 60 * 1000) {
            setIndexError(t("index.error"));
            setIsIndexing(false);
            setIndexStaleWarning(false);
            return;
          }
        }

        pollRef.current = setTimeout(poll, 3000);
      } catch {
        pollRef.current = setTimeout(poll, 5000);
      }
    };

    if (lastIndexProgressTimeRef.current === null) {
      lastIndexProgressTimeRef.current = Date.now();
    }

    pollRef.current = setTimeout(poll, 2000);
    return () => {
      if (pollRef.current) clearTimeout(pollRef.current);
    };
  }, [courseId, isIndexing, taskId, t, queryClient]);

  useEffect(() => {
    if (step !== "publish" || !courseId) return;

    const fetchPublishSummary = async () => {
      setIsFetchingPublishSummary(true);
      setRefusedSources(null);
      try {
        const [courseData, statusData, resourcesData, modulesData] = await Promise.all([
          apiFetch<{ title_fr: string; title_en: string; module_count: number }>(`/api/v1/admin/courses/${courseId}`),
          apiFetch<{ indexed: boolean; chunks_indexed: number; images_indexed?: number; unindexed_sources?: string[] }>(`/api/v1/admin/courses/${courseId}/index-status`),
          apiFetch<{ files: Array<{ name: string }> }>(`/api/v1/admin/courses/${courseId}/resources`),
          apiFetch<{ modules_count: number }>(`/api/v1/admin/courses/${courseId}/generate-status`),
        ]);
        setPublishSummaryTitle({ title_fr: courseData.title_fr, title_en: courseData.title_en });
        setPublishSummaryModuleCount(modulesData.modules_count ?? courseData.module_count ?? 0);
        setPublishSummaryIndexStatus(statusData);
        setPublishSummaryResources(resourcesData.files ?? []);
      } catch {
      } finally {
        setIsFetchingPublishSummary(false);
      }
    };

    fetchPublishSummary();
  }, [step, courseId]);

  const publishCourse = useCallback(async () => {
    if (!courseId) return;
    setIsPublishing(true);
    setPublishError(null);

    try {
      // The admin has seen the unindexed-sources warning by now (#2663).
      await publishAdminCourse(courseId, forcePublish);
      setPublishSuccess(true);
      queryClient.invalidateQueries({ queryKey: ["admin-courses"] });
      onCourseCreated();
    } catch (err) {
      const refused = unindexedSourcesFromError(err);
      if (refused) {
        setRefusedSources(refused);
      } else {
        // Surface the backend's real reason instead of always blaming indexation. #2543
        setPublishError(
          err instanceof ApiError && err.message ? err.message : t("publish.error"),
        );
      }
    } finally {
      setIsPublishing(false);
    }
  }, [courseId, forcePublish, queryClient, onCourseCreated, t]);

  const handleClose = useCallback(() => {
    if (isIndexing || isGenerating) {
      setShowCloseConfirm(true);
      return;
    }
    onClose();
  }, [isIndexing, isGenerating, onClose]);

  const handleForceClose = useCallback(() => {
    setShowCloseConfirm(false);
    onClose();
  }, [onClose]);

  const canGoNext = (): boolean => {
    // Upload step gating is delegated to the shared hook so both wizards
    // behave identically: at least one file present, none in error or
    // in-flight, no files force-marked as uploaded.
    if (step === "upload") return upload.canAdvance;
    if (step === "info") {
      const titleOk =
        courseInfo.title_fr.trim().length > 0 && courseInfo.title_en.trim().length > 0;
      // For the info step we only require that any earlier upload has fully
      // settled (no in-flight, no error). At-least-one-file is enforced by
      // the shared hook's canAdvance when the user originally left "upload".
      return titleOk && upload.canAdvance;
    }
    if (step === "generate") return generatedModules.length > 0;
    if (step === "index") return !!(indexStatus?.indexed && indexStatus.chunks_indexed > 0 && !isIndexing);
    return false;
  };

  const handleNext = () => {
    if (step === "upload" && !courseId) {
      setStep("info");
      return;
    }
    if (step === "info") {
      createCourseAndUploadFiles();
      return;
    }
    const idx = STEPS.indexOf(step);
    if (idx < STEPS.length - 1) setStep(STEPS[idx + 1]);
  };

  const handleBack = () => {
    if (isGenerating || isIndexing) return;
    const idx = STEPS.indexOf(step);
    if (idx > 0) setStep(STEPS[idx - 1]);
  };

  const getGenerateStepLabel = (s: string | undefined): string => {
    switch (s) {
      case "extracting_text": return t("generate.stepExtractingText");
      case "calling_claude": return t("generate.stepCallingClaude");
      case "parsing_response": return t("generate.stepParsingResponse");
      case "saving_modules": return t("generate.stepSavingModules");
      default: return t("generate.taskRunning");
    }
  };

  const formatElapsed = (seconds: number): string => {
    const m = Math.floor(seconds / 60);
    const s = seconds % 60;
    return m > 0 ? `${m}m ${s}s` : `${s}s`;
  };

  const getStepLabel = (s: string | undefined): string => {
    switch (s) {
      case "extracting": return t("index.stepExtracting");
      case "chunking": return t("index.stepChunking");
      case "embedding": return t("index.stepEmbedding");
      case "storing": return t("index.stepStoring");
      case "complete": return t("index.stepComplete");
      case "extracting_images": return t("index.stepExtractingImages");
      case "EXTRACTING_IMAGES": return t("index.stepExtractingImages");
      default: return t("index.taskPending");
    }
  };

  const StepIcon = ({ s }: { s: WizardStep }) => {
    const icons: Record<WizardStep, React.ReactNode> = {
      upload: <Upload className="h-4 w-4" />,
      info: <BookOpen className="h-4 w-4" />,
      generate: <Sparkles className="h-4 w-4" />,
      index: <Database className="h-4 w-4" />,
      publish: <Rocket className="h-4 w-4" />,
    };
    return <>{icons[s]}</>;
  };

  const taskProg = indexStatus?.task;
  const progressValue = taskProg?.progress ?? (indexStatus?.indexed ? 100 : 0);

  return (
    <>
      <div className="fixed inset-0 z-50 flex flex-col bg-background">
        <div className="flex items-center justify-between border-b px-4 py-3 shrink-0">
          <h2 className="text-lg font-semibold">{t("title")}</h2>
          <Button variant="ghost" size="icon" onClick={handleClose} aria-label={t("close")}>
            <X className="h-5 w-5" />
          </Button>
        </div>

        <div className="border-b px-4 py-3 shrink-0">
          <div className="flex items-center gap-1 overflow-x-auto">
            {STEPS.map((s, i) => (
              <div key={s} className="flex items-center gap-1 shrink-0">
                <div
                  className={`flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-medium transition-colors ${
                    s === step
                      ? "bg-primary text-primary-foreground"
                      : i < stepIndex
                      ? "bg-primary/20 text-primary"
                      : "bg-muted text-muted-foreground"
                  }`}
                >
                  {i < stepIndex ? (
                    <CheckCircle2 className="h-3.5 w-3.5" />
                  ) : (
                    <StepIcon s={s} />
                  )}
                  <span className="hidden sm:inline">{t(`steps.${s}`)}</span>
                </div>
                {i < STEPS.length - 1 && (
                  <div className={`h-px w-4 ${i < stepIndex ? "bg-primary/40" : "bg-border"}`} />
                )}
              </div>
            ))}
          </div>
        </div>

        <div className="flex-1 overflow-y-auto p-4 md:p-6">
          <div className="mx-auto max-w-2xl">
            {step === "upload" && (
              <CourseResourceUploadStep
                upload={upload}
                onRetry={() => {
                  if (courseId) void uploadAllPending(courseId);
                }}
              />
            )}

            {step === "info" && (
              <div className="space-y-4">
                <div>
                  <h3 className="text-xl font-semibold">{t("info.title")}</h3>
                  <p className="mt-1 text-sm text-muted-foreground">{t("info.description")}</p>
                </div>

                <AttachedResources files={files} t={t} />

                <div className="space-y-4">
                  <div className="space-y-1.5">
                    <Label htmlFor="title_fr">{t("info.titleFr")} *</Label>
                    <Input
                      id="title_fr"
                      value={courseInfo.title_fr}
                      onChange={(e) => setCourseInfo((p) => ({ ...p, title_fr: e.target.value }))}
                      placeholder="Santé Publique en Afrique de l'Ouest"
                      className={infoErrors.title_fr ? "border-destructive" : ""}
                    />
                    {infoErrors.title_fr && (
                      <p className="text-xs text-destructive">{infoErrors.title_fr}</p>
                    )}
                  </div>

                  <div className="space-y-1.5">
                    <Label htmlFor="title_en">{t("info.titleEn")} *</Label>
                    <Input
                      id="title_en"
                      value={courseInfo.title_en}
                      onChange={(e) => setCourseInfo((p) => ({ ...p, title_en: e.target.value }))}
                      placeholder="Public Health in West Africa"
                      className={infoErrors.title_en ? "border-destructive" : ""}
                    />
                    {infoErrors.title_en && (
                      <p className="text-xs text-destructive">{infoErrors.title_en}</p>
                    )}
                  </div>

                  <div className="space-y-1.5">
                    <Label htmlFor="description_fr">{t("info.courseDescription")}</Label>
                    <Textarea
                      id="description_fr"
                      value={courseInfo.description_fr}
                      onChange={(e) => setCourseInfo((p) => ({ ...p, description_fr: e.target.value }))}
                      placeholder="Décrivez les objectifs, la structure et les axes prioritaires de ce cours."
                      className="min-h-[80px] resize-none text-base"
                      rows={3}
                    />
                    <p className="text-xs text-muted-foreground">{t("info.courseDescriptionHint")}</p>
                  </div>

                  <div className="space-y-1.5">
                    <Label htmlFor="description_en">{t("info.courseDescriptionEn")}</Label>
                    <Textarea
                      id="description_en"
                      value={courseInfo.description_en}
                      onChange={(e) => setCourseInfo((p) => ({ ...p, description_en: e.target.value }))}
                      placeholder="Describe the goals, structure and focus areas of this course."
                      className="min-h-[80px] resize-none text-base"
                      rows={3}
                    />
                  </div>

                  {[
                    { label: t("info.domain"), options: domainOptions, field: "course_domain" as const },
                    { label: t("info.level"), options: levelOptions, field: "course_level" as const },
                    { label: t("info.audience"), options: audienceOptions, field: "audience_type" as const },
                  ].map(({ label, options, field }) => (
                    <div key={field} className="space-y-1.5">
                      <Label>{label}</Label>
                      <div className="flex flex-wrap gap-1.5">
                        {options.map((opt) => {
                          const sel = courseInfo[field].includes(opt.value);
                          return (
                            <button
                              key={opt.value}
                              type="button"
                              onClick={() =>
                                setCourseInfo((p) => ({
                                  ...p,
                                  [field]: sel
                                    ? p[field].filter((v: string) => v !== opt.value)
                                    : [...p[field], opt.value],
                                }))
                              }
                              className={`rounded-full px-2.5 py-1 text-xs font-medium transition-colors min-h-[32px] ${
                                sel
                                  ? "bg-teal-600 text-white hover:bg-teal-700"
                                  : "bg-stone-100 text-stone-600 hover:bg-stone-200 border border-stone-200"
                              }`}
                            >
                              {locale === "fr" ? opt.label_fr : opt.label_en}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  ))}

                  <div className="space-y-1.5">
                    <Label htmlFor="estimated_hours">{t("info.estimatedHours")}</Label>
                    <Input
                      id="estimated_hours"
                      type="number"
                      min={1}
                      max={500}
                      value={courseInfo.estimated_hours}
                      onChange={(e) =>
                        setCourseInfo((p) => ({
                          ...p,
                          estimated_hours: parseInt(e.target.value) || 20,
                        }))
                      }
                    />
                  </div>
                </div>
              </div>
            )}

            {step === "generate" && (
              <div className="space-y-4">
                <div>
                  <h3 className="text-xl font-semibold">{t("generate.title")}</h3>
                  <p className="mt-1 text-sm text-muted-foreground">{t("generate.description")}</p>
                </div>

                <AttachedResources files={files} t={t} />

                {isCheckingGenerateStatus && (
                  <div className="flex items-center justify-center py-6">
                    <div className="h-5 w-5 animate-spin rounded-full border-2 border-primary border-t-transparent" />
                  </div>
                )}

                {generatedModules.length === 0 &&
                  !isGenerating &&
                  !isCheckingGenerateStatus &&
                  !indexStatus?.indexed &&
                  !isIndexing && (
                    <div className="flex flex-col gap-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-300">
                      <div className="flex items-start gap-2">
                        <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                        <p>{t("generate.no_source_summary")}</p>
                      </div>
                      <Button
                        onClick={startIndexation}
                        size="sm"
                        className="self-start min-h-[44px]"
                      >
                        <Database className="mr-2 h-4 w-4" />
                        {t("generate.no_source_summaryRunIndex")}
                      </Button>
                    </div>
                  )}

                {generatedModules.length === 0 &&
                  !isGenerating &&
                  !isCheckingGenerateStatus &&
                  !indexStatus?.indexed &&
                  isIndexing && (
                    <div className="flex items-center gap-2 rounded-lg border bg-card p-3 text-sm">
                      <div className="h-4 w-4 animate-spin rounded-full border-2 border-primary border-t-transparent shrink-0" />
                      <p>{t("index.taskRunning")}</p>
                    </div>
                  )}

                {generatedModules.length === 0 && !isGenerating && !isCheckingGenerateStatus && (
                  <Button
                    onClick={() => generateSyllabus()}
                    className="w-full min-h-11"
                    disabled={isGenerating || !indexStatus?.indexed}
                    title={!indexStatus?.indexed ? t("generate.no_source_summary") : undefined}
                  >
                    <Sparkles className="mr-2 h-4 w-4" />
                    {t("generate.button")}
                  </Button>
                )}

                {isGenerating && (
                  <div className="flex flex-col gap-3 rounded-lg border bg-card p-4">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <div className="h-4 w-4 animate-spin rounded-full border-2 border-primary border-t-transparent shrink-0" />
                        <p className="text-sm font-medium">
                          {generationStep
                            ? getGenerateStepLabel(generationStep)
                            : generateTaskState
                            ? t("generate.taskRunning")
                            : t("generate.taskPending")}
                        </p>
                      </div>
                      {generationStartTime !== null && (
                        <div className="flex items-center gap-1 text-xs text-muted-foreground shrink-0">
                          <Clock className="h-3 w-3" />
                          <span>{t("generate.elapsed", { time: formatElapsed(generationElapsed) })}</span>
                        </div>
                      )}
                    </div>
                    <Progress value={generationProgress} className="h-2" />
                    <div className="flex items-center justify-between text-xs text-muted-foreground">
                      <span>{generationProgress}%</span>
                    </div>
                    {showTimeoutWarning && (
                      <div className="flex items-center gap-2 rounded-md border border-amber-200 bg-amber-50 p-2 text-xs text-amber-700 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-400">
                        <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                        {t("generate.timeoutWarning")}
                      </div>
                    )}
                  </div>
                )}

                {generateError && (
                  <div className="flex flex-col gap-3 rounded-lg border border-destructive/30 bg-destructive/5 p-3">
                    <div className="flex items-center gap-2 text-sm text-destructive">
                      <AlertCircle className="h-4 w-4 shrink-0" />
                      {generateError}
                    </div>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => generateSyllabus()}
                      className="self-start min-h-[44px]"
                    >
                      <Sparkles className="mr-2 h-4 w-4" />
                      {t("generate.retry")}
                    </Button>
                  </div>
                )}

                {generatedModules.length > 0 && (
                  <div className="space-y-3">
                    <div className="flex items-center gap-2">
                      <CheckCircle2 className="h-4 w-4 text-green-600" />
                      <p className="text-sm font-medium text-green-700">
                        {t("generate.moduleCount", { count: generatedModules.length })}
                      </p>
                    </div>
                    <div className="space-y-2 max-h-80 overflow-y-auto">
                      {generatedModules.map((m) => (
                        <div
                          key={m.id}
                          className="flex items-center gap-3 rounded-lg border bg-card p-3"
                        >
                          <Badge variant="outline" className="shrink-0 text-xs">
                            M{m.module_number}
                          </Badge>
                          <div className="min-w-0">
                            <p className="truncate text-sm font-medium">{m.title_fr}</p>
                            <p className="truncate text-xs text-muted-foreground">{m.title_en}</p>
                          </div>
                        </div>
                      ))}
                    </div>

                    {!isGenerating && (
                      <div className="flex flex-col gap-2 pt-1">
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => regenerateSyllabus("reuse")}
                          disabled={isRegenerating}
                          className="min-h-[44px] w-full"
                        >
                          {isRegenerating ? (
                            <div className="h-4 w-4 animate-spin rounded-full border-2 border-current border-t-transparent mr-2" />
                          ) : (
                            <Sparkles className="mr-2 h-4 w-4" />
                          )}
                          {t("generate.regenerate")}
                        </Button>
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => setShowFreshConfirm(true)}
                          disabled={isRegenerating}
                          className="min-h-[44px] w-full border-destructive/50 text-destructive hover:bg-destructive/5 hover:text-destructive"
                        >
                          <Trash2 className="mr-2 h-4 w-4" />
                          {t("generate.regenerateFresh")}
                        </Button>
                        {regenerateError && (
                          <div className="flex items-center gap-2 rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">
                            <AlertCircle className="h-4 w-4 shrink-0" />
                            {regenerateError}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}

            {step === "index" && (
              <div className="space-y-4">
                <div>
                  <h3 className="text-xl font-semibold">{t("index.title")}</h3>
                  <p className="mt-1 text-sm text-muted-foreground">{t("index.description")}</p>
                </div>

                <AttachedResources files={files} t={t} />

                {isCheckingIndexStatus && (
                  <div className="flex items-center justify-center py-6">
                    <div className="h-5 w-5 animate-spin rounded-full border-2 border-primary border-t-transparent" />
                  </div>
                )}

                {!isIndexing && !indexStatus?.indexed && !isCheckingIndexStatus && !indexConflictDetail && (
                  <Button onClick={startIndexation} className="w-full min-h-11" disabled={isIndexing}>
                    <Database className="mr-2 h-4 w-4" />
                    {t("index.button")}
                  </Button>
                )}

                {!isIndexing && indexConflictDetail && (
                  <div className="space-y-2">
                    <div className="rounded-lg border border-amber-500/40 bg-amber-50 p-3 text-sm dark:bg-amber-950/30">
                      <div className="flex items-start gap-2 text-amber-900 dark:text-amber-200">
                        <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
                        <div>
                          <p className="font-medium">{t("index.conflictTitle")}</p>
                          <p className="mt-1 text-xs opacity-90">{indexConflictDetail}</p>
                        </div>
                      </div>
                    </div>
                    <Button
                      onClick={resetAndRetryIndexation}
                      variant="outline"
                      size="sm"
                      className="w-full min-h-[44px]"
                    >
                      <RotateCcw className="mr-2 h-4 w-4" />
                      {t("index.resetAndRetry")}
                    </Button>
                  </div>
                )}

                {isIndexing && (
                  <div className="space-y-4">
                    <div className="rounded-lg border bg-card p-4 space-y-3">
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <div className="h-4 w-4 animate-spin rounded-full border-2 border-primary border-t-transparent shrink-0" />
                          <p className="text-sm font-medium">
                            {taskProg
                              ? (taskProg.state === "EXTRACTING_IMAGES"
                                ? t("index.stepExtractingImages")
                                : getStepLabel(taskProg.step))
                              : t("index.taskPending")}
                          </p>
                        </div>
                        {taskProg?.estimated_seconds_remaining !== undefined && taskProg.estimated_seconds_remaining > 0 && (
                          <div className="flex items-center gap-1 text-xs text-muted-foreground shrink-0">
                            <Clock className="h-3 w-3" />
                            <ETALabel seconds={taskProg.estimated_seconds_remaining} t={t} />
                          </div>
                        )}
                      </div>

                      <Progress value={progressValue} className="h-2" />

                      <div className="flex items-center justify-between text-xs text-muted-foreground">
                        <span>{progressValue}%</span>
                        {taskProg && taskProg.files_total > 0 && (
                          <span>
                            {t("index.filesProgress", {
                              current: taskProg.files_processed,
                              total: taskProg.files_total,
                            })}
                          </span>
                        )}
                      </div>

                      {taskProg?.current_file && (
                        <p className="text-xs text-muted-foreground truncate">
                          {taskProg.current_file}
                        </p>
                      )}

                      {taskProg && taskProg.chunks_processed > 0 && (
                        <p className="text-xs text-muted-foreground">
                          {t("index.chunksProgress", { count: taskProg.chunks_processed })}
                        </p>
                      )}

                      {taskProg?.state === "EXTRACTING_IMAGES" && indexStatus?.images_indexed !== undefined && indexStatus.images_indexed > 0 && (
                        <p className="text-xs text-muted-foreground">
                          {t("index.imagesProgress", { count: indexStatus.images_indexed })}
                        </p>
                      )}

                      {indexStaleWarning && (
                        <div className="flex items-center gap-2 rounded-md border border-amber-200 bg-amber-50 p-2 text-xs text-amber-700 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-400">
                          <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                          {t("index.staleWarning")}
                        </div>
                      )}

                      {cancelIndexationError && (
                        <div className="flex items-center gap-2 rounded-md border border-destructive/30 bg-destructive/5 p-2 text-xs text-destructive">
                          <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                          {cancelIndexationError}
                        </div>
                      )}

                      <Button
                        variant="outline"
                        size="sm"
                        onClick={cancelIndexation}
                        disabled={isCancellingIndexation}
                        className="w-full min-h-[44px] border-destructive/50 text-destructive hover:bg-destructive/5 hover:text-destructive"
                      >
                        {isCancellingIndexation ? (
                          <div className="h-4 w-4 animate-spin rounded-full border-2 border-current border-t-transparent mr-2" />
                        ) : (
                          <StopCircle className="mr-2 h-4 w-4" />
                        )}
                        {t("index.cancelIndexation")}
                      </Button>
                    </div>

                    <p className="text-xs text-muted-foreground text-center">
                      {t("index.resumeHint")}
                    </p>
                  </div>
                )}

                {!isIndexing && indexError && (
                  <Button
                    onClick={startIndexation}
                    variant="outline"
                    size="sm"
                    className="w-full min-h-[44px]"
                  >
                    <RotateCcw className="mr-2 h-4 w-4" />
                    {t("index.retryIndexation")}
                  </Button>
                )}

                {indexError && (
                  <div className="flex flex-col gap-2">
                    <div className="flex items-center gap-2 rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">
                      <AlertCircle className="h-4 w-4 shrink-0" />
                      {indexError}
                    </div>
                  </div>
                )}

                {indexStatus?.indexed && !isIndexing && (
                  <div className="space-y-3">
                    <div className="flex items-center gap-2 rounded-lg border border-green-200 bg-green-50 p-3 dark:border-green-900 dark:bg-green-950">
                      <CheckCircle2 className="h-5 w-5 text-green-600" />
                      <div>
                        <p className="text-sm font-medium text-green-700 dark:text-green-400">
                          {t("index.indexed")}
                        </p>
                        <p className="text-xs text-green-600 dark:text-green-500">
                          {indexStatus.images_indexed && indexStatus.images_indexed > 0
                            ? t("index.chunksAndImagesIndexed", {
                                chunks: indexStatus.chunks_indexed,
                                images: indexStatus.images_indexed,
                              })
                            : t("index.chunksIndexed", { count: indexStatus.chunks_indexed })}
                        </p>
                      </div>
                    </div>

                    {reindexImagesError && indexStatus.task?.partial && (
                      <div className="flex items-center gap-2 rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">
                        <AlertCircle className="h-4 w-4 shrink-0" />
                        {reindexImagesError}
                      </div>
                    )}
                    <IndexationPartialNotice
                      task={indexStatus.task}
                      disabled={isReindexingImages}
                      onRetryIndexation={startIndexation}
                      onReindexImages={reindexImages}
                      t={t}
                    />

                    {(!indexStatus.images_indexed || indexStatus.images_indexed === 0) &&
                      !indexStatus.task?.partial && (
                      <div className="space-y-2">
                        <p className="text-xs text-muted-foreground">
                          {t("index.noImagesIndexed")}
                        </p>
                        {reindexImagesError && (
                          <div className="flex items-center gap-2 rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">
                            <AlertCircle className="h-4 w-4 shrink-0" />
                            {reindexImagesError}
                          </div>
                        )}
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={reindexImages}
                          disabled={isReindexingImages}
                          className="min-h-[44px] w-full"
                        >
                          {isReindexingImages ? (
                            <div className="h-4 w-4 animate-spin rounded-full border-2 border-current border-t-transparent mr-2" />
                          ) : (
                            <Database className="mr-2 h-4 w-4" />
                          )}
                          {t("index.reindexImages")}
                        </Button>
                      </div>
                    )}
                  </div>
                )}

                {courseId && (
                  <div className="space-y-2">
                    <p className="text-sm font-medium">{t("sourcesUsage.title")}</p>
                    <CourseSourcesUsage
                      courseId={courseId}
                      refreshKey={indexStatus?.chunks_indexed}
                    />
                  </div>
                )}
              </div>
            )}

            {step === "publish" && (
              <div className="space-y-4">
                <div>
                  <h3 className="text-xl font-semibold">{t("publish.title")}</h3>
                  <p className="mt-1 text-sm text-muted-foreground">{t("publish.description")}</p>
                </div>

                <Card>
                  <CardHeader>
                    <CardTitle className="text-base">{t("publish.summary.title")}</CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-2 text-sm">
                    {isFetchingPublishSummary ? (
                      <div className="flex items-center justify-center py-4">
                        <div className="h-4 w-4 animate-spin rounded-full border-2 border-primary border-t-transparent" />
                      </div>
                    ) : (
                      <>
                        {publishSummaryTitle && (
                          <>
                            <div className="flex justify-between gap-4">
                              <span className="text-muted-foreground shrink-0">{t("publish.summary.titleFr")}</span>
                              <span className="font-medium text-right truncate">{publishSummaryTitle.title_fr}</span>
                            </div>
                            <div className="flex justify-between gap-4">
                              <span className="text-muted-foreground shrink-0">{t("publish.summary.titleEn")}</span>
                              <span className="font-medium text-right truncate">{publishSummaryTitle.title_en}</span>
                            </div>
                          </>
                        )}
                        <div className="flex justify-between">
                          <span className="text-muted-foreground">{t("publish.summary.modules")}</span>
                          <span className="font-medium">{publishSummaryModuleCount}</span>
                        </div>
                        <div className="flex justify-between">
                          <span className="text-muted-foreground">{t("publish.summary.chunks")}</span>
                          <span className="font-medium">{publishSummaryIndexStatus?.chunks_indexed ?? 0}</span>
                        </div>
                        {(publishSummaryIndexStatus?.images_indexed ?? 0) > 0 && (
                          <div className="flex justify-between">
                            <span className="text-muted-foreground">{t("publish.summary.images")}</span>
                            <span className="font-medium">{publishSummaryIndexStatus?.images_indexed}</span>
                          </div>
                        )}
                        {publishSummaryResources.length > 0 && (
                          <div className="flex justify-between">
                            <span className="text-muted-foreground shrink-0">{t("publish.summary.resources")}</span>
                            <span className="font-medium text-right">
                              {t("publish.summary.resourcesCount", { count: publishSummaryResources.length })}
                            </span>
                          </div>
                        )}
                        <div className="flex justify-between">
                          <span className="text-muted-foreground">{t("publish.summary.status")}</span>
                          <Badge variant="outline" className="text-amber-600 border-amber-300">
                            draft
                          </Badge>
                        </div>
                      </>
                    )}
                  </CardContent>
                </Card>

                {publishSuccess ? (
                  <div className="flex flex-col items-center gap-3 py-4 text-center">
                    <CheckCircle2 className="h-12 w-12 text-green-600" />
                    <div>
                      <p className="font-semibold text-green-700">{t("publish.success")}</p>
                      <p className="text-sm text-muted-foreground">{t("publish.successDesc")}</p>
                    </div>
                    <Button onClick={onClose} className="mt-2">
                      {t("close")}
                    </Button>
                  </div>
                ) : (
                  <>
                    {unindexedSources.length > 0 && (
                      <UnindexedSourcesWarning files={unindexedSources} />
                    )}
                    {publishError && (
                      <div className="flex items-center gap-2 rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">
                        <AlertCircle className="h-4 w-4 shrink-0" />
                        {publishError}
                      </div>
                    )}
                    <Button
                      onClick={publishCourse}
                      className="w-full min-h-11"
                      disabled={
                        isPublishing ||
                        isIndexing ||
                        !(() => {
                          // Match the AI wizard's gate: task must be fully
                          // complete (text + image + linker phases) before
                          // publish. (#2032 / #2035)
                          const taskState = indexStatus?.task?.state;
                          const taskComplete =
                            taskState === "COMPLETE" ||
                            taskState === "SUCCESS" ||
                            (!taskState &&
                              indexStatus?.indexed === true &&
                              (indexStatus?.chunks_indexed ?? 0) > 0);
                          if (!taskComplete) return false;
                          const images = indexStatus?.images_indexed ?? 0;
                          const links = indexStatus?.links_indexed ?? 0;
                          // If the linker had work to do, at least one row
                          // must exist; otherwise lessons publish without
                          // figure refs (#2035).
                          if (images > 0 && links === 0) return false;
                          return true;
                        })()
                      }
                    >
                      {isPublishing ? (
                        <div className="h-4 w-4 animate-spin rounded-full border-2 border-current border-t-transparent mr-2" />
                      ) : (
                        <Rocket className="mr-2 h-4 w-4" />
                      )}
                      {isPublishing
                        ? t("publish.publishing")
                        : forcePublish
                          ? t("publishGuard.publishAnyway")
                          : t("publish.button")}
                    </Button>
                  </>
                )}
              </div>
            )}
          </div>
        </div>

        {!publishSuccess && (
          <div className="flex items-center justify-between border-t bg-background px-4 py-3 shrink-0">
            <Button
              variant="outline"
              onClick={handleBack}
              disabled={stepIndex === 0 || isGenerating || isIndexing}
              className="min-h-11"
            >
              <ChevronLeft className="mr-1 h-4 w-4" />
              {t("back")}
            </Button>

            {step !== "publish" && (
              <Button
                onClick={handleNext}
                disabled={!canGoNext() || isCreatingCourse || isGenerating}
                className="min-h-11"
              >
                {isCreatingCourse ? (
                  <>
                    <div className="mr-2 h-4 w-4 animate-spin rounded-full border-2 border-current border-t-transparent" />
                    {t("info.creating")}
                  </>
                ) : (
                  <>
                    {t("next")}
                    <ChevronRight className="ml-1 h-4 w-4" />
                  </>
                )}
              </Button>
            )}
          </div>
        )}
      </div>

      <AlertDialog open={showCloseConfirm} onOpenChange={setShowCloseConfirm}>
        <AlertDialogContent>
          <AlertDialogTitle>{t("closeWhileRunning.title")}</AlertDialogTitle>
          <AlertDialogDescription>{t("closeWhileRunning.description")}</AlertDialogDescription>
          <div className="flex justify-end gap-3 mt-4">
            <Button variant="outline" onClick={() => setShowCloseConfirm(false)}>
              {t("closeWhileRunning.cancel")}
            </Button>
            <Button onClick={handleForceClose}>
              {t("closeWhileRunning.confirmClose")}
            </Button>
          </div>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={showFreshConfirm} onOpenChange={setShowFreshConfirm}>
        <AlertDialogContent>
          <AlertDialogTitle>{t("generate.regenerateFreshConfirmTitle")}</AlertDialogTitle>
          <AlertDialogDescription>
            {t("generate.regenerateFreshConfirmDescription")}
          </AlertDialogDescription>
          <div className="flex justify-end gap-3 mt-4">
            <Button variant="outline" onClick={() => setShowFreshConfirm(false)}>
              {t("generate.regenerateFreshConfirmCancel")}
            </Button>
            <Button
              variant="destructive"
              onClick={() => {
                setShowFreshConfirm(false);
                regenerateSyllabus("fresh");
              }}
            >
              {t("generate.regenerateFreshConfirmAction")}
            </Button>
          </div>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
