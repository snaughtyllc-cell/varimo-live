import {
  AdminWorkspace,
  AuthMe,
  Caption,
  CaptionBank,
  CaptionBankFolder,
  CreateJobResponse,
  Destination,
  DiagnosticsItem,
  DriveStatus,
  DropLedgerEnsure,
  DropLedgerStatus,
  DropLedgerSync,
  DriveVideo,
  DropPack,
  ExportJob,
  GalleryFolder,
  GalleryFolders,
  ExportVariantRef,
  Invite,
  InviteKind,
  BillingCheckout,
  BillingCheckoutSession,
  LicenceReceipt,
  BillingPlans,
  BillingStatus,
  SplitExportDest,
  SplitExportResult,
  InstagramAnalytics,
  InstagramStatus,
  InstagramSync,
  JobDetail,
  JobSummary,
  PlatformResult,
  QueueSnapshot,
  SourceOut,
  Team,
  VariantOut,
  Workflow,
} from "./types";
import { MAX_UPLOAD_BYTES } from "./files";
import type { JobUploadProgress } from "./jobUpload";

/**
 * FastAPI error bodies are `{"detail": string | Array<{msg: string, ...}>}`.
 * Prefer that over the generic status text so actionable messages (e.g. Drive
 * permission/quota errors) reach the UI instead of "400 Bad Request".
 */
async function errorMessage(res: Response): Promise<string> {
  if (res.status === 502 || res.status === 503) {
    return "Upload dropped before Generate started — hit Generate again.";
  }
  const fallback = `${res.status} ${res.statusText}`;
  try {
    const body = await res.clone().json();
    const detail = body?.detail;
    if (typeof detail === "string" && detail.trim()) return detail;
    if (Array.isArray(detail) && detail.length) {
      return detail
        .map((d) => (typeof d === "string" ? d : d?.msg ?? JSON.stringify(d)))
        .join("; ");
    }
  } catch {
    // Body wasn't JSON (or was empty) — fall back to status text below.
  }
  return fallback;
}

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) throw new Error(await errorMessage(res));
  return res.json() as Promise<T>;
}

export const variantUrl = (sourceId: string, filename: string) =>
  `/api/variants/${encodeURIComponent(sourceId)}/${encodeURIComponent(filename)}`;
export const sourceUrl = (sourceId: string) => `/api/sources/${sourceId}/source`;
export const eventsUrl = (jobId: string) => `/api/jobs/${jobId}/events`;
export const sourceZipUrl = (sourceId: string) => `/api/sources/${sourceId}/zip`;
export const sourceDownloadsUrl = (sourceId: string) => `/api/sources/${sourceId}/downloads`;

export type DirectUploadInit = {
  mode: "direct" | "local";
  url?: string;
  key?: string;
  upload_id?: string;
  method?: string;
  headers?: Record<string, string>;
  chunk_hint?: number;
};

export type SourceDownloads = {
  source_id: string;
  files: Array<{ filename: string; url: string; index?: number }>;
  zip_url?: string | null;
};

export const getSourceDownloads = (sourceId: string) =>
  fetch(sourceDownloadsUrl(sourceId)).then(json<SourceDownloads>);

export const getHealth = () => fetch("/api/health").then(json<{ status: string; lab?: boolean }>);
export const getJobs = () => fetch("/api/jobs").then(json<JobSummary[]>);
export const getQueue = () => fetch("/api/queue").then(json<QueueSnapshot>);
export const getJob = (id: string) =>
  fetch(`/api/jobs/${id}`, { cache: "no-store" }).then(json<JobDetail>);
export const cancelJob = (id: string) =>
  fetch(`/api/jobs/${id}/cancel`, { method: "POST" }).then(json<JobDetail>);
export const getGallery = () => fetch("/api/gallery").then(json<SourceOut[]>);
export const listGalleryFolders = () =>
  fetch("/api/gallery/folders").then(json<GalleryFolders>);

export function createGalleryFolder(name: string): Promise<GalleryFolder> {
  return fetch("/api/gallery/folders", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  }).then(json<GalleryFolder>);
}

export function renameGalleryFolder(id: string, name: string): Promise<GalleryFolder> {
  return fetch(`/api/gallery/folders/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  }).then(json<GalleryFolder>);
}

export async function deleteGalleryFolder(id: string): Promise<void> {
  const res = await fetch(`/api/gallery/folders/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
  if (!res.ok) throw new Error(await errorMessage(res));
}

export function assignGalleryFolder(
  sourceId: string,
  folderId: string | null,
): Promise<SourceOut> {
  return fetch(`/api/sources/${encodeURIComponent(sourceId)}/gallery-folder`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ folder_id: folderId }),
  }).then(json<SourceOut>);
}
export const getDiagnostics = () => fetch("/api/diagnostics").then(json<DiagnosticsItem[]>);

