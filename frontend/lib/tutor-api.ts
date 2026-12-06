'use client';

import { authClient } from '@/lib/auth';
import { API_BASE, type SourceImageMeta } from '@/lib/api';
import { errorDetailMessage } from '@/lib/error-detail';

export interface UploadedFile {
  file_id: string;
  original_name: string;
  mime_type: string;
  size_bytes: number;
  expires_at: string;
}

export async function transcribeAudio(
  audio: Blob,
  locale: string = 'en'
): Promise<string> {
  const token = await authClient.getValidToken();
  const formData = new FormData();
  const filename = audio.type.includes('mp4')
    ? 'recording.m4a'
    : audio.type.includes('ogg')
      ? 'recording.ogg'
      : audio.type.includes('wav')
        ? 'recording.wav'
        : 'recording.webm';
  formData.append('audio', audio, filename);
  formData.append('locale', locale);

  const response = await fetch(`${API_BASE}/api/v1/tutor/transcribe`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}` },
    body: formData,
  });

  if (!response.ok) {
    if (response.status === 413) throw new Error('RECORDING_TOO_LARGE');
    if (response.status === 503) throw new Error('TRANSCRIBE_UNAVAILABLE');
    try {
      const err = await response.json();
      throw new Error(errorDetailMessage(err?.detail, 'Transcription failed'));
    } catch {
      throw new Error(`Transcription failed: ${response.status}`);
    }
  }

  const data = (await response.json()) as { transcript: string };
  return (data.transcript || '').trim();
}

export async function uploadTutorFile(
  file: File,
  onProgress?: (percent: number) => void
): Promise<UploadedFile> {
  const token = await authClient.getValidToken();
  const formData = new FormData();
  formData.append('file', file);

  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `${API_BASE}/api/v1/tutor/upload`);
    xhr.setRequestHeader('Authorization', `Bearer ${token}`);

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) {
        onProgress(Math.round((event.loaded / event.total) * 100));
      }
    };

    xhr.onload = () => {
      if (xhr.status === 200) {
        try {
          resolve(JSON.parse(xhr.responseText) as UploadedFile);
        } catch {
          reject(new Error('Invalid response from server'));
        }
      } else if (xhr.status === 429) {
        reject(new Error('DAILY_LIMIT_REACHED'));
      } else {
        try {
          const err = JSON.parse(xhr.responseText);
          reject(new Error(errorDetailMessage(err?.detail, 'Upload failed')));
        } catch {
          reject(new Error(`Upload failed: ${xhr.status}`));
        }
      }
    };

    xhr.onerror = () => reject(new Error('Network error during upload'));
    xhr.send(formData);
  });
}

const CACHE_KEY_CONVERSATIONS = 'tutor_conversations_cache';
const CACHE_KEY_PREFIX_CONVERSATION = 'tutor_conversation_';
// 30s instead of 5 min: belt-and-suspenders for tabs not actively sending
// messages so the sidebar count doesn't sit on a stale value for minutes.
// Active senders bypass this anyway via the onMessageSent re-fetch (#1978).
const CACHE_TTL_MS = 30 * 1000;

export interface ConversationSummary {
  id: string;
  module_id: string | null;
  course_id: string | null;
  message_count: number;
  last_message_at: string;
  preview: string;
}

export interface ConversationMessage {
  role: 'user' | 'assistant';
  content: string;
  sources: Array<{ source: string; chapter?: number; page?: number }>;
  timestamp: string;
  activity_suggestions: Array<{ type: string; label: string; url?: string }>;
  // Resolved by backend on GET so history-loaded messages render images
  // identically to live-stream messages (#1937). Optional for backward-compat
  // with cached responses from before the field existed.
  source_image_refs?: SourceImageMeta[];
}

export interface ConversationDetail {
  id: string;
  module_id: string | null;
  course_id: string | null;
  messages: ConversationMessage[];
  created_at: string;
}

interface CachedData<T> {
  data: T;
  cached_at: number;
}

function getCached<T>(key: string): T | null {
  if (typeof window === 'undefined') return null;
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return null;
    const parsed: CachedData<T> = JSON.parse(raw);
    if (Date.now() - parsed.cached_at > CACHE_TTL_MS) {
      localStorage.removeItem(key);
      return null;
    }
    return parsed.data;
  } catch {
    return null;
  }
}

function setCache<T>(key: string, data: T): void {
  if (typeof window === 'undefined') return;
  try {
    const payload: CachedData<T> = { data, cached_at: Date.now() };
    localStorage.setItem(key, JSON.stringify(payload));
  } catch {
    // Ignore storage quota errors
  }
}

function clearCache(key: string): void {
  if (typeof window === 'undefined') return;
  try {
    localStorage.removeItem(key);
  } catch {
    // Ignore
  }
}

export async function fetchConversations(
  options: { limit?: number; offset?: number } = {}
): Promise<{ conversations: ConversationSummary[]; total: number }> {
  const { limit = 20, offset = 0 } = options;

  const cached = getCached<{ conversations: ConversationSummary[]; total: number }>(
    CACHE_KEY_CONVERSATIONS
  );
  if (cached) return cached;

  const token = await authClient.getValidToken();
  const response = await fetch(
    `${API_BASE}/api/v1/tutor/conversations?limit=${limit}&offset=${offset}`,
    {
      headers: { Authorization: `Bearer ${token}` },
    }
  );

  if (!response.ok) {
    throw new Error(`Failed to fetch conversations: ${response.status}`);
  }

  const data = await response.json();
  setCache(CACHE_KEY_CONVERSATIONS, data);
  return data;
}

export async function fetchConversation(conversationId: string): Promise<ConversationDetail> {
  const cacheKey = `${CACHE_KEY_PREFIX_CONVERSATION}${conversationId}`;
  const cached = getCached<ConversationDetail>(cacheKey);
  if (cached) return cached;

  const token = await authClient.getValidToken();
  const response = await fetch(`${API_BASE}/api/v1/tutor/conversations/${conversationId}`, {
    headers: { Authorization: `Bearer ${token}` },
  });

  if (!response.ok) {
    throw new Error(`Failed to fetch conversation: ${response.status}`);
  }

  const data = await response.json();
  setCache(cacheKey, data);
  return data;
}

export function invalidateConversationsCache(): void {
  clearCache(CACHE_KEY_CONVERSATIONS);
}

export function invalidateConversationCache(conversationId: string): void {
  clearCache(`${CACHE_KEY_PREFIX_CONVERSATION}${conversationId}`);
}

export function getOfflineConversations(): { conversations: ConversationSummary[]; total: number } | null {
  try {
    const raw = localStorage.getItem(CACHE_KEY_CONVERSATIONS);
    if (!raw) return null;
    const parsed: CachedData<{ conversations: ConversationSummary[]; total: number }> = JSON.parse(raw);
    return parsed.data;
  } catch {
    return null;
  }
}

export function getOfflineConversation(conversationId: string): ConversationDetail | null {
  try {
    const raw = localStorage.getItem(`${CACHE_KEY_PREFIX_CONVERSATION}${conversationId}`);
    if (!raw) return null;
    const parsed: CachedData<ConversationDetail> = JSON.parse(raw);
    return parsed.data;
  } catch {
    return null;
  }
}

export interface TutorStats {
  daily_messages_used: number;
  daily_messages_limit: number;
  total_conversations: number;
  most_discussed_topics: string[];
}

export async function deleteConversation(conversationId: string): Promise<void> {
  const token = await authClient.getValidToken();
  const response = await fetch(
    `${API_BASE}/api/v1/tutor/conversations/${conversationId}`,
    { method: 'DELETE', headers: { Authorization: `Bearer ${token}` } }
  );
  if (!response.ok && response.status !== 204) {
    throw new Error(`Failed to delete conversation: ${response.status}`);
  }
  invalidateConversationsCache();
  invalidateConversationCache(conversationId);
}

export async function deleteAllConversations(): Promise<number> {
  const token = await authClient.getValidToken();
  const response = await fetch(`${API_BASE}/api/v1/tutor/conversations`, {
    method: 'DELETE',
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!response.ok) {
    throw new Error(`Failed to delete conversations: ${response.status}`);
  }
  invalidateConversationsCache();
  const data = await response.json();
  return data.deleted_count;
}

export async function fetchTutorStats(): Promise<TutorStats> {
  const token = await authClient.getValidToken();
  const response = await fetch(`${API_BASE}/api/v1/tutor/stats`, {
    headers: { Authorization: `Bearer ${token}` },
  });

  if (!response.ok) {
    throw new Error(`Failed to fetch tutor stats: ${response.status}`);
  }

  return response.json();
}

export interface LastTouchedModule {
  module_id: string;
  module_number: number | null;
  module_title: string;
  course_id: string | null;
  course_title: string | null;
  last_accessed: string | null;
}

/**
 * Fetch the user's most recently accessed module so the standalone /tutor
 * page can default-anchor the chat in that module's context (#1988).
 *
 * When ``courseId`` is provided (the user's active course on the frontend),
 * scopes the lookup to that course — required to prevent the cross-course
 * leak fixed in #1992 (badge would show a module from a different course
 * than the one the user has selected).
 *
 * Returns null when the user has no recorded module activity in the
 * requested scope.
 */
export async function fetchLastTouchedModule(
  courseId?: string | null
): Promise<LastTouchedModule | null> {
  const token = await authClient.getValidToken();
  const url = new URL(`${API_BASE}/api/v1/tutor/last-module`);
  if (courseId) {
    url.searchParams.set('course_id', courseId);
  }
  const response = await fetch(url.toString(), {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!response.ok) {
    if (response.status === 404) return null;
    throw new Error(`Failed to fetch last-touched module: ${response.status}`);
  }
  const body = await response.text();
  if (!body || body === 'null') return null;
  return JSON.parse(body) as LastTouchedModule;
}

const DRAFT_KEY_PREFIX = 'tutor_draft_';
const DRAFT_TTL_MS = 7 * 24 * 60 * 60 * 1000;

interface DraftData {
  text: string;
  savedAt: number;
}

export function saveDraft(conversationId: string | null, text: string): void {
  if (typeof window === 'undefined') return;
  const key = `${DRAFT_KEY_PREFIX}${conversationId ?? 'new'}`;
  try {
    if (!text) {
      localStorage.removeItem(key);
      return;
    }
    const payload: DraftData = { text, savedAt: Date.now() };
    localStorage.setItem(key, JSON.stringify(payload));
  } catch {
    // Ignore storage quota errors
  }
}

export function loadDraft(conversationId: string | null): string {
  if (typeof window === 'undefined') return '';
  const key = `${DRAFT_KEY_PREFIX}${conversationId ?? 'new'}`;
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return '';
    const parsed: DraftData = JSON.parse(raw);
    if (Date.now() - parsed.savedAt > DRAFT_TTL_MS) {
      localStorage.removeItem(key);
      return '';
    }
    return parsed.text;
  } catch {
    return '';
  }
}

export function clearDraft(conversationId: string | null): void {
  if (typeof window === 'undefined') return;
  const key = `${DRAFT_KEY_PREFIX}${conversationId ?? 'new'}`;
  try {
    localStorage.removeItem(key);
  } catch {
    // Ignore
  }
}

export function clearStaleDrafts(): void {
  if (typeof window === 'undefined') return;
  try {
    const keysToRemove: string[] = [];
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (!key?.startsWith(DRAFT_KEY_PREFIX)) continue;
      try {
        const raw = localStorage.getItem(key);
        if (!raw) continue;
        const parsed: DraftData = JSON.parse(raw);
        if (Date.now() - parsed.savedAt > DRAFT_TTL_MS) {
          keysToRemove.push(key);
        }
      } catch {
        keysToRemove.push(key!);
      }
    }
    keysToRemove.forEach((k) => localStorage.removeItem(k));
  } catch {
    // Ignore
  }
}
