"""FastAPI control-plane app."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import threading
import traceback
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from sse_starlette.sse import EventSourceResponse
from starlette.requests import ClientDisconnect

from variant_maker.farm.drive import DriveClient, is_video_file
from variant_maker.farm.ledger import Ledger

from .auth_app import PUBLIC_API_PATHS, AttrProxy, JobStoreProxy, current_bundle, tenant_cv
from .billing import billing_status_payload, grant_from_checkout, session_email, session_is_paid
from .creator_waitlist import register_creator_waitlist_routes
from .billing_api import register_billing_routes
from .caption_ai import parse_caption_prompts_field
from .captions import CaptionError, CaptionStore, split_caption_bank, strip_internal_index_lines
from .destinations import Destination, DestinationError, DestinationStore, probe_folder_writable
from .drive_config import (
    ENV_OAUTH_CLIENT_ID,
    ENV_OAUTH_CLIENT_SECRET,
    ENV_OAUTH_REDIRECT_URI,
    oauth_token_is_usable,
    read_share_email,
    resolve_drive_oauth_token_path,
    resolve_drive_status,
    studio_oauth_token_path,
)
from .drive_exports import (
    ExportError,
    ExportJob,
    ExportRunner,
    ExportStore,
    VariantRef,
    bind_studio_export,
    build_export_files,
)
from .drive_oauth import (
    ENV_LOGIN_REDIRECT_URI,
    LOGIN_SCOPES,
    OAuthPendingStore,
    OAuthTokenStore,
    build_authorization_url,
    exchange_code_for_token,
    fetch_connected_email,
    new_oauth_state,
    public_request_base,
    resolve_login_profile,
    resolve_login_redirect_uri,
    resolve_redirect_uri,
    studio_origin_from_redirect_uri,
)
from .drive_split import execute_split_export
from .drive_urls import DriveUrlError, parse_folder_id
from .drop_ledger import (
    ensure_ledger,
    list_job_ids_on_disk,
    load_manifest_rows,
    persist_platform_result,
    resolve_sheet_id,
    spreadsheet_url,
    sync_rows,
    update_post_url_cell,
    write_sheet_id_file,
)
from .drops import DropPack, build_drop_packs
from .events import VariantEvent, event_to_dict
from .experience import resolve_experience
from .gallery_folders import GalleryFolderError, GalleryFolderStore
from .hq_sso import (
    HqSsoError,
    JtiStore,
    parse_token_body,
    read_sso_secret,
    sso_failure,
    verify_hq_token,
    wall_now,
)
from .instagram_insights import (
    IgMedia,
    InstagramSyncStamp,
    InstagramUnmatchedStore,
    VariantLink,
    apply_look_deltas,
    export_caption_hints,
    fetch_media_insights,
    gallery_analytics,
    lanes_from_sources,
    latest_insights_fetched_at,
    match_media,
    merge_insight_snapshots,
    now_utc,
    pack_analytics,
    pack_look_totals,
    pack_suggestions,
    stamp_tracked_accounts,
    unmatched_payload,
    video_duration_s,
)
from .instagram_insights import (
    list_media as list_ig_media,
)
from .instagram_oauth import (
    ENV_APP_ID,
    ENV_APP_SECRET,
    InstagramAccountStore,
    InstagramOAuthPendingStore,
)
from .instagram_oauth import (
    build_authorization_url as build_ig_authorization_url,
)
from .instagram_oauth import (
    exchange_code_for_token as exchange_ig_code_for_token,
)
from .instagram_oauth import (
    fetch_profile as fetch_ig_profile,
)
from .instagram_oauth import (
    oauth_client_configured as ig_oauth_configured,
)
from .instagram_oauth import (
    resolve_redirect_uri as resolve_ig_redirect_uri,
)
from .instagram_oauth import (
    status_payload as ig_status_payload,
)
from .jobs import (
    Job,
    JobSource,
    JobStore,
    is_shipped,
    source_copy_status,
    source_files_ready,
    variant_on_disk,
)
from .onscreen_beds import (
    BedError,
    audio_media_type,
    lookup as lookup_bed,
    retain_project,
    source_byte_limit,
    source_too_big_detail,
)
from .onscreen_templates import TemplateError, delete_template, list_templates, save_template
from .models import (
    AdminMemberOut,
    AdminViewIn,
    AdminWorkspaceOut,
    AuthMeOut,
    CaptionAdvanceIn,
    CaptionBankFolderOut,
    CaptionBankOut,
    CaptionBulkIn,
    CaptionCreateIn,
    CaptionFolderCreateIn,
    CaptionIn,
    CaptionOut,
    CaptionPreviewOut,
    CaptionRewriteIn,
    CreateJobResponse,
    DestinationCreateIn,
    DestinationOut,
    DestinationUpdateIn,
    DiagnosticsItem,
    DriveStatusOut,
    DriveVideoOut,
    DriveVideosOut,
    DropFileOut,
    DropLedgerEnsureOut,
    DropLedgerStatusOut,
    DropLedgerSyncIn,
    DropLedgerSyncOut,
    DropPackOut,
    ExportCreateIn,
    ExportFileOut,
    ExportJobOut,
    ExportSplitIn,
    GalleryFolderAssignIn,
    GalleryFolderCreateIn,
    GalleryFolderOut,
    GalleryFoldersOut,
    InFlightOut,
    InstagramLinkIn,
    InstagramStatusOut,
    InstagramSyncOut,
    InstagramTokenIn,
    InstagramUnlinkIn,
    InviteCreateIn,
    InviteOut,
    JobDetail,
    JobEventsSnapshot,
    JobFromDriveIn,
    JobSummary,
    LookPreviewOut,
    PasswordLoginIn,
    PasswordSetIn,
    PlatformResultIn,
    PostUrlIn,
    QueueOut,
    SourceOut,
    SplitExportOut,
    TeamOut,
    UsageOut,
    VariantOut,
    WorkflowCreateIn,
    WorkflowOut,
    WorkflowSummaryOut,
    WorkflowUpdateIn,
    WorkspaceExperienceIn,
    WorkspaceInviteIn,
)
from .password_reset import register_password_reset_routes
from .passwords import MIN_PASSWORD_LENGTH, hash_password, verify_password
from .plans import UsageLimitError, enforce_quota, get_plan, meter_line, parse_plan, remaining_pct
from .post_url import normalize_post_url
from .runner import LocalRunner
from .sessions import (
    COOKIE_NAME,
    DEFAULT_TTL_S,
    VIEW_COOKIE_NAME,
    credential_version,
    load_or_create_secret,
    read_session,
    read_view,
    sign_session,
    sign_view,
)
from .sheets import GoogleSheets, SheetsClient
from .stripe_billing import gateway_from_env
from .tenant_runtime import TenantHub, admin_workspace_token_paths
from .tenants import (
    TenantStore,
    invite_to_workspace,
    can_manage_instagram,
    combined_admin_emails,
    is_admin_email,
    normalize_email,
    provision_login,
)
from .tenants import (
    auth_required as tenant_auth_required,
)
from .usage import count_ok_union, month_key
from .workflow_runner import cancel_workflow_jobs, public_workflow_error, tick_workflow
from .workflows import Workflow, WorkflowError, WorkflowStore
from .workspace import Workspace

_IN_FLIGHT_STATES = frozenset({"rendering", "checking", "looking", "rerolling", "uniqueness", "escalating"})
_UPLOAD_META: dict[str, dict] = {}

ExchangeFn = Callable[..., dict[str, Any]]
FetchEmailFn = Callable[[dict[str, Any]], str | None]


def _look_file_url(source_id: str, name: str | None) -> str | None:
    if not name:
        return None
    return f"/api/look/{source_id}/{quote(name, safe='')}"


def _variant_out(source_id: str, v, *, file_ready: bool = True) -> VariantOut:
    return VariantOut(
        index=v.index, filename=v.filename, status=v.status, quality=v.quality,
        file_url=f"/api/variants/{source_id}/{quote(v.filename, safe='')}",
        uniqueness=v.uniqueness, uniqueness_status=v.uniqueness_status,
        uniqueness_metric=v.uniqueness_metric, uniqueness_target=v.uniqueness_target,
        preset_used=v.preset_used, strength_final=v.strength_final,
        escalated=v.escalated, platform_result=v.platform_result,
        post_url=v.post_url,
        file_ready=file_ready,
        look_status=v.look_status,
        look_mae=v.look_mae,
        look_src_url=_look_file_url(source_id, v.look_src),
        look_var_url=_look_file_url(source_id, v.look_var),
        caption=strip_internal_index_lines(getattr(v, "caption", None) or "") or None,
        ig_media_id=getattr(v, "ig_media_id", None),
        ig_user_id=getattr(v, "ig_user_id", None),
        ig_insights=getattr(v, "ig_insights", None),
    )


def _in_flights(job: Job | None, source_id: str) -> list[InFlightOut]:
    """Latest live state per variant index. Fast runs several copies at once."""
    if job is None or job.state in ("done", "cancelled"):
        return []
    latest: dict[int, VariantEvent] = {}
    for e in job.events:
        if e.source_id != source_id:
            continue
        latest[e.index] = e
    out: list[InFlightOut] = []
    for idx in sorted(latest):
        e = latest[idx]
        if e.state in _IN_FLIGHT_STATES:
            out.append(InFlightOut(
                index=e.index, state=e.state, attempt=e.attempt, max_attempts=e.max_attempts,
            ))
    return out


def _in_flight(job: Job | None, source_id: str) -> InFlightOut | None:
    """Newest live copy (Gallery 'still running'). Prefer ``_in_flights`` for Studio.

    Walk newest-first and skip finished indexes — a done v01 must not hide v02–v08.
    """
    if job is None or job.state in ("done", "cancelled"):
        return None
    for e in reversed(job.events):
        if e.source_id != source_id:
            continue
        if e.state in _IN_FLIGHT_STATES:
            return InFlightOut(
                index=e.index, state=e.state, attempt=e.attempt, max_attempts=e.max_attempts,
            )
    return None


def _look_preview(job: Job | None, source_id: str) -> LookPreviewOut | None:
    if job is None:
        return None
    for e in reversed(job.events):
        if e.source_id != source_id:
            continue
        if e.state == "looking" and (e.look_src or e.look_var):
            return LookPreviewOut(
                index=e.index,
                look_status=e.look_status,
                look_mae=e.look_mae,
                look_src_url=_look_file_url(source_id, e.look_src),
                look_var_url=_look_file_url(source_id, e.look_var),
            )
    return None


def _source_out(s: JobSource, *, ok_only: bool, job: Job | None = None,
                ws: Workspace | None = None) -> SourceOut:
    variants = [v for v in s.variants if (is_shipped(v.status) or not ok_only)]
    failed = sum(1 for v in s.variants if v.status in ("best_effort", "corrupt", "uniqueness_fail"))
    job_id = job.job_id if job is not None else None
    files_ready = (
        source_files_ready(s, ws, job_id) if ws is not None and job_id else s.delivered
    )
    copy_status = (
        source_copy_status(s, ws, job_id, job.state if job is not None else None)
        if ws is not None and job_id else "ok"
    )
    pack = pack_analytics(variants)
    return SourceOut(
        source_id=s.source_id, filename=s.filename, requested=s.requested,
        delivered=s.delivered, shortfall=s.shortfall,
        variants=[
            _variant_out(
                s.source_id, v,
                file_ready=(
                    variant_on_disk(ws, job_id, s.source_id, v.filename)
                    if ws is not None and job_id else True
                ),
            )
            for v in variants
        ],
        in_flight=_in_flight(job, s.source_id),
        in_flights=_in_flights(job, s.source_id),
        look_preview=_look_preview(job, s.source_id),
        job_state=job.state if job is not None else None,
        failed=failed,
        created_utc=job.created_utc if job is not None else None,
        files_ready=files_ready,
        copy_status=copy_status,
        job_id=job_id,
        caption_prompt=(s.caption_prompt or None),
        insights_views=pack["insights_views"],
        insights_likes=pack.get("insights_likes") if isinstance(pack.get("insights_likes"), int) else None,
        insights_comments=pack.get("insights_comments") if isinstance(pack.get("insights_comments"), int) else None,
        insights_shares=pack.get("insights_shares") if isinstance(pack.get("insights_shares"), int) else None,
        insights_saved=pack.get("insights_saved") if isinstance(pack.get("insights_saved"), int) else None,
        insights_reach=pack.get("insights_reach") if isinstance(pack.get("insights_reach"), int) else None,
        insights_follows=pack.get("insights_follows") if isinstance(pack.get("insights_follows"), int) else None,
        insights_linked=int(pack["insights_linked"] or 0),
        insights_unknown=int(pack["insights_unknown"] or 0),
        hold_kind=pack.get("hold_kind") if isinstance(pack.get("hold_kind"), str) else None,
    )


def _stamp_source_suggestions(sources: list[SourceOut]) -> list[SourceOut]:
    packs = [
        {
            "source_id": s.source_id,
            "filename": s.filename,
            "insights_views": s.insights_views,
            "insights_linked": s.insights_linked,
            "hold_kind": s.hold_kind,
            "created_utc": s.created_utc,
        }
        for s in sources
    ]
    by_id = {row["source_id"]: row for row in pack_suggestions(packs)}
    for source in sources:
        hit = by_id.get(source.source_id)
        if not hit:
            continue
        source.suggestion_kind = str(hit.get("kind") or "") or None
        source.suggestion_copy = str(hit.get("copy") or "") or None
    return sources


def _destination_out(d: Destination) -> DestinationOut:
    return DestinationOut(id=d.id, name=d.name, folder_id=d.folder_id, auth_mode=d.auth_mode)


def _workflow_summary_out(raw: dict | None) -> WorkflowSummaryOut | None:
    if not raw:
        return None
    return WorkflowSummaryOut(
        queued=int(raw.get("queued") or 0),
        exported=int(raw.get("exported") or 0),
        skipped=int(raw.get("skipped") or 0),
        failed=int(raw.get("failed") or 0),
        running=int(raw.get("running") or 0),
        job_ids=list(raw.get("job_ids") or []),
        error=raw.get("error"),
    )


def _workflow_out(w: Workflow) -> WorkflowOut:
    return WorkflowOut(
        id=w.id,
        name=w.name, winner=w.winner,
        inbox_destination_id=w.inbox_destination_id,
        output_destination_id=w.output_destination_id,
        count=w.count,
        quality_mode=w.quality_mode,
        allow_creative_escalate=w.allow_creative_escalate,
        enabled=w.enabled,
        poll_seconds=w.poll_seconds,
        last_sweep_at=w.last_sweep_at,
        last_summary=_workflow_summary_out(w.last_summary),
        auto_caption=w.auto_caption,
        caption_bank_id=w.caption_bank_id or None,
        caption_from_filename=bool(w.caption_from_filename),
    )


def _caption_bank_payload(store: CaptionStore, bank_id: str | None = None) -> CaptionBankOut:
    meta = store.bank_meta(bank_id)
    return CaptionBankOut(
        cursor=meta.cursor,
        items=[CaptionOut(id=c.id, text=c.text) for c in store.list(meta.id)],
        bank_id=meta.id,
        bank_name=meta.name,
        count=meta.count,
        remaining=meta.remaining,
        low=meta.low,
        is_default=meta.is_default,
    )


def _caption_folder_out(meta) -> CaptionBankFolderOut:
    return CaptionBankFolderOut(
        id=meta.id,
        name=meta.name,
        is_default=meta.is_default,
        count=meta.count,
        remaining=meta.remaining,
        cursor=meta.cursor,
        low=meta.low,
    )



def _export_job_out(job: ExportJob) -> ExportJobOut:
    return ExportJobOut(
        export_id=job.export_id, destination_id=job.destination_id, folder_id=job.folder_id,
        state=job.state, created_utc=job.created_utc,
        files=[ExportFileOut(source_id=f.source_id, index=f.index, filename=f.filename,
                             status=f.status, error=f.error, drive_file_id=f.drive_file_id)
               for f in job.files],
    )


def _drop_pack_out(pack: DropPack) -> DropPackOut:
    return DropPackOut(
        export_id=pack.export_id,
        created_utc=pack.created_utc,
        destination_id=pack.destination_id,
        destination_name=pack.destination_name,
        folder_id=pack.folder_id,
        count=pack.count,
        outcome=pack.outcome,
        miss_labels=list(pack.miss_labels),
        files=[
            DropFileOut(
                source_id=f.source_id, index=f.index, variant_id=f.variant_id,
                job_id=f.job_id, drive_file_id=f.drive_file_id,
                platform_result=f.platform_result, outcome=f.outcome,
            )
            for f in pack.files
        ],
    )


def _drive_status_out(info) -> DriveStatusOut:
    return DriveStatusOut(
        status=info.status,
        sa_email=info.sa_email,
        message=info.message,
        auth_mode=info.auth_mode,
        connected_email=info.connected_email,
        oauth_available=info.oauth_available,
        share_email=read_share_email(),
    )


def _build_drive_client(*, sa_json_path: str | None = None,
                        oauth_token_path: str | None = None) -> DriveClient:
    from variant_maker.farm.drive import GoogleDrive
    if oauth_token_path:
        return GoogleDrive(oauth_token=oauth_token_path)
    if sa_json_path:
        return GoogleDrive(service_account_json=sa_json_path)
    raise ValueError("need sa_json_path or oauth_token_path")


def _resolve_folder_id(folder_url: str) -> str:
    """`parse_folder_id`'s bare-id heuristic requires 10+ chars (real Drive ids are
    long); fall back to treating any non-URL, non-file-link token as a literal id and
    let the write-probe be the real check, so short test-double ids still resolve."""
    s = (folder_url or "").strip()
    try:
        return parse_folder_id(s)
    except DriveUrlError:
        if s and "://" not in s and "/" not in s:
            return s
        raise


def create_app(
    store: JobStore | None = None,
    *,
    drive: DriveClient | None = None,
    sheets: SheetsClient | None = None,
    sa_json_path: str | None = None,
    oauth_token_path: str | None = None,
    oauth_environ: Mapping[str, str] | None = None,
    oauth_exchange: ExchangeFn | None = None,
    oauth_fetch_email: FetchEmailFn | None = None,
    hydrate: bool = True,
    enable_workflow_poller: bool = False,
    auth_environ: Mapping[str, str] | None = None,
    login_exchange: ExchangeFn | None = None,
    instagram_environ: Mapping[str, str] | None = None,
    instagram_exchange: ExchangeFn | None = None,
    instagram_fetch_profile: Callable[[str], dict[str, Any]] | None = None,
    instagram_list_media: Callable[..., list] | None = None,
    instagram_fetch_insights: Callable[..., dict] | None = None,
    stripe_gateway: Any = None,
    billing_environ: Mapping[str, str] | None = None,
    runner_factory: Callable | None = None,
) -> FastAPI:
    if store is None:
        store = JobStore(Workspace("./.vmdata"), LocalRunner())
    fallback_store = store
    oauth_env: Mapping[str, str] = oauth_environ if oauth_environ is not None else os.environ
    auth_env: Mapping[str, str] = auth_environ if auth_environ is not None else os.environ
    auth_on = tenant_auth_required(auth_env)
    admin_email = combined_admin_emails(auth_env) or None
    data_dir = fallback_store._ws.root
    billing_env: Mapping[str, str] = billing_environ if billing_environ is not None else auth_env
    billing_gateway = gateway_from_env(billing_env, injected=stripe_gateway)

    app = FastAPI(title="variant-maker control plane")

    @app.exception_handler(UsageLimitError)
    async def usage_limit_handler(_request: Request, exc: UsageLimitError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=403)

    tenants: TenantStore | None = None
    hub: TenantHub | None = None
    auth_secret = ""
    login_pending: OAuthPendingStore | None = None
    if auth_on:
        auth_dir = os.path.join(data_dir, "auth")
        os.makedirs(auth_dir, exist_ok=True)
        tenants = TenantStore(os.path.join(auth_dir, "tenants.json"))

        def quota_factory(workspace_id: str, ws: Workspace):
            def check(requested: int, extra: list[tuple[str, int]] | tuple = ()) -> None:
                info = tenants.get_workspace(workspace_id) if tenants else None
                plan = get_plan(getattr(info, "plan", None) if info else None)
                used = count_ok_union(ws.usage_path(), list(extra))
                enforce_quota(plan, used, requested)
            return check

        hub = TenantHub(
            data_dir, fallback_store._runner,
            object_store=getattr(fallback_store, "_object_store", None),
            gallery_keep_jobs=getattr(fallback_store, "_keep", None),
            gallery_keep_hours=getattr(fallback_store, "_keep_hours", None),
            quota_factory=quota_factory, runner_factory=runner_factory,
        )
        auth_secret = load_or_create_secret(
            os.path.join(auth_dir, "secret"),
            environ=auth_env if auth_environ is not None else None,
        )
        login_pending = OAuthPendingStore(os.path.join(auth_dir, "login_pending.json"))

    sso_secret = read_sso_secret(auth_env)
    sso_jti: JtiStore | None = None
    if auth_on and sso_secret:
        sso_jti = JtiStore(os.path.join(data_dir, "auth", "hq_sso_jti.json"))

    store = JobStoreProxy(fallback_store)
    app.state.store = store
    app.state.tenants = tenants
    app.state.tenant_hub = hub
    app.state.auth_required = auth_on

    def _admin_token_paths() -> list[str]:
        if tenants is None:
            return []
        return admin_workspace_token_paths(data_dir, tenants.list_users(), admin_email)

    if auth_on:
        site_token_path = studio_oauth_token_path(data_dir, oauth_env)
        token_store = OAuthTokenStore(site_token_path)
        oauth_token_path = resolve_drive_oauth_token_path(
            data_dir=data_dir,
            workspace_token_path=None,
            admin_token_paths=_admin_token_paths(),
            environ=oauth_env,
            auth_on=True,
        )
        if (
            oauth_token_path
            and oauth_token_path != site_token_path
            and oauth_token_is_usable(oauth_token_path)
        ):
            os.makedirs(os.path.dirname(site_token_path) or ".", exist_ok=True)
            shutil.copy2(oauth_token_path, site_token_path)
            oauth_token_path = site_token_path
    else:
        if oauth_token_path is None:
            oauth_token_path = fallback_store._ws.oauth_token_path()
        token_store = OAuthTokenStore(oauth_token_path)
    pending_store = OAuthPendingStore(fallback_store._ws.oauth_pending_path())
    app.state.oauth_token_store = token_store
    app.state.oauth_pending = pending_store
    app.state.oauth_environ = oauth_env
    app.state.oauth_exchange = oauth_exchange or exchange_code_for_token
    app.state.oauth_fetch_email = oauth_fetch_email or fetch_connected_email
    app.state.login_exchange = login_exchange

    ig_env: Mapping[str, str] = instagram_environ if instagram_environ is not None else os.environ
    fallback_ig_accounts = InstagramAccountStore(fallback_store._ws.instagram_dir())
    if auth_on:
        ig_oauth_pending = InstagramOAuthPendingStore(
            os.path.join(data_dir, "auth", "instagram_oauth_pending.json"),
        )
    else:
        ig_oauth_pending = InstagramOAuthPendingStore(
            fallback_store._ws.instagram_pending_path(),
        )
    app.state.instagram_oauth_pending = ig_oauth_pending
    app.state.instagram_environ = ig_env
    app.state.instagram_exchange = instagram_exchange or exchange_ig_code_for_token
    app.state.instagram_fetch_profile = instagram_fetch_profile or fetch_ig_profile
    app.state.instagram_list_media = instagram_list_media or list_ig_media
    app.state.instagram_fetch_insights = instagram_fetch_insights or fetch_media_insights

    # Explicit "" means "no SA" (tests); None means fall through to env.
    sa_arg = None if sa_json_path in (None, "") else sa_json_path
    drive_info = resolve_drive_status(
        sa_arg,
        oauth_token_path=oauth_token_path,
        environ=oauth_env if oauth_environ is not None else None,
    )
    if sa_json_path == "":
        drive_info = resolve_drive_status(
            None, oauth_token_path=oauth_token_path, environ=oauth_env,
        )

    if drive is None and drive_info.status == "ready":
        if drive_info.auth_mode == "oauth":
            drive = _build_drive_client(oauth_token_path=oauth_token_path)
        elif sa_arg:
            drive = _build_drive_client(sa_json_path=sa_arg)
        else:
            from .drive_config import ENV_SA_JSON
            env_sa = oauth_env.get(ENV_SA_JSON) if oauth_environ is not None else os.environ.get(ENV_SA_JSON)
            if env_sa:
                drive = _build_drive_client(sa_json_path=env_sa)

    if sheets is None and drive_info.status == "ready" and drive_info.auth_mode == "oauth":
        try:
            sheets = GoogleSheets(oauth_token=oauth_token_path)
        except Exception:
            sheets = None

    app.state.drive = drive
    app.state.sheets = sheets
    app.state.drive_info = drive_info
    fallback_destinations = DestinationStore(fallback_store._ws.destinations_path())
    fallback_exports = ExportStore(fallback_store._ws.exports_dir())
    app.state.destinations = AttrProxy("destinations", fallback_destinations)
    app.state.exports = AttrProxy("exports", fallback_exports)
    bind_studio_export(
        fallback_store, fallback_destinations, fallback_exports, lambda: app.state.drive,
    )
    if hub is not None:
        def _attach_studio_export(bundle) -> None:
            bind_studio_export(
                bundle.store, bundle.destinations, bundle.exports, lambda: app.state.drive,
            )
        hub.set_on_bundle(_attach_studio_export)
    if hydrate:
        if hub is not None and tenants is not None:
            hub.hydrate_all(tenants.list_workspace_ids())
        elif hub is None:
            fallback_store.hydrate_from_disk()
    app.state.workflows = AttrProxy(
        "workflows", WorkflowStore(fallback_store._ws.workflows_path()),
    )
    app.state.captions = AttrProxy("captions", CaptionStore(fallback_store._ws.captions_path()))
    app.state.gallery_folders = AttrProxy(
        "gallery_folders", GalleryFolderStore(fallback_store._ws.gallery_folders_path()),
    )
    app.state.workflow_tick_lock = threading.Lock()

    def _oauth_tokens() -> OAuthTokenStore:
        if auth_on:
            return token_store
        bundle = current_bundle()
        if bundle is not None:
            return bundle.oauth_token_store
        return token_store

    def _oauth_pending() -> OAuthPendingStore:
        if auth_on:
            return OAuthPendingStore(os.path.join(data_dir, "auth", "studio_oauth_pending.json"))
        bundle = current_bundle()
        if bundle is not None:
            return bundle.oauth_pending
        return pending_store

    def _ig_accounts() -> InstagramAccountStore:
        bundle = current_bundle()
        if bundle is not None:
            return bundle.instagram_accounts
        return fallback_ig_accounts

    def _ig_accounts_for(workspace_id: str | None = None) -> InstagramAccountStore:
        if workspace_id and hub is not None:
            if tenants is not None and tenants.get_workspace(workspace_id) is None:
                raise ValueError("unknown workspace for Instagram OAuth")
            return hub.bundle(workspace_id).instagram_accounts
        return _ig_accounts()

    def _ig_unmatched() -> InstagramUnmatchedStore:
        bundle = current_bundle()
        if bundle is not None:
            return InstagramUnmatchedStore(bundle.ws.instagram_unmatched_path())
        return InstagramUnmatchedStore(fallback_store._ws.instagram_unmatched_path())

    def _ig_sync_stamp() -> InstagramSyncStamp:
        bundle = current_bundle()
        if bundle is not None:
            return InstagramSyncStamp(bundle.ws.instagram_sync_stamp_path())
        return InstagramSyncStamp(fallback_store._ws.instagram_sync_stamp_path())

    def _linked_ig_media_ids() -> set[str]:
        ids: set[str] = set()
        for job in store.list():
            for source in job.sources:
                for variant in source.variants:
                    mid = getattr(variant, "ig_media_id", None)
                    if isinstance(mid, str) and mid:
                        ids.add(mid)
        return ids

    def _ig_snapshot_if_same_reel(source_id: str, index: int, media_id: str) -> dict[str, Any] | None:
        loc = store._locate(source_id)
        if loc is None:
            return None
        _job_id, source = loc
        variant = next((v for v in source.variants if v.index == index), None)
        if variant is None:
            return None
        if variant.ig_media_id and variant.ig_media_id != media_id:
            return None
        snapshot = variant.ig_insights
        return dict(snapshot) if isinstance(snapshot, dict) else None

    def _steal_ig_media(
        media_id: str, *, keep_source_id: str, keep_index: int,
    ) -> dict[str, Any]:
        stolen: dict[str, Any] = {}
        for job in store.list():
            for source in job.sources:
                for variant in source.variants:
                    if variant.ig_media_id != media_id:
                        continue
                    same = source.source_id == keep_source_id and variant.index == keep_index
                    if isinstance(variant.ig_insights, dict) and variant.ig_insights:
                        stolen = dict(variant.ig_insights)
                    if not same:
                        store.set_ig_insights(
                            source.source_id, variant.index,
                            ig_media_id=None,
                            ig_user_id=None,
                            insights=None,
                        )
        return stolen

    def _token_path() -> str | None:
        if not auth_on:
            return _oauth_tokens().path
        return resolve_drive_oauth_token_path(
            data_dir=data_dir,
            workspace_token_path=None,
            admin_token_paths=_admin_token_paths(),
            environ=oauth_env,
            auth_on=True,
        )

    def _compute_drive_info():
        path = _token_path()
        if sa_json_path == "":
            return resolve_drive_status(None, oauth_token_path=path, environ=oauth_env)
        return resolve_drive_status(
            None if sa_json_path in (None, "") else sa_json_path,
            oauth_token_path=path,
            environ=oauth_env,
        )

    def _refresh_drive_info() -> None:
        info = _compute_drive_info()
        if current_bundle() is None:
            app.state.drive_info = info

    def _drive_info():
        if current_bundle() is None:
            return app.state.drive_info
        return _compute_drive_info()

    def _attach_oauth_clients() -> tuple[DriveClient | None, SheetsClient | None]:
        path = _token_path()
        if not path:
            return None, None
        client = None
        sheets_client = None
        try:
            client = _build_drive_client(oauth_token_path=path)
        except Exception:  # noqa: BLE001 — token file may be incomplete
            client = None
        try:
            sheets_client = GoogleSheets(oauth_token=path)
        except Exception:  # noqa: BLE001 — sheets optional
            sheets_client = None
        return client, sheets_client

    def _drive() -> DriveClient | None:
        # Site studio@ client. Every workspace uses this token. Do not rebuild a
        # per-tenant GoogleDrive from the SA JSON — that cannot see folders
        # shared only with studio@, and Run now 500s.
        if app.state.drive is not None:
            return app.state.drive
        bundle = current_bundle()
        if bundle is None:
            return None
        if bundle.drive is not None:
            return bundle.drive
        info = _compute_drive_info()
        if info.status == "ready" and info.auth_mode == "oauth":
            bundle.drive, bundle.sheets = _attach_oauth_clients()
        elif info.status == "ready" and info.auth_mode == "service_account" and sa_arg:
            try:
                bundle.drive = _build_drive_client(sa_json_path=sa_arg)
            except Exception:  # noqa: BLE001 — SA json may be unreadable
                bundle.drive = None
        if bundle.drive is not None:
            app.state.drive = bundle.drive
        return bundle.drive

    def _sheets() -> SheetsClient | None:
        bundle = current_bundle()
        if bundle is None:
            return app.state.sheets
        if bundle.sheets is not None:
            return bundle.sheets
        info = _compute_drive_info()
        if info.status == "ready" and info.auth_mode == "oauth":
            _, bundle.sheets = _attach_oauth_clients()
        return bundle.sheets

    def _set_drive(client: DriveClient | None) -> None:
        app.state.drive = client
        bundle = current_bundle()
        if bundle is not None:
            bundle.drive = client

    def _set_sheets(client: SheetsClient | None) -> None:
        app.state.sheets = client
        bundle = current_bundle()
        if bundle is not None:
            bundle.sheets = client

    def _account_email() -> str | None:
        info = _drive_info()
        return read_share_email() or info.connected_email or info.sa_email

    def _require_drive() -> None:
        info = _drive_info()
        if _drive() is None or info.status != "ready":
            raise HTTPException(status_code=503, detail=info.message)

    def _require_sheets() -> SheetsClient:
        sheets_client = _sheets()
        if sheets_client is None:
            raise HTTPException(
                status_code=503,
                detail="Sheets not available — Connect Google in Settings → Drive "
                       "(must grant Spreadsheets scope)",
            )
        return sheets_client

    def _drop_sheet_path() -> str:
        return store._ws.drop_sheet_config_path()

    def _current_sheet_id() -> str | None:
        return resolve_sheet_id(oauth_env, _drop_sheet_path())

    def _persist_sheet_id(sid: str) -> None:
        write_sheet_id_file(_drop_sheet_path(), sid)

    def _cookie_kw(request: Request) -> dict[str, Any]:
        proto = request.headers.get("x-forwarded-proto") or request.url.scheme
        secure = str(proto).split(",")[0].strip() == "https"
        return {
            "httponly": True,
            "samesite": "lax",
            "path": "/",
            "max_age": DEFAULT_TTL_S,
            "secure": secure,
        }

    def _oauth_client_pair() -> tuple[str, str]:
        cid = str(oauth_env.get(ENV_OAUTH_CLIENT_ID) or auth_env.get(ENV_OAUTH_CLIENT_ID) or "")
        csec = str(oauth_env.get(ENV_OAUTH_CLIENT_SECRET) or auth_env.get(ENV_OAUTH_CLIENT_SECRET) or "")
        return cid, csec

    def _login_redirect_uri(request: Request) -> str:
        explicit = auth_env.get(ENV_LOGIN_REDIRECT_URI)
        fallback = str(request.base_url).rstrip("/")
        base = public_request_base(request.headers, fallback)
        return resolve_login_redirect_uri(auth_env, request_base=base, explicit=explicit)

    def _login_origin(request: Request) -> str:
        fallback = str(request.base_url).rstrip("/")
        return studio_origin_from_redirect_uri(
            _login_redirect_uri(request),
            public_request_base(request.headers, fallback),
        )

    def _require_user(request: Request):
        user = getattr(request.state, "user", None)
        if user is None:
            raise HTTPException(status_code=401, detail="login required")
        return user

    def _require_admin(request: Request):
        user = _require_user(request)
        if not is_admin_email(user.email, admin_email):
            raise HTTPException(status_code=403, detail="admin only")
        return user

    def _require_workspace_owner(request: Request):
        user = _require_user(request)
        if user.role != "owner" and not is_admin_email(user.email, admin_email):
            raise HTTPException(status_code=403, detail="owner only")
        return user

    def _require_agency_team(request: Request):
        """Agency owners invite VAs. Solo creators cannot — they only get Studio/Gallery/Drive."""
        user = _require_workspace_owner(request)
        assert tenants is not None
        ws = tenants.get_workspace(user.workspace_id)
        exp = resolve_experience(
            workspace_experience=getattr(ws, "experience", None) if ws else None,
            email=user.email,
        )
        if exp != "agency" and not is_admin_email(user.email, admin_email):
            raise HTTPException(status_code=403, detail="solo creators cannot invite")
        return user

    def _team_out(home_id: str) -> TeamOut:
        assert tenants is not None
        ws = tenants.get_workspace(home_id)
        users = [u for u in tenants.list_users() if u.workspace_id == home_id]
        members = sorted(users, key=lambda u: (0 if u.role == "owner" else 1, u.email))
        invites = [i for i in tenants.list_invites() if i.workspace_id == home_id]
        return TeamOut(
            workspace_id=home_id,
            workspace_name=ws.name if ws else None,
            members=[
                AdminMemberOut(email=u.email, name=u.name, role=u.role)
                for u in members
            ],
            invites=[
                InviteOut(
                    id=i.id, email=i.email, kind=i.kind,
                    workspace_id=i.workspace_id, created_utc=i.created_utc,
                )
                for i in invites
            ],
        )

    def _admin_workspace_out(ws) -> AdminWorkspaceOut:
        assert tenants is not None and hub is not None
        users = [u for u in tenants.list_users() if u.workspace_id == ws.id]
        owner = next((u.email for u in users if u.role == "owner"), None)
        if owner is None and users:
            owner = users[0].email
        bundle = hub.bundle(ws.id)
        q = bundle.store.queue()
        ordered = sorted(bundle.store.list(), key=lambda j: j.created_utc or "", reverse=True)
        last_job_utc = ordered[0].created_utc if ordered else None
        last_error = next((j.error for j in ordered if j.error), None)
        members = sorted(users, key=lambda u: (0 if u.role == "owner" else 1, u.email))
        return AdminWorkspaceOut(
            id=ws.id,
            name=ws.name,
            owner_email=owner,
            member_count=len(users),
            members=[
                AdminMemberOut(email=u.email, name=u.name, role=u.role)
                for u in members
            ],
            running=int(q.get("running") or 0),
            fast=int(q.get("fast") or 0),
            hq=int(q.get("hq") or 0),
            last_job_utc=last_job_utc,
            last_error=last_error,
            experience=getattr(ws, "experience", None) or "agency",
            plan=get_plan(getattr(ws, "plan", None)).id,
        )

    def _default_login_exchange(
        *, code: str, client_id: str, client_secret: str, redirect_uri: str, **_kwargs: Any,
    ) -> dict[str, Any]:
        token_data = exchange_code_for_token(
            code=code, client_id=client_id, client_secret=client_secret,
            redirect_uri=redirect_uri, scopes=LOGIN_SCOPES,
        )
        email, name = resolve_login_profile(token_data)
        return {"email": email, "name": name, **token_data}

    def _sync_platform_result_to_sheet(source_id: str, index: int, result: str) -> None:
        sheets_client = _sheets()
        sid = _current_sheet_id()
        if sheets_client is None or not sid:
            return
        loc = store._locate(source_id)
        if loc is None:
            return
        job_id, _ = loc
        try:
            persist_platform_result(
                sheets_client, sid,
                job_id=job_id, source_id=source_id, index=index, result=result,
                rows=load_manifest_rows(store._ws.root, job_id),
            )
        except Exception as exc:
            print(f"drop ledger platform_result write failed: {exc}", flush=True)

    def _sync_post_url_to_sheet(source_id: str, index: int, url: str | None) -> None:
        sheets_client = _sheets()
        sid = _current_sheet_id()
        if sheets_client is None or not sid:
            return
        loc = store._locate(source_id)
        if loc is None:
            return
        job_id, _ = loc
        try:
            update_post_url_cell(
                sheets_client, sid,
                job_id=job_id, source_id=source_id, index=index, url=url or "",
            )
        except Exception as exc:
            print(f"drop ledger post_url write failed: {exc}", flush=True)

    def _redirect_uri_for(request: Request) -> str:
        explicit = oauth_env.get(ENV_OAUTH_REDIRECT_URI)
        fallback = str(request.base_url).rstrip("/")
        base = public_request_base(request.headers, fallback)
        return resolve_redirect_uri(oauth_env, request_base=base, explicit=explicit)

    def _settings_url(request: Request, query: str) -> str:
        fallback = str(request.base_url).rstrip("/")
        origin = studio_origin_from_redirect_uri(
            _redirect_uri_for(request),
            public_request_base(request.headers, fallback),
        )
        return f"{origin}/settings/drive?{query}"

    def _ig_done_url(request: Request, query: str) -> str:
        fallback = str(request.base_url).rstrip("/")
        origin = studio_origin_from_redirect_uri(
            _ig_redirect_uri_for(request),
            public_request_base(request.headers, fallback),
        )
        return f"{origin}/analytics?{query}"

    def _ig_redirect_uri_for(request: Request) -> str:
        fallback = str(request.base_url).rstrip("/")
        return resolve_ig_redirect_uri(
            ig_env,
            request_base=public_request_base(request.headers, fallback),
        )

    def _require_instagram_manager(request: Request):
        if not auth_on:
            return
        user = _require_user(request)
        if not can_manage_instagram(
            email=user.email, role=user.role, admin_email=admin_email, auth_on=True,
        ):
            raise HTTPException(status_code=403, detail="owner only")

    def _ig_finish_account(
        token_data: dict[str, Any],
        *,
        workspace_id: str | None = None,
    ) -> None:
        access = token_data.get("access_token")
        if not isinstance(access, str) or not access:
            raise ValueError("Instagram did not return an access token")
        profile = app.state.instagram_fetch_profile(access)
        user_id = str(profile.get("user_id") or token_data.get("user_id") or "")
        if not user_id:
            raise ValueError("Instagram profile is missing user_id")
        payload = {
            **token_data,
            "access_token": access,
            "user_id": user_id,
            "username": profile.get("username") or "",
            "name": profile.get("name") or "",
        }
        _ig_accounts_for(workspace_id).save(payload)

    def _run_instagram_sync() -> dict[str, Any]:
        accounts = _ig_accounts().tokens()
        media_rows: list[IgMedia] = []
        media_owner: dict[str, str] = {}
        list_errors: list[str] = []
        listed_any = False
        for acc in accounts:
            token = acc.get("access_token")
            user_id = str(acc.get("user_id") or "")
            if not isinstance(token, str) or not token or not user_id:
                continue
            try:
                listed = app.state.instagram_list_media(user_id, token)
            except Exception as exc:
                handle = str(acc.get("username") or user_id)
                list_errors.append(f"@{handle}: {exc}")
                print(f"instagram list_media failed for @{handle}: {exc}", flush=True)
                continue
            listed_any = True
            for row in listed:
                mid = str(row.get("id") or "")
                if not mid:
                    continue
                media_owner[mid] = user_id
                media_rows.append(IgMedia(
                    id=mid,
                    permalink=row.get("permalink") if isinstance(row.get("permalink"), str) else None,
                    caption=row.get("caption") if isinstance(row.get("caption"), str) else None,
                    username=str(acc.get("username") or "") or None,
                    user_id=user_id,
                    video_duration=video_duration_s(row),
                ))
        hints = export_caption_hints(app.state.exports.list())
        links: list[VariantLink] = []
        for job in store.list():
            for source in job.sources:
                for variant in source.variants:
                    links.append(VariantLink(
                        source_id=source.source_id,
                        index=variant.index,
                        post_url=variant.post_url,
                        caption=variant.caption or hints.get((source.source_id, variant.index)),
                        ig_media_id=variant.ig_media_id,
                    ))
        hits = match_media(links, media_rows)
        media_by_id = {m.id: m for m in media_rows}
        token_by_user = {
            str(acc.get("user_id")): acc.get("access_token")
            for acc in accounts
            if acc.get("user_id") and isinstance(acc.get("access_token"), str)
        }
        matched = 0
        fetched_at = now_utc()
        for hit in hits:
            incoming: dict[str, Any] = {"fetched_at": fetched_at}
            owner = media_owner.get(hit.media_id)
            token = token_by_user.get(owner or "")
            if isinstance(token, str):
                try:
                    counts = app.state.instagram_fetch_insights(hit.media_id, token)
                except Exception:
                    counts = {}
                if counts:
                    incoming.update(counts)
            media = media_by_id.get(hit.media_id)
            if media is not None and media.video_duration:
                incoming["video_duration"] = media.video_duration
            if media is not None and media.username:
                incoming["username"] = media.username
            permalink = hit.permalink or (
                media_by_id[hit.media_id].permalink if hit.media_id in media_by_id else None
            )
            existing = _ig_snapshot_if_same_reel(hit.source_id, hit.index, hit.media_id)
            store.set_ig_insights(
                hit.source_id, hit.index,
                ig_media_id=hit.media_id,
                ig_user_id=owner,
                insights=merge_insight_snapshots(existing, incoming),
                post_url=permalink,
            )
            matched += 1
        leftover = unmatched_payload(media_rows, hits)
        _ig_unmatched().save(leftover)
        if listed_any:
            stamp = _ig_sync_stamp()
            baseline = stamp.packs()
            analytics = _ig_analytics_body(look_baseline=baseline)
            stamp.write(fetched_at, packs=pack_look_totals(analytics))
        else:
            analytics = _ig_analytics_body()
        print(
            "instagram sync "
            f"accounts={len(accounts)} media={len(media_rows)} "
            f"matched={matched} unmatched={len(leftover)} errors={len(list_errors)}",
            flush=True,
        )
        return {
            "matched": matched,
            "accounts": len(accounts),
            "media": len(media_rows),
            "unmatched": leftover,
            "errors": list_errors,
            "analytics": analytics,
        }

    def _ig_analytics_body(look_baseline: Mapping[str, Any] | None = None) -> dict[str, Any]:
        sources = [s for job in store.list() for s in job.sources]
        body = gallery_analytics(sources)
        created = {
            s.source_id: job.created_utc
            for job in store.list()
            for s in job.sources
        }
        for row in list(body.get("packs") or []) + list(body.get("ranked") or []):
            if isinstance(row, dict):
                row["created_utc"] = created.get(row.get("source_id"))
        body["suggestions"] = pack_suggestions(body.get("packs") or [])
        accounts = ig_status_payload(_ig_accounts(), ig_env)["accounts"]
        body["accounts"] = accounts
        names = {
            str(acc.get("user_id") or ""): str(acc.get("username") or "")
            for acc in accounts
            if isinstance(acc, dict)
        }
        connected_ids = [uid for uid in names if uid]
        stamp_tracked_accounts(
            list(body.get("packs") or []) + list(body.get("ranked") or []),
            usernames=names,
            connected_ids=connected_ids,
        )
        lanes: list[dict[str, Any]] = []
        for lane in lanes_from_sources(sources):
            uid = str(lane.get("ig_user_id") or "")
            lanes.append({
                **lane,
                "username": names.get(uid) or lane.get("username") or "",
                "account_connected": bool(uid and uid in names),
            })
        body["lanes"] = lanes
        body["unmatched"] = _ig_unmatched().drop_linked(_linked_ig_media_ids())
        stamp = _ig_sync_stamp()
        body["insights_fetched_at"] = latest_insights_fetched_at(
            sources, last_sync=stamp.read(),
        )
        baseline = look_baseline if look_baseline is not None else stamp.previous_packs()
        apply_look_deltas(body, baseline)
        return body

    def _run_workflow_tick(wf: Workflow) -> Workflow:
        from datetime import datetime
        ts = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        inbox = app.state.destinations.get(wf.inbox_destination_id)
        output = app.state.destinations.get(wf.output_destination_id)
        if inbox is None or output is None:
            summary = {
                "queued": 0, "exported": 0, "skipped": 0, "failed": 0,
                "running": 0, "job_ids": [], "error": "destination missing",
            }
            return app.state.workflows.update(
                wf.id, last_sweep_at=ts, last_summary=summary, touch_sweep=True,
            ) or wf
        drive_client = _drive()
        info = _drive_info()
        if drive_client is None or info.status != "ready":
            summary = {
                "queued": 0, "exported": 0, "skipped": 0, "failed": 0,
                "running": 0, "job_ids": [],
                "error": info.message,
            }
            return app.state.workflows.update(
                wf.id, last_sweep_at=ts, last_summary=summary, touch_sweep=True,
            ) or wf
        ledger = Ledger(store._ws.workflow_ledger_path(wf.id))
        try:
            with app.state.workflow_tick_lock:
                result = tick_workflow(
                    wf,
                    drive=drive_client,
                    inbox_folder_id=inbox.folder_id,
                    output_folder_id=output.folder_id,
                    job_store=store,
                    ledger=ledger,
                    work_dir=store._ws.workflow_work_dir(),
                    caption_store=app.state.captions,
                )
            summary = result.as_dict()
        except Exception as exc:  # noqa: BLE001 — show the operator why Run now failed
            print(f"workflow {wf.id} tick failed: {type(exc).__name__}: {exc}", flush=True)
            summary = {
                "queued": 0, "exported": 0, "skipped": 0, "failed": 0,
                "running": 0, "job_ids": [],
                "error": public_workflow_error(exc, share_email=_account_email()),
            }
        return app.state.workflows.update(
            wf.id, last_sweep_at=ts, last_summary=summary, touch_sweep=True,
        ) or wf

    @app.middleware("http")
    async def tenant_middleware(request: Request, call_next):
        token = tenant_cv.set(None)
        try:
            # Dedicated routes authenticate their own narrowly scoped worker token.
            if getattr(app.state, "mini_worker_enabled", False) and request.url.path.startswith("/api/mini-worker/"):
                return await call_next(request)
            if not auth_on or tenants is None or hub is None:
                if request.url.path == "/api/hq/jobs" or request.url.path.startswith("/api/hq/jobs/"):
                    return JSONResponse({"detail": "HQ API disabled"}, status_code=404)
                return await call_next(request)
            path = request.url.path
            if path == "/api/hq/jobs" or path.startswith("/api/hq/jobs/"):
                from .hq_api import authenticate
                grant = authenticate(request.headers.get("authorization", ""),
                                     auth_env.get("VARIMO_HQ_API_KEYS_JSON", ""), wall_now())
                user = tenants.get_user(grant["email"]) if grant else None
                if user is None or user.workspace_id != grant["workspace_id"]:
                    return JSONResponse({"detail": "invalid HQ credential"}, status_code=401)
                tenant_cv.set(hub.bundle(user.workspace_id))
                request.state.user = user
                request.state.viewing_workspace_id = user.workspace_id
                request.state.hq_models = None if grant.get("model_scope") == "workspace" else grant["models"]
                return await call_next(request)
            sess = read_session(request.cookies.get(COOKIE_NAME), auth_secret)
            user = tenants.get_user(sess["email"]) if sess else None
            if (user is not None and "credential_version" in sess and
                    sess["credential_version"] != credential_version(user.password_hash, auth_secret)):
                user = None
            if user is not None and not tenants.session_is_current(user.email, sess.get("iat")):
                user = None
            if user is None or not user.workspace_id:
                user = None
            protected = path.startswith("/api/") and path not in PUBLIC_API_PATHS
            if protected and user is None:
                return JSONResponse({"detail": "login required"}, status_code=401)
            if user is not None:
                viewing_id = user.workspace_id
                if is_admin_email(user.email, admin_email):
                    view = read_view(request.cookies.get(VIEW_COOKIE_NAME), auth_secret)
                    if view and tenants.get_workspace(view) is not None:
                        viewing_id = view
                tenant_cv.set(hub.bundle(viewing_id))
                request.state.user = user
                request.state.viewing_workspace_id = viewing_id
            else:
                request.state.user = None
                request.state.viewing_workspace_id = None
            return await call_next(request)
        finally:
            tenant_cv.reset(token)

    @app.get("/api/health")
    def health() -> dict:
        raw = (os.environ.get("VARIANT_LAB") or "").strip().lower()
        return {"status": "ok", "lab": raw in {"1", "true", "yes"}}

    def _auth_me_out(user, viewing_id: str | None = None) -> AuthMeOut:
        assert tenants is not None
        viewing_id = viewing_id or user.workspace_id
        ws = tenants.get_workspace(viewing_id) or tenants.get_workspace(user.workspace_id)
        fresh = tenants.get_user(user.email) or user
        plan = get_plan(getattr(ws, "plan", None) if ws else None)
        used = 0
        if hub is not None and viewing_id:
            bundle = hub.bundle(viewing_id)
            used = count_ok_union(
                bundle.ws.usage_path(),
                bundle.store.ok_copies_this_month(),
            )
        remaining = remaining_pct(used, plan.included_variants)
        usage = None
        if not plan.uncapped:
            usage = UsageOut(
                month=month_key(),
                used_variants=used,
                included_packs=plan.included_packs,
                included_variants=plan.included_variants,
                extra_pack_price=plan.extra_pack_price,
                uncapped=False,
                hard_stop=plan.hard_stop,
                meter_line=meter_line(plan, used),
                label=plan.label,
                remaining_pct=remaining,
            )
        rec = tenants.get_billing(user.email) or tenants.get_billing_for_workspace(viewing_id)
        jobs = None
        ws_obj = None
        if hub is not None and viewing_id:
            bundle = hub.bundle(viewing_id)
            ws_obj = bundle.ws
            jobs = list(getattr(bundle.store, "_jobs", {}).values())
        billed = billing_status_payload(
            rec=rec,
            workspace=ws_obj,
            is_admin=is_admin_email(user.email, admin_email),
            environ=billing_environ if billing_environ is not None else auth_env,
            jobs=jobs,
        )
        fast = billed.get("usage")
        if fast:
            usage = UsageOut(
                month=month_key(),
                used_variants=used,
                included_packs=None,
                included_variants=None,
                extra_pack_price=None,
                uncapped=False,
                hard_stop=False,
                tone=fast.get("tone"),
                meter_line=fast.get("meter_line"),
                label=fast.get("label") or plan.label,
                remaining_pct=fast.get("remaining_pct"),
                included_fast_hours=fast.get("included_fast_hours"),
            )
        return AuthMeOut(
            auth_required=True,
            email=user.email,
            name=user.name,
            workspace_id=viewing_id,
            workspace_name=ws.name if ws else None,
            home_workspace_id=user.workspace_id,
            viewing_other=viewing_id != user.workspace_id,
            role=user.role,
            is_admin=is_admin_email(user.email, admin_email),
            has_password=bool(fresh.password_hash),
            experience=resolve_experience(
                workspace_experience=getattr(ws, "experience", None) if ws else None,
                email=user.email,
            ),
            plan=plan.id,
            usage=usage,
        )

    def _set_session_cookie(response: Response, request: Request, user) -> None:
        token = sign_session(
            email=user.email, workspace_id=user.workspace_id, secret=auth_secret,
            password_hash=user.password_hash, bind_credential=True,
        )
        response.set_cookie(COOKIE_NAME, token, **_cookie_kw(request))
        # Login always lands in the account's home studio. Admin view is opt-in.
        response.delete_cookie(VIEW_COOKIE_NAME, path="/")

    @app.get("/api/auth/me", response_model=AuthMeOut)
    def auth_me(request: Request) -> AuthMeOut:
        if not auth_on or tenants is None:
            return AuthMeOut(auth_required=False)
        user = getattr(request.state, "user", None)
        if user is None:
            return AuthMeOut(auth_required=True)
        viewing_id = getattr(request.state, "viewing_workspace_id", None) or user.workspace_id
        return _auth_me_out(user, viewing_id)

    def _claim_paid_checkout(session_id: str, email: str) -> str:
        """Use the Stripe success receipt so login does not wait on the webhook."""
        sid = (session_id or "").strip()
        if not sid.startswith("cs_") or billing_gateway is None or tenants is None:
            return email
        retrieve = getattr(billing_gateway, "retrieve_checkout_session", None)
        if not callable(retrieve):
            return email
        try:
            session = retrieve(sid)
        except Exception:
            return email
        if not isinstance(session, dict) or not session_is_paid(session):
            return email
        paid_email = session_email(session)
        addr = normalize_email(email)
        if paid_email and addr and paid_email != addr:
            raise HTTPException(status_code=400, detail="Use the same email you paid with.")
        grant_from_checkout(tenants, session)
        return paid_email or addr

    @app.post("/api/auth/password", response_model=AuthMeOut)
    def auth_password(request: Request, body: PasswordLoginIn, response: Response) -> AuthMeOut:
        if not auth_on or tenants is None:
            raise HTTPException(status_code=404, detail="auth is off")
        email = _claim_paid_checkout(body.session_id, body.email)
        password = body.password or ""
        if not email:
            raise HTTPException(status_code=400, detail="email is required")
        if len(password) < MIN_PASSWORD_LENGTH:
            raise HTTPException(
                status_code=400,
                detail=f"Password must be at least {MIN_PASSWORD_LENGTH} characters.",
            )
        existing = tenants.get_user(email)
        if existing is not None and existing.password_hash:
            if not verify_password(password, existing.password_hash):
                raise HTTPException(status_code=401, detail="Email or password is wrong.")
            user = existing
        else:
            if existing is not None and not existing.password_hash:
                raise HTTPException(
                    status_code=400,
                    detail="This account signs in with Google. Use Continue with Google, "
                           "then add a password under Drive.",
                )
            user = provision_login(
                tenants,
                email=email,
                name=email.split("@")[0] or email,
                admin_email=admin_email,
                data_dir=data_dir,
            )
            if user is None:
                raise HTTPException(
                    status_code=401,
                    detail="This email isn't invited. Subscribe at /pricing or ask the operator to add you.",
                )
            tenants.set_password(user.email, hash_password(password))
            user = tenants.get_user(user.email) or user
        _set_session_cookie(response, request, user)
        return _auth_me_out(user)

    @app.post("/api/auth/hq")
    async def auth_hq(request: Request) -> Response:
        if not auth_on or tenants is None or sso_jti is None or not sso_secret:
            status, detail = sso_failure("disabled")
            raise HTTPException(status_code=status, detail=detail)
        try:
            token = parse_token_body(await request.body())
            claims = verify_hq_token(token, sso_secret, now=wall_now())
        except HqSsoError as exc:
            status, detail = sso_failure(exc.code)
            raise HTTPException(status_code=status, detail=detail) from None
        user = tenants.get_user(claims["email"])
        if user is None or not user.workspace_id:
            status, detail = sso_failure("unknown_email")
            raise HTTPException(status_code=status, detail=detail)
        try:
            fresh = sso_jti.consume(claims["jti"], claims["exp"], now=wall_now())
        except HqSsoError as exc:
            status, detail = sso_failure(exc.code)
            raise HTTPException(status_code=status, detail=detail) from None
        if not fresh:
            status, detail = sso_failure("replay")
            raise HTTPException(status_code=status, detail=detail)
        if claims.get("target"):
            handoff_id = _register_hq_target(user, claims["target"])
            resp = JSONResponse({"next": "/studio?handoff=" + handoff_id})
        else:
            resp = Response(status_code=204)
        _set_session_cookie(resp, request, user)
        return resp

    def _register_hq_target(user, target):
        from .postdesk import handoff_path, locked, load, save, validate_target
        try:
            target = validate_target(target)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        handoff_id, path = handoff_path(data_dir, user.workspace_id, target)
        with locked(path):
            existing = load(path)
            if existing and (existing.get("target") != target or existing.get("email") != user.email):
                raise HTTPException(status_code=409, detail="Winner already belongs to another request")
            if not existing:
                save(path, {"workspace_id": user.workspace_id, "email": user.email, "target": target})
        return handoff_id

    _INHERIT_MOTION = object()

    @app.post("/api/hq/jobs")
    def submit_hq_job(request: Request, body: dict):
        from .postdesk import validate_target
        if (not {"target", "count"} <= set(body) <= {"target", "count", "motion"}
                or type(body.get("count")) is not int):
            raise HTTPException(status_code=400, detail="Expected target and integer count")
        if "motion" in body and body["motion"] != "off":
            raise HTTPException(status_code=400, detail='motion must be "off" when present')
        if not 1 <= body["count"] <= 40:
            raise HTTPException(status_code=400, detail="count must be 1–40")
        try:
            target = validate_target(body["target"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        if request.state.hq_models is not None and target["model"] not in request.state.hq_models:
            raise HTTPException(status_code=403, detail="Model outside credential scope")
        handoff_id = _register_hq_target(_require_user(request), target)
        result = _generate_hq(request, handoff_id, body["count"], body.get("motion"))
        return {"status": "accepted", "operation_id": handoff_id, "job_id": result.job_id,
                "status_url": "/api/hq/jobs/" + handoff_id,
                "manual_url": "/studio?handoff=" + handoff_id}

    @app.get("/api/hq/jobs/lookup")
    def lookup_hq_job(request: Request, source_file_id: str, model: str, page: str, winner: str):
        from .postdesk import handoff_path, validate_target
        try:
            target = validate_target({"source_file_id": source_file_id, "model": model,
                                      "page": page, "winner": winner})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        user = _require_user(request)
        handoff_id, _ = handoff_path(data_dir, user.workspace_id, target)
        _path, record = _handoff_record(request, handoff_id)
        if record["target"] != target:
            raise HTTPException(status_code=409, detail="Winner belongs to another request")
        return preview_hq_target(request, handoff_id)

    @app.get("/api/hq/jobs/{handoff_id}")
    def hq_job_status(request: Request, handoff_id: str):
        return preview_hq_target(request, handoff_id)

    @app.post("/api/hq/jobs/{handoff_id}/reconcile")
    def hq_job_reconcile(request: Request, handoff_id: str):
        return resume_hq_export(request, handoff_id)

    def _handoff_record(request: Request, handoff_id: str):
        from .postdesk import load
        user = _require_user(request)
        if getattr(request.state, "viewing_workspace_id", user.workspace_id) != user.workspace_id:
            raise HTTPException(status_code=403, detail="Return to your own workspace for HQ jobs")
        if len(handoff_id) != 64 or any(c not in "0123456789abcdef" for c in handoff_id):
            raise HTTPException(status_code=404, detail="handoff not found")
        path = os.path.join(data_dir, "postdesk", "handoffs", handoff_id + ".json")
        record = load(path)
        if record.get("workspace_id") != user.workspace_id or record.get("email") != user.email:
            raise HTTPException(status_code=404, detail="handoff not found")
        allowed = getattr(request.state, "hq_models", None)
        if allowed is not None and record["target"]["model"] not in allowed:
            raise HTTPException(status_code=403, detail="Model outside credential scope")
        return path, record

    @app.get("/api/hq/targets/{handoff_id}")
    def preview_hq_target(request: Request, handoff_id: str):
        from .postdesk import authorized_source, resolve_target_folder, load
        _path, record = _handoff_record(request, handoff_id)
        job = store.get(record.get("job_id", ""))
        if job is None:
            # Recover an interrupted response before the operation receipt was saved.
            job = next((j for j in store.list()
                        if (j.postdesk_target or {}).get("handoff_id") == handoff_id), None)
        result = {"operation_id": handoff_id, "target": record["target"],
                  "count": record.get("count", 20), "job_id": job.job_id if job else record.get("job_id"),
                  "state": job.state if job else ("needs_review" if record.get("submitting") else "ready"),
                  "exported": 0, "delivery_state": "pending"}
        if job:
            result["source_name"] = job.sources[0].filename if job.sources else "source"
            result["folder_id"] = job.postdesk_target["folder_id"]
            receipt = load(os.path.join(store._ws.job_dir(job.job_id), "postdesk-export.json"))
            rows = receipt.get("files", {}).values()
            result["exported"] = sum(bool(x.get("drive_id")) for x in rows)
            result["drive_file_ids"] = [x["drive_id"] for x in rows if x.get("drive_id")]
            result["winner_folder_id"] = receipt.get("folder_id")
            result["requested"] = sum(x.requested for x in job.sources)
            result["rendered"] = sum(v.status == "ok" for x in job.sources for v in x.variants)
            if any(not x.get("drive_id") for x in rows):
                result["delivery_state"] = "needs_review"
            elif job.state == "done":
                result["delivery_state"] = ("complete" if result["exported"] == result["requested"]
                                            else "partial" if result["exported"] else "pending")
        else:
            _require_drive()
            try:
                result["folder_id"] = resolve_target_folder(_drive(), app.state.destinations, record["target"])
                result["source_name"] = authorized_source(_drive(), app.state.destinations, record["target"]).name
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from None
        return result

    @app.post("/api/hq/targets/{handoff_id}/generate", response_model=CreateJobResponse)
    def generate_hq_target(request: Request, handoff_id: str, count: int = 20):
        # Manual fallback: adopts whatever motion the operation was created with.
        return _generate_hq(request, handoff_id, count, _INHERIT_MOTION)

    def _generate_hq(request: Request, handoff_id: str, count: int, motion):
        from .postdesk import authorized_source, resolve_target_folder, locked, load, save, claim_winner
        path, _record = _handoff_record(request, handoff_id)
        _require_drive()
        if not 1 <= count <= 40:
            raise HTTPException(status_code=400, detail="count must be 1–40")
        with locked(path):
            record = load(path)
            if record.get("count") is not None and record["count"] != count:
                raise HTTPException(status_code=409, detail="Operation count conflicts with original request")
            if motion is _INHERIT_MOTION:
                motion = record.get("motion")
            elif record.get("count") is not None and record.get("motion") != motion:
                raise HTTPException(status_code=409, detail="Operation motion conflicts with original request")
            # Recover a crash after job creation but before the handoff receipt.
            found = next((j for j in store.list()
                          if (j.postdesk_target or {}).get("handoff_id") == handoff_id), None)
            if found:
                job = found
            elif record.get("job_id") or record.get("submitting"):
                raise HTTPException(status_code=409, detail="Submission outcome needs review; no duplicate job started")
            else:
                try:
                    folder = resolve_target_folder(_drive(), app.state.destinations, record["target"])
                    source = authorized_source(_drive(), app.state.destinations, record["target"])
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from None
                with tempfile.TemporaryDirectory(prefix="hq-source-", dir=store._ws.root) as stage:
                    name = os.path.basename(source.name) or "source.mp4"
                    local = os.path.join(stage, "source.mp4")
                    _drive().download(source.id, local)
                    try:
                        claim_winner(store._ws.root, folder, record["target"]["winner"], source.id, owner="hq:" + handoff_id)
                    except ValueError as exc:
                        raise HTTPException(status_code=409, detail=str(exc)) from None
                    record["submitting"] = True
                    record["count"] = count
                    if motion:
                        record["motion"] = motion
                    save(path, record)
                    job = store.create_job_from_paths(
                        [(name, local)], count=count, quality_mode="fast", motion=motion,
                        postdesk_target={**record["target"], "folder_id": folder,
                                         "handoff_id": handoff_id},
                    )
            record["job_id"] = job.job_id
            save(path, record)
            return CreateJobResponse(job_id=job.job_id,
                                     sources=[_source_out(s, ok_only=True, job=job, ws=store._ws)
                                              for s in job.sources])

    @app.post("/api/hq/targets/{handoff_id}/export")
    def resume_hq_export(request: Request, handoff_id: str):
        from .postdesk import export_job
        _path, record = _handoff_record(request, handoff_id)
        _require_drive()
        job = store.get(record.get("job_id", ""))
        if job is None:
            job = next((j for j in store.list()
                        if (j.postdesk_target or {}).get("handoff_id") == handoff_id), None)
        if job is None or job.state != "done":
            raise HTTPException(status_code=409, detail="Render is not finished")
        try:
            receipt = export_job(_drive(), store, job)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return {"folder_id": receipt["folder_id"], "exported": len(receipt["files"])}

    register_password_reset_routes(app, tenants if auth_on else None, _login_origin)

    @app.post("/api/auth/password/set", status_code=204)
    def auth_password_set(request: Request, body: PasswordSetIn) -> Response:
        if not auth_on or tenants is None:
            raise HTTPException(status_code=404, detail="auth is off")
        user = getattr(request.state, "user", None)
        if user is None:
            raise HTTPException(status_code=401, detail="login required")
        password = body.password or ""
        if len(password) < MIN_PASSWORD_LENGTH:
            raise HTTPException(
                status_code=400,
                detail=f"Password must be at least {MIN_PASSWORD_LENGTH} characters.",
            )
        updated_user = tenants.set_password(user.email, hash_password(password))
        response = Response(status_code=204)
        _set_session_cookie(response, request, updated_user)
        return response

    @app.post("/api/auth/logout", status_code=204)
    def auth_logout() -> Response:
        resp = Response(status_code=204)
        resp.delete_cookie(COOKIE_NAME, path="/")
        resp.delete_cookie(VIEW_COOKIE_NAME, path="/")
        return resp

    @app.get("/api/auth/google/start")
    def auth_google_start(request: Request):
        if not auth_on or login_pending is None:
            raise HTTPException(status_code=404, detail="auth is off")
        client_id, _client_secret = _oauth_client_pair()
        if not client_id:
            raise HTTPException(
                status_code=503,
                detail="OAuth not configured — set VARIANT_DRIVE_OAUTH_CLIENT_ID and "
                       "VARIANT_DRIVE_OAUTH_CLIENT_SECRET",
            )
        state = new_oauth_state()
        login_pending.add(state)
        redirect_uri = _login_redirect_uri(request)
        url = build_authorization_url(
            client_id=client_id,
            redirect_uri=redirect_uri,
            state=state,
            scopes=LOGIN_SCOPES,
        )
        return RedirectResponse(url=url, status_code=302)

    @app.get("/api/auth/google/callback")
    def auth_google_callback(
        request: Request,
        code: str | None = None,
        state: str | None = None,
        error: str | None = None,
    ):
        if not auth_on or tenants is None or login_pending is None:
            raise HTTPException(status_code=404, detail="auth is off")
        origin = _login_origin(request)

        def fail(reason: str) -> RedirectResponse:
            return RedirectResponse(url=f"{origin}/login?error={reason}", status_code=302)

        if error or not code or not state or not login_pending.consume(state):
            return fail("oauth")
        client_id, client_secret = _oauth_client_pair()
        redirect_uri = _login_redirect_uri(request)
        exch = login_exchange or _default_login_exchange
        try:
            profile = exch(
                code=code, client_id=client_id, client_secret=client_secret,
                redirect_uri=redirect_uri,
            )
            email = str((profile or {}).get("email") or "")
            name = str((profile or {}).get("name") or "")
        except Exception as exc:  # noqa: BLE001 — Google token exchange is opaque
            print(f"login exchange failed: {exc}", flush=True)
            traceback.print_exc()
            return fail("oauth")
        if not email:
            return fail("oauth")
        user = provision_login(
            tenants, email=email, name=name, admin_email=admin_email, data_dir=data_dir,
        )
        if user is None:
            return fail("not_invited")
        resp = RedirectResponse(url=f"{origin}/studio", status_code=302)
        _set_session_cookie(resp, request, user)
        return resp

    @app.get("/api/auth/invites", response_model=list[InviteOut])
    def list_invites(request: Request) -> list[InviteOut]:
        _require_admin(request)
        assert tenants is not None
        return [
            InviteOut(
                id=i.id, email=i.email, kind=i.kind,
                workspace_id=i.workspace_id, created_utc=i.created_utc,
            )
            for i in tenants.list_invites()
        ]

    @app.post("/api/auth/invites", status_code=201, response_model=InviteOut)
    def create_invite(request: Request, body: InviteCreateIn) -> InviteOut:
        admin = _require_admin(request)
        assert tenants is not None
        ws_id = admin.workspace_id if body.kind == "join" else None
        try:
            if body.kind == "join":
                inv = invite_to_workspace(
                    tenants, email=body.email, workspace_id=ws_id or "",
                    admin_email=admin_email,
                )
            else:
                inv = tenants.add_invite(email=body.email, kind=body.kind, workspace_id=ws_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return InviteOut(
            id=inv.id, email=inv.email, kind=inv.kind,
            workspace_id=inv.workspace_id, created_utc=inv.created_utc,
        )

    @app.delete("/api/auth/invites/{invite_id}", status_code=204)
    def delete_invite(request: Request, invite_id: str) -> None:
        _require_admin(request)
        assert tenants is not None
        if not tenants.delete_invite(invite_id):
            raise HTTPException(status_code=404, detail="invite not found")

    @app.get("/api/admin/workspaces", response_model=list[AdminWorkspaceOut])
    def admin_workspaces(request: Request) -> list[AdminWorkspaceOut]:
        _require_admin(request)
        assert tenants is not None
        return [_admin_workspace_out(ws) for ws in tenants.list_workspaces()]

    @app.patch("/api/admin/workspaces/{workspace_id}", response_model=AdminWorkspaceOut)
    def admin_patch_workspace(
        request: Request, workspace_id: str, body: WorkspaceExperienceIn,
    ) -> AdminWorkspaceOut:
        _require_admin(request)
        assert tenants is not None
        if body.plan is not None:
            if parse_plan(body.plan) is None:
                raise HTTPException(status_code=400, detail="unknown plan")
            ws = tenants.set_workspace_plan(workspace_id, body.plan)
        elif body.experience is not None:
            ws = tenants.set_workspace_experience(workspace_id, body.experience)
        else:
            raise HTTPException(status_code=400, detail="plan or experience required")
        if ws is None:
            raise HTTPException(status_code=404, detail="workspace not found")
        return _admin_workspace_out(ws)

    @app.delete("/api/admin/users/{email}", status_code=204)
    def admin_delete_user(request: Request, email: str) -> None:
        _require_admin(request)
        assert tenants is not None
        addr = normalize_email(email)
        if is_admin_email(addr, admin_email):
            raise HTTPException(status_code=400, detail="cannot remove the admin account")
        if not tenants.delete_user(addr):
            raise HTTPException(status_code=404, detail="user not found")

    @app.get("/api/workspace/team", response_model=TeamOut)
    def workspace_team(request: Request) -> TeamOut:
        owner = _require_agency_team(request)
        return _team_out(owner.workspace_id)

    @app.post("/api/workspace/invites", status_code=201, response_model=InviteOut)
    def workspace_create_invite(request: Request, body: WorkspaceInviteIn) -> InviteOut:
        owner = _require_agency_team(request)
        assert tenants is not None
        try:
            inv = invite_to_workspace(
                tenants, email=body.email, workspace_id=owner.workspace_id,
                admin_email=admin_email,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return InviteOut(
            id=inv.id, email=inv.email, kind=inv.kind,
            workspace_id=inv.workspace_id, created_utc=inv.created_utc,
        )

    @app.delete("/api/workspace/invites/{invite_id}", status_code=204)
    def workspace_delete_invite(request: Request, invite_id: str) -> None:
        owner = _require_agency_team(request)
        assert tenants is not None
        inv = next((i for i in tenants.list_invites() if i.id == invite_id), None)
        if inv is None or inv.workspace_id != owner.workspace_id:
            raise HTTPException(status_code=404, detail="invite not found")
        tenants.delete_invite(invite_id)

    @app.delete("/api/workspace/members/{email}", status_code=204)
    def workspace_remove_member(request: Request, email: str) -> None:
        owner = _require_agency_team(request)
        assert tenants is not None
        addr = normalize_email(email)
        if addr == normalize_email(owner.email) or is_admin_email(addr, admin_email):
            raise HTTPException(status_code=400, detail="cannot remove this account")
        target = tenants.get_user(addr)
        if target is None or target.workspace_id != owner.workspace_id:
            raise HTTPException(status_code=404, detail="user not found")
        tenants.delete_user(addr)

    @app.post("/api/admin/view", status_code=204)
    def admin_view(request: Request, body: AdminViewIn) -> Response:
        _require_admin(request)
        assert tenants is not None
        resp = Response(status_code=204)
        if not body.workspace_id:
            resp.delete_cookie(VIEW_COOKIE_NAME, path="/")
            return resp
        if tenants.get_workspace(body.workspace_id) is None:
            raise HTTPException(status_code=404, detail="workspace not found")
        resp.set_cookie(
            VIEW_COOKIE_NAME, sign_view(body.workspace_id, auth_secret), **_cookie_kw(request),
        )
        return resp

    def _parse_onscreen_field(raw: str) -> dict | None:
        text = (raw or "").strip()
        if not text or text == "null":
            return None
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="onscreen must be JSON") from exc
        if data is None:
            return None
        if not isinstance(data, dict):
            raise HTTPException(status_code=400, detail="onscreen must be an object")
        return data

    def _parse_onscreens_field(raw: str) -> list | None:
        text = (raw or "").strip()
        if not text or text == "null":
            return None
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="onscreens must be JSON") from exc
        if data is None:
            return None
        if not isinstance(data, list):
            raise HTTPException(status_code=400, detail="onscreens must be a list")
        return data

    def _audio_file_map(uploads: list[UploadFile] | None) -> tuple[dict[str, str], str | None]:
        mapping: dict[str, str] = {}
        if not uploads:
            return mapping, None
        tmp = tempfile.mkdtemp(prefix="onscreen-audio-", dir=store._ws.root)
        for upload in uploads:
            name = os.path.basename(upload.filename or "")
            if not name or name in (".", "..") or name in mapping:
                continue
            dest = os.path.join(tmp, name)
            size = 0
            with open(dest, "wb") as fh:
                while True:
                    chunk = upload.file.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > source_byte_limit(name):
                        shutil.rmtree(tmp, ignore_errors=True)
                        raise HTTPException(status_code=413, detail=source_too_big_detail(name))
                    fh.write(chunk)
            mapping[name] = dest
        return mapping, tmp

    def _bind_onscreen(onscreen, onscreens, audio_map: dict[str, str]):
        bundle = current_bundle()
        workspace_id = bundle.workspace_id if bundle is not None else None

        def claim(_key: str) -> str:
            raise BedError("That sound is not from this Studio.")

        retain_args = {
            "root": store._ws.root,
            "workspace_id": workspace_id,
            "object_store": getattr(store, "_object_store", None),
            "claim_upload": claim,
            "files": audio_map,
            "cache": {},
        }
        try:
            if isinstance(onscreens, list):
                onscreens = [
                    retain_project(item, **retain_args) if isinstance(item, dict) else item
                    for item in onscreens
                ]
            if isinstance(onscreen, dict):
                onscreen = retain_project(onscreen, **retain_args)
        except BedError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return onscreen, onscreens

    @app.get("/api/onscreen/templates")
    def get_onscreen_templates() -> dict:
        return {"templates": list_templates(store._ws.root)}

    @app.post("/api/onscreen/templates", status_code=201)
    async def create_onscreen_template(request: Request):
        ctype = request.headers.get("content-type") or ""
        audio_map: dict[str, str] = {}
        tmp = None
        try:
            if "application/json" in ctype:
                body = await request.json()
                name = str((body or {}).get("name") or "")
                project = (body or {}).get("project")
            else:
                form = await request.form()
                name = str(form.get("name") or "")
                raw = form.get("project")
                try:
                    project = json.loads(raw) if isinstance(raw, str) and raw else None
                except json.JSONDecodeError as exc:
                    raise HTTPException(status_code=400, detail="project must be JSON") from exc
                uploads = [
                    item for item in form.getlist("audio_files")
                    if hasattr(item, "file")
                ]
                audio_map, tmp = _audio_file_map(uploads)
            if not isinstance(project, dict):
                raise HTTPException(status_code=400, detail="project must be an object")
            bound, _many = _bind_onscreen(project, None, audio_map)
            try:
                return save_template(store._ws.root, name, bound)
            except TemplateError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)

    @app.delete("/api/onscreen/templates/{template_id}", status_code=204)
    def remove_onscreen_template(template_id: str) -> Response:
        try:
            delete_template(store._ws.root, template_id)
        except TemplateError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return Response(status_code=204)

    @app.get("/api/onscreen/beds/{bed_id}")
    def get_onscreen_bed(bed_id: str):
        row = lookup_bed(store._ws.root, bed_id=bed_id)
        if row is None:
            raise HTTPException(status_code=404, detail="sound not found")
        path = row.get("path")
        if isinstance(path, str) and os.path.isfile(path):
            return FileResponse(
                path, media_type=audio_media_type(path), filename=os.path.basename(path),
            )
        key = row.get("key")
        blob = getattr(store, "_object_store", None)
        presign = getattr(blob, "presign_get", None) if blob is not None else None
        if key and callable(presign):
            return RedirectResponse(presign(key, expires=900), status_code=302)
        raise HTTPException(status_code=404, detail="sound not found")

    def _export_destination_id(raw: str | None) -> str | None:
        dest_id = (raw or "").strip()
        if not dest_id:
            return None
        dest = app.state.destinations.get(dest_id)
        if dest is None:
            raise HTTPException(status_code=404, detail="destination not found")
        _require_drive()
        return dest.id

    @app.post("/api/jobs", status_code=201, response_model=CreateJobResponse)
    async def create_job(files: list[UploadFile], count: int = Form(...),
                          allow_creative_escalate: bool = Form(True),
                          quality_mode: str = Form("fast"),
                          generate_captions: bool = Form(False),
                          caption_prompt: str = Form(""),
                          caption_prompts: str = Form(""),
                          export_destination_id: str = Form(""),
                          onscreen: str = Form(""),
                          onscreens: str = Form(""),
                          audio_files: list[UploadFile] = File(default=[]),  # noqa: B008
                          ) -> CreateJobResponse:
        dest_id = _export_destination_id(export_destination_id)
        uploads = [(f.filename or "video.mp4", await f.read()) for f in files]
        audio_map, tmp = _audio_file_map(audio_files)
        try:
            bound, bound_many = _bind_onscreen(
                _parse_onscreen_field(onscreen),
                _parse_onscreens_field(onscreens),
                audio_map,
            )
            job = store.create_job(
                uploads, count=count, allow_creative_escalate=allow_creative_escalate,
                quality_mode=quality_mode, generate_captions=generate_captions,
                caption_prompt=caption_prompt,
                caption_prompts=parse_caption_prompts_field(caption_prompts),
                export_destination_id=dest_id,
                onscreen=bound,
                onscreens=bound_many,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)
        return CreateJobResponse(job_id=job.job_id,
                                 sources=[_source_out(s, ok_only=True, job=job, ws=store._ws)
                                          for s in job.sources])

    @app.post("/api/uploads")
    def init_upload(filename: str = Form(...), size: int = Form(...)) -> dict:
        """Start a chunked upload (RunPod HTTP proxy drops large multipart bodies)."""
        upload_id = uuid.uuid4().hex[:12]
        safe = os.path.basename(filename) or "video.mp4"
        path = store._ws.upload_blob_path(upload_id, safe)
        open(path, "wb").close()
        _UPLOAD_META[upload_id] = {"filename": safe, "size": int(size), "received": 0, "path": path}
        return {"upload_id": upload_id, "chunk_hint": 2_000_000}

    @app.put("/api/uploads/{upload_id}")
    async def put_upload_chunk(upload_id: str, request: Request, offset: int = 0) -> dict:
        meta = _UPLOAD_META.get(upload_id)
        if meta is None:
            raise HTTPException(status_code=404, detail="upload not found")
        try:
            data = await request.body()
        except ClientDisconnect as exc:
            raise HTTPException(
                status_code=400,
                detail="Upload dropped — hit Generate again.",
            ) from exc
        path = meta["path"]
        with open(path, "r+b") as f:
            f.seek(int(offset))
            f.write(data)
            received = f.tell()
            # if writing past EOF with holes, size is max
            f.seek(0, os.SEEK_END)
            received = max(received, f.tell())
        meta["received"] = max(meta["received"], received)
        return {"received": meta["received"]}

    @app.post("/api/jobs/from-uploads", status_code=201, response_model=CreateJobResponse)
    def create_job_from_uploads(
        upload_ids: str = Form(...),
        count: int = Form(...),
        allow_creative_escalate: bool = Form(True),
        quality_mode: str = Form("fast"),
        generate_captions: bool = Form(False),
        caption_prompt: str = Form(""),
        caption_prompts: str = Form(""),
        export_destination_id: str = Form(""),
        onscreen: str = Form(""),
        onscreens: str = Form(""),
        audio_files: list[UploadFile] = File(default=[]),  # noqa: B008
    ) -> CreateJobResponse:
        dest_id = _export_destination_id(export_destination_id)
        ids = [u.strip() for u in upload_ids.split(",") if u.strip()]
        if not ids:
            raise HTTPException(status_code=400, detail="upload_ids required")
        paths: list[tuple[str, str]] = []
        for uid in ids:
            meta = _UPLOAD_META.get(uid)
            if meta is None:
                raise HTTPException(status_code=404, detail=f"upload not found: {uid}")
            if meta["received"] <= 0 or not os.path.exists(meta["path"]):
                raise HTTPException(status_code=400, detail=f"upload incomplete: {uid}")
            paths.append((meta["filename"], meta["path"]))
        audio_map, tmp = _audio_file_map(audio_files)
        try:
            bound, bound_many = _bind_onscreen(
                _parse_onscreen_field(onscreen),
                _parse_onscreens_field(onscreens),
                audio_map,
            )
            job = store.create_job_from_paths(
                paths, count=count, allow_creative_escalate=allow_creative_escalate,
                quality_mode=quality_mode, generate_captions=generate_captions,
                caption_prompt=caption_prompt,
                caption_prompts=parse_caption_prompts_field(caption_prompts),
                export_destination_id=dest_id,
                onscreen=bound,
                onscreens=bound_many,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)
        for uid in ids:
            _UPLOAD_META.pop(uid, None)
        return CreateJobResponse(job_id=job.job_id,
                                 sources=[_source_out(s, ok_only=True, job=job, ws=store._ws)
                                          for s in job.sources])

    @app.post("/api/jobs/from-drive", status_code=201, response_model=CreateJobResponse)
    def create_job_from_drive(body: JobFromDriveIn) -> CreateJobResponse:
        _require_drive()
        dest = app.state.destinations.get(body.destination_id)
        if dest is None:
            raise HTTPException(status_code=404, detail="destination not found")
        dest_id = _export_destination_id(body.export_destination_id)
        file_ids = [fid.strip() for fid in body.file_ids if str(fid).strip()]
        if not file_ids:
            raise HTTPException(status_code=400, detail="file_ids required")
        children = {
            f.id: f for f in _drive().list_files(dest.folder_id) if is_video_file(f)
        }
        missing = [fid for fid in file_ids if fid not in children]
        if missing:
            raise HTTPException(status_code=400, detail="file is not a video in that folder")
        bound, bound_many = _bind_onscreen(body.onscreen, body.onscreens, {})
        stage = tempfile.mkdtemp(prefix="vm_drive_in_", dir=store._ws.root)
        paths: list[tuple[str, str]] = []
        try:
            for i, fid in enumerate(file_ids):
                f = children[fid]
                name = os.path.basename(f.name) or "clip.mp4"
                local = os.path.join(stage, f"{i}_{name}")
                _drive().download(fid, local)
                paths.append((name, local))
            job = store.create_job_from_paths(
                paths, count=body.count,
                allow_creative_escalate=body.allow_creative_escalate,
                quality_mode=body.quality_mode,
                generate_captions=body.generate_captions,
                caption_prompt=body.caption_prompt,
                caption_prompts=list(body.caption_prompts or []),
                export_destination_id=dest_id,
                onscreen=bound,
                onscreens=bound_many,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            shutil.rmtree(stage, ignore_errors=True)
        return CreateJobResponse(job_id=job.job_id,
                                 sources=[_source_out(s, ok_only=True, job=job, ws=store._ws)
                                          for s in job.sources])

    @app.get("/api/jobs", response_model=list[JobSummary])
    def list_jobs() -> list[JobSummary]:
        return [JobSummary(job_id=j.job_id, count=j.count, created_utc=j.created_utc,
                           state=j.state, source_count=len(j.sources))
                for j in store.list()]

    @app.get("/api/queue", response_model=QueueOut)
    def studio_queue() -> QueueOut:
        """Who is generating on this shared URL. Filenames only — no video bytes."""
        return QueueOut(**store.queue())

    @app.get("/api/jobs/{job_id}", response_model=JobDetail)
    def get_job(job_id: str) -> JobDetail:
        job = store.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="job not found")
        return JobDetail(job_id=job.job_id, count=job.count, created_utc=job.created_utc,
                         state=job.state,
                         sources=[_source_out(s, ok_only=True, job=job, ws=store._ws)
                                  for s in job.sources],
                         error=job.error,
                         export_destination_id=job.export_destination_id,
                         export_id=job.export_id)

    @app.post("/api/jobs/{job_id}/cancel", response_model=JobDetail)
    def cancel_job(job_id: str) -> JobDetail:
        job = store.cancel(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="job not found")
        return JobDetail(job_id=job.job_id, count=job.count, created_utc=job.created_utc,
                         state=job.state,
                         sources=[_source_out(s, ok_only=True, job=job, ws=store._ws)
                                  for s in job.sources],
                         error=job.error,
                         export_destination_id=job.export_destination_id,
                         export_id=job.export_id)

    @app.get("/api/jobs/{job_id}/events-snapshot", response_model=JobEventsSnapshot)
    def job_events_snapshot(job_id: str) -> JobEventsSnapshot:
        """Non-streaming event log for proxies that buffer SSE (e.g. RunPod HTTP)."""
        job = store.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="job not found")
        return JobEventsSnapshot(
            job_id=job.job_id,
            state=job.state,
            events=[event_to_dict(e) for e in job.events],
        )

    @app.get("/api/jobs/{job_id}/events")
    async def job_events(job_id: str):
        job = store.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="job not found")

        async def gen():
            sent = 0
            while True:
                # drain newly-appended events from the in-memory log
                while sent < len(job.events):
                    yield {"data": json.dumps(event_to_dict(job.events[sent]))}
                    sent += 1
                if job.state in ("done", "cancelled") and sent >= len(job.events):
                    yield {"data": json.dumps({"state": "job-done"})}
                    return
                await asyncio.sleep(0.1)

        return EventSourceResponse(gen())

    def _gallery_source_ids() -> set[str]:
        ids: set[str] = set()
        for job in store.list():
            for source in job.sources:
                ids.add(source.source_id)
        return ids

    def _stamp_gallery_folder(item: SourceOut) -> SourceOut:
        item.gallery_folder_id = app.state.gallery_folders.assignment(item.source_id)
        return item

    def _folders_out() -> GalleryFoldersOut:
        rows, unassigned = app.state.gallery_folders.overview(_gallery_source_ids())
        return GalleryFoldersOut(
            folders=[
                GalleryFolderOut(
                    id=folder.id,
                    name=folder.name,
                    pack_count=count,
                    created_utc=folder.created_utc or None,
                )
                for folder, count in rows
            ],
            unassigned_count=unassigned,
        )

    @app.get("/api/gallery", response_model=list[SourceOut])
    def gallery() -> list[SourceOut]:
        out = []
        for job in store.list():
            for s in job.sources:
                out.append(_stamp_gallery_folder(
                    _source_out(s, ok_only=True, job=job, ws=store._ws),
                ))
        out.sort(key=lambda s: s.created_utc or "", reverse=True)
        return _stamp_source_suggestions(out)

    @app.get("/api/gallery/folders", response_model=GalleryFoldersOut)
    def list_gallery_folders() -> GalleryFoldersOut:
        return _folders_out()

    @app.post("/api/gallery/folders", status_code=201, response_model=GalleryFolderOut)
    def create_gallery_folder(body: GalleryFolderCreateIn) -> GalleryFolderOut:
        try:
            folder = app.state.gallery_folders.create(body.name)
        except GalleryFolderError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return GalleryFolderOut(
            id=folder.id, name=folder.name, pack_count=0, created_utc=folder.created_utc,
        )

    @app.patch("/api/gallery/folders/{folder_id}", response_model=GalleryFolderOut)
    def rename_gallery_folder(folder_id: str, body: GalleryFolderCreateIn) -> GalleryFolderOut:
        try:
            folder = app.state.gallery_folders.rename(folder_id, body.name)
        except GalleryFolderError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if folder is None:
            raise HTTPException(status_code=404, detail="folder not found")
        rows, _unassigned = app.state.gallery_folders.overview(_gallery_source_ids())
        count = next((n for item, n in rows if item.id == folder.id), 0)
        return GalleryFolderOut(
            id=folder.id, name=folder.name, pack_count=count, created_utc=folder.created_utc,
        )

    @app.delete("/api/gallery/folders/{folder_id}", status_code=204)
    def delete_gallery_folder(folder_id: str) -> None:
        if not app.state.gallery_folders.delete(folder_id):
            raise HTTPException(status_code=404, detail="folder not found")

    @app.put("/api/sources/{source_id}/gallery-folder", response_model=SourceOut)
    def assign_gallery_folder(source_id: str, body: GalleryFolderAssignIn) -> SourceOut:
        loc = store._locate(source_id)
        if loc is None:
            raise HTTPException(status_code=404, detail="source not found")
        try:
            app.state.gallery_folders.assign(source_id, body.folder_id or None)
        except GalleryFolderError as exc:
            status = 404 if "not found" in str(exc).lower() else 400
            raise HTTPException(status_code=status, detail=str(exc)) from exc
        job_id, source = loc
        job = store.get(job_id)
        return _stamp_gallery_folder(
            _source_out(source, ok_only=True, job=job, ws=store._ws),
        )

    @app.get("/api/diagnostics", response_model=list[DiagnosticsItem])
    def diagnostics() -> list[DiagnosticsItem]:
        return [DiagnosticsItem(source_id=v.source_id, index=v.index, filename=v.filename,
                                status=v.status, quality=v.quality)
                for v in store.diagnostics()]

    @app.get("/api/look/{source_id}/{filename}")
    def look_still(source_id: str, filename: str):
        """Source vs variant JPEG stills for the look-first visual test."""
        if not str(filename).startswith("look_") or not str(filename).endswith(".jpg"):
            raise HTTPException(status_code=404, detail="look still not found")
        path = store.find_variant(source_id, filename)
        if path is None:
            raise HTTPException(status_code=404, detail="look still not found")
        return FileResponse(path, media_type="image/jpeg")

    @app.get("/api/variants/{source_id}/{filename}")
    def variant_file(source_id: str, filename: str):
        path = store.find_variant(source_id, filename)
        if path is None:
            raise HTTPException(status_code=404, detail="variant not found")
        return FileResponse(path, media_type="video/mp4")

    @app.get("/api/sources/{source_id}/source")
    def source_file(source_id: str):
        path = store.source_file(source_id)
        if path is None:
            raise HTTPException(status_code=404, detail="source not found")
        return FileResponse(path, media_type="video/mp4")

    @app.post("/api/sources/{source_id}/regenerate", response_model=SourceOut)
    def regenerate(source_id: str, n: int = Form(...)) -> SourceOut:
        source = store.regenerate(source_id, n)
        if source is None:
            raise HTTPException(status_code=404, detail="source not found")
        loc = store._locate(source_id)
        job = store.get(loc[0]) if loc else None
        return _source_out(source, ok_only=True, job=job, ws=store._ws)

    @app.post("/api/sources/{source_id}/retry-copy", response_model=SourceOut)
    def retry_copy(source_id: str) -> SourceOut:
        source = store.retry_copy(source_id)
        if source is None:
            raise HTTPException(status_code=404, detail="source not found")
        loc = store._locate(source_id)
        job = store.get(loc[0]) if loc else None
        return _source_out(source, ok_only=True, job=job, ws=store._ws)

    @app.delete("/api/sources/{source_id}", status_code=204)
    def delete_source(source_id: str) -> None:
        if not store.delete_source(source_id):
            raise HTTPException(status_code=404, detail="source not found")
        app.state.gallery_folders.unassign(source_id)

    @app.post("/api/sources/{source_id}/captions", response_model=SourceOut)
    def rewrite_captions(source_id: str, body: CaptionRewriteIn) -> SourceOut:
        source = store.rewrite_captions(source_id, body.prompt)
        if source is None:
            raise HTTPException(status_code=404, detail="source not found")
        loc = store._locate(source_id)
        job = store.get(loc[0]) if loc else None
        return _source_out(source, ok_only=True, job=job, ws=store._ws)

    @app.post("/api/variants/{source_id}/{index}/platform-result", response_model=VariantOut)
    def set_platform_result(source_id: str, index: int, body: PlatformResultIn) -> VariantOut:
        variant = store.set_platform_result(source_id, index, body.result)
        if variant is None:
            raise HTTPException(status_code=404, detail="variant not found")
        _sync_platform_result_to_sheet(source_id, index, body.result)
        loc = store._locate(source_id)
        file_ready = True
        if loc is not None:
            file_ready = variant_on_disk(store._ws, loc[0], source_id, variant.filename)
        return _variant_out(source_id, variant, file_ready=file_ready)

    @app.post("/api/variants/{source_id}/{index}/post-url", response_model=VariantOut)
    def set_post_url(source_id: str, index: int, body: PostUrlIn) -> VariantOut:
        try:
            url = normalize_post_url(body.url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        variant = store.set_post_url(source_id, index, url)
        if variant is None:
            raise HTTPException(status_code=404, detail="variant not found")
        _sync_post_url_to_sheet(source_id, index, url)
        loc = store._locate(source_id)
        file_ready = True
        if loc is not None:
            file_ready = variant_on_disk(store._ws, loc[0], source_id, variant.filename)
        return _variant_out(source_id, variant, file_ready=file_ready)

    @app.post("/api/variants/{source_id}/{index}/caption", response_model=VariantOut)
    def set_caption(source_id: str, index: int, body: CaptionIn) -> VariantOut:
        variant = store.set_caption(source_id, index, body.caption)
        if variant is None:
            raise HTTPException(status_code=404, detail="variant not found")
        loc = store._locate(source_id)
        file_ready = True
        if loc is not None:
            file_ready = variant_on_disk(store._ws, loc[0], source_id, variant.filename)
        return _variant_out(source_id, variant, file_ready=file_ready)

    @app.get("/api/drop-ledger/status", response_model=DropLedgerStatusOut)
    def drop_ledger_status() -> DropLedgerStatusOut:
        sid = _current_sheet_id()
        if sid:
            return DropLedgerStatusOut(
                configured=True, spreadsheet_id=sid,
                spreadsheet_url=spreadsheet_url(sid),
                message="Drop Ledger is ready",
            )
        if _sheets() is None:
            return DropLedgerStatusOut(
                configured=False,
                message="Connect Google first (Settings → Drive), then tap Ensure sheet to create VaryForge Drop Ledger",
            )
        return DropLedgerStatusOut(
            configured=False,
            message="No sheet yet — tap Ensure sheet to create VaryForge Drop Ledger",
        )

    @app.post("/api/drop-ledger/ensure", response_model=DropLedgerEnsureOut)
    def drop_ledger_ensure() -> DropLedgerEnsureOut:
        sheets_client = _require_sheets()
        existing = _current_sheet_id()
        created = existing is None
        sid = ensure_ledger(sheets_client, existing)
        _persist_sheet_id(sid)
        return DropLedgerEnsureOut(
            spreadsheet_id=sid, spreadsheet_url=spreadsheet_url(sid), created=created,
        )

    @app.post("/api/drop-ledger/sync", response_model=DropLedgerSyncOut)
    def drop_ledger_sync(body: DropLedgerSyncIn | None = None) -> DropLedgerSyncOut:
        sheets_client = _require_sheets()
        body = body or DropLedgerSyncIn()
        sid = _current_sheet_id()
        if body.ensure or not sid:
            sid = ensure_ledger(sheets_client, sid)
            _persist_sheet_id(sid)
        assert sid is not None
        job_ids = body.job_ids or list_job_ids_on_disk(store._ws.root)
        rows: list = []
        for jid in job_ids:
            rows.extend(load_manifest_rows(store._ws.root, jid))
        stats = sync_rows(sheets_client, sid, rows)
        return DropLedgerSyncOut(
            spreadsheet_id=sid,
            spreadsheet_url=spreadsheet_url(sid),
            job_ids=list(job_ids),
            rows=len(rows),
            inserted=stats["inserted"],
            updated=stats["updated"],
            unchanged=stats["unchanged"],
        )

    @app.get("/api/sources/{source_id}/downloads")
    def source_downloads(source_id: str) -> dict:
        """Gallery's download plan, scoped to the authenticated tenant's source.

        Use the existing same-origin file and ZIP endpoints so session checks
        apply to each download. Never offer a zero-byte or missing file.
        """
        loc = store._locate(source_id)
        if loc is None:
            raise HTTPException(status_code=404, detail="source not found")
        _, source = loc
        store._pull_missing_outputs(source_id)
        files = []
        sid = quote(source_id, safe="")
        for v in source.variants:
            if not is_shipped(v.status) or not v.filename:
                continue
            path = store.find_variant(source_id, v.filename)
            if not path or not os.path.isfile(path) or os.path.getsize(path) <= 0:
                continue
            files.append({"filename": v.filename, "index": v.index,
                          "url": f"/api/variants/{sid}/{quote(v.filename, safe='')}"})
        return {"source_id": source_id, "files": files,
                "zip_url": f"/api/sources/{sid}/zip" if files else None}

    @app.get("/api/sources/{source_id}/zip")
    def source_zip(source_id: str):
        path = store.zip_ok_variants(source_id)
        if path is None:
            raise HTTPException(status_code=404, detail="no ok variants for source")
        return FileResponse(path, media_type="application/zip",
                            filename=f"{source_id}_variants.zip")

    @app.get("/api/drive/status", response_model=DriveStatusOut)
    def drive_status() -> DriveStatusOut:
        _refresh_drive_info()
        return _drive_status_out(_drive_info())

    @app.get("/api/drive/oauth/start")
    def drive_oauth_start(request: Request):
        if auth_on:
            _require_admin(request)
        if not oauth_env.get(ENV_OAUTH_CLIENT_ID) or not oauth_env.get(ENV_OAUTH_CLIENT_SECRET):
            raise HTTPException(
                status_code=503,
                detail="OAuth not configured — set VARIANT_DRIVE_OAUTH_CLIENT_ID and "
                       "VARIANT_DRIVE_OAUTH_CLIENT_SECRET",
            )
        state = new_oauth_state()
        _oauth_pending().add(state)
        redirect_uri = _redirect_uri_for(request)
        url = build_authorization_url(
            client_id=oauth_env[ENV_OAUTH_CLIENT_ID],
            redirect_uri=redirect_uri,
            state=state,
        )
        return RedirectResponse(url=url, status_code=302)

    @app.get("/api/drive/oauth/callback")
    def drive_oauth_callback(request: Request, code: str | None = None, state: str | None = None,
                             error: str | None = None):
        if error:
            return RedirectResponse(url=_settings_url(request, f"oauth=error&reason={error}"),
                                    status_code=302)
        if not code or not state:
            return RedirectResponse(url=_settings_url(request, "oauth=error&reason=missing_code"),
                                    status_code=302)
        if not _oauth_pending().consume(state):
            return RedirectResponse(url=_settings_url(request, "oauth=error&reason=bad_state"),
                                    status_code=302)

        client_id = oauth_env.get(ENV_OAUTH_CLIENT_ID, "")
        client_secret = oauth_env.get(ENV_OAUTH_CLIENT_SECRET, "")
        redirect_uri = _redirect_uri_for(request)
        try:
            token_data = app.state.oauth_exchange(
                code=code,
                client_id=client_id,
                client_secret=client_secret,
                redirect_uri=redirect_uri,
            )
            email = app.state.oauth_fetch_email(token_data)
            if email:
                token_data = {**token_data, "email": email}
            # Persist client secrets alongside token so GoogleDrive can refresh headless
            token_data.setdefault("client_id", client_id)
            token_data.setdefault("client_secret", client_secret)
            _oauth_tokens().save(token_data)
        except Exception as exc:
            print(f"oauth exchange failed: {exc}", flush=True)
            traceback.print_exc()
            return RedirectResponse(url=_settings_url(request, "oauth=error&reason=exchange_failed"),
                                    status_code=302)

        client, sheets_client = _attach_oauth_clients()
        _set_drive(client)
        if sheets_client is not None:
            _set_sheets(sheets_client)
        _refresh_drive_info()
        return RedirectResponse(url=_settings_url(request, "oauth=connected"), status_code=302)

    @app.post("/api/drive/oauth/disconnect")
    def drive_oauth_disconnect(request: Request) -> dict:
        if auth_on:
            _require_admin(request)
            _oauth_tokens().clear()
            for path in _admin_token_paths():
                OAuthTokenStore(path).clear()
        else:
            _oauth_tokens().clear()
        _set_drive(None)
        _set_sheets(None)
        _refresh_drive_info()
        info = _drive_info()
        if (
            _drive() is None
            and info.status == "ready"
            and info.auth_mode == "service_account"
            and sa_arg
        ):
            _set_drive(_build_drive_client(sa_json_path=sa_arg))
        return {"ok": True}

    @app.get("/api/instagram/status", response_model=InstagramStatusOut)
    def instagram_status(request: Request) -> InstagramStatusOut:
        _require_instagram_manager(request)
        return InstagramStatusOut(**ig_status_payload(_ig_accounts(), ig_env))

    @app.get("/api/instagram/analytics")
    def instagram_analytics(request: Request) -> dict:
        _require_instagram_manager(request)
        return _ig_analytics_body()

    @app.get("/api/instagram/oauth/start")
    def instagram_oauth_start(request: Request):
        _require_instagram_manager(request)
        if not ig_oauth_configured(ig_env):
            raise HTTPException(
                status_code=503,
                detail="Instagram app not configured — set VARIANT_IG_APP_ID and VARIANT_IG_APP_SECRET",
            )
        state = new_oauth_state()
        workspace_id = getattr(request.state, "viewing_workspace_id", None)
        ig_oauth_pending.add(
            state,
            workspace_id=workspace_id if isinstance(workspace_id, str) else None,
        )
        redirect_uri = _ig_redirect_uri_for(request)
        url = build_ig_authorization_url(
            client_id=ig_env[ENV_APP_ID],
            redirect_uri=redirect_uri,
            state=state,
        )
        return RedirectResponse(url=url, status_code=302)

    @app.get("/api/instagram/oauth/callback")
    def instagram_oauth_callback(
        request: Request,
        code: str | None = None,
        state: str | None = None,
        error: str | None = None,
    ):
        if error:
            return RedirectResponse(
                url=_ig_done_url(request, f"ig=error&reason={error}"),
                status_code=302,
            )
        if not code or not state:
            return RedirectResponse(
                url=_ig_done_url(request, "ig=error&reason=missing_code"),
                status_code=302,
            )
        pending = ig_oauth_pending.consume(state)
        if pending is None:
            return RedirectResponse(
                url=_ig_done_url(request, "ig=error&reason=bad_state"),
                status_code=302,
            )
        try:
            token_data = app.state.instagram_exchange(
                code=code,
                client_id=ig_env.get(ENV_APP_ID, ""),
                client_secret=ig_env.get(ENV_APP_SECRET, ""),
                redirect_uri=_ig_redirect_uri_for(request),
            )
            _ig_finish_account(token_data, workspace_id=pending.workspace_id)
        except Exception as exc:
            print(f"instagram oauth exchange failed: {exc}", flush=True)
            traceback.print_exc()
            return RedirectResponse(
                url=_ig_done_url(request, "ig=error&reason=exchange_failed"),
                status_code=302,
            )
        return RedirectResponse(url=_ig_done_url(request, "ig=connected"), status_code=302)

    @app.post("/api/instagram/token", response_model=InstagramStatusOut)
    def instagram_paste_token(request: Request, body: InstagramTokenIn) -> InstagramStatusOut:
        _require_instagram_manager(request)
        token = (body.access_token or "").strip()
        if not token:
            raise HTTPException(status_code=400, detail="Paste the Instagram access token")
        try:
            _ig_finish_account({"access_token": token})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return InstagramStatusOut(**ig_status_payload(_ig_accounts(), ig_env))

    @app.post("/api/instagram/accounts/{user_id}/disconnect", response_model=InstagramStatusOut)
    def instagram_disconnect(request: Request, user_id: str) -> InstagramStatusOut:
        _require_instagram_manager(request)
        _ig_accounts().remove(user_id)
        return InstagramStatusOut(**ig_status_payload(_ig_accounts(), ig_env))

    @app.post("/api/instagram/sync", response_model=InstagramSyncOut)
    def instagram_sync(request: Request) -> InstagramSyncOut:
        _require_instagram_manager(request)
        if not _ig_accounts().list_accounts():
            raise HTTPException(status_code=400, detail="Connect an Instagram tester account first")
        return InstagramSyncOut(**_run_instagram_sync())

    @app.post("/api/instagram/link")
    def instagram_link(request: Request, body: InstagramLinkIn) -> dict:
        _require_instagram_manager(request)
        media_id = (body.media_id or "").strip()
        if not media_id:
            raise HTTPException(status_code=400, detail="media_id required")
        owner = (body.ig_user_id or "").strip() or None
        stolen = _steal_ig_media(media_id, keep_source_id=body.source_id, keep_index=body.index)
        incoming: dict[str, Any] = {"fetched_at": now_utc()}
        handle = (body.username or "").strip().lstrip("@")
        if handle:
            incoming["username"] = handle
        token = None
        if owner:
            data = _ig_accounts().load(owner)
            if data and isinstance(data.get("access_token"), str):
                token = data["access_token"]
        if isinstance(token, str):
            try:
                counts = app.state.instagram_fetch_insights(media_id, token)
            except Exception:
                counts = {}
            if counts:
                incoming.update(counts)
        updated = store.set_ig_insights(
            body.source_id, body.index,
            ig_media_id=media_id,
            ig_user_id=owner,
            insights=merge_insight_snapshots(stolen, incoming),
            post_url=(body.permalink or "").strip() or None,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Variant not found")
        _ig_unmatched().remove(media_id)
        return _ig_analytics_body()

    @app.post("/api/instagram/unlink")
    def instagram_unlink(request: Request, body: InstagramUnlinkIn) -> dict:
        _require_instagram_manager(request)
        updated = store.set_ig_insights(
            body.source_id, body.index,
            ig_media_id=None,
            ig_user_id=None,
            insights=None,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Variant not found")
        return _ig_analytics_body()

    @app.get("/api/drive/destinations", response_model=list[DestinationOut])
    def list_destinations() -> list[DestinationOut]:
        return [_destination_out(d) for d in app.state.destinations.list()]

    @app.post("/api/drive/destinations", status_code=201, response_model=DestinationOut)
    def create_destination(body: DestinationCreateIn) -> DestinationOut:
        _require_drive()
        try:
            folder_id = _resolve_folder_id(body.folder_url)
        except DriveUrlError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        auth_mode = _drive_info().auth_mode or "service_account"
        try:
            probe_folder_writable(
                _drive(), folder_id,
                sa_email=_account_email(), auth_mode=auth_mode,
            )
        except DestinationError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        dest = app.state.destinations.create(
            name=body.name, folder_id=folder_id, auth_mode=auth_mode,
        )
        return _destination_out(dest)

    @app.patch("/api/drive/destinations/{dest_id}", response_model=DestinationOut)
    def update_destination(dest_id: str, body: DestinationUpdateIn) -> DestinationOut:
        _require_drive()
        existing = app.state.destinations.get(dest_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="destination not found")
        folder_id = None
        auth_mode = _drive_info().auth_mode or existing.auth_mode
        if body.folder_url is not None:
            try:
                folder_id = _resolve_folder_id(body.folder_url)
            except DriveUrlError as e:
                raise HTTPException(status_code=400, detail=str(e)) from e
            if folder_id != existing.folder_id:
                try:
                    probe_folder_writable(
                        _drive(), folder_id,
                        sa_email=_account_email(), auth_mode=auth_mode,
                    )
                except DestinationError as e:
                    raise HTTPException(status_code=400, detail=str(e)) from e
        updated = app.state.destinations.update(dest_id, name=body.name, folder_id=folder_id)
        return _destination_out(updated)

    @app.delete("/api/drive/destinations/{dest_id}", status_code=204)
    def delete_destination(dest_id: str) -> None:
        _require_drive()
        if not app.state.destinations.delete(dest_id):
            raise HTTPException(status_code=404, detail="destination not found")

    @app.post("/api/drive/destinations/{dest_id}/test")
    def test_destination(dest_id: str) -> dict:
        _require_drive()
        dest = app.state.destinations.get(dest_id)
        if dest is None:
            raise HTTPException(status_code=404, detail="destination not found")
        try:
            probe_folder_writable(
                _drive(), dest.folder_id,
                sa_email=_account_email(),
                auth_mode=_drive_info().auth_mode or dest.auth_mode,
            )
        except DestinationError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {"ok": True}

    @app.get("/api/drive/destinations/{dest_id}/videos", response_model=DriveVideosOut)
    def list_destination_videos(dest_id: str) -> DriveVideosOut:
        _require_drive()
        dest = app.state.destinations.get(dest_id)
        if dest is None:
            raise HTTPException(status_code=404, detail="destination not found")
        videos = [
            DriveVideoOut(id=f.id, name=f.name, mime_type=f.mime_type, md5=f.md5)
            for f in _drive().list_files(dest.folder_id)
            if is_video_file(f)
        ]
        return DriveVideosOut(videos=videos)

    @app.get("/api/workflows", response_model=list[WorkflowOut])
    def list_workflows() -> list[WorkflowOut]:
        return [_workflow_out(w) for w in app.state.workflows.list()]

    def _require_distinct_workflow_folders(inbox_dest_id: str, output_dest_id: str) -> None:
        inbox = app.state.destinations.get(inbox_dest_id)
        output = app.state.destinations.get(output_dest_id)
        if inbox is None:
            raise HTTPException(status_code=400, detail="unknown inbox destination")
        if output is None:
            raise HTTPException(status_code=400, detail="unknown output destination")
        if inbox.id == output.id or inbox.folder_id == output.folder_id:
            raise HTTPException(
                status_code=400, detail="inbox and output folders must be different",
            )

    @app.post("/api/workflows", status_code=201, response_model=WorkflowOut)
    def create_workflow(body: WorkflowCreateIn) -> WorkflowOut:
        _require_distinct_workflow_folders(body.inbox_destination_id, body.output_destination_id)
        try:
            wf = app.state.workflows.create(
                name=body.name,
                inbox_destination_id=body.inbox_destination_id,
                output_destination_id=body.output_destination_id,
                count=body.count,
                quality_mode=body.quality_mode,
                allow_creative_escalate=body.allow_creative_escalate,
                enabled=body.enabled,
                poll_seconds=body.poll_seconds,
                auto_caption=body.auto_caption,
                caption_bank_id=body.caption_bank_id or "",
                caption_from_filename=body.caption_from_filename,
                winner=body.winner,
            )
        except (WorkflowError, ValueError) as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return _workflow_out(wf)

    @app.patch("/api/workflows/{workflow_id}", response_model=WorkflowOut)
    def update_workflow(workflow_id: str, body: WorkflowUpdateIn) -> WorkflowOut:
        existing = app.state.workflows.get(workflow_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="workflow not found")
        inbox_id = existing.inbox_destination_id if body.inbox_destination_id is None else body.inbox_destination_id
        output_id = existing.output_destination_id if body.output_destination_id is None else body.output_destination_id
        _require_distinct_workflow_folders(inbox_id, output_id)
        try:
            updated = app.state.workflows.update(
                workflow_id,
                name=body.name,
                inbox_destination_id=body.inbox_destination_id,
                output_destination_id=body.output_destination_id,
                count=body.count,
                quality_mode=body.quality_mode,
                allow_creative_escalate=body.allow_creative_escalate,
                enabled=body.enabled,
                poll_seconds=body.poll_seconds,
                auto_caption=body.auto_caption,
                caption_bank_id=body.caption_bank_id,
                caption_from_filename=body.caption_from_filename,
                winner=body.winner,
            )
        except (WorkflowError, ValueError) as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        if updated is None:
            raise HTTPException(status_code=404, detail="workflow not found")
        return _workflow_out(updated)

    @app.delete("/api/workflows/{workflow_id}", status_code=204)
    def delete_workflow(workflow_id: str) -> None:
        if not app.state.workflows.delete(workflow_id):
            raise HTTPException(status_code=404, detail="workflow not found")
        ledger_path = store._ws.workflow_ledger_path(workflow_id)
        try:
            os.remove(ledger_path)
        except OSError:
            pass

    @app.post("/api/workflows/{workflow_id}/run", response_model=WorkflowOut)
    def run_workflow(workflow_id: str) -> WorkflowOut:
        _require_drive()
        wf = app.state.workflows.get(workflow_id)
        if wf is None:
            raise HTTPException(status_code=404, detail="workflow not found")
        return _workflow_out(_run_workflow_tick(wf))

    @app.post("/api/workflows/{workflow_id}/cancel", response_model=WorkflowOut)
    def cancel_workflow(workflow_id: str) -> WorkflowOut:
        wf = app.state.workflows.get(workflow_id)
        if wf is None:
            raise HTTPException(status_code=404, detail="workflow not found")
        extra = list((wf.last_summary or {}).get("job_ids") or [])
        with app.state.workflow_tick_lock:
            ledger = Ledger(store._ws.workflow_ledger_path(wf.id))
            cancel_workflow_jobs(ledger, store, extra_job_ids=extra)
            summary = dict(wf.last_summary or {})
            summary["running"] = 0
            updated = app.state.workflows.update(
                wf.id,
                enabled=False,
                last_sweep_at=wf.last_sweep_at,
                last_summary=summary,
                touch_sweep=True,
            )
        return _workflow_out(updated or wf)

    @app.get("/api/caption-banks", response_model=list[CaptionBankFolderOut])
    def list_caption_banks() -> list[CaptionBankFolderOut]:
        return [_caption_folder_out(m) for m in app.state.captions.list_banks()]

    @app.post("/api/caption-banks", status_code=201, response_model=CaptionBankFolderOut)
    def create_caption_bank(body: CaptionFolderCreateIn) -> CaptionBankFolderOut:
        try:
            return _caption_folder_out(app.state.captions.create_bank(body.name))
        except CaptionError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @app.patch("/api/caption-banks/{bank_id}", response_model=CaptionBankFolderOut)
    def rename_caption_bank(bank_id: str, body: CaptionFolderCreateIn) -> CaptionBankFolderOut:
        try:
            meta = app.state.captions.rename_bank(bank_id, body.name)
        except CaptionError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        if meta is None:
            raise HTTPException(status_code=404, detail="caption folder not found")
        return _caption_folder_out(meta)

    @app.delete("/api/caption-banks/{bank_id}", status_code=204)
    def delete_caption_bank(bank_id: str) -> None:
        try:
            ok = app.state.captions.delete_bank(bank_id)
        except CaptionError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        if not ok:
            raise HTTPException(status_code=404, detail="caption folder not found")

    @app.get("/api/captions", response_model=CaptionBankOut)
    def list_captions(bank_id: str | None = None) -> CaptionBankOut:
        return _caption_bank_payload(app.state.captions, bank_id)

    @app.get("/api/captions/preview", response_model=CaptionPreviewOut)
    def preview_captions(n: int = 1, bank_id: str | None = None) -> CaptionPreviewOut:
        return CaptionPreviewOut(captions=app.state.captions.peek(max(0, n), bank_id=bank_id))

    @app.post("/api/captions", status_code=201, response_model=CaptionOut)
    def create_caption(body: CaptionCreateIn) -> CaptionOut:
        try:
            cap = app.state.captions.add(body.text, bank_id=body.bank_id)
        except CaptionError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return CaptionOut(id=cap.id, text=cap.text)

    @app.post("/api/captions/bulk", status_code=201, response_model=CaptionBankOut)
    def bulk_captions(body: CaptionBulkIn) -> CaptionBankOut:
        try:
            app.state.captions.add_many(split_caption_bank(body.raw), bank_id=body.bank_id)
        except CaptionError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return _caption_bank_payload(app.state.captions, body.bank_id)

    @app.patch("/api/captions/{caption_id}", response_model=CaptionOut)
    def update_caption(caption_id: str, body: CaptionCreateIn) -> CaptionOut:
        try:
            cap = app.state.captions.update(caption_id, body.text)
        except CaptionError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        if cap is None:
            raise HTTPException(status_code=404, detail="caption not found")
        return CaptionOut(id=cap.id, text=cap.text)

    @app.delete("/api/captions/{caption_id}", status_code=204)
    def delete_caption(caption_id: str) -> None:
        if not app.state.captions.delete(caption_id):
            raise HTTPException(status_code=404, detail="caption not found")

    @app.post("/api/captions/advance", response_model=CaptionBankOut)
    def advance_captions(body: CaptionAdvanceIn) -> CaptionBankOut:
        app.state.captions.advance(body.n, bank_id=body.bank_id)
        return _caption_bank_payload(app.state.captions, body.bank_id)

    @app.post("/api/drive/exports", status_code=201, response_model=ExportJobOut)
    def create_export(body: ExportCreateIn) -> ExportJobOut:
        _require_drive()
        dest = app.state.destinations.get(body.destination_id)
        if dest is None:
            raise HTTPException(status_code=404, detail="destination not found")
        refs = [
            VariantRef(source_id=v.source_id, index=v.index, caption=v.caption)
            for v in body.variants
        ]
        try:
            files = build_export_files(store, refs)
        except ExportError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        if body.consume_bank:
            app.state.captions.advance(len(files), bank_id=body.caption_bank_id)
        job = app.state.exports.create(destination_id=dest.id, folder_id=dest.folder_id, files=files)
        ExportRunner(_drive(), app.state.exports).start(job)
        return _export_job_out(job)

    @app.get("/api/drive/exports", response_model=list[DropPackOut])
    def list_exports() -> list[DropPackOut]:
        packs = build_drop_packs(
            app.state.exports.list(), app.state.destinations, store,
        )
        return [_drop_pack_out(p) for p in packs]

    @app.post("/api/drive/exports/split", status_code=201, response_model=SplitExportOut)
    def split_export(body: ExportSplitIn) -> SplitExportOut:
        """Partition one generate across Main/Trial/Growth. No re-render."""
        _require_drive()
        return execute_split_export(
            drive=_drive(),
            job_store=store,
            dest_store=app.state.destinations,
            export_store=app.state.exports,
            caption_store=app.state.captions,
            body=body,
        )

    @app.get("/api/drive/exports/{export_id}", response_model=ExportJobOut)
    def get_export(export_id: str) -> ExportJobOut:
        job = app.state.exports.get(export_id)
        if job is None:
            raise HTTPException(status_code=404, detail="export not found")
        return _export_job_out(job)

    @app.post("/api/drive/exports/{export_id}/retry", response_model=ExportJobOut)
    def retry_export(export_id: str) -> ExportJobOut:
        _require_drive()
        try:
            job = ExportRunner(_drive(), app.state.exports).retry_failed(export_id)
        except ExportError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e
        return _export_job_out(job)

    if enable_workflow_poller:
        stop = threading.Event()
        app.state.workflow_poller_stop = stop

        def _workflow_poll_delay() -> float:
            if auth_on and tenants is not None and hub is not None:
                secs: list[int] = []
                for ws_id in tenants.list_workspace_ids():
                    secs.extend(
                        w.poll_seconds for w in hub.bundle(ws_id).workflows.list() if w.enabled
                    )
                return float(min(secs)) if secs else 30.0
            enabled = [w.poll_seconds for w in app.state.workflows.list() if w.enabled]
            return float(min(enabled)) if enabled else 30.0

        def _poll_loop() -> None:
            while not stop.wait(timeout=_workflow_poll_delay()):
                try:
                    if auth_on and tenants is not None and hub is not None:
                        for ws_id in tenants.list_workspace_ids():
                            token = tenant_cv.set(hub.bundle(ws_id))
                            try:
                                for wf in app.state.workflows.list():
                                    if wf.enabled:
                                        _run_workflow_tick(wf)
                            finally:
                                tenant_cv.reset(token)
                    else:
                        for wf in app.state.workflows.list():
                            if wf.enabled:
                                _run_workflow_tick(wf)
                except Exception as exc:  # noqa: BLE001 — poller must not die on one sweep
                    print(f"workflow poller: {type(exc).__name__}: {exc}", flush=True)

        threading.Thread(target=_poll_loop, name="workflow-poller", daemon=True).start()

    register_creator_waitlist_routes(app, data_dir=data_dir, require_admin=_require_admin)

    register_billing_routes(
        app,
        tenants=tenants,
        auth_on=auth_on,
        store=store,
        billing_env=billing_env,
        gateway=billing_gateway,
        studio_origin=_login_origin,
        require_user=_require_user,
        admin_email=admin_email,
        is_admin=is_admin_email,
    )

    return app