/** RunPod's HTTP proxy often drops multipart bodies above a few MB — chunk instead. */
const CHUNK_THRESHOLD = 3_500_000;
const CHUNK_SIZE = 2_000_000;
const CHUNK_RETRIES = 4;

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function putChunk(url: string, body: ArrayBuffer): Promise<void> {
  let last = "Upload dropped — hit Generate again.";
  for (let attempt = 0; attempt < CHUNK_RETRIES; attempt++) {
    try {
      const res = await fetch(url, {
        method: "PUT",
        headers: { "Content-Type": "application/octet-stream" },
        body,
      });
      if (res.ok) return;
      last = await errorMessage(res);
      if (res.status !== 400 && res.status !== 408 && res.status < 500) {
        throw new Error(last);
      }
    } catch (err) {
      last = err instanceof Error ? err.message : last;
    }
    await sleep(400 * 2 ** attempt);
  }
  throw new Error(last);
}

async function uploadFileChunked(
  file: File,
  onBytes?: (loaded: number, total: number) => void,
): Promise<string> {
  const initFd = new FormData();
  initFd.append("filename", file.name);
  initFd.append("size", String(file.size));
  const init = await fetch("/api/uploads", { method: "POST", body: initFd }).then(
    json<{ upload_id: string; chunk_hint?: number }>,
  );
  const chunkSize = init.chunk_hint || CHUNK_SIZE;
  let offset = 0;
  while (offset < file.size) {
    const blob = file.slice(offset, offset + chunkSize);
    const buf = await blob.arrayBuffer();
    await putChunk(`/api/uploads/${init.upload_id}?offset=${offset}`, buf);
    offset += blob.size;
    onBytes?.(Math.min(offset, file.size), file.size);
  }
  return init.upload_id;
}

async function initDirectUpload(file: File): Promise<DirectUploadInit> {
  const fd = new FormData();
  fd.append("filename", file.name);
  fd.append("size", String(file.size));
  fd.append("content_type", file.type || "video/mp4");
  try {
    const res = await fetch("/api/uploads/direct", { method: "POST", body: fd });
    if (!res.ok) return { mode: "local" };
    const body = (await res.json()) as DirectUploadInit;
    if (body?.mode === "direct" && body.url && body.key) return body;
    return { ...body, mode: "local" };
  } catch {
    return { mode: "local" };
  }
}

async function putDirectObject(
  file: File,
  init: DirectUploadInit,
  onBytes?: (loaded: number, total: number) => void,
): Promise<void> {
  const url = init.url as string;
  const method = init.method || "PUT";
  const headers = init.headers || { "Content-Type": file.type || "video/mp4" };
  onBytes?.(0, file.size);
  // Vitest has no ImportMeta.env; Next typecheck rejects import.meta.env.
  const inVitest = typeof process !== "undefined" && Boolean(process.env.VITEST);
  const useXhr = typeof XMLHttpRequest === "function" && !inVitest;
  if (useXhr) {
    await new Promise<void>((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open(method, url);
      for (const [key, value] of Object.entries(headers)) {
        xhr.setRequestHeader(key, value);
      }
      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable) onBytes?.(event.loaded, event.total);
      };
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          onBytes?.(file.size, file.size);
          resolve();
          return;
        }
        reject(new Error(`Upload failed (${xhr.status})`));
      };
      xhr.onerror = () => reject(new Error("Upload dropped — hit Generate again."));
      xhr.send(file);
    });
    return;
  }
  const res = await fetch(url, { method, headers, body: file });
  if (!res.ok) {
    throw new Error(await errorMessage(res));
  }
  onBytes?.(file.size, file.size);
}

function captionFields(generate: boolean, captionPrompt: string | string[]): {
  caption_prompt: string;
  caption_prompts: string;
} {
  if (!generate) return { caption_prompt: "", caption_prompts: "[]" };
  const list = Array.isArray(captionPrompt) ? captionPrompt : [captionPrompt];
  return {
    caption_prompt: list.length === 1 ? (list[0] ?? "") : "",
    caption_prompts: JSON.stringify(list),
  };
}

export type OnScreenTemplate = {
  id: string;
  name: string;
  project: {
    captions: { id?: string; text: string; box_ids: string[]; place?: Record<string, { x: number; y: number }>; size?: number; lines?: 1 | 2 | "both"; show?: number; hide?: number }[];
    boxes: { id: string; x: number; y: number; w: number; h: number; color?: string; seats?: string[] }[];
    look: { style: string; background: string; color: string };
    audios?: {
      id?: string;
      name: string;
      volume: number;
      mode: "under" | "replace";
      start: number;
      key?: string;
      bed_id?: string;
      file?: File;
    }[];
    prints?: unknown[];
  };
};

const MAX_SOUND_BYTES = 20 * 1024 * 1024;
const VIDEO_SOUND = /\.(mp4|mov|m4v|webm|mkv|avi)$/i;
const AUDIO_SOUND = /\.(mp3|m4a|aac|wav|ogg|flac)$/i;

export function soundFileKind(file: File): "audio" | "video" | null {
  const name = file.name || "";
  if (file.type.startsWith("video/") || VIDEO_SOUND.test(name)) return "video";
  if (file.type.startsWith("audio/") || AUDIO_SOUND.test(name)) return "audio";
  return null;
}

export function soundSizeNote(file: File): string | null {
  const kind = soundFileKind(file);
  if (kind === "video") return file.size > MAX_UPLOAD_BYTES ? "That video is too big." : null;
  if (kind === "audio") return file.size > MAX_SOUND_BYTES ? "Sound files stay under 20 MB." : null;
  return null;
}

function namedSound(file: File): File {
  const name = file.name || "sound";
  if (soundFileKind(file) === "video" && !VIDEO_SOUND.test(name)) {
    const ext = file.type === "video/quicktime" ? ".mov" : ".mp4";
    return new File([file], `${name}${ext}`, { type: file.type || "video/mp4" });
  }
  if (soundFileKind(file) === "audio" && !AUDIO_SOUND.test(name)) {
    return new File([file], `${name}.m4a`, { type: file.type || "audio/mp4" });
  }
  return file;
}

async function uploadSound(file: File): Promise<{ key?: string; local?: File }> {
  const note = soundSizeNote(file);
  if (note) throw new Error(note);
  const named = namedSound(file);
  const init = await initDirectUpload(named);
  if (init.mode === "direct" && init.url && init.key) {
    await putDirectObject(named, init);
    return { key: init.key };
  }
  return { local: named };
}

async function prepareProject(project: OnScreenTemplate["project"] | null | undefined, files: File[]) {
  if (!project) return project;
  const audios = [];
  for (const audio of project.audios || []) {
    const row: Record<string, unknown> = {
      id: audio.id,
      name: audio.name,
      volume: audio.volume,
      mode: audio.mode,
      start: audio.start,
    };
    if (audio.bed_id) row.bed_id = audio.bed_id;
    if (audio.key) row.key = audio.key;
    else if (audio.file instanceof File) {
      const uploaded = await uploadSound(audio.file);
      if (uploaded.key) row.key = uploaded.key;
      else if (uploaded.local) {
        const safe = `bed-${files.length}-${uploaded.local.name}`.replace(/[^\w.\-]+/g, "_");
        files.push(new File([uploaded.local], safe, { type: uploaded.local.type || "audio/mpeg" }));
        row.file = safe;
      }
    }
    if (row.key || row.bed_id || row.file) audios.push(row);
  }
  const prints = [];
  for (const child of project.prints || []) {
    prints.push(await prepareProject(child as OnScreenTemplate["project"], files));
  }
  const next: Record<string, unknown> = { ...project };
  delete next.audios;
  delete next.prints;
  delete next.previewAudio;
  delete next.chooseSeats;
  if (audios.length) next.audios = audios;
  if (prints.length) next.prints = prints;
  return next;
}

async function prepareOnScreen(input: OnScreenTemplate["project"] | OnScreenTemplate["project"][] | null | undefined) {
  const files: File[] = [];
  if (!input) return { payload: input ?? null, files };
  if (Array.isArray(input)) {
    const payload = [];
    for (const item of input) payload.push(await prepareProject(item, files));
    return { payload, files };
  }
  return { payload: await prepareProject(input, files), files };
}

function appendSounds(fd: FormData, files: File[]) {
  for (const file of files) fd.append("audio_files", file, file.name);
}

function appendOnScreen(fd: FormData, payload: unknown) {
  if (Array.isArray(payload)) fd.append("onscreens", JSON.stringify(payload));
  else if (payload && typeof payload === "object") fd.append("onscreen", JSON.stringify(payload));
}

export function listOnScreenTemplates(): Promise<OnScreenTemplate[]> {
  return fetch("/api/onscreen/templates", { cache: "no-store" })
    .then(json<{ templates: OnScreenTemplate[] }>)
    .then((body) => body.templates || []);
}

export async function saveOnScreenTemplate(name: string, project: OnScreenTemplate["project"]): Promise<OnScreenTemplate> {
  const prepared = await prepareOnScreen(project);
  const saved = prepared.payload as OnScreenTemplate["project"];
  if (prepared.files.length) {
    const fd = new FormData();
    fd.append("name", name);
    fd.append("project", JSON.stringify(saved));
    appendSounds(fd, prepared.files);
    return fetch("/api/onscreen/templates", { method: "POST", body: fd }).then(json<OnScreenTemplate>);
  }
  return fetch("/api/onscreen/templates", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, project: saved }),
  }).then(json<OnScreenTemplate>);
}

export async function deleteOnScreenTemplate(id: string): Promise<void> {
  const res = await fetch(`/api/onscreen/templates/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await errorMessage(res));
}

export async function createJob(
  files: File[],
  count: number,
  allowCreativeEscalate: boolean = true,
  qualityMode: "fast" | "hq" = "fast",
  generateCaptions: boolean = false,
  prepMode: "none" | "hq" = "none",
  captionPrompt: string | string[] = "",
  onProgress?: (p: JobUploadProgress) => void,
  exportDestinationId: string = "",
  onscreen?: OnScreenTemplate["project"] | OnScreenTemplate["project"][] | null,
): Promise<CreateJobResponse> {
  const captions = generateCaptions ? "true" : "false";
  const prompts = captionFields(generateCaptions, captionPrompt);
  const report = (
    phase: JobUploadProgress["phase"],
    fileIndex: number,
    file: File | null,
    loaded: number,
    total: number,
  ) => {
    onProgress?.({
      phase,
      fileIndex,
      fileCount: files.length,
      filename: file?.name ?? "",
      loaded,
      total,
    });
  };
  const prepared = await prepareOnScreen(onscreen);
  const onscreenPayload = prepared.payload;
  const soundFiles = prepared.files;
  const first = files[0];
  if (first) report("direct", 0, first, 0, first.size || 1);
  const direct = first ? await initDirectUpload(first) : { mode: "local" as const };
  if (direct.mode === "direct" && soundFiles.length === 0) {
    try {
      const items: Array<{ filename: string; key: string }> = [];
      for (let i = 0; i < files.length; i++) {
        const file = files[i];
        const init = i === 0 ? direct : await initDirectUpload(file);
        if (init.mode !== "direct" || !init.url || !init.key) {
          throw new Error("direct upload unavailable");
        }
        await putDirectObject(file, init, (loaded, total) => report("direct", i, file, loaded, total));
        items.push({ filename: file.name, key: init.key });
      }
      report("create", Math.max(0, files.length - 1), files[files.length - 1] ?? null, 1, 1);
      return fetch("/api/jobs/from-object", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          items,
          count,
          allow_creative_escalate: allowCreativeEscalate,
          quality_mode: qualityMode,
          generate_captions: generateCaptions,
          prep_mode: prepMode,
          caption_prompt: prompts.caption_prompt,
          caption_prompts: JSON.parse(prompts.caption_prompts) as string[],
          export_destination_id: exportDestinationId,
          ...(Array.isArray(onscreenPayload)
            ? { onscreens: onscreenPayload }
            : onscreenPayload
              ? { onscreen: onscreenPayload }
              : {}),
        }),
      }).then(json<CreateJobResponse>);
    } catch {
      // CORS or object-store PUT failed — fall through to Railway upload.
    }
  }

  const needsChunk = files.some((f) => f.size > CHUNK_THRESHOLD);
  if (!needsChunk) {
    report("chunk", 0, files[0] ?? null, 0, files.reduce((sum, f) => sum + f.size, 0) || 1);
    const fd = new FormData();
    fd.append("count", String(count));
    fd.append("allow_creative_escalate", String(allowCreativeEscalate));
    fd.append("quality_mode", qualityMode);
    fd.append("generate_captions", captions);
    fd.append("caption_prompt", prompts.caption_prompt);
    fd.append("caption_prompts", prompts.caption_prompts);
    fd.append("prep_mode", prepMode);
    fd.append("export_destination_id", exportDestinationId);
    appendOnScreen(fd, onscreenPayload);
    appendSounds(fd, soundFiles);
    for (const f of files) fd.append("files", f, f.name);
    report("create", Math.max(0, files.length - 1), files[files.length - 1] ?? null, 1, 1);
    return fetch("/api/jobs", { method: "POST", body: fd }).then(json<CreateJobResponse>);
  }

  const uploadIds: string[] = [];
  for (let i = 0; i < files.length; i++) {
    const f = files[i];
    uploadIds.push(await uploadFileChunked(f, (loaded, total) => report("chunk", i, f, loaded, total)));
  }
  report("create", Math.max(0, files.length - 1), files[files.length - 1] ?? null, 1, 1);
  const fd = new FormData();
  fd.append("upload_ids", uploadIds.join(","));
  fd.append("count", String(count));
  fd.append("allow_creative_escalate", String(allowCreativeEscalate));
  fd.append("quality_mode", qualityMode);
  fd.append("generate_captions", captions);
  fd.append("caption_prompt", prompts.caption_prompt);
  fd.append("caption_prompts", prompts.caption_prompts);
  fd.append("prep_mode", prepMode);
  fd.append("export_destination_id", exportDestinationId);
  appendOnScreen(fd, onscreenPayload);
  appendSounds(fd, soundFiles);
  return fetch("/api/jobs/from-uploads", { method: "POST", body: fd }).then(json<CreateJobResponse>);
}

export function regenerate(sourceId: string, n: number): Promise<SourceOut> {
  const fd = new FormData();
  fd.append("n", String(n));
  return fetch(`/api/sources/${sourceId}/regenerate`, { method: "POST", body: fd }).then(json<SourceOut>);
}

export async function removeSource(sourceId: string): Promise<void> {
  const res = await fetch(`/api/sources/${sourceId}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await errorMessage(res));
}

export function retryCopy(sourceId: string): Promise<SourceOut> {
  return fetch(`/api/sources/${sourceId}/retry-copy`, { method: "POST" }).then(json<SourceOut>);
}

export function setPlatformResult(sourceId: string, index: number, result: PlatformResult): Promise<VariantOut> {
  return fetch(`/api/variants/${sourceId}/${index}/platform-result`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ result }),
  }).then(json<VariantOut>);
}

export function setPostUrl(sourceId: string, index: number, url: string): Promise<VariantOut> {
  return fetch(`/api/variants/${sourceId}/${index}/post-url`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url }),
  }).then(json<VariantOut>);
}

export function approveLookEncode(
  sourceId: string,
  index: number,
  approved = true,
): Promise<VariantOut> {
  return fetch(`/api/variants/${sourceId}/${index}/look-approval`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ approved }),
  }).then(json<VariantOut>);
}

export function setVariantCaption(sourceId: string, index: number, caption: string): Promise<VariantOut> {
  return fetch(`/api/variants/${sourceId}/${index}/caption`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ caption }),
  }).then(json<VariantOut>);
}

export function rewriteSourceCaptions(sourceId: string, prompt: string): Promise<SourceOut> {
  return fetch(`/api/sources/${sourceId}/captions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ prompt }),
  }).then(json<SourceOut>);
}

export const getDriveStatus = () => fetch("/api/drive/status").then(json<DriveStatus>);

export async function disconnectDriveOAuth(): Promise<void> {
  const res = await fetch("/api/drive/oauth/disconnect", { method: "POST" });
  if (!res.ok) throw new Error(await errorMessage(res));
}

export const getInstagramStatus = () =>
  fetch("/api/instagram/status").then(json<InstagramStatus>);

export const getInstagramAnalytics = () =>
  fetch("/api/instagram/analytics").then(json<InstagramAnalytics>);

export function syncInstagram(): Promise<InstagramSync> {
  return fetch("/api/instagram/sync", { method: "POST" }).then(json<InstagramSync>);
}

export function unlinkInstagramMedia(body: {
  source_id: string;
  index: number;
}): Promise<InstagramAnalytics> {
  return fetch("/api/instagram/unlink", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }).then(json<InstagramAnalytics>);
}

export function linkInstagramMedia(body: {
  source_id: string;
  index: number;
  media_id: string;
  ig_user_id?: string | null;
  permalink?: string | null;
  username?: string | null;
}): Promise<InstagramAnalytics> {
  return fetch("/api/instagram/link", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }).then(json<InstagramAnalytics>);
}

export function disconnectInstagram(userId: string): Promise<InstagramStatus> {
  return fetch(`/api/instagram/accounts/${encodeURIComponent(userId)}/disconnect`, {
    method: "POST",
  }).then(json<InstagramStatus>);
}

export function pasteInstagramToken(accessToken: string): Promise<InstagramStatus> {
  return fetch("/api/instagram/token", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ access_token: accessToken }),
  }).then(json<InstagramStatus>);
}

export const listDestinations = () => fetch("/api/drive/destinations").then(json<Destination[]>);

export function createDestination(name: string, folderUrl: string): Promise<Destination> {
  return fetch("/api/drive/destinations", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, folder_url: folderUrl }),
  }).then(json<Destination>);
}

export function updateDestination(
  id: string,
  patch: { name?: string; folder_url?: string },
): Promise<Destination> {
  return fetch(`/api/drive/destinations/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  }).then(json<Destination>);
}

export async function deleteDestination(id: string): Promise<void> {
  const res = await fetch(`/api/drive/destinations/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await errorMessage(res));
}

export const testDestination = (id: string) =>
  fetch(`/api/drive/destinations/${id}/test`, { method: "POST" }).then(json<{ ok: boolean }>);

export function createDriveExport(
  destinationId: string,
  variants: ExportVariantRef[],
  consumeBank = false,
  captionBankId?: string,
): Promise<ExportJob> {
  return fetch("/api/drive/exports", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      destination_id: destinationId,
      variants,
      consume_bank: consumeBank,
      ...(captionBankId ? { caption_bank_id: captionBankId } : {}),
    }),
  }).then(json<ExportJob>);
}

export function createDriveExportSplit(body: {
  job_id?: string;
  selected: ExportVariantRef[];
  destinations: SplitExportDest[];
  consume_bank?: boolean;
  caption_bank_id?: string;
}): Promise<SplitExportResult> {
  return fetch("/api/drive/exports/split", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      ...(body.job_id ? { job_id: body.job_id } : {}),
      selected: body.selected,
      destinations: body.destinations,
      consume_bank: body.consume_bank ?? false,
      ...(body.caption_bank_id ? { caption_bank_id: body.caption_bank_id } : {}),
    }),
  }).then(json<SplitExportResult>);
}

export function splitResultToJobs(result: SplitExportResult): ExportJob[] {
  return result.jobs.map((j) => ({
    export_id: j.id,
    destination_id: j.dest,
    folder_id: "",
    state: "pending",
    created_utc: "",
    files: j.files.map((filename, index) => ({
      source_id: "",
      index: index + 1,
      filename,
      status: "pending",
    })),
  }));
}

export async function createSplitDriveExport(
  destinationIds: string[],
  variants: ExportVariantRef[],
  consumeBank = false,
  captionBankId?: string,
  jobId?: string,
): Promise<ExportJob[]> {
  const labels = ["main", "trial", "growth"] as const;
  const result = await createDriveExportSplit({
    job_id: jobId,
    selected: variants,
    destinations: destinationIds.map((destination_id, i) => ({
      destination_id,
      label: labels[i],
    })),
    consume_bank: consumeBank,
    caption_bank_id: captionBankId,
  });
  return splitResultToJobs(result);
}

export const getDriveExport = (exportId: string) =>
  fetch(`/api/drive/exports/${exportId}`, { cache: "no-store" }).then(json<ExportJob>);

export const listDriveExports = () =>
  fetch("/api/drive/exports", { cache: "no-store" }).then(json<DropPack[]>);

export const retryDriveExport = (exportId: string) =>
  fetch(`/api/drive/exports/${exportId}/retry`, { method: "POST" }).then(json<ExportJob>);

export const listDestinationVideos = (destinationId: string) =>
  fetch(`/api/drive/destinations/${destinationId}/videos`).then(json<{ videos: DriveVideo[] }>);

export async function createJobFromDrive(opts: {
  destinationId: string;
  fileIds: string[];
  count: number;
  qualityMode?: "fast" | "hq";
  allowCreativeEscalate?: boolean;
  generateCaptions?: boolean;
  prepMode?: "none" | "hq";
  captionPrompt?: string | string[];
  onProgress?: (p: JobUploadProgress) => void;
  exportDestinationId?: string;
  onscreens?: OnScreenTemplate["project"][] | null;
}): Promise<CreateJobResponse> {
  opts.onProgress?.({
    phase: "create",
    fileIndex: 0,
    fileCount: opts.fileIds.length,
    filename: "",
    loaded: 1,
    total: 1,
  });
  const packed = captionFields(opts.generateCaptions ?? false, opts.captionPrompt ?? "");
  const prepared = await prepareOnScreen(opts.onscreens || null);
  if (prepared.files.length) {
    throw new Error("Could not upload that sound. Try again.");
  }
  const onscreens = prepared.payload;
  return fetch("/api/jobs/from-drive", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      destination_id: opts.destinationId,
      file_ids: opts.fileIds,
      count: opts.count,
      quality_mode: opts.qualityMode ?? "fast",
      allow_creative_escalate: opts.allowCreativeEscalate ?? true,
      generate_captions: opts.generateCaptions ?? false,
      prep_mode: opts.prepMode ?? "none",
      caption_prompt: packed.caption_prompt,
      caption_prompts: JSON.parse(packed.caption_prompts) as string[],
      export_destination_id: opts.exportDestinationId ?? "",
      ...(Array.isArray(onscreens) && onscreens.length ? { onscreens } : {}),
    }),
  }).then(json<CreateJobResponse>);
}

export const listWorkflows = () => fetch("/api/workflows").then(json<Workflow[]>);

export function createWorkflow(body: {
  name: string;
  inbox_destination_id: string;
  output_destination_id: string;
  count?: number;
  quality_mode?: "fast" | "hq";
  prep_mode?: "none" | "hq";
  allow_creative_escalate?: boolean;
  enabled?: boolean;
  poll_seconds?: number;
  auto_caption?: boolean;
  caption_bank_id?: string | null;
  caption_from_filename?: boolean;
  winner?: string;
}): Promise<Workflow> {
  return fetch("/api/workflows", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      ...body,
      quality_mode: body.quality_mode ?? "fast",
      prep_mode: body.prep_mode ?? "none",
    }),
  }).then(json<Workflow>);
}

export function updateWorkflow(
  id: string,
  patch: Partial<{
    name: string;
    inbox_destination_id: string;
    output_destination_id: string;
    count: number;
    quality_mode: "fast" | "hq";
    prep_mode: "none" | "hq";
    allow_creative_escalate: boolean;
    enabled: boolean;
    poll_seconds: number;
    auto_caption: boolean;
    caption_bank_id: string | null;
    caption_from_filename: boolean;
    winner: string;
  }>,
): Promise<Workflow> {
  return fetch(`/api/workflows/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  }).then(json<Workflow>);
}

export async function deleteWorkflow(id: string): Promise<void> {
  const res = await fetch(`/api/workflows/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await errorMessage(res));
}

export const runWorkflow = (id: string) =>
  fetch(`/api/workflows/${id}/run`, { method: "POST" }).then(json<Workflow>);

export const cancelWorkflow = (id: string) =>
  fetch(`/api/workflows/${id}/cancel`, { method: "POST" }).then(json<Workflow>);

function bankQuery(bankId?: string | null): string {
  return bankId ? `bank_id=${encodeURIComponent(bankId)}` : "";
}

export const listCaptionBanks = () =>
  fetch("/api/caption-banks").then(json<CaptionBankFolder[]>);

export function createCaptionBank(name: string): Promise<CaptionBankFolder> {
  return fetch("/api/caption-banks", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  }).then(json<CaptionBankFolder>);
}

export async function deleteCaptionBank(id: string): Promise<void> {
  const res = await fetch(`/api/caption-banks/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await errorMessage(res));
}

export const listCaptions = (bankId?: string) => {
  const q = bankQuery(bankId);
  return fetch(q ? `/api/captions?${q}` : "/api/captions").then(json<CaptionBank>);
};

export const previewCaptions = (n: number, bankId?: string) => {
  const parts = [`n=${encodeURIComponent(String(n))}`];
  const b = bankQuery(bankId);
  if (b) parts.push(b);
  return fetch(`/api/captions/preview?${parts.join("&")}`).then(
    json<{ captions: string[] }>,
  );
};

export function createCaption(text: string, bankId?: string): Promise<Caption> {
  return fetch("/api/captions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, bank_id: bankId || undefined }),
  }).then(json<Caption>);
}

export function bulkCaptions(raw: string, bankId?: string): Promise<CaptionBank> {
  return fetch("/api/captions/bulk", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ raw, bank_id: bankId || undefined }),
  }).then(json<CaptionBank>);
}

export function updateCaption(id: string, text: string): Promise<Caption> {
  return fetch(`/api/captions/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  }).then(json<Caption>);
}

export async function deleteCaption(id: string): Promise<void> {
  const res = await fetch(`/api/captions/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await errorMessage(res));
}

/** 401 from a public /api/auth/me means login is on and the cookie is missing. */
export const LOGGED_OUT_ME: AuthMe = {
  auth_required: true,
  email: null,
  name: null,
  workspace_id: null,
  workspace_name: null,
  home_workspace_id: null,
  viewing_other: false,
  role: null,
  is_admin: false,
  has_password: false,
  experience: "agency",
};

export async function getAuthMe(): Promise<AuthMe> {
  const res = await fetch("/api/auth/me");
  if (res.status === 401) return { ...LOGGED_OUT_ME };
  return json<AuthMe>(res);
}

export async function logout(): Promise<void> {
  const res = await fetch("/api/auth/logout", { method: "POST" });
  if (!res.ok) throw new Error(await errorMessage(res));
}

export function passwordLogin(email: string, password: string, sessionId?: string): Promise<AuthMe> {
  return fetch("/api/auth/password", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      email,
      password,
      ...(sessionId ? { session_id: sessionId } : {}),
    }),
  }).then(json<AuthMe>);
}

export const listBillingPlans = () => fetch("/api/billing/plans").then(json<BillingPlans>);

export function getBillingCheckoutSession(sessionId: string): Promise<BillingCheckoutSession> {
  return fetch(`/api/billing/checkout-session?session_id=${encodeURIComponent(sessionId)}`)
    .then(json<BillingCheckoutSession>);
}

export function getLicenceReceipt(sessionId: string): Promise<LicenceReceipt> {
  return fetch(`/api/licence/receipt/${encodeURIComponent(sessionId)}`).then(json<LicenceReceipt>);
}

export function startBillingCheckout(email?: string, plan = "agency"): Promise<BillingCheckout> {
  return fetch("/api/billing/checkout", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, plan }),
  }).then(json<BillingCheckout>);
}

export const getBillingStatus = () => fetch("/api/billing/status").then(json<BillingStatus>);

export async function setStudioPassword(password: string): Promise<void> {
  const res = await fetch("/api/auth/password/set", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password }),
  });
  if (!res.ok) throw new Error(await errorMessage(res));
}

export const listInvites = () => fetch("/api/auth/invites").then(json<Invite[]>);

export function createInvite(email: string, kind: InviteKind): Promise<Invite> {
  return fetch("/api/auth/invites", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, kind }),
  }).then(json<Invite>);
}

export async function deleteInvite(id: string): Promise<void> {
  const res = await fetch(`/api/auth/invites/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await errorMessage(res));
}

export const listAdminWorkspaces = () =>
  fetch("/api/admin/workspaces").then(json<AdminWorkspace[]>);

export function setWorkspacePlan(
  id: string,
  plan: "payg" | "creator" | "studio" | "agency" | "internal",
): Promise<AdminWorkspace> {
  return fetch(`/api/admin/workspaces/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ plan }),
  }).then(json<AdminWorkspace>);
}

export function setWorkspaceExperience(
  id: string,
  experience: "solo" | "agency",
): Promise<AdminWorkspace> {
  return fetch(`/api/admin/workspaces/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ experience }),
  }).then(json<AdminWorkspace>);
}

export async function removeAdminUser(email: string): Promise<void> {
  const res = await fetch(`/api/admin/users/${encodeURIComponent(email)}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await errorMessage(res));
}

export async function setAdminView(workspaceId: string | null): Promise<void> {
  const res = await fetch("/api/admin/view", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ workspace_id: workspaceId }),
  });
  if (!res.ok) throw new Error(await errorMessage(res));
}

export const getWorkspaceTeam = () => fetch("/api/workspace/team").then(json<Team>);

export function createWorkspaceInvite(email: string): Promise<Invite> {
  return fetch("/api/workspace/invites", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email }),
  }).then(json<Invite>);
}

export async function deleteWorkspaceInvite(id: string): Promise<void> {
  const res = await fetch(`/api/workspace/invites/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
  if (!res.ok) throw new Error(await errorMessage(res));
}

export async function removeWorkspaceMember(email: string): Promise<void> {
  const res = await fetch(`/api/workspace/members/${encodeURIComponent(email)}`, {
    method: "DELETE",
  });
  if (!res.ok) throw new Error(await errorMessage(res));
}

export const getDropLedgerStatus = () =>
  fetch("/api/drop-ledger/status").then(json<DropLedgerStatus>);

export function ensureDropLedger(): Promise<DropLedgerEnsure> {
  return fetch("/api/drop-ledger/ensure", { method: "POST" }).then(json<DropLedgerEnsure>);
}

export function syncDropLedger(body?: {
  job_ids?: string[];
  ensure?: boolean;
}): Promise<DropLedgerSync> {
  return fetch("/api/drop-ledger/sync", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body ?? { ensure: true }),
  }).then(json<DropLedgerSync>);
}

export const getLicenceSeats = () =>
  fetch("/api/licence/seats").then(json<import("./types").LicenceSeatList>);

export function resetLicenceSeat(seatId: string): Promise<{ reset: boolean; seat_id: string }> {
  return fetch(`/api/licence/seats/${encodeURIComponent(seatId)}/reset`, {
    method: "POST",
  }).then(json<{ reset: boolean; seat_id: string }>);
}
