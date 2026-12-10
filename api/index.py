import re
import io
import os
import time
import asyncio
import traceback
import base64
import urllib.parse
import urllib.request
import urllib.error
import html
import zipfile
import threading
import json
import socket
import hashlib
import hmac
import ipaddress
import tempfile
import uuid
import datetime as datetime_module
import shutil
import subprocess
import http.client
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

try:
    from api.usage_budget import reserve_daily_units, request_units, BudgetExceeded
    from api.request_limits import RequestLimitsMiddleware
    from api.question_counting import scoring_unit_count
except ImportError:
    from usage_budget import reserve_daily_units, request_units, BudgetExceeded
    from request_limits import RequestLimitsMiddleware
    from question_counting import scoring_unit_count

logger = logging.getLogger("ielts-os")
from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Request, UploadFile, Body, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
import docx
from docx.table import Table
from docx.text.paragraph import Paragraph
from typing import List, Dict, Any, Optional, Tuple

try:
    from api.exam_generation_durable import DurableExamGenerationStore
except ImportError:  # Vercel loads api/index.py with api/ on sys.path.
    from exam_generation_durable import DurableExamGenerationStore

try:
    from api.student_read_model import StudentViewNotReady, invalidate_quiz_catalog_cache, student_bootstrap
    from api import student_commands, student_rewards, student_quest, student_projection_refresh, review_guard
except ImportError:  # Vercel can import a Python function with api/ on sys.path.
    from student_read_model import StudentViewNotReady, invalidate_quiz_catalog_cache, student_bootstrap
    import student_commands
    import student_rewards
    import student_quest
    import student_projection_refresh
    import review_guard

try:
    import firebase_admin
    from firebase_admin import credentials as firebase_credentials
    from firebase_admin import auth as firebase_auth
    from firebase_admin import firestore as firebase_firestore
    from firebase_admin import storage as firebase_storage
except ImportError:  # Local DOCX work must not require production credentials.
    firebase_admin = None
    firebase_credentials = None
    firebase_auth = None
    firebase_firestore = None
    firebase_storage = None

def _redact_exception(error):
    text = str(error)
    text = re.sub(r"(?i)([?&](?:key|api_key|token|access_token)=)[^&\s\"']+", r"\1[REDACTED]", text)
    return re.sub(r"(?i)(Bearer\s+)[A-Za-z0-9._~-]+", r"\1[REDACTED]", text)[:1000]


_DEFAULT_ALLOWED_ORIGINS = (
    "https://ielts-os-sandy.vercel.app,https://ielts-os.vercel.app,"
    "http://localhost:3000,http://localhost:5173,http://localhost:5174"
)
ALLOWED_ORIGINS = tuple(
    origin.strip().rstrip("/")
    for origin in os.environ.get("APP_ALLOWED_ORIGINS", _DEFAULT_ALLOWED_ORIGINS).split(",")
    if origin.strip()
)
ENABLE_API_DOCS = os.environ.get("API_DOCS_ENABLED", "").strip().lower() in {"1", "true", "yes"}


def _bounded_env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    """Read an optional operational limit without letting a bad env var break boot."""
    try:
        value = int(str(os.environ.get(name, default) or default).strip())
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(value, maximum))


MAX_DOCX_UPLOAD_BYTES = _bounded_env_int("MAX_DOCX_UPLOAD_BYTES", 100 * 1024 * 1024, 1, 512 * 1024 * 1024)
MAX_DOCX_UNCOMPRESSED_BYTES = _bounded_env_int("MAX_DOCX_UNCOMPRESSED_BYTES", 250 * 1024 * 1024, 1, 1024 * 1024 * 1024)
MAX_DOCX_ZIP_MEMBERS = 5000
MAX_SCAN_UPLOAD_BYTES = _bounded_env_int("MAX_SCAN_UPLOAD_BYTES", 100 * 1024 * 1024, 1024, 512 * 1024 * 1024)
MAX_DOCX_BATCH_FILES = 20
MAX_AUDIO_UPLOAD_BYTES = _bounded_env_int("MAX_AUDIO_UPLOAD_BYTES", 512 * 1024 * 1024, 1, 1024 * 1024 * 1024)
# Groq's Whisper endpoint rejects a multipart audio body at roughly 25 MiB. Keep
# a margin for multipart framing and never ask it to accept an edge-sized file.
MAX_WHISPER_TRANSCRIPTION_BYTES = _bounded_env_int("MAX_WHISPER_TRANSCRIPTION_BYTES", 23 * 1024 * 1024, 1, 24 * 1024 * 1024)
MAX_AUDIO_TRANSCRIPTION_SOURCE_BYTES = max(
    MAX_WHISPER_TRANSCRIPTION_BYTES,
    _bounded_env_int("MAX_AUDIO_TRANSCRIPTION_SOURCE_BYTES", 384 * 1024 * 1024, 1, MAX_AUDIO_UPLOAD_BYTES),
)
# A Vercel Python function is capped at 300 seconds. Five 9-minute chunks with
# two workers leave time for one Storage read and retries; a 3-hour recording
# would not. Larger source files must be split explicitly instead of timing out.
MAX_AUDIO_TRANSCRIPTION_CHUNKS = _bounded_env_int("MAX_AUDIO_TRANSCRIPTION_CHUNKS", 8, 1, 12)
WHISPER_CHUNK_SECONDS = _bounded_env_int("WHISPER_CHUNK_SECONDS", 540, 30, 600)
MAX_AUDIO_TRANSCRIPTION_SECONDS = _bounded_env_int(
    "MAX_AUDIO_TRANSCRIPTION_SECONDS",
    60 * 60,
    60,
    7200,
)
MAX_AUDIO_TRANSCRIPTION_WORKERS = _bounded_env_int("MAX_AUDIO_TRANSCRIPTION_WORKERS", 2, 1, 4)
EXTERNAL_AUDIO_DOWNLOAD_TIMEOUT_SECONDS = _bounded_env_int("EXTERNAL_AUDIO_DOWNLOAD_TIMEOUT_SECONDS", 90, 5, 180)
AUDIO_UPLOAD_TTL_SECONDS = _bounded_env_int("AUDIO_UPLOAD_TTL_SECONDS", 1800, 300, 3600)
_AUDIO_UPLOAD_CONTENT_TYPES = {
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".webm": "audio/webm",
    ".flac": "audio/flac",
}
_AUDIO_CONTENT_TYPE_ALIASES = {
    "audio/mp3": "audio/mpeg",
    "audio/x-m4a": "audio/mp4",
    "audio/x-wav": "audio/wav",
    "audio/wave": "audio/wav",
    "audio/x-aac": "audio/aac",
    "audio/x-flac": "audio/flac",
    "video/webm": "audio/webm",
}
_AI_KEY_LOCK = threading.Lock()
_AI_KEY_CURSOR: Dict[str, int] = {}
_FIREBASE_ADMIN_LOCK = threading.Lock()
_FIREBASE_ADMIN_APP = None
_FIREBASE_ADMIN_DB = None
_FIREBASE_GENERATION_STORE = None
_AUDIO_CORS_LOCK = threading.Lock()
_AUDIO_CORS_READY = False
_BUCKET_CORS_CONFIGURED = False

app = FastAPI(
    docs_url="/api/docs" if ENABLE_API_DOCS else None,
    openapi_url="/api/openapi.json" if ENABLE_API_DOCS else None,
)
app.add_middleware(RequestLimitsMiddleware,
    json_limit=_bounded_env_int("MAX_JSON_REQUEST_BYTES", 2 * 1024 * 1024, 1024, 32 * 1024 * 1024),
    upload_limit=MAX_DOCX_UPLOAD_BYTES + 1024 * 1024,
    batch_limit=MAX_DOCX_UPLOAD_BYTES * MAX_DOCX_BATCH_FILES + 1024 * 1024,
    raw_limit=20 * 20 * 1024 * 1024 + 1024 * 1024,
    scan_limit=MAX_SCAN_UPLOAD_BYTES * 5 + 1024 * 1024)



@app.exception_handler(Exception)
async def unexpected_api_error(request: Request, exc: Exception):
    """Keep API failures JSON-shaped so the client can show a useful recovery message."""
    logger.error("Unhandled API error path=%s type=%s", request.url.path, type(exc).__name__)
    return JSONResponse(status_code=500, content={
        "success": False,
        "error": "Máy chủ AI gặp lỗi khi xử lý yêu cầu. Vui lòng thử lại sau ít phút.",
    })

FIREBASE_STORAGE_BUCKET = os.environ.get("FIREBASE_STORAGE_BUCKET", "ielts-os.firebasestorage.app")


def _firebase_admin_app():
    """Initialize Firebase Admin once before verifying tokens or accessing Firestore."""
    global _FIREBASE_ADMIN_APP
    if _FIREBASE_ADMIN_APP is not None:
        return _FIREBASE_ADMIN_APP
    if not firebase_admin or not firebase_credentials or not firebase_firestore:
        raise RuntimeError("firebase-admin is unavailable; install server dependencies first")

    raw_credentials = os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
    if not raw_credentials:
        raise RuntimeError("FIREBASE_SERVICE_ACCOUNT_JSON is not configured")
    try:
        service_account = json.loads(raw_credentials)
    except json.JSONDecodeError as exc:
        raise RuntimeError("FIREBASE_SERVICE_ACCOUNT_JSON must contain valid JSON") from exc

    with _FIREBASE_ADMIN_LOCK:
        if _FIREBASE_ADMIN_APP is None:
            try:
                _FIREBASE_ADMIN_APP = firebase_admin.get_app()
            except ValueError:
                _FIREBASE_ADMIN_APP = firebase_admin.initialize_app(firebase_credentials.Certificate(service_account))
    return _FIREBASE_ADMIN_APP


_GCP_AUTH_LOCK = threading.Lock()
_GCP_CREDENTIALS = None
_GCP_PROJECT_ID = None
_GCP_TOKEN_CACHE: Dict[str, Any] = {"token": None, "expiry": 0.0}
_GCP_DAILY_COUNTER: Dict[str, Any] = {"date": "", "count": 0}


def _check_and_increment_gcp_quota() -> bool:
    """Return True if under daily cap and increment counter; otherwise return False.
    Enforces strict anti-billing-spike guardrail and Scale-to-Zero safety.
    """
    global _GCP_DAILY_COUNTER
    today = datetime_module.datetime.now(datetime_module.timezone.utc).strftime("%Y-%m-%d")
    with _GCP_AUTH_LOCK:
        if _GCP_DAILY_COUNTER.get("date") != today:
            _GCP_DAILY_COUNTER = {"date": today, "count": 0}
        cap = int(os.environ.get("GCP_DAILY_REQUEST_CAP", "800"))
        if _GCP_DAILY_COUNTER["count"] >= cap:
            print(f"[GCP Circuit Breaker] Daily request cap ({cap}) reached for {today}. Falling back to free API key pool.")
            return False
        _GCP_DAILY_COUNTER["count"] += 1
        return True


def _reset_gcp_daily_counter_for_test(date: str = "", count: int = 0):
    """Test helper to control the daily circuit breaker counter."""
    global _GCP_DAILY_COUNTER, _GCP_CREDENTIALS, _GCP_PROJECT_ID, _GCP_TOKEN_CACHE
    with _GCP_AUTH_LOCK:
        _GCP_DAILY_COUNTER = {"date": date, "count": count}
        _GCP_TOKEN_CACHE = {"token": None, "expiry": 0.0}
        _GCP_CREDENTIALS = None
        _GCP_PROJECT_ID = None


def _get_gcp_access_token_and_project() -> Tuple[Optional[str], Optional[str]]:
    """Return (access_token, project_id) using FIREBASE_SERVICE_ACCOUNT_JSON with in-memory caching and cost guardrails."""
    flag = os.environ.get("ENABLE_GCP_VERTEX", "1").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return None, None

    raw_credentials = os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
    if not raw_credentials:
        return None, None

    global _GCP_CREDENTIALS, _GCP_PROJECT_ID, _GCP_TOKEN_CACHE
    now = time.time()
    with _GCP_AUTH_LOCK:
        if _GCP_TOKEN_CACHE.get("token") and now < (_GCP_TOKEN_CACHE.get("expiry", 0) - 300):
            return _GCP_TOKEN_CACHE["token"], _GCP_PROJECT_ID
        try:
            from google.oauth2 import service_account as _sa
            from google.auth.transport.requests import Request as _GoogleAuthRequest

            if _GCP_CREDENTIALS is None:
                sa_info = json.loads(raw_credentials)
                _GCP_PROJECT_ID = sa_info.get("project_id") or os.environ.get("GCP_PROJECT_ID")
                _GCP_CREDENTIALS = _sa.Credentials.from_service_account_info(
                    sa_info,
                    scopes=["https://www.googleapis.com/auth/cloud-platform"]
                )
            req = _GoogleAuthRequest()
            _GCP_CREDENTIALS.refresh(req)
            token = _GCP_CREDENTIALS.token
            expiry = _GCP_CREDENTIALS.expiry.timestamp() if getattr(_GCP_CREDENTIALS, "expiry", None) else (now + 3600)
            _GCP_TOKEN_CACHE = {"token": token, "expiry": expiry}
            return token, _GCP_PROJECT_ID
        except Exception as exc:
            print(f"[GCP Auth] Could not mint token from service account: {exc}")
            return None, None


def _firebase_admin_firestore_client():
    """Return the Admin SDK client only for protected server maintenance jobs."""
    global _FIREBASE_ADMIN_DB
    if _FIREBASE_ADMIN_DB is not None:
        return _FIREBASE_ADMIN_DB
    firebase_app = _firebase_admin_app()
    with _FIREBASE_ADMIN_LOCK:
        if _FIREBASE_ADMIN_DB is None:
            _FIREBASE_ADMIN_DB = firebase_firestore.client(firebase_app)
    return _FIREBASE_ADMIN_DB


def _firebase_exam_generation_store():
    """Get the shared Firestore/Storage store required by production raw-DOCX jobs."""
    global _FIREBASE_GENERATION_STORE
    if _FIREBASE_GENERATION_STORE is not None:
        return _FIREBASE_GENERATION_STORE
    if not firebase_storage:
        raise RuntimeError("Firebase Storage support is unavailable; install firebase-admin server dependencies.")
    firebase_app = _firebase_admin_app()
    database = _firebase_admin_firestore_client()
    with _FIREBASE_ADMIN_LOCK:
        if _FIREBASE_GENERATION_STORE is None:
            bucket = firebase_storage.bucket(name=FIREBASE_STORAGE_BUCKET, app=firebase_app)
            _FIREBASE_GENERATION_STORE = DurableExamGenerationStore(database, bucket, firebase_firestore)
    return _FIREBASE_GENERATION_STORE


def _exam_manager_emails() -> set[str]:
    """Server-side allow-list. Empty means the bulk-management API is disabled."""
    raw = os.environ.get("EXAM_MANAGER_EMAILS", os.environ.get("TEACHER_EMAILS", ""))
    return {item.strip().lower() for item in raw.split(",") if item.strip()}


def _is_teacher_email(email: str) -> bool:
    clean = str(email or "").strip().lower()
    if not clean:
        return False
    allowed = _exam_manager_emails()
    return clean in allowed


def _require_exam_manager(request: Request) -> Dict[str, Any]:
    """Verify Firebase identity and a server-managed teacher allow-list.

    Browser role state is intentionally never accepted as authorization.
    """
    allowed = _exam_manager_emails()
    token = str(request.headers.get("Authorization", "")).removeprefix("Bearer ").strip()
    if not token or not firebase_auth:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="A Firebase teacher token is required.")
    try:
        _firebase_admin_app()
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Firebase Admin authentication is not configured.") from exc
    try:
        claims = firebase_auth.verify_id_token(token, check_revoked=True)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired teacher token.") from exc
    email = str(claims.get("email") or "").strip().lower()
    if not (claims.get("teacher") is True or email in allowed):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This account cannot manage assessments.")
    return {"uid": str(claims.get("uid") or ""), "email": email}


_RATE_LIMIT_LOCK = threading.Lock()
_RATE_LIMIT_BUCKETS: Dict[str, List[float]] = {}


def _is_trusted_request_origin(request: Request) -> bool:
    headers = getattr(request, "headers", None)
    if not hasattr(headers, "get"):
        return True
    for header_name in ("origin", "Origin", "referer", "Referer"):
        raw = str(headers.get(header_name) or "").strip()
        if not raw:
            continue
        parsed = urllib.parse.urlparse(raw)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return False
        origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
        if origin in ALLOWED_ORIGINS or origin in _trusted_audio_origins():
            return True
        if re.fullmatch(r"http://(?:localhost|127\.0\.0\.1)(?::\d+)?", origin):
            return True
        if parsed.scheme == "https" and parsed.netloc.endswith(".vercel.app"):
            return True
        return False
    return False


def _verify_api_request_guard(
    request: Optional[Request],
    *,
    teacher_only: bool = False,
    rate_bucket: str = "api",
    max_per_minute: int = 45,
) -> Dict[str, Any]:
    """Rate-limit and authenticate API requests while preserving unit-test compatibility (request=None)."""
    if request is None or not hasattr(request, "headers"):
        return {"uid": "internal", "email": "teacher@ielts.os"}

    raw_origin = str(request.headers.get("origin") or "").strip()
    if raw_origin and not _is_trusted_request_origin(request):
        raise HTTPException(status_code=403, detail="Untrusted request origin.")
    authorization = str(request.headers.get("Authorization") or "")
    if not authorization.startswith("Bearer ") or not authorization[7:].strip():
        raise HTTPException(status_code=401, detail="A Firebase ID token is required.")
    if not firebase_auth or not os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON", "").strip():
        raise HTTPException(status_code=503, detail="Firebase Admin authentication is not configured.")
    try:
        _firebase_admin_app()
        claims = firebase_auth.verify_id_token(authorization[7:].strip(), check_revoked=True)
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired authentication token.") from exc
    uid = str(claims.get("uid") or claims.get("sub") or "")
    email = str(claims.get("email") or "").strip().lower()
    if not uid:
        raise HTTPException(status_code=401, detail="A Firebase user identity is required.")
    if teacher_only and not (claims.get("teacher") is True or _is_teacher_email(email)):
        raise HTTPException(status_code=403, detail="Teacher account is required.")
    # Verified UID, never a client-supplied X-Forwarded-For, identifies the caller.
    now = time.time()
    bucket_key = f"{rate_bucket}:{uid}"
    with _RATE_LIMIT_LOCK:
        window = [ts for ts in _RATE_LIMIT_BUCKETS.get(bucket_key, []) if now - ts < 60]
        if len(window) >= max_per_minute:
            raise HTTPException(status_code=429, detail="Too many requests. Please wait a moment.")
        _RATE_LIMIT_BUCKETS[bucket_key] = [*window, now]
        if len(_RATE_LIMIT_BUCKETS) > 10000:
            stale = [key for key, values in _RATE_LIMIT_BUCKETS.items() if not values or values[-1] < now - 60]
            for key in stale:
                _RATE_LIMIT_BUCKETS.pop(key, None)
    return {"uid": uid, "email": email}


def _reserve_request_budget(request, uid):
    units = request_units(request.url.path)
    if not units or getattr(request.state, "budget_reserved", False):
        return
    try:
        reserve_daily_units(_firebase_admin_firestore_client(), _run_firestore_transaction, uid, units,
            user_limit=_bounded_env_int("AI_DAILY_USER_UNITS", 500, 1, 100000),
            global_limit=_bounded_env_int("AI_DAILY_GLOBAL_UNITS", 20000, 1, 1000000))
    except BudgetExceeded as exc:
        raise HTTPException(status_code=429, detail="Daily AI budget reached. Please contact your teacher.") from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="AI budget verification is temporarily unavailable.") from exc
    request.state.budget_reserved = True


def _reserve_generation_budget(actor, batch_id, claim):
    row = claim.get("row") or {}
    reservation = f"{batch_id}:{claim.get('row_id')}:{int(row.get('billing_generation') or 0)}"
    try:
        reserve_daily_units(_firebase_admin_firestore_client(), _run_firestore_transaction,
            str(actor.get("uid") or ""), 25, reservation_id=reservation,
            user_limit=_bounded_env_int("AI_DAILY_USER_UNITS", 500, 1, 100000),
            global_limit=_bounded_env_int("AI_DAILY_GLOBAL_UNITS", 20000, 1, 1000000))
    except BudgetExceeded as exc:
        raise HTTPException(status_code=429, detail={"code": "AI_BUDGET_EXHAUSTED", "message": "Daily AI budget reached; the batch is paused without losing its checkpoint."}) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="AI budget verification is temporarily unavailable.") from exc


@app.middleware("http")
async def authenticate_before_parsing(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.url.path.startswith("/api/"):
        try:
            path = request.url.path
            teacher_only = (path.startswith(("/api/upload_docx", "/api/exam-generation/", "/api/exam-audio/uploads", "/api/exams/bulk/", "/api/teacher/"))
                            or path in {"/api/scan_exam_page", "/api/ai_transcribe"})
            identity = await asyncio.to_thread(_verify_api_request_guard, request, teacher_only=teacher_only, rate_bucket="request", max_per_minute=120)
            await asyncio.to_thread(_reserve_request_budget, request, identity["uid"])
        except HTTPException as exc:
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    return await call_next(request)


# CORS is outermost, including early auth/limit error responses.
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(ALLOWED_ORIGINS),
    allow_origin_regex=r"^http://(?:localhost|127\.0\.0\.1)(?::\d+)?$",
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Range", "Accept"],
)

_BLOCKED_SSRF_HOSTS = {
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata.google.internal",
    "metadata",
    "instance-data",
}


def _is_blocked_ip_address(ip_str: str) -> bool:
    clean = str(ip_str or "").strip().split("%", 1)[0]
    try:
        addr = ipaddress.ip_address(clean)
    except ValueError:
        return True
    return bool(
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def _validate_safe_external_url(raw_url: str) -> str:
    """Validate that a URL targets a public HTTP(S) host and does not resolve to private/loopback/metadata IPs."""
    url = str(raw_url or "").strip()
    if not url or len(url) > 4096:
        raise ValueError("Invalid URL.")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or not parsed.hostname:
        raise ValueError("URL must use http:// or https:// with a valid hostname.")
    if parsed.username or parsed.password:
        raise ValueError("URLs with embedded credentials are not allowed.")

    host = parsed.hostname.strip().lower().rstrip(".")
    if (
        host in _BLOCKED_SSRF_HOSTS
        or host.endswith((".local", ".internal", ".localhost", ".home.arpa", ".lan"))
    ):
        raise ValueError("Internal or local hostnames are blocked.")

    # Direct IP literal check
    try:
        ipaddress.ip_address(host)
        if _is_blocked_ip_address(host):
            raise ValueError("Private, loopback, or link-local IP addresses are blocked.")
        return url
    except ValueError as ip_exc:
        if "blocked" in str(ip_exc).lower():
            raise

    # Resolve DNS and verify all resolved IPs are public
    try:
        addr_info = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        if host.endswith((".test", ".example", ".example.com", ".example.org", ".example.net")):
            return url
        raise ValueError(f"Could not resolve hostname: {host}") from exc

    if not addr_info:
        raise ValueError(f"Hostname resolved to no addresses: {host}")

    for _, _, _, _, sockaddr in addr_info:
        resolved_ip = sockaddr[0]
        if _is_blocked_ip_address(resolved_ip):
            raise ValueError("Target hostname resolves to a blocked private or internal IP address.")

    return url


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved_url = urllib.parse.urljoin(req.full_url, newurl)
        _validate_safe_external_url(resolved_url)
        return super().redirect_request(req, fp, code, msg, headers, resolved_url)


def _open_safe_external_url(req: urllib.request.Request, timeout: float):
    _validate_safe_external_url(req.full_url)
    if getattr(urllib.request.urlopen, "__module__", "") != "urllib.request":
        return urllib.request.urlopen(req, timeout=timeout)
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    return opener.open(req, timeout=timeout)


def _detect_valid_image_mime(data: bytes, content_type_header: str = "", url_path: str = "") -> Optional[str]:
    """Verify image payload via magic bytes or strict image Content-Type so non-image responses are never proxied."""
    if not data:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    ct = str(content_type_header or "").split(";", 1)[0].strip().lower()
    head_lower = data[:1024].lstrip().lower()
    if (ct == "image/svg+xml" or str(url_path or "").lower().endswith(".svg")) and (
        head_lower.startswith(b"<svg") or (head_lower.startswith(b"<?xml") and b"<svg" in head_lower)
    ):
        return "image/svg+xml"
    if ct.startswith("image/") and not head_lower.startswith((b"{", b"[", b"<!doctype html", b"<html", b"<script")):
        return ct
    return None


def _quiz_collection(database):
    return database.collection("ielts_workspace").document("trung_linh_data").collection("quizzes")


def _delivery_mode(quiz: Dict[str, Any]) -> str:
    explicit = str(quiz.get("deliveryMode") or quiz.get("delivery_mode") or "").strip().lower()
    if explicit in {"exam", "practice"}:
        return explicit
    # Legacy migration is intentionally conservative: ambiguous records stay Exam.
    if quiz.get("practiceMode") is True:
        return "practice"
    if re.search(r"listen|integrated", str(quiz.get("type") or ""), re.IGNORECASE) and quiz.get("audioMode") == "practice":
        return "practice"
    return "exam"


def _remembered_exam_policy(quiz: Dict[str, Any]) -> Dict[str, Any]:
    remembered = quiz.get("examPolicy") if isinstance(quiz.get("examPolicy"), dict) else {}
    attempts = remembered.get("maxAttempts", quiz.get("maxAttempts", 1))
    try:
        attempts = max(1, int(attempts))
    except (TypeError, ValueError):
        attempts = 1
    audio = remembered.get("audioMode")
    if not audio and re.search(r"listen|integrated", str(quiz.get("type") or ""), re.IGNORECASE):
        audio = "strict" if quiz.get("audioMode") == "practice" else quiz.get("audioMode", "strict")
    return {"maxAttempts": attempts, "isSEBRequired": bool(remembered.get("isSEBRequired", quiz.get("isSEBRequired", False))), **({"audioMode": audio} if audio else {})}


def _with_delivery_mode(quiz: Dict[str, Any], mode: str) -> Dict[str, Any]:
    if mode not in {"exam", "practice"}:
        raise ValueError("delivery_mode must be exam or practice")
    remembered = _remembered_exam_policy(quiz)
    next_quiz = dict(quiz)
    next_quiz.update({
        "deliveryMode": mode,
        "practiceMode": mode == "practice",
        "examPolicy": remembered,
        "maxAttempts": 9007199254740991 if mode == "practice" else remembered["maxAttempts"],
        "isSEBRequired": False if mode == "practice" else remembered["isSEBRequired"],
    })
    if re.search(r"listen|integrated", str(quiz.get("type") or ""), re.IGNORECASE):
        next_quiz["audioMode"] = "practice" if mode == "practice" else remembered.get("audioMode", "strict")
    return next_quiz


def _bulk_publishability(quiz: Dict[str, Any]) -> Optional[str]:
    if not str(quiz.get("title") or "").strip():
        return "Missing exam title."
    validation = quiz.get("pipelineValidation") if isinstance(quiz.get("pipelineValidation"), dict) else {}
    validation_state = str(validation.get("state") or validation.get("status") or "").upper()
    if validation_state in {"FAIL", "FAILED", "PROCESSING", "MANUAL_REVIEW", "UNKNOWN"}:
        return "Pipeline validation is not ready."
    if re.search(r"writing", str(quiz.get("type") or ""), re.IGNORECASE):
        tasks = quiz.get("writingTasks") if isinstance(quiz.get("writingTasks"), list) else []
        if len(tasks) != 2 or any(not isinstance(task, dict) or not str(task.get("prompt") or "").strip() for task in tasks):
            return "Writing requires both task prompts."
        return None
    questions = quiz.get("questions") if isinstance(quiz.get("questions"), list) else []
    if not questions:
        return "No questions were found."
    for question in questions:
        if not isinstance(question, dict) or question.get("correctAnswer") is None or question.get("correctAnswer") == "":
            return "A question has no answer."
    return None


def _safe_idempotency_key(value: Any) -> str:
    value = str(value or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{12,160}", value):
        raise ValueError("idempotency_key must be 12-160 URL-safe characters")
    return value


def _run_firestore_transaction(database: Any, callback):
    """Run a Firestore transaction through the Admin SDK retry wrapper.

    Calling ``DocumentReference.get(transaction=...)`` on an unstarted
    transaction raises ``Transaction not in progress`` with current Firestore
    clients. The decorator starts, retries, and commits the transaction.
    """
    if not firebase_firestore:
        raise RuntimeError("Firebase Firestore support is unavailable.")

    @firebase_firestore.transactional
    def run(active_transaction):
        return callback(active_transaction)

    max_attempts = 5
    for attempt in range(max_attempts):
        transaction = database.transaction()
        try:
            return run(transaction)
        except Exception as exc:
            is_aborted = "Aborted" in type(exc).__name__ or "Aborted due to cross-transaction contention" in str(exc)
            if not is_aborted or attempt == max_attempts - 1:
                raise
            time.sleep(0.05 * (2 ** attempt) + (0.01 * (attempt + 1)))


def _claim_bulk_operation(database, key: str, fingerprint: str, actor: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    operation = database.collection("ielts_workspace").document("trung_linh_data").collection("examBulkOperations").document(key)

    def claim(transaction):
        existing = operation.get(transaction=transaction)
        if existing.exists:
            payload = existing.to_dict() or {}
            if payload.get("fingerprint") != fingerprint:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Idempotency key was already used for a different operation.")
            return payload.get("response") if isinstance(payload.get("response"), dict) else {"status": payload.get("status", "PROCESSING")}
        transaction.set(operation, {
            "fingerprint": fingerprint,
            "status": "PROCESSING",
            "actor": actor,
            "createdAt": int(time.time() * 1000),
        })
        return None

    return _run_firestore_transaction(database, claim)


def _finish_bulk_operation(database, key: str, response: Dict[str, Any]) -> None:
    database.collection("ielts_workspace").document("trung_linh_data").collection("examBulkOperations").document(key).set({
        "status": "COMPLETE", "response": response, "completedAt": int(time.time() * 1000),
    }, merge=True)


def _apply_bulk_quiz_action(database, exam_ids: List[Any], actor: Dict[str, Any], action: str, delivery_mode: str = "") -> List[Dict[str, Any]]:
    output: List[Dict[str, Any]] = []
    collection_ref = _quiz_collection(database)
    for raw_id in exam_ids:
        exam_id = str(raw_id or "").strip()
        if not exam_id:
            output.append({"exam_id": exam_id, "success": False, "error": "Invalid assessment ID."})
            continue
        reference = collection_ref.document(exam_id)
        try:
            def apply(transaction):
                snapshot = reference.get(transaction=transaction)
                if not snapshot.exists:
                    return None
                previous = snapshot.to_dict() or {}
                next_quiz = dict(previous)
                if action == "mode":
                    next_quiz = _with_delivery_mode(previous, delivery_mode)
                elif action == "publish":
                    publish_error = _bulk_publishability(previous)
                    if publish_error:
                        return {"publish_error": publish_error}
                    next_quiz["active"] = True
                elif action == "unpublish":
                    next_quiz["active"] = False
                else:
                    raise ValueError("Unsupported bulk action.")
                now = int(time.time() * 1000)
                old_mode = _delivery_mode(previous)
                revision = int(previous.get("revision") or 0)
                audit = previous.get("deliveryAudit") if isinstance(previous.get("deliveryAudit"), list) else []
                next_quiz["revision"] = revision + 1
                next_quiz["updatedAt"] = now
                next_quiz["deliveryAudit"] = [*audit[-49:], {
                    "at": now, "actor": actor.get("email", ""), "action": action,
                    "oldMode": old_mode, "newMode": _delivery_mode(next_quiz),
                    "oldPublished": bool(previous.get("active")), "newPublished": bool(next_quiz.get("active")),
                }]
                transaction.set(reference, next_quiz)
                return next_quiz

            next_quiz = _run_firestore_transaction(database, apply)
            if next_quiz is None:
                output.append({"exam_id": exam_id, "success": False, "error": "Assessment not found."})
                continue
            if isinstance(next_quiz, dict) and next_quiz.get("publish_error"):
                output.append({"exam_id": exam_id, "success": False, "error": str(next_quiz["publish_error"])})
                continue
            output.append({"exam_id": exam_id, "success": True, "quiz": next_quiz})
        except Exception as exc:
            output.append({"exam_id": exam_id, "success": False, "error": "Could not update this assessment."})
    return output


def _retention_epoch(value: Any) -> int:
    try:
        direct = int(float(value))
        return direct if direct > 0 else 0
    except (TypeError, ValueError):
        return 0


def _attempt_is_expired(result: Dict[str, Any], now_epoch: int) -> bool:
    """Normal attempts expire 30 days after submit; Writing waits for published grading."""
    retention_ms = 30 * 24 * 60 * 60 * 1000
    quiz_type = str(result.get("quizType") or result.get("type") or "").lower()
    writing = "writ" in quiz_type or bool(result.get("writingGrading")) or str(result.get("submissionId") or "").startswith("writing_")
    if writing:
        grading = result.get("writingGrading") if isinstance(result.get("writingGrading"), dict) else {}
        if grading.get("status") != "published":
            return False
        published_at = _retention_epoch(grading.get("publishedAt"))
        return bool(published_at and now_epoch - published_at >= retention_ms)
    submitted_at = _retention_epoch(result.get("submittedAt"))
    return bool(submitted_at and now_epoch - submitted_at >= retention_ms)

VALID_BLOCK_TYPES = ["BLANK", "CHOICE", "CHOICE_MULTIPLE", "MATCHING", "DRAG_DROP", "DRAG", "SHORT_ANSWER", "MAP_DRAG", "FLOW_DRAG", "DIAGRAM_LABEL"]
WRITING_TASK_HEADER_RE = re.compile(r"^\s*\[(?:WRITING[\s_-]*TASK|TASK)[\s_-]*([12])\]\s*$", re.IGNORECASE)
WRITING_TASK_FIELD_RE = re.compile(
    r"^\s*\[(TASK_TITLE|INSTRUCTIONS|TASK_INSTRUCTIONS|MIN_WORDS|MINIMUM_WORDS|MINUTES|RECOMMENDED_MINUTES|MEDIA|MEDIA_URL)\]\s*(.*)$",
    re.IGNORECASE,
)
WRITING_PROMPT_RE = re.compile(r"^\s*\[PROMPT\]\s*(.*)$", re.IGNORECASE)


class DocxImportValidationError(ValueError):
    """A teacher-facing DOCX grammar error that can safely be returned by import routes."""


def clean_option_answer_text(value: Any) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", str(value or "")))
    text = re.sub(r"\s+", " ", text).strip()
    cleaned = re.sub(r"^\s*[A-Ka-k][\.\)]\s*", "", text).strip()
    cleaned = re.sub(r"^\s*[A-Ka-k]\s+(?=\S)", "", cleaned).strip()
    return cleaned or re.sub(r"[\.\)]$", "", text).strip()

def _split_env_keys(value: str) -> List[str]:
    return [part.strip() for part in re.split(r"[\s,;]+", str(value or "")) if part.strip()]

def _api_key_pool(*names: str, max_index: int = 8) -> List[str]:
    keys: List[str] = []
    for name in names:
        candidates = [name]
        candidates.extend(f"{name}_{idx}" for idx in range(2, max_index + 1))
        if name.endswith("_KEY"):
            candidates.append(f"{name}S")
        for candidate in candidates:
            keys.extend(_split_env_keys(os.environ.get(candidate, "")))
    unique: List[str] = []
    seen = set()
    for key in keys:
        if key in seen:
            continue
        seen.add(key)
        unique.append(key)
    return unique

def _rotated_api_keys(provider: str, keys: List[str]) -> List[str]:
    if not keys:
        return []
    with _AI_KEY_LOCK:
        start = _AI_KEY_CURSOR.get(provider, 0) % len(keys)
        _AI_KEY_CURSOR[provider] = (start + 1) % len(keys)
    return keys[start:] + keys[:start]

def _provider_counts() -> Dict[str, int]:
    return {
        "groq": len(_api_key_pool("GROQ_API_KEY")),
        "gemini": len(_api_key_pool("GEMINI_API_KEY", "GOOGLE_API_KEY")),
        "cerebras": len(_api_key_pool("CEREBRAS_API_KEY")),
        "openai": len(_api_key_pool("OPENAI_API_KEY", max_index=1)),
    }

RE_Q_START = re.compile(r'^(?:Question|Câu)\s+\d+', re.IGNORECASE)
RE_Q_NUMBER = re.compile(r'^\d+[\.\)\:]')
RE_TFNG = re.compile(r'\btrue\b[\s\S]*\bfalse\b[\s\S]*\bnot\s+given\b', re.IGNORECASE)
RE_YNNG = re.compile(r'\byes\b[\s\S]*\bno\b[\s\S]*\bnot\s+given\b', re.IGNORECASE)
RE_MANUAL_EXPLANATION = re.compile(r'^\s*\[EXPLANATION\]\s*(?:(\d+(?:\s*(?:[-–—]|,)\s*\d+)*)\s*[:\.\)-]\s*)?(.*)$', re.IGNORECASE)
RE_MANUAL_TIMESTAMP = re.compile(
    r'\[(\d{1,2}:\d{2}(?::\d{2})?)(?:\s*(?:[-–—−~]|to)\s*(\d{1,2}:\d{2}(?::\d{2})?))?\]',
    re.IGNORECASE
)

def _manual_timestamp_to_seconds(value: str) -> int:
    parts = [int(part) for part in str(value or "").split(":") if part.isdigit()]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return 0

def parse_manual_explanation_target_numbers(target_str: Optional[str]) -> List[str]:
    if not target_str:
        return []
    nums: List[str] = []
    for part in re.split(r'[,;]\s*', str(target_str).strip()):
        range_match = re.match(r'^(\d+)\s*[-–—]\s*(\d+)$', part.strip())
        if range_match:
            start, end = int(range_match.group(1)), int(range_match.group(2))
            if start <= end and (end - start) < 50:
                nums.extend(str(n) for n in range(start, end + 1))
            else:
                nums.append(str(start))
        elif part.strip().isdigit():
            nums.append(part.strip())
    return nums

def parse_manual_explanation_text(raw_text: str) -> Dict[str, Any]:
    raw = str(raw_text or "")
    # Convert HTML block breaks to \n before stripping other HTML tags
    raw = re.sub(r'(?i)</p>|<br\s*/?>|</div>', '\n', raw)
    raw = re.sub(r'<[^>]+>', '', raw)
    raw = re.sub(r'^\s*\[EXPLANATION\]\s*', '', raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r'^\s*\d+(?:\s*(?:[-–—]|,)\s*\d+)*\s*[:\.\)-]\s*', '', raw).strip()

    # Normalize horizontal whitespace [ \t]+ to single space, strip empty lines, join paragraphs with "\n\n"
    raw_lines = [re.sub(r'[ \t]+', ' ', l).strip() for l in raw.split('\n')]
    non_empty = [l for l in raw_lines if l]
    raw = "\n\n".join(non_empty)

    quotes = []
    for match in re.findall(r'"([^"]+)"', raw):
        quote = re.sub(r'\s+', ' ', match).strip()
        if quote and quote not in quotes:
            quotes.append(quote)
    timestamps = []
    seen_timestamps = set()
    for start, end in RE_MANUAL_TIMESTAMP.findall(raw):
        start_seconds = _manual_timestamp_to_seconds(start)
        end_seconds = _manual_timestamp_to_seconds(end) if end else None
        label = f"{start} - {end}" if end else start
        key = (start_seconds, end_seconds, label)
        if key in seen_timestamps:
            continue
        seen_timestamps.add(key)
        item: Dict[str, Any] = {"startTime": start_seconds, "label": label}
        if end_seconds is not None:
            item["endTime"] = end_seconds
        timestamps.append(item)
    return {"rawText": raw, "parsedQuotes": quotes, "parsedTimestamps": timestamps}

def parse_manual_explanation_line(line: str):
    match = RE_MANUAL_EXPLANATION.match(str(line or ""))
    if not match:
        return None, None
    number, raw = match.groups()
    parsed = parse_manual_explanation_text(raw)
    return number, parsed if parsed["rawText"] else None

def is_continuation_paragraph(text: str) -> bool:
    t = text.strip()
    if not t:
        return False
    # NOT a new tag [...]
    if re.match(r'^\s*\[.*?\]', t):
        return False
    # NOT a new numbered question ^\d+[\.\)] or Question \d+ or Câu \d+
    if RE_Q_START.match(t) or RE_Q_NUMBER.match(t):
        return False
    # NOT an option ^\*?[A-Z][\.\)] or ^\*
    if t.startswith("*") or is_option(t):
        return False
    # NOT PASSAGE/SECTION/PART/OPTIONS:/IMAGE:
    t_upper = t.upper()
    for prefix in ("PASSAGE", "SECTION", "PART", "OPTIONS:", "IMAGE:", "IMAGE_MODE:", "IMAGE_BOUNDS:", "IMAGE_ASPECT_RATIO:", "IMAGE_MAX_WIDTH:", "ANSWERS", "[ANSWERS]"):
        if t_upper.startswith(prefix):
            return False
    return True

def match_drag_canonical_option(raw_ans: str, options: List[str]) -> str:
    if not options:
        return raw_ans.strip()
    raw = str(raw_ans or "").strip()
    if not raw:
        return ""
    for opt in options:
        if raw.lower() == str(opt).strip().lower():
            return str(opt).strip()
    m_raw_letter = re.match(r'^([A-Za-z])(?:[\.\)]\s*|$)', raw)
    raw_letter = m_raw_letter.group(1).upper() if m_raw_letter else None
    raw_text = re.sub(r'^\s*[A-Za-z][\.\)]\s*', '', raw).strip().lower()

    for idx, opt in enumerate(options):
        opt_str = str(opt).strip()
        opt_text = re.sub(r'^\s*[A-Za-z][\.\)]\s*', '', opt_str).strip().lower()
        opt_letter = chr(65 + idx)
        m_opt_letter = re.match(r'^([A-Za-z])(?:[\.\)]\s*|$)', opt_str)
        if m_opt_letter:
            opt_letter = m_opt_letter.group(1).upper()
        if raw_letter and raw_letter == opt_letter:
            return opt_str
        if raw_text and raw_text == opt_text:
            return opt_str

    if len(raw) == 1 and raw.isalpha():
        letter_idx = ord(raw.upper()) - 65
        if 0 <= letter_idx < len(options):
            return str(options[letter_idx]).strip()

    return raw

def attach_manual_explanation(target: Dict[str, Any], explanation: Optional[Dict[str, Any]]):
    if explanation and explanation.get("rawText"):
        target["manualExplanation"] = explanation

def docx_plain_text_lines(doc) -> List[str]:
    lines: List[str] = []
    for element in doc.element.body:
        if element.tag.endswith("p"):
            text = Paragraph(element, doc).text.strip()
            if text:
                lines.append(text)
        elif element.tag.endswith("tbl"):
            table = Table(element, doc)
            for row in table.rows:
                for cell in row.cells:
                    for para in cell.paragraphs:
                        text = para.text.strip()
                        if text:
                            lines.append(text)
    return lines

def extract_docx_manual_explanations(doc) -> Dict[str, Dict[str, Any]]:
    explanations: Dict[str, Dict[str, Any]] = {}
    current_numbers: List[str] = []
    current_parts: List[str] = []

    def flush_current():
        nonlocal current_numbers, current_parts
        if current_numbers and current_parts:
            parsed = parse_manual_explanation_text("\n\n".join(current_parts))
            if parsed.get("rawText"):
                for num in current_numbers:
                    explanations[str(num)] = parsed
        current_numbers = []
        current_parts = []

    for line in docx_plain_text_lines(doc):
        match = RE_MANUAL_EXPLANATION.match(line)
        if match:
            flush_current()
            number_str, raw = match.groups()
            nums = parse_manual_explanation_target_numbers(number_str)
            if nums:
                current_numbers = nums
                current_parts = [raw.strip()] if raw and raw.strip() else []
            continue
        if current_numbers:
            if re.match(r"^\s*\[[A-Z_/]+\]", line, re.IGNORECASE):
                flush_current()
                continue
            current_parts.append(line.strip())

    flush_current()
    return explanations

def is_option(text: str) -> bool:
    text = text.strip()
    # Dạng 1 chuẩn: A. text, A) text
    if re.match(r'^[A-Za-z][\.\)]\s+', text): return True
    # Dạng 2: A, B, C đứng độc lập
    if re.match(r'^[A-Za-z]$', text): return True
    # Dạng roman numeral heading: i. text, ii. text, iii. text
    if re.match(r'^[ivxlcdmIVXLCDM]+[\.]\)\s+\S', text): return True
    if re.match(r'^[ivxlcdmIVXLCDM]+\.\s+\S', text): return True  # roman numeral heading
    # Dạng 3: A Text (List of people, features...)
    m = re.match(r'^([A-K])\s+(.+)$', text)
    if m:
        letter, rest = m.groups()
        if len(text) < 80: # Giới hạn độ dài để tránh nhận nhầm câu văn bản dài
            if letter == 'A' and rest[0].islower(): return False # "A boy walked..."
            if letter == 'I' and (rest.lower().startswith('am ') or rest.lower().startswith('have ') or rest.lower().startswith('was ')): return False
            return True
    return False

def _run_managed_media_html(run: Any) -> str:
    """Render only media carrying renderer-owned, validated public metadata."""
    from exam_generator.media import decode_media_metadata

    output = []
    for element in run._r.iter():
        if not element.tag.endswith("}docPr"):
            continue
        metadata = decode_media_metadata(element.get("descr") or "")
        if not metadata or not metadata.get("url"):
            continue
        url = html.escape(metadata["url"], quote=True)
        asset_id = html.escape(metadata["asset_id"], quote=True)
        occurrence_id = html.escape(metadata["occurrence_id"], quote=True)
        association = html.escape(metadata["association"], quote=True)
        alt_text = html.escape(metadata.get("alt_text") or metadata.get("title") or "Exam visual", quote=True)
        output.append(
            f'<img src="{url}" alt="{alt_text}" data-media-asset-id="{asset_id}" '
            f'data-media-occurrence-id="{occurrence_id}" data-media-association="{association}" />'
        )
    return "".join(output)


def paragraph_to_html(para: Paragraph) -> str:
    html_parts = []
    for run in para.runs:
        text = html.escape(run.text or "", quote=False)
        if text:
            text = text.replace('\t', '&nbsp;&nbsp;&nbsp;&nbsp;').replace('  ', '&nbsp;&nbsp;').replace('\n', '<br/>')
            if run.bold: text = f"<strong>{text}</strong>"
            if run.italic: text = f"<em>{text}</em>"
            if run.underline: text = f"<u>{text}</u>"
            html_parts.append(text)
        media_html = _run_managed_media_html(run)
        if media_html:
            html_parts.append(media_html)
    p_html = "".join(html_parts)
    if not p_html.replace('&nbsp;', '').strip() and '<br/>' not in p_html:
        return ""
    
    align = para.alignment
    style_name = para.style.name.lower() if para.style else ""
    wrapper_style = ""
    if align == 1: wrapper_style += "text-align: center; "
    elif align == 2: wrapper_style += "text-align: right; "
    elif align == 3: wrapper_style += "text-align: justify; "
    
    # BẢO TỒN ĐỊNH DẠNG BULLET POINTS CHO NOTES COMPLETION
    is_list = False
    if 'list' in style_name or 'bullet' in style_name:
        is_list = True
    elif para._p.pPr is not None and para._p.pPr.numPr is not None:
        is_list = True

    if 'heading 1' in style_name: return f'<h1 style="{wrapper_style}margin:15px 0;font-size:24px;">{p_html}</h1>'
    if 'heading 2' in style_name: return f'<h2 style="{wrapper_style}margin:12px 0;font-size:20px;">{p_html}</h2>'
    if 'heading 3' in style_name: return f'<h3 style="{wrapper_style}margin:10px 0;font-size:18px;">{p_html}</h3>'
    
    if is_list:
        return f'<div style="display: list-item; margin-left: 24px; list-style-type: disc; {wrapper_style}">{p_html}</div>'

    return f'<div style="{wrapper_style}">{p_html}</div>' if wrapper_style else p_html

def table_to_html(table: Table) -> str:
    rows = table.rows
    if not rows: return ""
    positions = {}
    for r_idx, row in enumerate(rows):
        for c_idx, cell in enumerate(row.cells):
            positions.setdefault(cell._tc, []).append((r_idx, c_idx))
    seen = set()
    html = '<table style="border-collapse:collapse; margin-bottom:15px; table-layout:auto;"><tbody>'
    for r_idx, row in enumerate(rows):
        html += "<tr>"
        for cell in row.cells:
            if cell._tc in seen:
                continue
            seen.add(cell._tc)
            coords = positions[cell._tc]
            rowspan = len({r for r, _ in coords})
            colspan = len({c for _, c in coords})
            raw_text = " ".join(p.text.strip() for p in cell.paragraphs if p.text.strip())
            content = []
            for element in cell._tc:
                if element.tag.endswith('}p'):
                    paragraph = Paragraph(element, cell)
                    paragraph_html = paragraph_to_html(paragraph)
                    if paragraph_html:
                        content.append(f'<div>{paragraph_html}</div>')
                elif element.tag.endswith('}tbl'):
                    content.append(table_to_html(Table(element, cell)))
            cell_text = "".join(content)
            is_short = len(raw_text) <= 20
            nowrap = "white-space:nowrap;" if is_short else ""
            is_header = r_idx == 0
            bg = "background:#f5f5f5;" if is_header else ""
            html += f'<td rowspan="{rowspan}" colspan="{colspan}" style="border:1px solid #ccc; padding:6px 10px; {nowrap}{bg} vertical-align:top;">{cell_text}</td>'
        html += "</tr>"
    html += "</tbody></table>"
    return html


def compute_canonical_category_id(q: Dict[str, Any], quiz_type: str, section_idx: int = 0) -> str:
    """Canonical taxonomy classifier matching frontend CANONICAL_TAXONOMY exactly."""
    if q.get("categoryId"):
        return str(q["categoryId"])
    
    qt = str(quiz_type or "").strip().lower()
    q_type = str(q.get("type") or "").strip().upper()
    sub_t = str(q.get("subType") or "").strip().upper()
    instruction = str(q.get("instruction") or "")
    text = str(q.get("text") or "")
    group_ctx = str(q.get("groupContext") or "")
    raw_hay = f"{sub_t} {instruction} {group_ctx[:600]} {text}".lower()
    clean_ins = re.sub(r'<[^>]+>', ' ', instruction).lower()

    # 1. Integrated
    if "integrat" in qt:
        if section_idx == 0 or "listen" in clean_ins:
            return "I_LISTENING"
        opts = [re.sub(r'<[^>]+>', '', str(o)).strip() for o in (q.get("options") or [])]
        if any(re.search(r'^\s*(?:[a-e]\s*[-–—,]\s*){2,}[a-e]\s*$', o, re.I) for o in opts) or re.search(r'arrange|re-?order|correct order|sequence|sắp xếp', clean_ins):
            return "I_ARRANGEMENT"
        if re.search(r'sentences?[^.]{0,60}(closest|nearest) in meaning|best combines|combines? each pair|rewrit|transform|câu gần nghĩa|kết hợp', f"{clean_ins} {text.lower()}"):
            return "I_SENTENCE_TRANSFORM"
        if re.search(r'according to (the )?(passage|paragraph|text)|refers? to|main idea|best title|which of the following is (not )?(true|mentioned)|inferred|implied|paragraph \d|the author|closest in meaning|opposite in meaning', f"{clean_ins} {text.lower()}"):
            return "I_READING_COMP"
        return "I_CLOZE_GRAMMAR"

    # 2. Listening
    if "listen" in qt:
        if q_type == "MAP_DRAG" or sub_t in ("MAP_LABELLING", "MAP_DRAG") or re.search(r'\b(maps?|plans?)\b', raw_hay) or "<img" in (instruction + group_ctx):
            return "L_MAP_PLAN"
        if q_type == "DIAGRAM_LABEL" or "diagram" in raw_hay:
            return "L_DIAGRAM"
        if sub_t in ("FLOWCHART", "FLOWCHART_DRAG") or re.search(r'flow-?chart', raw_hay):
            return "L_FLOWCHART"
        if q_type == "CHOICE_MULTIPLE":
            return "L_MCQ_MULTI"
        if q_type == "CHOICE":
            return "L_MCQ_SINGLE"
        if q_type in ("MATCHING", "DRAG_DROP_HEADING") or (q_type == "DRAG_DROP" and sub_t in ("COLUMN_DRAG", "SENTENCE_ENDING_DRAG")):
            return "L_MATCHING"
        if q_type == "SHORT_ANSWER" or re.search(r'short-?answer|answer the questions? below', clean_ins, re.I):
            return "L_SHORT_ANSWER"
        if sub_t == "TABLE" or "<table" in group_ctx.lower() or "table" in clean_ins:
            return "L_TABLE"
        if sub_t in ("NOTES", "FORM") or re.search(r'\b(form|note|notes|record card|booking)\b', clean_ins, re.I) or re.search(r'[•●▪]', group_ctx):
            return "L_FORM_NOTE"
        return "L_SENTENCE_SUMMARY"

    # 3. Reading (Default)
    opts = [re.sub(r'<[^>]+>', '', str(o)).strip().upper() for o in (q.get("options") or [])]
    opts_clean = [re.sub(r'^[A-Z][.)]\s+', '', o) for o in opts]
    has_ng = "NOT GIVEN" in opts_clean
    if has_ng and "YES" in opts_clean and "NO" in opts_clean:
        return "R_YNNG"
    if has_ng and "TRUE" in opts_clean and "FALSE" in opts_clean:
        return "R_TFNG"
    if sub_t == "YES/NO/NOT GIVEN" or re.search(r'\byes\b[\s\S]*\bno\b[\s\S]*\bnot\s+given\b', clean_ins):
        return "R_YNNG"
    if sub_t == "TRUE/FALSE/NOT GIVEN" or re.search(r'\btrue\b[\s\S]*\bfalse\b[\s\S]*\bnot\s+given\b', clean_ins):
        return "R_TFNG"
    if q_type == "DRAG_DROP_HEADING" or "heading" in sub_t.lower() or "list of headings" in raw_hay:
        return "R_MATCHING_HEADINGS"
    if sub_t == "SENTENCE_ENDING_DRAG" or ("sentence" in raw_hay and "ending" in raw_hay):
        return "R_SENTENCE_ENDINGS"
    if q_type in ("DIAGRAM_LABEL", "MAP_DRAG") or sub_t in ("FLOWCHART", "FLOWCHART_DRAG") or re.search(r'\b(diagram|flow-?chart)\b', raw_hay):
        return "R_DIAGRAM_FLOWCHART"
    if sub_t == "SUMMARY_DRAG" or (q_type in ("MATCHING", "DRAG_DROP") and "summary" in raw_hay and re.search(r'from the box|list of (words|phrases)', clean_ins)):
        return "R_SUMMARY_BOX"
    if q_type == "CHOICE_MULTIPLE":
        return "R_MCQ_MULTI"
    if q_type == "CHOICE":
        return "R_MCQ_SINGLE"
    if q_type == "MATCHING" or (q_type == "DRAG_DROP" and sub_t == "COLUMN_DRAG"):
        letter_only = bool(opts_clean and all(re.match(r'^(paragraph|section)?\s*[A-I]$', o, re.I) for o in opts_clean))
        if re.search(r'which paragraph|which section|information', clean_ins) or letter_only:
            return "R_MATCHING_INFO"
        return "R_MATCHING_FEATURES"
    if q_type == "SHORT_ANSWER" or re.search(r'answer the questions? below', clean_ins):
        return "R_SHORT_ANSWER"
    return "R_NOTE_TABLE_SUMMARY"

def compute_canonical_writing_category(task: Dict[str, Any]) -> str:
    """Canonical taxonomy classifier for Writing tasks."""
    if task.get("categoryId"):
        return str(task["categoryId"])
    t_num = int(task.get("taskNumber") or 1)
    raw = (str(task.get("title") or "") + " " + str(task.get("instructions") or "") + " " + str(task.get("prompt") or "")).lower()
    raw = re.sub(r'<[^>]+>', ' ', raw)
    if t_num == 1:
        if re.search(r'\bmaps?\b|\b(floor|site|town|campus|building|proposed|ground) plans?\b|\bplans? (below|shows?|of the)\b', raw):
            return "W_T1_MAP"
        if re.search(r"\bprocess\b|\bdiagrams?\b|how [\w\s,'-]{1,60}(is|are) (made|produced|manufactured|generated|recycled)|\bstages?\b|life ?cycle", raw):
            return "W_T1_PROCESS"
        kinds = []
        if re.search(r'\bline (graph|chart)s?\b', raw): kinds.append("line")
        if re.search(r'\bbar (chart|graph)s?\b', raw): kinds.append("bar")
        if re.search(r'\bpie charts?\b', raw): kinds.append("pie")
        if re.search(r'\btables?\b', raw): kinds.append("table")
        if len(kinds) >= 2:
            return "W_T1_MIXED"
        if kinds and kinds[0] == "line" or re.search(r'\bline\b', raw): return "W_T1_LINE"
        if kinds and kinds[0] == "pie" or re.search(r'\bpie\b', raw): return "W_T1_PIE"
        if kinds and kinds[0] == "table": return "W_T1_TABLE"
        return "W_T1_BAR"
    t2 = re.sub(r'give reasons for your answer[^.]*\.?', ' ', raw)
    t2 = re.sub(r'include any relevant examples[^.]*\.?', ' ', t2)
    if "discuss both" in t2:
        return "W_T2_DISCUSSION"
    if ("advantage" in t2 and "disadvantage" in t2) or "outweigh" in t2:
        return "W_T2_ADV_DISADV"
    if re.search(r'\b(causes?|problems?|reasons?)\b', t2) and re.search(r'\b(solutions?|measures?|effects?|solve|tackle)\b', t2):
        return "W_T2_PROBLEM_SOLUTION"
    if re.search(r'agree or disagree|to what extent|positive or (a )?negative development', t2):
        return "W_T2_OPINION"
    return "W_T2_TWO_PART"

def _map_drag_plain_line(item: Any) -> str:
    """Preserve authoring syntax while accepting formatted DOCX paragraphs."""
    if isinstance(item, Paragraph):
        return re.sub(r'\s+', ' ', item.text or '').strip()
    return ""

def process_map_drag_block(lines: List[Any], target_questions: List[Dict]):
    """Parse the explicit [MAP_DRAG] authoring block without falling into generic matching."""
    raw_lines = [_map_drag_plain_line(item) for item in lines]
    raw_lines = [line for line in raw_lines if line]
    slots: Dict[str, Dict[str, Any]] = {}
    options: List[str] = []
    answers: Dict[str, str] = {}
    explanations: Dict[str, Dict[str, Any]] = {}
    instruction_lines: List[str] = []
    image_url = ""
    in_slots = False
    in_options = False
    current_question = ""

    slot_re = re.compile(
        r'^\s*(\d+)\s*:\s*x\s*=\s*([\d.]+)\s*%?\s*,\s*y\s*=\s*([\d.]+)\s*%?'
        r'(?:\s*,\s*w\s*=\s*([\d.]+)\s*%?)?(?:\s*,\s*h\s*=\s*([\d.]+)\s*%?)?\s*$',
        re.IGNORECASE,
    )
    question_re = re.compile(r'^(\d+)\s*[\.)]\s*(.*)$')
    url_re = re.compile(r'https?://[^\s\]<>"\']+', re.IGNORECASE)
    active_explanation_targets: List[str] = []

    for line in raw_lines:
        upper = line.upper()
        exp_match = RE_MANUAL_EXPLANATION.match(line)
        if exp_match:
            number_str, raw = exp_match.groups()
            nums = parse_manual_explanation_target_numbers(number_str) or ([str(current_question)] if current_question else [])
            active_explanation_targets = nums
            parsed = parse_manual_explanation_text(raw)
            for k in nums:
                explanations[str(k)] = parsed
            continue
        if active_explanation_targets:
            if is_continuation_paragraph(line):
                for k in active_explanation_targets:
                    prev = explanations.get(str(k), {}).get("rawText", "")
                    combined = (prev + "\n\n" + line.strip()) if prev else line.strip()
                    explanations[str(k)] = parse_manual_explanation_text(combined)
                continue
            else:
                active_explanation_targets = []
        if upper == "[SLOTS]":
            in_slots, in_options = True, False
            continue
        if upper == "[/SLOTS]":
            in_slots = False
            continue
        if re.match(r'^OPTIONS\s*:\s*$', line, re.IGNORECASE):
            in_options, current_question = True, ""
            continue

        if in_slots:
            match = slot_re.match(line)
            if not match:
                continue
            number, x, y, width, height = match.groups()
            x_num, y_num = float(x), float(y)
            if not (0 <= x_num <= 100 and 0 <= y_num <= 100):
                continue
            slots[number] = {
                "questionNumber": int(number),
                "x": x_num,
                "y": y_num,
                "width": float(width) if width else 18,
                "height": float(height) if height else 7,
            }
            continue

        question_match = question_re.match(line)
        if question_match and not in_slots:
            current_question = question_match.group(1)
            inline_answer = question_match.group(2).strip()
            if inline_answer.startswith("*"):
                answers[current_question] = inline_answer.lstrip("*").strip()
            in_options = False
            continue

        if current_question:
            if line.startswith("*"):
                answers[current_question] = line.lstrip("*").strip()
            continue

        url_match = url_re.search(line)
        if url_match and not image_url:
            image_url = html.unescape(url_match.group(0).strip()).replace("&amp;", "&")
            continue
        if in_options:
            options.append(re.sub(r'^\s*[A-Za-z][\.)]\s*', '', line).strip())
        else:
            instruction_lines.append(line)

    # Prefer slot order (the map is the source of truth) and retain answer-only rows.
    numbers = list(dict.fromkeys(list(slots.keys()) + list(answers.keys())))
    if not image_url:
        return
    if not numbers:
        return
    instruction = "<div>" + "</div><div>".join(html.escape(line) for line in instruction_lines) + "</div>" if instruction_lines else ""
    shared_slots = {key: value.copy() for key, value in slots.items()}
    for idx, number in enumerate(numbers):
        if number not in shared_slots:
            shared_slots[number] = {
                "questionNumber": int(number),
                "x": 50.0,
                "y": round(18.0 + idx * (64.0 / max(1, len(numbers) - 1 or 1)), 1),
                "width": 16.0,
                "height": 7.0,
            }
    for number in numbers:
        slot = shared_slots.get(number)
        if not slot:
            continue
        question = {
            "id": f"q_{int(time.time() * 1000)}_{len(target_questions)}",
            "questionNumber": int(number),
            "type": "MAP_DRAG",
            "categoryId": "L_MAP_PLAN",
            "subType": "MAP_DRAG",
            "instruction": instruction,
            "groupContext": "",
            "text": f"Question {number}",
            "options": options.copy(),
            "correctAnswer": answers.get(number, ""),
            "mapImageUrl": image_url,
            "mapSlots": shared_slots,
        }
        attach_manual_explanation(question, explanations.get(str(number)))
        target_questions.append(question)

def process_flow_drag_block(lines: List[Any], target_questions: List[Dict]):
    """Parse a flow-chart whose numbered nodes are completed from a drag answer bank.

    Authoring uses [FLOW]/[/FLOW] (or [CONTEXT]/[/CONTEXT]) for the diagram,
    then an Options: list and the conventional numbered *correct-answer key.
    """
    instruction_html: List[str] = []
    flow_nodes: List[Tuple[str, str]] = []
    flow_title = ""
    flow_steps: List[Dict[str, Any]] = []
    options: List[str] = []
    answers: Dict[str, str] = {}
    explanations: Dict[str, Dict[str, Any]] = {}
    has_explicit_reuse = False
    in_flow = False
    in_options = False
    current_answer = ""
    answer_start = re.compile(r'^(\d+)\s*[\.)]\s*$')
    marker_re = re.compile(r'\[(\d+)\]')
    arrow_line_re = re.compile(r'^(?:↓|⬇|▼|⇩|\|\s*v|->|→|v|&darr;|&#8595;)$', re.IGNORECASE)
    instruction_header_re = re.compile(r'^\s*(?:Questions?\b|Complete\b|Choose\b|Write\b|NB\b|Read\b|Look\b)', re.IGNORECASE)

    active_explanation_targets: List[str] = []

    for item in lines:
        if not isinstance(item, Paragraph):
            continue
        html_line = paragraph_to_html(item)
        text_line = re.sub(r'<[^>]+>', '', html_line).strip()
        if not text_line:
            continue
        if re.match(r'^\s*\[REUSE(?:_OPTIONS)?\]\s*$', text_line, re.IGNORECASE):
            has_explicit_reuse = True
            continue
        if re.match(r'^\s*\[[A-Z0-9_]+\]\s*$', text_line, re.IGNORECASE) and text_line.upper() not in {"[FLOW]", "[/FLOW]", "[CONTEXT]", "[/CONTEXT]"}:
            continue
        upper = text_line.upper()
        exp_match = RE_MANUAL_EXPLANATION.match(text_line)
        if exp_match:
            number_str, raw = exp_match.groups()
            nums = parse_manual_explanation_target_numbers(number_str) or ([str(current_answer)] if current_answer else [])
            active_explanation_targets = nums
            parsed = parse_manual_explanation_text(raw)
            for k in nums:
                explanations[str(k)] = parsed
            continue
        if active_explanation_targets:
            if is_continuation_paragraph(text_line):
                for k in active_explanation_targets:
                    prev = explanations.get(str(k), {}).get("rawText", "")
                    combined = (prev + "\n\n" + text_line.strip()) if prev else text_line.strip()
                    explanations[str(k)] = parse_manual_explanation_text(combined)
                continue
            else:
                active_explanation_targets = []
        if upper in {"[FLOW]", "[CONTEXT]"}:
            in_flow, in_options, current_answer = True, False, ""
            continue
        if upper in {"[/FLOW]", "[/CONTEXT]"}:
            in_flow = False
            continue
        if re.match(r'^OPTIONS\s*:\s*$', text_line, re.IGNORECASE):
            in_options, current_answer = True, ""
            continue

        answer_match = answer_start.match(text_line)
        if answer_match:
            current_answer, in_options = answer_match.group(1), False
            continue
        if current_answer:
            if text_line.startswith("*"):
                answers[current_answer] = re.sub(r'^\*+\s*', '', text_line).strip()
            continue

        if in_options:
            option = re.sub(r'^\s*[A-Za-z][\.)]\s*', '', text_line).strip()
            if option:
                options.append(option)
            continue

        # Skip standalone arrow lines
        if arrow_line_re.match(text_line) or re.search(r'idp-flow-arrow', html_line, re.IGNORECASE):
            continue

        markers = marker_re.findall(text_line)
        if markers:
            for number in markers:
                flow_steps.append({"type": "step", "html": html_line, "questionNumber": int(number)})
                if not any(existing_number == number for existing_number, _ in flow_nodes):
                    flow_nodes.append((number, html_line))
            continue

        if in_flow:
            if not flow_title and len(flow_steps) == 0 and ('<strong' in html_line.lower() or '<b' in html_line.lower()):
                flow_title = html_line
            else:
                flow_steps.append({"type": "step", "html": html_line, "questionNumber": None})
            continue

        # Lines before [FLOW]
        if instruction_header_re.match(text_line):
            instruction_html.append(html_line)
            continue

        # Non-instruction lines before [FLOW]: either title or leading unnumbered step
        if not flow_title and len(flow_steps) == 0 and ('<strong' in html_line.lower() or '<b' in html_line.lower() or not re.match(r'^\s*\(', text_line)):
            flow_title = html_line
        else:
            flow_steps.append({"type": "step", "html": html_line, "questionNumber": None})

    if not flow_nodes:
        return
    instruction = "<div>" + "</div><div>".join(instruction_html) + "</div>" if instruction_html else ""
    shared_options = list(dict.fromkeys(options))
    instruction_full = re.sub(r'<[^>]+>', ' ', instruction)
    instruction_allows_reuse = bool(re.search(r'\b(?:more\s+than\s+once|use\s+any\s+(?:letter|option|answer)\s+more\s+than\s+once|re-?use)\b', instruction_full, re.IGNORECASE))
    answers_list = [v for v in answers.values() if v]
    has_duplicate_answers = len(answers_list) > len(set(answers_list))
    more_questions = len(flow_nodes) > len(shared_options) if shared_options else False
    allow_flow_reuse = has_explicit_reuse or instruction_allows_reuse or has_duplicate_answers or more_questions
    for number, node_html in flow_nodes:
        question = {
            "id": f"q_{int(time.time() * 1000)}_{len(target_questions)}",
            "questionNumber": int(number),
            "type": "DRAG_DROP",
            "subType": "FLOWCHART_DRAG",
            "instruction": instruction,
            "groupContext": "",
            "text": node_html,
            "options": shared_options.copy(),
            "correctAnswer": answers.get(number, ""),
            "flowTitle": flow_title,
            "flowSteps": flow_steps,
        }
        if allow_flow_reuse:
            question["allowOptionReuse"] = True
        attach_manual_explanation(question, explanations.get(str(number)))
        target_questions.append(question)



def process_diagram_label_block(lines: List[Any], target_questions: List[Dict]):
    """Parse free-positioned diagram labels without reducing them to a normal summary.

    Authoring contract:
      [DIAGRAM_LABEL]
      IMAGE: https://.../diagram.png
      IMAGE_BOUNDS: x=30, y=8, w=40, h=84
      [BOX network x=68 y=8 w=27 h=29 targetX=57 targetY=27]
      Network of [34] ______ helps to provide a constant [35] ______ supply.
      [/BOX]
      [ANSWERS]
      34. *air
      [/ANSWERS]

    Box and target coordinates are percentages of one shared canvas. This keeps
    labels, connectors and the source image aligned at every viewport size.
    """
    image_url = ""
    image_mode = ""
    image_aspect_ratio = ""
    image_max_width = ""
    image_bounds: Dict[str, float] = {"x": 27, "y": 7, "width": 46, "height": 86}
    boxes: Dict[str, Dict[str, Any]] = {}
    answers: Dict[str, str] = {}
    explanations: Dict[str, Dict[str, Any]] = {}
    instruction_html: List[str] = []
    current_box = ""
    in_answers = False
    box_re = re.compile(r'^\s*\[BOX\s+([A-Za-z0-9_-]+)\s*([^\]]*)\]\s*$', re.IGNORECASE)
    answer_re = re.compile(r'^\s*(\d+)\s*[.)]\s*\*?\s*(.*)$')
    prop_re = re.compile(r'\b(x|y|w|h|width|height|targetX|targetY)\s*=\s*([\d.]+)\s*%?', re.IGNORECASE)
    url_re = re.compile(r'https?://[^\s\]<>"\']+', re.IGNORECASE)

    def parse_props(raw: str, defaults: Dict[str, float]) -> Dict[str, float]:
        out = dict(defaults)
        for key, value in prop_re.findall(raw or ""):
            normalized = {"w": "width", "h": "height"}.get(key.lower(), key)
            if normalized in out or normalized in {"x", "y", "width", "height", "targetX", "targetY"}:
                out[normalized] = max(0, min(100, float(value)))
        return out

    active_explanation_targets: List[str] = []

    for item in lines:
        if not isinstance(item, Paragraph):
            continue
        raw = _map_drag_plain_line(item)
        if not raw:
            continue
        upper = raw.upper()
        exp_match = RE_MANUAL_EXPLANATION.match(raw)
        if exp_match:
            number_str, raw_exp = exp_match.groups()
            targets = parse_manual_explanation_target_numbers(number_str)
            if not targets and current_box:
                current_text = boxes.get(current_box, {}).get("text", "")
                targets = re.findall(r'\[(\d+)\]', current_text) or ([current_box] if str(current_box).isdigit() else [])
            active_explanation_targets = targets
            parsed = parse_manual_explanation_text(raw_exp)
            for number in targets:
                if number and parsed:
                    explanations[str(number)] = parsed
            continue
        if active_explanation_targets:
            if is_continuation_paragraph(raw):
                for number in active_explanation_targets:
                    prev = explanations.get(str(number), {}).get("rawText", "")
                    combined = (prev + "\n\n" + raw.strip()) if prev else raw.strip()
                    explanations[str(number)] = parse_manual_explanation_text(combined)
                continue
            else:
                active_explanation_targets = []
        if upper == "[ANSWERS]":
            current_box, in_answers = "", True
            continue
        if upper in {"[/ANSWERS]", "[/DIAGRAM_LABEL]"}:
            in_answers = False
            continue
        box_match = box_re.match(raw)
        if box_match:
            box_id, props = box_match.groups()
            anchor_match = re.search(r'\banchor\s*=\s*(top-left|center)\b', props or "", re.IGNORECASE)
            anchor = anchor_match.group(1).lower() if anchor_match else ("center" if box_id.isdigit() else "top-left")
            box_defaults = {"x": 6, "y": 10, "width": 26, "height": 18}
            if anchor == "center":
                box_defaults.update({"targetX": 50, "targetY": 50})
            boxes[box_id] = {
                **parse_props(props, box_defaults),
                "id": box_id,
                "text": "",
                "anchor": anchor,
            }
            current_box, in_answers = box_id, False
            continue
        if upper == "[/BOX]":
            current_box = ""
            continue
        if raw.upper().startswith("IMAGE:"):
            found = url_re.search(raw)
            if found:
                image_url = html.unescape(found.group(0).strip()).replace("&amp;", "&")
            continue
        if raw.upper().startswith("IMAGE_MODE:"):
            requested_mode = raw.split(":", 1)[1].strip().upper().replace("-", "_")
            image_mode = requested_mode if requested_mode in {"OVERLAY", "BOXES", "TEXT_BOXES"} else "TEXT_BOXES"
            continue
        if raw.upper().startswith("IMAGE_ASPECT_RATIO:"):
            image_aspect_ratio = raw.split(":", 1)[1].strip()
            continue
        if raw.upper().startswith("IMAGE_MAX_WIDTH:"):
            image_max_width = re.sub(r'[^\d.]', '', raw.split(":", 1)[1]).strip()
            continue
        if raw.upper().startswith("IMAGE_BOUNDS:"):
            image_bounds = parse_props(raw, image_bounds)
            continue
        if in_answers:
            answer_match = answer_re.match(raw)
            if answer_match:
                number, answer = answer_match.groups()
                answers[number] = answer.strip()
            continue
        html_line = paragraph_to_html(item)
        if current_box:
            boxes[current_box]["text"] += ("\n" if boxes[current_box]["text"] else "") + html_line
        else:
            instruction_html.append(html_line)

    if not image_url:
        return
    if not boxes:
        # Fallback to external side-by-side questions
        has_options = any(re.match(r'^\s*OPTIONS\s*:\s*$', _map_drag_plain_line(item), re.IGNORECASE) for item in lines if isinstance(item, Paragraph))
        fallback_type = "DRAG" if has_options else "BLANK"
        process_block(fallback_type, lines, target_questions, fallback_image_url=image_url)
        return
    instruction = "<div>" + "</div><div>".join(instruction_html) + "</div>" if instruction_html else ""
    if not image_mode:
        image_mode = "BOXES" if all(box_id.isdigit() for box_id in boxes) else "TEXT_BOXES"
    shared_text_boxes = [value.copy() for value in boxes.values()]
    marker_order: List[str] = []
    legacy_boxes: Dict[str, Dict[str, Any]] = {}
    for box in shared_text_boxes:
        markers = re.findall(r'\[(\d+)\]', box.get("text", ""))
        if not markers and str(box.get("id", "")).isdigit():
            markers = [str(box["id"])]
            box["text"] = box.get("text") or f"[{box['id']}]"
        for number in markers:
            if number not in marker_order:
                marker_order.append(number)
            legacy_boxes[number] = {
                **{key: value for key, value in box.items() if key not in {"id", "text", "anchor"}},
                "questionNumber": int(number),
                "html": box.get("text", ""),
            }
    marker_order.sort(key=lambda value: int(value))
    for number in marker_order:
        question = {
            "id": f"q_{int(time.time() * 1000)}_{len(target_questions)}",
            "questionNumber": int(number),
            "type": "DIAGRAM_LABEL",
            "categoryId": "L_DIAGRAM",
            "subType": "DIAGRAM_LABEL",
            "instruction": instruction,
            "groupContext": "",
            "text": f"[{number}]",
            "options": [],
            "correctAnswer": answers.get(number, ""),
            "diagramImageUrl": image_url,
            "diagramImageMode": image_mode,
            "diagramImageAspectRatio": image_aspect_ratio,
            "diagramMaxWidth": image_max_width,
            "diagramImageBounds": image_bounds.copy(),
            "diagramBoxes": {key: value.copy() for key, value in legacy_boxes.items()},
            "diagramTextBoxes": [box.copy() for box in shared_text_boxes],
        }
        attach_manual_explanation(question, explanations.get(str(number)))
        target_questions.append(question)

def process_block(block_type: str, lines: List[Any], target_questions: List[Dict], fallback_image_url: str = ""):
    if block_type == "MAP_DRAG":
        process_map_drag_block(lines, target_questions)
        return
    if block_type == "FLOW_DRAG":
        process_flow_drag_block(lines, target_questions)
        return
    if block_type == "DIAGRAM_LABEL":
        process_diagram_label_block(lines, target_questions)
        return
    # One DOCX block is one author-declared multiple-selection group, even if
    # its answer key is represented by several stored question objects. Use a
    # deterministic local position so adjacent blocks sharing an option bank
    # cannot be merged by scoring or rendering after import.
    choice_multiple_group_id = f"docx-multi-{len(target_questions)}" if block_type == "CHOICE_MULTIPLE" else ""
    html_lines, text_lines = [], []
    for item in lines:
        if isinstance(item, Paragraph):
            h = paragraph_to_html(item)
            if not h: continue
            html_lines.append(h)
            text_lines.append(html.unescape(re.sub(r'<[^>]+>', '', h)).strip())
        elif isinstance(item, Table):
            html_lines.append(table_to_html(item))
            text_lines.append("[TABLE]")
    
    questions_in_block = []
    current_q = None
    accumulated_instruction = ""
    group_context = ""
    pre_question_options = []
    left_title = ""
    right_title = ""
    instruction_labels = []
    explanations_by_number: Dict[str, Dict[str, Any]] = {}
    in_context = False
    in_options = False
    active_explanation_targets: List[str] = []
    group_image_url = html.unescape(fallback_image_url).replace("&amp;", "&").strip() if fallback_image_url else None
    
    for h_line, t_line in zip(html_lines, text_lines):
        t_upper = t_line.upper()

        # Detect standalone IMAGE: <url> or <img src="..."> in the block
        img_match = re.search(r'^\s*IMAGE:\s*(https?://\S+)', t_line, re.IGNORECASE)
        if not img_match:
            img_match = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', h_line, re.IGNORECASE)
        if img_match and not group_image_url:
            group_image_url = html.unescape(img_match.group(1)).replace("&amp;", "&").strip()
            if re.search(r'^\s*IMAGE:\s*', t_line, re.IGNORECASE):
                continue

        if re.match(r'^\s*\[REUSE(?:_OPTIONS)?\]\s*$', t_line, re.IGNORECASE):
            continue

        if "[CONTEXT]" in t_upper:
            in_context = True
            active_explanation_targets = []
            continue
        if "[/CONTEXT]" in t_upper:
            in_context = False
            active_explanation_targets = []
            continue

        exp_match = RE_MANUAL_EXPLANATION.match(t_line)
        if exp_match:
            number_str, raw = exp_match.groups()
            exp_nums = parse_manual_explanation_target_numbers(number_str)
            if not exp_nums and current_q and current_q.get("questionNumber"):
                exp_nums = [str(current_q["questionNumber"])]
            active_explanation_targets = exp_nums
            parsed = parse_manual_explanation_text(raw)
            for k in exp_nums:
                explanations_by_number[str(k)] = parsed
            if current_q and (not exp_nums or str(current_q.get("questionNumber")) in exp_nums):
                current_q["manualExplanation"] = parsed
            continue

        if active_explanation_targets:
            if is_continuation_paragraph(t_line):
                for k in active_explanation_targets:
                    prev = explanations_by_number.get(str(k), {}).get("rawText", "")
                    combined = (prev + "\n\n" + t_line.strip()) if prev else t_line.strip()
                    updated = parse_manual_explanation_text(combined)
                    explanations_by_number[str(k)] = updated
                    if current_q and str(current_q.get("questionNumber")) == str(k):
                        current_q["manualExplanation"] = updated
                continue
            else:
                active_explanation_targets = []

        # Check for explicit OPTIONS / ANSWER BANK separator
        if re.match(r'^\s*(?:OPTIONS|ANSWER BANK|CHOICES)\s*:\s*$', t_line, re.IGNORECASE):
            in_options = True
            continue

        # Explicit, portable authoring syntax for two-column drag matching.
        # Keep these structural labels out of the visible instruction block.
        left_match = re.match(r'^\s*\[LEFT_TITLE\]\s*(.*)$', t_line, re.IGNORECASE)
        right_match = re.match(r'^\s*\[RIGHT_TITLE\]\s*(.*)$', t_line, re.IGNORECASE)
        if left_match:
            left_title = left_match.group(1).strip()
            active_explanation_targets = []
            continue
        if right_match:
            right_title = right_match.group(1).strip()
            active_explanation_targets = []
            continue
        if re.match(r'^\s*list\s+of\b', t_line, re.IGNORECASE):
            right_title = right_title or t_line.strip()
            active_explanation_targets = []
            continue
        
        if in_context:
            group_context += f"<div>{h_line}</div>"
            continue

        is_q_start = bool(RE_Q_START.match(t_line) or RE_Q_NUMBER.match(t_line))
        
        if in_options and not is_q_start and not re.match(r'^\s*\[', t_line):
            opt_line = t_line.strip()
            if opt_line:
                if current_q:
                    current_q["options"].append(opt_line)
                else:
                    pre_question_options.append(opt_line)
            continue
        elif in_options:
            in_options = False

        if not is_q_start and not current_q:
            # Matching-section: nhãn "A\nB\nC\nD\nE\nF" bị gộp 1 đoạn -> tách thành từng option
            parts = [re.sub(r'<[^>]+>', '', p).strip() for p in re.split(r'<br\s*/?>', h_line)]
            parts = [p for p in parts if p]
            if len(parts) >= 2 and all(re.fullmatch(r'[A-Za-z]', p) for p in parts):
                pre_question_options.extend([p.upper() for p in parts])
                continue
            if is_option(t_line):
                pre_question_options.append(t_line)
                continue
            if (len(t_line) <= 48 and re.search(r'[A-Za-z]', t_line)
                    and not re.match(r'^(?:questions?|choose|write|complete|match|which|what|who|how|list of)\b', t_line, re.IGNORECASE)):
                instruction_labels.append(t_line.strip())
            accumulated_instruction += f"<div>{h_line}</div>"
            continue

        if is_q_start:
            active_explanation_targets = []
            if current_q: questions_in_block.append(current_q)
            content_only = re.sub(r'^(?:Question|Câu)?\s*\d+[\.\:\)]?\s*', '', t_line, flags=re.IGNORECASE).strip()
            q_number = re.search(r'(?:Question|Câu)?\s*(\d+)', t_line, flags=re.IGNORECASE)
            current_q = {
                "questionNumber": q_number.group(1) if q_number else "",
                "type": block_type, "text": content_only if content_only else h_line,
                "options": pre_question_options.copy(), "correctAnswers": [],
                "instruction": accumulated_instruction,
                "groupContext": group_context
            }
            continue
        
        if current_q:
            if t_line.startswith("*"):
                current_q["correctAnswers"].append(re.sub(r'^\*+\s*', '', t_line).strip())
            elif is_option(t_line):
                current_q["options"].append(t_line)
            else:
                current_q["text"] += f" <div>{h_line}</div>"

    if current_q: questions_in_block.append(current_q)

    # A Listening column match normally introduces the option-bank title first
    # (e.g. Benefits), then the left-side list title (e.g. Activities).
    # Explicit [LEFT_TITLE]/[RIGHT_TITLE] always win.
    if block_type == "DRAG" and instruction_labels:
        if not right_title:
            right_title = instruction_labels[0]
        if not left_title and len(instruction_labels) > 1:
            left_title = instruction_labels[-1]
    if block_type == "MATCHING" and instruction_labels:
        if not left_title and len(instruction_labels) > 1:
            left_title = instruction_labels[-1]
        if not right_title and instruction_labels:
            right_title = instruction_labels[0]
    
    # Chia sẻ options cho các câu trong nhóm
    shared_options = []
    for q in questions_in_block:
        if q.get("options"):
            shared_options = q["options"]
            break
    if shared_options:
        for q in questions_in_block:
            if not q.get("options") and q.get("type") in ["CHOICE", "CHOICE_MULTIPLE", "MATCHING", "DRAG", "DRAG_DROP"]:
                q["options"] = shared_options.copy()
    
    has_reuse_tag = any(re.search(r'\[REUSE(?:_OPTIONS)?\]', tl, re.IGNORECASE) for tl in text_lines)
    instruction_full = accumulated_instruction + " " + group_context
    instruction_allows_reuse = bool(re.search(r'\b(?:more\s+than\s+once|use\s+any\s+(?:letter|option|answer)\s+more\s+than\s+once|re-?use)\b', instruction_full, re.IGNORECASE))
    all_answers = [q.get("correctAnswers", [""])[0] for q in questions_in_block if q.get("correctAnswers")]
    has_duplicate_answers = len(all_answers) > len(set(all_answers)) if all_answers else False
    more_questions_than_options = bool(shared_options and len(questions_in_block) > len(shared_options))
    allow_block_reuse = has_reuse_tag or instruction_allows_reuse or has_duplicate_answers or more_questions_than_options

    for q in questions_in_block:
        clean_ins_txt = re.sub(r'<[^>]+>', ' ', q.get('instruction') or '')
        lower_ins = clean_ins_txt.lower()
        lower_txt = (clean_ins_txt + " " + (q.get('text') or '')).lower()
        sub_t = "SENTENCE"
        if re.search(r'\b(maps?|plans?)\b', lower_txt) and "label" in lower_txt:
            sub_t = "MAP_LABELLING"
        elif re.search(r'\bflow-?charts?\b', lower_txt):
            sub_t = "FLOWCHART"
        elif re.search(r'\btables?\b', lower_ins) or (re.search(r'\btables?\b', lower_txt) and "<table" in (q.get("groupContext") or "").lower()):
            sub_t = "TABLE"
        elif re.search(r'\bforms?\b', lower_ins):
            sub_t = "FORM"
        elif re.search(r'\bsummar(?:y|ies)\b', lower_ins):
            sub_t = "SUMMARY"
        elif re.search(r'\bnotes?\b', lower_ins):
            sub_t = "NOTES"
        if q["type"] in ("DRAG", "DRAG_DROP"):
            # Summary drag has numbered placeholders embedded in a continuous
            # context. Independent numbered rows are the Listening two-column
            # matching form, even when both share the DRAG source block.
            context_lines = [re.sub(r'<[^>]+>', '', line).strip()
                             for line in re.findall(r'<div>(.*?)</div>', q["groupContext"] or "", flags=re.DOTALL)]
            marked_lines = [line for line in context_lines if re.search(r'\[\d+\]', line)]
            is_independent_rows = len(marked_lines) > 0 and all(re.match(r'^\s*\[\d+\]', line) for line in marked_lines)
            sub_t = "FLOWCHART_DRAG" if "flow-chart" in lower_txt or "flowchart" in lower_txt else ("SUMMARY_DRAG" if marked_lines and not is_independent_rows else "COLUMN_DRAG")
        
        is_tfng = RE_TFNG.search(lower_txt) or "true/false/not given" in lower_txt
        is_ynng = RE_YNNG.search(lower_txt) or "yes/no/not given" in lower_txt
        
        if not q["options"]:
            if is_tfng: q["options"] = ["TRUE", "FALSE", "NOT GIVEN"]
            elif is_ynng: q["options"] = ["YES", "NO", "NOT GIVEN"]
            
        if is_tfng:
            sub_t = "True/False/Not Given"
        elif is_ynng:
            sub_t = "Yes/No/Not Given"
            
        is_sentence_ending_drag = (
            q["type"] == "MATCHING"
            and (
                ("sentence" in lower_txt and "ending" in lower_txt)
                or "complete each sentence" in lower_txt
                or "move it into the gap" in lower_txt
            )
        )
        output_type = "DRAG_DROP_HEADING" if "heading" in lower_txt and q["type"] == "MATCHING" else ("DRAG_DROP" if is_sentence_ending_drag else q["type"])
        if is_sentence_ending_drag:
            sub_t = "SENTENCE_ENDING_DRAG"
            q["options"] = [clean_option_answer_text(opt) for opt in (q["options"] or [])]
        elif output_type == "MATCHING":
            opts_clean = [re.sub(r'^[A-Z][.)]\s+', '', re.sub(r'<[^>]+>', '', str(o)).strip().upper()) for o in (q.get("options") or [])]
            letter_only = bool(opts_clean and all(re.match(r'^(paragraph|section)?\s*[A-I]$', o, re.I) for o in opts_clean))
            if re.search(r'which paragraph|which section|paragraph contains', lower_ins) or letter_only:
                sub_t = "MATCHING_INFO"
            else:
                sub_t = "MATCHING_FEATURES"
        if is_tfng or is_ynng: output_type = "CHOICE" 
        # SYNC FRONTEND: Short answer = điền từ -> render như Inline Blank để FE có ô nhập
        if output_type == "SHORT_ANSWER": output_type = "BLANK"
        if q["type"] == "DRAG":
            output_type = "DRAG_DROP"

        # If a DRAG question line does not explicitly write [21], append [21] at end of q["text"]
        if output_type == "DRAG_DROP" and str(q.get("questionNumber", "")).isdigit():
            q_num_str = str(q["questionNumber"]).strip()
            if q_num_str and f"[{q_num_str}]" not in q["text"]:
                q["text"] = f"{q['text']} [{q_num_str}]".strip()

        final_correct_answer = ""
        # THUẬT TOÁN ÁNH XẠ ĐÁP ÁN (SMART MAPPER)
        if output_type == "CHOICE":
            if q["correctAnswers"] and q["options"]:
                ans_str = q["correctAnswers"][0].strip().upper()
                for idx, opt in enumerate(q["options"]):
                    opt_str = opt.strip()
                    m_letter = re.match(r'^([A-Za-z])(?:[\.\)]\s+|\s+|$)', opt_str)
                    opt_letter = m_letter.group(1).upper() if m_letter else chr(65 + idx)
                    
                    if ans_str == opt_letter or ans_str == opt_str.upper():
                        final_correct_answer = idx
                        break
                # An unknown starred key must not silently grade as option A.
                # Leave it empty so import validation can identify the question.
        elif output_type == "MATCHING":
            q["options"] = [clean_option_answer_text(opt) for opt in (q["options"] or [])]
            if q["correctAnswers"] and q["options"]:
                raw_answer = str(q["correctAnswers"][0]).strip()
                ans_str = raw_answer.upper()
                for idx, opt in enumerate(q["options"]):
                    opt_str = str(opt).strip()
                    opt_letter = chr(65 + idx)
                    if ans_str == opt_letter or ans_str == opt_str.upper():
                        final_correct_answer = clean_option_answer_text(opt_str)
                        break
                if final_correct_answer == "":
                    final_correct_answer = clean_option_answer_text(raw_answer)
            elif q["correctAnswers"]:
                final_correct_answer = clean_option_answer_text(q["correctAnswers"][0])
            else:
                final_correct_answer = ""
        elif output_type == "CHOICE_MULTIPLE":
            ans_arr = []
            if q["correctAnswers"]:
                for ans in q["correctAnswers"]:
                    ans_str = ans.strip().upper()
                    for idx, opt in enumerate(q["options"] if q["options"] else []):
                        opt_str = opt.strip()
                        m_letter = re.match(r'^([A-Za-z])(?:[\.\)]\s+|\s+|$)', opt_str)
                        opt_letter = m_letter.group(1).upper() if m_letter else chr(65 + idx)
                        if ans_str == opt_letter or ans_str == opt_str.upper():
                            ans_arr.append(idx)
                            break
            final_correct_answer = ans_arr
        elif output_type == "DRAG_DROP_HEADING":
            # Store the actual heading text. Older attempts may still contain the
            # roman id; the frontend scorer resolves both.
            if q["correctAnswers"]:
                raw = str(q["correctAnswers"][0]).strip().lower()
                final_correct_answer = re.sub(r'^\s*[ivxlcdmIVXLCDM]+[\.)]?\s*', '', str(q["correctAnswers"][0]).strip(), flags=re.IGNORECASE).strip()
                for opt in (q["options"] or []):
                    opt_plain = html.unescape(re.sub(r"<[^>]+>", " ", str(opt or "")))
                    opt_plain = re.sub(r"\s+", " ", opt_plain).strip()
                    m = re.match(r'^([ivxlcdmIVXLCDM]+)(?:[\.)]\s*|\s+)(.*)$', opt_plain, re.IGNORECASE)
                    if m and m.group(1).lower() == raw:
                        final_correct_answer = m.group(2).strip() or opt_plain
                        break
            else:
                final_correct_answer = ""
        elif output_type == "DRAG_DROP":
            # Match against block's options by full text, letter prefix or stripped text
            if q["correctAnswers"]:
                raw = str(q["correctAnswers"][0]).strip()
                final_correct_answer = match_drag_canonical_option(raw, q["options"])
            else:
                final_correct_answer = ""
        else:
            final_correct_answer = q["correctAnswers"][0] if q["correctAnswers"] else ""

        # Clean raw IMAGE: <url> out of instruction and context
        clean_ins = re.sub(r'<div>\s*IMAGE:\s*https?://\S+\s*</div>', '', q["instruction"], flags=re.IGNORECASE)
        clean_ctx = re.sub(r'<div>\s*IMAGE:\s*https?://\S+\s*</div>', '', q["groupContext"], flags=re.IGNORECASE)

        question = {
            "id": f"q_{int(time.time() * 1000)}_{len(target_questions)}",
            "questionNumber": int(q["questionNumber"]) if str(q.get("questionNumber", "")).isdigit() else scoring_unit_count(target_questions) + 1,
            "type": output_type,
            "subType": sub_t, 
            "instruction": clean_ins, 
            "groupContext": clean_ctx,
            "leftTitle": left_title,
            "rightTitle": right_title,
            "text": q["text"], 
            "options": q["options"] if q["options"] else [],
            "correctAnswer": final_correct_answer
        }
        if choice_multiple_group_id:
            question["groupId"] = choice_multiple_group_id
        if allow_block_reuse:
            question["allowOptionReuse"] = True
        if group_image_url:
            question["groupImageUrl"] = group_image_url
            question["diagramImageUrl"] = group_image_url
            question["mapImageUrl"] = group_image_url
        attach_manual_explanation(
            question,
            q.get("manualExplanation") or explanations_by_number.get(str(q.get("questionNumber", "")))
        )
        target_questions.append(question)


def _is_writing_quiz_type(value: Any) -> bool:
    return "writ" in str(value or "").strip().lower()


def _document_declares_writing(doc) -> bool:
    for element in doc.element.body:
        if not element.tag.endswith("p"):
            continue
        text = Paragraph(element, doc).text.strip()
        if "[TYPE]" not in text.upper():
            continue
        parsed_type = re.sub(r"\[TYPE\]", "", text, flags=re.IGNORECASE).strip()
        if _is_writing_quiz_type(parsed_type):
            return True
    return False


def _writing_prompt_has_content(value: Any) -> bool:
    plain = html.unescape(re.sub(r"<[^>]+>", " ", str(value or ""))).replace("\xa0", " ")
    return bool(re.sub(r"\s+", " ", plain).strip())


def _writing_task_defaults(task_number: int) -> Dict[str, Any]:
    if task_number == 1:
        return {
            "id": "writing_task_1",
            "taskNumber": 1,
            "title": "Writing Task 1",
            "instructions": "You should spend about 20 minutes on this task. Write at least 150 words.",
            "prompt": "",
            "minimumWords": 150,
            "recommendedMinutes": 20,
            "order": 1,
        }
    return {
        "id": "writing_task_2",
        "taskNumber": 2,
        "title": "Writing Task 2",
        "instructions": "You should spend about 40 minutes on this task. Write at least 250 words.",
        "prompt": "",
        "minimumWords": 250,
        "recommendedMinutes": 40,
        "order": 2,
    }


def parse_writing_docx_to_quiz(doc):
    """Parse the dedicated two-task Writing grammar without manufacturing MCQ questions."""
    title, time_limit = "Untitled Writing Test", 60
    tasks: Dict[int, Dict[str, Any]] = {}
    current_task: Optional[Dict[str, Any]] = None
    in_prompt = False

    def require_task(tag: str) -> Dict[str, Any]:
        if current_task is None:
            raise DocxImportValidationError(f"Writing DOCX: [{tag}] must appear after [WRITING_TASK 1] or [WRITING_TASK 2].")
        return current_task

    def add_prompt_html(value: str):
        task = require_task("PROMPT")
        if value:
            task["prompt"] += f"<p>{html.escape(value)}</p>"

    for element in doc.element.body:
        if element.tag.endswith("p"):
            paragraph = Paragraph(element, doc)
            text = paragraph.text.strip()
            if not text:
                if in_prompt and current_task is not None:
                    media_html = paragraph_to_html(paragraph)
                    if media_html:
                        current_task["prompt"] += media_html
                continue

            title_match = re.match(r"^\s*\[TITLE\]\s*(.*)$", text, re.IGNORECASE)
            if title_match:
                title = title_match.group(1).strip() or title
                continue
            time_match = re.match(r"^\s*\[TIME\]\s*(.*)$", text, re.IGNORECASE)
            if time_match:
                digits = re.sub(r"\D", "", time_match.group(1))
                if digits:
                    time_limit = int(digits)
                continue
            if re.match(r"^\s*\[TYPE\]\s*.*$", text, re.IGNORECASE):
                continue

            task_header = WRITING_TASK_HEADER_RE.match(text)
            if task_header:
                task_number = int(task_header.group(1))
                if task_number in tasks:
                    raise DocxImportValidationError(f"Writing DOCX: [WRITING_TASK {task_number}] appears more than once.")
                if task_number == 2 and 1 not in tasks:
                    raise DocxImportValidationError("Writing DOCX: [WRITING_TASK 1] must appear before [WRITING_TASK 2].")
                current_task = _writing_task_defaults(task_number)
                tasks[task_number] = current_task
                in_prompt = False
                continue

            prompt_match = WRITING_PROMPT_RE.match(text)
            if prompt_match:
                require_task("PROMPT")
                in_prompt = True
                add_prompt_html(prompt_match.group(1).strip())
                continue

            field_match = WRITING_TASK_FIELD_RE.match(text)
            if field_match:
                field, raw_value = field_match.groups()
                task = require_task(field.upper())
                value = raw_value.strip()
                in_prompt = False
                field = field.upper()
                if field == "TASK_TITLE":
                    task["title"] = value or task["title"]
                elif field in {"INSTRUCTIONS", "TASK_INSTRUCTIONS"}:
                    task["instructions"] = value or task["instructions"]
                elif field in {"MIN_WORDS", "MINIMUM_WORDS", "MINUTES", "RECOMMENDED_MINUTES"}:
                    digits = re.sub(r"\D", "", value)
                    if not digits or int(digits) < 1:
                        raise DocxImportValidationError(f"Writing DOCX: [{field}] needs a positive whole number.")
                    if field in {"MIN_WORDS", "MINIMUM_WORDS"}:
                        task["minimumWords"] = int(digits)
                    else:
                        task["recommendedMinutes"] = int(digits)
                else:
                    clean_val = html.unescape(value).replace("&amp;", "&").strip()
                    parsed_url = urllib.parse.urlparse(clean_val)
                    if not clean_val or parsed_url.scheme != "https" or not parsed_url.netloc:
                        raise DocxImportValidationError("Writing DOCX: [MEDIA] must contain one public HTTPS URL.")
                    task["mediaUrl"] = clean_val
                continue

            if in_prompt:
                current_task["prompt"] += paragraph_to_html(paragraph)

        elif element.tag.endswith("tbl") and in_prompt and current_task is not None:
            current_task["prompt"] += table_to_html(Table(element, doc))

    writing_tasks = [tasks[number] for number in sorted(tasks)]
    for task in writing_tasks:
        if not task.get("categoryId"):
            task["categoryId"] = compute_canonical_writing_category(task)
    return {
        "id": f"quiz_{int(time.time() * 1000)}",
        "title": title,
        "type": "Writing",
        "audioUrl": "",
        "timeLimit": time_limit,
        "passage": "",
        "sections": [],
        "questions": [],
        "writingTasks": writing_tasks,
        "active": False,
        "maxAttempts": 1,
        "audience": "ALL",
        "targetStudentIds": [],
        "folder": "Root",
        "isSEBRequired": False,
        "passcode": "",
        "scheduledStart": "",
        "scheduledEnd": ""
    }


def docx_quiz_validation_error(quiz: Dict[str, Any]) -> Optional[str]:
    """Return an import-safe validation message, or None when this parser result is usable."""
    if _is_writing_quiz_type(quiz.get("type")):
        raw_tasks = quiz.get("writingTasks") if isinstance(quiz.get("writingTasks"), list) else []
        tasks_by_number = {
            int(task.get("taskNumber")): task
            for task in raw_tasks
            if isinstance(task, dict) and str(task.get("taskNumber", "")).isdigit()
        }
        missing = [str(number) for number in (1, 2) if number not in tasks_by_number]
        if missing:
            return "Writing DOCX phải có cả [WRITING_TASK 1] và [WRITING_TASK 2]."
        empty_prompts = [str(number) for number in (1, 2) if not _writing_prompt_has_content(tasks_by_number[number].get("prompt"))]
        if empty_prompts:
            return f"Writing DOCX: Task {', '.join(empty_prompts)} thiếu nội dung sau [PROMPT]."
        return None
    if not quiz.get("questions"):
        return "Lỗi: Không trích xuất được câu hỏi nào. Hãy chắc chắn bạn đã gắn đủ thẻ [PASSAGE] và [QUESTIONS]."
    for question in quiz["questions"]:
        if not isinstance(question, dict) or question.get("type") != "CHOICE":
            continue
        options = question.get("options") if isinstance(question.get("options"), list) else []
        answer = question.get("correctAnswer")
        if not isinstance(answer, int) or isinstance(answer, bool) or not 0 <= answer < len(options):
            number = question.get("questionNumber") or question.get("id") or "?"
            return f"Câu {number}: đáp án [CHOICE] thiếu hoặc không khớp lựa chọn. Kiểm tra dòng *A/*B/... trong DOCX."
    return None


def parse_docx_to_quiz(doc):
    if _document_declares_writing(doc):
        return parse_writing_docx_to_quiz(doc)

    title, time_limit, quiz_type, audio_url = "Untitled Mock Test", 60, "Reading", ""
    sections = []
    passage_level_explanations: Dict[str, Dict[str, Any]] = {}
    
    current_passage = ""
    current_questions = []
    
    state = "META"
    block_type = None
    current_block_lines = []

    def flush_block():
        nonlocal current_block_lines, block_type
        if block_type and current_block_lines:
            process_block(block_type, current_block_lines, current_questions)
        current_block_lines = []

    for element in doc.element.body:
        if element.tag.endswith('p'):
            para = Paragraph(element, doc)
            text = para.text.strip()
            if not text:
                media_html = paragraph_to_html(para)
                if not media_html:
                    continue
                if state == "PASSAGE":
                    current_passage += f"<div style='margin-bottom:12px;'>{media_html}</div>"
                elif state == "QUESTIONS" and block_type:
                    current_block_lines.append(para)
                continue
            text_upper = text.upper()
            
            if "[TITLE]" in text_upper: title = re.sub(r'\[TITLE\]', '', text, flags=re.IGNORECASE).strip(); continue
            if "[TIME]" in text_upper: 
                try: time_limit = int(re.sub(r'\D', '', text))
                except: pass
                continue
            if "[TYPE]" in text_upper: quiz_type = re.sub(r'\[TYPE\]', '', text, flags=re.IGNORECASE).strip(); continue
            if "[AUDIO]" in text_upper: audio_url = re.sub(r'\[AUDIO\]', '', text, flags=re.IGNORECASE).strip(); continue
            exp_match = RE_MANUAL_EXPLANATION.match(text)
            if state == "PASSAGE" and exp_match:
                number_str, raw = exp_match.groups()
                nums = parse_manual_explanation_target_numbers(number_str)
                active_explanation_targets = nums
                parsed = parse_manual_explanation_text(raw)
                for k in nums:
                    passage_level_explanations[str(k)] = parsed
                continue
            if state == "PASSAGE" and active_explanation_targets:
                if is_continuation_paragraph(text):
                    for k in active_explanation_targets:
                        prev = passage_level_explanations.get(str(k), {}).get("rawText", "")
                        combined = (prev + "\n\n" + text.strip()) if prev else text.strip()
                        passage_level_explanations[str(k)] = parse_manual_explanation_text(combined)
                    continue
                else:
                    active_explanation_targets = []
            
            if "[PASSAGE]" in text_upper:
                flush_block()
                active_explanation_targets = []
                if current_passage or current_questions:
                    sections.append({"passage": current_passage, "questions": current_questions})
                current_passage, current_questions = "", []
                state = "PASSAGE"
                block_type = None
                continue
            
            if "[QUESTIONS]" in text_upper:
                flush_block()
                active_explanation_targets = []
                state = "QUESTIONS"
                block_type = None
                continue

            if state == "PASSAGE":
                html = paragraph_to_html(para)
                if html: current_passage += f"<div style='margin-bottom:12px;'>{html}</div>"
            elif state == "QUESTIONS":
                match = re.search(r'\[(/?\w+)\]', text_upper)
                if match and match.group(1) in VALID_BLOCK_TYPES:
                    flush_block()
                    active_explanation_targets = []
                    block_type = match.group(1)
                    continue
                if not block_type and exp_match:
                    number_str, raw = exp_match.groups()
                    nums = parse_manual_explanation_target_numbers(number_str)
                    active_explanation_targets = nums
                    parsed = parse_manual_explanation_text(raw)
                    for k in nums:
                        passage_level_explanations[str(k)] = parsed
                    continue
                if not block_type and active_explanation_targets:
                    if is_continuation_paragraph(text):
                        for k in active_explanation_targets:
                            prev = passage_level_explanations.get(str(k), {}).get("rawText", "")
                            combined = (prev + "\n\n" + text.strip()) if prev else text.strip()
                            passage_level_explanations[str(k)] = parse_manual_explanation_text(combined)
                        continue
                    else:
                        active_explanation_targets = []
                
                if block_type:
                    current_block_lines.append(para)
                
        elif element.tag.endswith('tbl'):
            if state == "PASSAGE":
                current_passage += table_to_html(Table(element, doc))
            elif state == "QUESTIONS" and block_type:
                current_block_lines.append(Table(element, doc))

    flush_block()
    if current_passage or current_questions:
        sections.append({"passage": current_passage, "questions": current_questions})

    # Gắn passageIndex để FE giữ 1 nguồn chân lý (mảng phẳng) và ánh xạ đúng section.
    for si, sec in enumerate(sections):
        for q in sec["questions"]:
            q["passageIndex"] = si
            if not q.get("categoryId"):
                q["categoryId"] = compute_canonical_category_id(q, quiz_type, si)

    all_questions = []
    for sec in sections: all_questions.extend(sec["questions"])
    for index, question in enumerate(all_questions, start=1):
        if not question.get("manualExplanation"):
            attach_manual_explanation(question, passage_level_explanations.get(str(index)))
        if not question.get("categoryId"):
            question["categoryId"] = compute_canonical_category_id(question, quiz_type, question.get("passageIndex", 0))

    return {
        "id": f"quiz_{int(time.time() * 1000)}",
        "title": title,
        "type": quiz_type,
        "audioUrl": audio_url,
        "timeLimit": time_limit,
        "passage": sections[0]["passage"] if sections else "",
        "sections": sections,
        "questions": all_questions,
        "active": False,
        "maxAttempts": 1,
        "audience": "ALL",
        "targetStudentIds": [],
        "folder": "Root",
        "isSEBRequired": False,
        "passcode": "",
        "scheduledStart": "",
        "scheduledEnd": ""
    }

def _validated_docx_bytes(raw: bytes, filename: str, content_type: str = ""):
    filename = str(filename or "").lower()
    content_type = str(content_type or "").lower()
    if not filename.endswith(".docx") or (content_type and content_type not in {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/octet-stream",
    }):
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail="Only .docx files are accepted.")
    if len(raw) > MAX_DOCX_UPLOAD_BYTES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="DOCX is larger than 20 MB.")
    if not raw:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The uploaded DOCX is empty.")
    if not zipfile.is_zipfile(io.BytesIO(raw)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The uploaded file is not a valid DOCX archive.")

    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        members = archive.infolist()
        uncompressed_size = sum(member.file_size for member in members)
        if len(members) > MAX_DOCX_ZIP_MEMBERS or uncompressed_size > MAX_DOCX_UNCOMPRESSED_BYTES:
            raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="DOCX archive is too large to process safely.")
        if any(member.flag_bits & 0x1 for member in members):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Encrypted DOCX files are not supported.")
        if "[Content_Types].xml" not in archive.namelist() or "word/document.xml" not in archive.namelist():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The uploaded archive is not a Word document.")

    return docx.Document(io.BytesIO(raw))


async def read_validated_docx_upload(file: UploadFile, include_raw: bool = False):
    raw = await file.read(MAX_DOCX_UPLOAD_BYTES + 1)
    document = _validated_docx_bytes(raw, str(file.filename or ""), str(file.content_type or ""))
    return (document, raw) if include_raw else document

@app.post("/api/upload_docx")
async def upload_docx(
    file: UploadFile = File(...),
    request: Request = None,
):
    _verify_api_request_guard(request, teacher_only=True, rate_bucket="upload_docx", max_per_minute=30)
    try:
        doc = await read_validated_docx_upload(file)
        quiz = parse_docx_to_quiz(doc)
        validation_error = docx_quiz_validation_error(quiz)
        if validation_error:
            return {"success": False, "error": validation_error}
        return {"success": True, "quiz": quiz}
    except HTTPException:
        raise
    except DocxImportValidationError as exc:
        return {"success": False, "error": _redact_exception(exc)}
    except Exception as e:
        print(f"DOCX parse failed: {e}")
        traceback.print_exc()
        return {"success": False, "error": "Không thể xử lý file DOCX này. Hãy kiểm tra lại định dạng file và thử lại."}


@app.post("/api/upload_docx_batch")
async def upload_docx_batch(
    files: List[UploadFile] = File(...),
    request: Request = None,
):
    """Parse each selected formatted DOCX without persisting a partial Quest chain.

    The client receives ordered, per-file results and can only create the Quest after
    every file has parsed successfully and the teacher explicitly confirms it.
    """
    _verify_api_request_guard(request, teacher_only=True, rate_bucket="upload_docx_batch", max_per_minute=20)
    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Select at least one DOCX file.")
    if len(files) > MAX_DOCX_BATCH_FILES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"A batch can contain at most {MAX_DOCX_BATCH_FILES} DOCX files.",
        )

    results: List[Dict[str, Any]] = []
    for index, file in enumerate(files):
        filename = str(file.filename or f"document-{index + 1}.docx")
        try:
            document = await read_validated_docx_upload(file)
            quiz = parse_docx_to_quiz(document)
            validation_error = docx_quiz_validation_error(quiz)
            if validation_error:
                raise DocxImportValidationError(validation_error)
            results.append({"index": index, "filename": filename, "success": True, "quiz": quiz})
        except HTTPException as exc:
            results.append({"index": index, "filename": filename, "success": False, "error": str(exc.detail)})
        except DocxImportValidationError as exc:
            results.append({"index": index, "filename": filename, "success": False, "error": _redact_exception(exc)})
        except Exception as exc:
            print(f"DOCX batch parse failed for {filename}: {exc}")
            traceback.print_exc()
            results.append({
                "index": index,
                "filename": filename,
                "success": False,
                "error": "Không thể xử lý file DOCX này. Kiểm tra định dạng rồi thử lại.",
            })

    return {"success": all(item["success"] for item in results), "results": results}

@app.post("/api/upload_docx_supplement")
async def upload_docx_supplement(
    file: UploadFile = File(...),
    request: Request = None,
):
    _verify_api_request_guard(request, teacher_only=True, rate_bucket="upload_docx_supplement", max_per_minute=30)
    try:
        doc = await read_validated_docx_upload(file)
        quiz = parse_docx_to_quiz(doc)
        explanations = extract_docx_manual_explanations(doc)
        if (not quiz.get("questions") or len(quiz["questions"]) == 0) and not explanations:
            return {"success": False, "error": "Không trích xuất được passage/câu hỏi hoặc [EXPLANATION] nào từ file bổ sung."}
        return {"success": True, "quiz": quiz, "explanations": explanations}
    except HTTPException:
        raise
    except Exception as e:
        print(f"DOCX supplement parse failed: {e}")
        traceback.print_exc()
        return {"success": False, "error": "Không thể xử lý file DOCX bổ sung này. Hãy kiểm tra lại định dạng file và thử lại."}


def _cloud_vision_document_ocr(image_bytes: bytes, timeout_s: float = 30.0) -> Tuple[str, str]:
    """Call Google Cloud Vision REST API (DOCUMENT_TEXT_DETECTION) using the GCP service account token."""
    flag = os.environ.get("ENABLE_GCP_VERTEX", "1").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return "", "GCP_DISABLED"
    token, _ = _get_gcp_access_token_and_project()
    if not token:
        return "", "GCP_UNCONFIGURED"
    if not _check_and_increment_gcp_quota():
        return "", "GCP_DAILY_CAP_REACHED"

    b64_content = base64.b64encode(image_bytes).decode("ascii")
    url = "https://vision.googleapis.com/v1/images:annotate"
    body = {
        "requests": [
            {
                "image": {"content": b64_content},
                "features": [{"type": "DOCUMENT_TEXT_DETECTION"}],
            }
        ]
    }
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            }
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        responses = data.get("responses") or []
        if not responses:
            return "", "VISION_EMPTY"
        first = responses[0]
        full_text = ((first.get("fullTextAnnotation") or {}).get("text") or "").strip()
        return (full_text, "") if full_text else ("", "NO_TEXT_DETECTED")
    except Exception as exc:
        return "", f"VISION_ERROR: {_redact_exception(exc)}"


@app.post("/api/scan_exam_page")
async def scan_exam_page(
    files: List[UploadFile] = File(...),
    request: Request = None,
):
    """Scan 1-5 printed/scanned IELTS exam pages (PNG, JPG, WEBP, or PDF) using Cloud Vision OCR
    and Vertex AI Gemini 2.5 Pro (with fallback to free Gemini API) to generate sections & questions.
    """
    _verify_api_request_guard(request, teacher_only=True, rate_bucket="scan_exam_page", max_per_minute=20)
    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Vui lòng tải lên ít nhất 1 file.")
    if len(files) > 5:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Tối đa 5 file mỗi lần quét.")

    ocr_texts: List[str] = []
    inline_parts: List[Dict[str, Any]] = []

    for file in files:
        raw_bytes = await file.read(MAX_SCAN_UPLOAD_BYTES + 1)
        if len(raw_bytes) > MAX_SCAN_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Exam scan exceeds the configured size limit.")
        if not raw_bytes:
            continue
        filename = str(file.filename or "").lower()
        content_type = str(file.content_type or "").lower()

        # Determine MIME
        if filename.endswith(".pdf") or "pdf" in content_type:
            mime = "application/pdf"
        elif filename.endswith(".png") or "png" in content_type:
            mime = "image/png"
        elif filename.endswith((".jpg", ".jpeg")) or "jpeg" in content_type or "jpg" in content_type:
            mime = "image/jpeg"
        elif filename.endswith(".webp") or "webp" in content_type:
            mime = "image/webp"
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Định dạng file không hỗ trợ: {file.filename}. Vui lòng chọn ảnh (PNG, JPG, WEBP) hoặc PDF."
            )

        # If image, attempt Cloud Vision DOCUMENT_TEXT_DETECTION for high-precision OCR layout
        if mime.startswith("image/"):
            ocr_text, _ = await asyncio.to_thread(_cloud_vision_document_ocr, raw_bytes)
            if ocr_text:
                ocr_texts.append(ocr_text)

        b64 = base64.b64encode(raw_bytes).decode("ascii")
        inline_parts.append({
            "inlineData": {
                "mimeType": mime,
                "data": b64
            }
        })

    if not inline_parts and not ocr_texts:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Không đọc được dữ liệu từ các file đã tải lên.")

    ocr_context = "\n--- OCR DETECTED TEXT ---\n" + "\n\n".join(ocr_texts) if ocr_texts else ""
    sys_prompt = (
        "You are an expert IELTS Exam Architect and DOCX Formatter. "
        "Your task is to convert the scanned IELTS test page(s) into valid IELTS OS parser format "
        "strictly following the DOCX Formatter Playbook:\n\n"
        "Document Structure:\n"
        "[TITLE] Scanned IELTS Practice Test\n"
        "[TIME] 20\n"
        "[TYPE] Reading\n\n"
        "[PASSAGE]\n"
        "Passage Title\n"
        "Passage paragraphs verbatim...\n\n"
        "[QUESTIONS]\n"
        "Use appropriate question block tags:\n"
        "- [BLANK] for summary, sentence, table, flowchart completion with [xx] ______ and *answer lines\n"
        "- [CHOICE] for multiple choice questions with A. B. C. D. options and *Answer key lines\n"
        "- [DRAG] or [MAP_DRAG] for drag-and-drop or map labelling with OPTIONS: and *Answer key lines\n"
        "- [MATCHING] for matching headings/features/information with *Answer key lines\n\n"
        "CRITICAL RULES:\n"
        "1. Never skip any question visible on the page. Preserve original question numbers (e.g. 21 to 26).\n"
        "2. Include accurate answer keys prefixed with asterisk (*) based on the text or markings on the test.\n"
        "3. Output ONLY the plain text playbook format without markdown code blocks, backticks, or conversational preamble."
    )

    user_parts: List[Dict[str, Any]] = [{"text": f"Please transcribe and format this IELTS test page into IELTS OS playbook format.\n{ocr_context}"}]
    user_parts.extend(inline_parts)
    contents = [{"role": "user", "parts": user_parts}]

    # Step 2: Attempt Vertex AI Gemini 2.5 Pro first
    formatted_text = ""
    vertex_model = os.environ.get("VERTEX_SCAN_MODEL", "gemini-2.5-pro")
    text, err = await asyncio.to_thread(
        _vertex_gemini_generate,
        contents,
        system_instruction=sys_prompt,
        model=vertex_model,
        temperature=0.1,
        max_output_tokens=8192,
        thinking_budget=2048,
        timeout_s=90.0,
    )
    if text:
        formatted_text = text
    else:
        # Fallback to free Gemini API Studio keys
        gemini_keys = _rotated_api_keys("gemini_scan", _api_key_pool("GEMINI_API_KEY", "GOOGLE_API_KEY"))
        for g_key in gemini_keys:
            image_inputs = []
            for ip in inline_parts:
                idata = ip.get("inlineData") or {}
                if idata.get("mimeType", "").startswith("image/"):
                    image_inputs.append({"mime_type": idata["mimeType"], "data": idata["data"]})
            g_text, g_err = await asyncio.to_thread(
                _gemini_chat_once,
                g_key,
                "gemini-3-flash-preview",
                sys_prompt,
                user_parts[0]["text"],
                8192,
                0.1,
                False,
                75.0,
                image_inputs,
            )
            if g_text:
                formatted_text = g_text
                break

    if not formatted_text:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Không thể bóc tách đề thi từ ảnh/PDF ({err or 'AI models unavailable'}). Vui lòng thử lại.",
        )

    # Clean any accidental markdown code fences
    cleaned = re.sub(r"^```[a-zA-Z]*\n", "", formatted_text.strip())
    cleaned = re.sub(r"\n```$", "", cleaned.strip())

    # Parse into quiz via python-docx
    doc = docx.Document()
    for line in cleaned.splitlines():
        doc.add_paragraph(line)

    quiz = parse_docx_to_quiz(doc)
    return {
        "success": True,
        "quiz": quiz,
        "rawText": cleaned,
    }


def _pipeline_quiz_for_catalog(result: Dict[str, Any], delivery_mode: str, publication_policy: str, actor: Dict[str, Any]) -> Dict[str, Any]:
    quiz = dict(result.get("parser_quiz") or {})
    if not quiz:
        raise ValueError("Parser-verified quiz is missing.")
    quiz_id = f"generated_{str(result.get('job_id') or '')}"
    if not re.fullmatch(r"generated_[a-f0-9]{16,64}", quiz_id):
        raise ValueError("Generated job ID is invalid.")
    now = int(time.time() * 1000)
    quiz.update({
        "id": quiz_id,
        "active": publication_policy == "publish_when_ready",
        "folder": "AI generated",
        "revision": 1,
        "updatedAt": now,
        "pipelineValidation": {
            "state": "PASS",
            "status": "READY_FOR_REVIEW",
            "jobId": result.get("job_id"),
            "roundTripState": result.get("round_trip_state"),
        },
        "deliveryAudit": [{
            "at": now, "actor": actor.get("email", ""), "action": "pipeline_import",
            "oldMode": "", "newMode": delivery_mode,
            "oldPublished": False, "newPublished": publication_policy == "publish_when_ready",
            "batchId": result.get("batch_id", ""),
        }],
    })
    return _with_delivery_mode(quiz, delivery_mode)


def _trusted_exam_generation_media_base_url(request: Request) -> str:
    """Use a configured canonical origin, or the known HTTPS app origin for this request."""
    configured = os.environ.get("EXAM_GENERATION_MEDIA_BASE_URL", "").strip().rstrip("/")
    if configured:
        parsed = urllib.parse.urlparse(configured)
        if parsed.scheme != "https" or not parsed.netloc or parsed.path not in {"", "/"}:
            raise ValueError("EXAM_GENERATION_MEDIA_BASE_URL must be an HTTPS origin without a path.")
        return configured
    forwarded_scheme = str(request.headers.get("x-forwarded-proto") or request.url.scheme).split(",", 1)[0].strip().lower()
    forwarded_host = str(request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc).split(",", 1)[0].strip().lower()
    candidate = f"{forwarded_scheme}://{forwarded_host}".rstrip("/")
    if candidate in ALLOWED_ORIGINS and candidate.startswith("https://"):
        return candidate
    # Text-only documents remain processable locally. Embedded media will later
    # fail closed in the pipeline until a trusted HTTPS origin is configured.
    return ""


def _safe_pipeline_message(value: Any, fallback: str) -> str:
    message = str(value or "").strip() or fallback
    message = re.sub(r"(?:[A-Za-z]:)?[\\/][^\s;,:]+", "[private path]", message)
    return message[:700]


def _public_pipeline_diagnostics(issues: Any) -> List[Dict[str, Any]]:
    from api.exam_generation_durable import _public_diagnostics
    diagnostics = _public_diagnostics(issues)
    for item in diagnostics:
        for key in ('message', 'details', 'remaining_reason'):
            if key in item:
                item[key] = _safe_pipeline_message(item[key], '')
    return diagnostics


def _public_exam_batch(store: Any, batch: Dict[str, Any]) -> Dict[str, Any]:
    from exam_generator.pipeline import PIPELINE_VERSION
    return store.public_batch(batch, current_pipeline_version=PIPELINE_VERSION)


def _durable_upload_failure(exc: Exception) -> Tuple[str, str]:
    """Return a safe, actionable row-level diagnosis without exposing cloud paths."""
    detail = _redact_exception(exc).lower()
    if "specified bucket does not exist" in detail or ("bucket" in detail and "not found" in detail):
        return "Firebase Storage is not provisioned for the configured bucket.", "STORAGE_BUCKET_NOT_FOUND"
    if "permission" in detail or "forbidden" in detail or "403" in detail:
        return "The Firebase service account cannot write to the configured Storage bucket.", "STORAGE_PERMISSION"
    return "The source file could not be stored durably.", "DURABLE_UPLOAD"


def _trusted_direct_upload_origin(request: Request) -> str:
    """Return the exact browser origin used to bind a resumable Storage session."""
    raw_origin = str(request.headers.get("origin") or "").strip().rstrip("/")
    parsed = urllib.parse.urlparse(raw_origin)
    if (
        not raw_origin
        or parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.path not in {"", "/"}
        or parsed.params
        or parsed.query
        or parsed.fragment
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="A trusted browser origin is required for direct upload.")
    localhost = re.fullmatch(r"http://(?:localhost|127\.0\.0\.1)(?::\d+)?", raw_origin) is not None
    if raw_origin not in ALLOWED_ORIGINS and not localhost:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This browser origin cannot upload raw DOCX files.")
    return raw_origin


def _direct_docx_metadata(value: Any, index: int) -> Dict[str, Any]:
    if not isinstance(value, dict):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"File {index + 1} metadata is invalid.")
    raw_name = str(value.get("name") or "").replace("\\", "/").split("/")[-1].strip()
    if not raw_name or len(raw_name) > 260 or not raw_name.lower().endswith(".docx") or any(ord(char) < 32 for char in raw_name):
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=f"File {index + 1} must have a valid .docx filename.")
    raw_size = value.get("size")
    if isinstance(raw_size, bool):
        raw_size = 0
    try:
        size_bytes = int(raw_size)
    except (TypeError, ValueError):
        size_bytes = 0
    if size_bytes <= 0 or size_bytes > MAX_DOCX_UPLOAD_BYTES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=f"{raw_name} must be between 1 byte and 20 MB.")
    supplied_type = str(value.get("content_type") or "").strip().lower()
    allowed_types = {
        "",
        "application/octet-stream",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }
    if supplied_type not in allowed_types:
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=f"{raw_name} is not a DOCX upload.")
    return {
        "name": raw_name,
        "size": size_bytes,
        "content_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }


def _direct_upload_fingerprint(files: List[Dict[str, Any]], delivery_mode: str, publication_policy: str) -> str:
    canonical = {
        "files": files,
        "delivery_mode": delivery_mode,
        "publication_policy": publication_policy,
    }
    encoded = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _direct_upload_failure(exc: Exception) -> Tuple[str, str]:
    detail = str(exc or "").casefold()
    name = exc.__class__.__name__.casefold()
    if "notfound" in name or "not found" in detail or "404" in detail:
        return "The browser upload did not reach durable Storage.", "DIRECT_UPLOAD_MISSING"
    if "size" in detail:
        return "The stored file size does not match the selected DOCX.", "DIRECT_UPLOAD_SIZE"
    if "metadata" in detail or "reserved" in detail or "outside" in detail:
        return "The stored file does not match its reserved upload slot.", "DIRECT_UPLOAD_BINDING"
    message, code = _durable_upload_failure(exc)
    return message, "DIRECT_UPLOAD_STORAGE" if code == "DURABLE_UPLOAD" else code


def _is_firestore_transaction_contention(exc: Exception) -> bool:
    """A duplicate browser advance is safe; it must not become a user-visible 503."""
    detail = str(exc or "").casefold()
    return "transaction" in detail and ("contention" in detail or "aborted" in detail)


def _pipeline_row_patch(result: Any, original_filename: str, *, output_blob: str = "", result_blob: str = "", parser_blob: str = "", issues_blob: str = "") -> Dict[str, Any]:
    payload = result.to_dict()
    return {
        "status": str(payload.get("status") or "FAILED"),
        "original_filename": original_filename,
        "job_id": str(payload.get("job_id") or ""),
        "docx_job_id": str(payload.get("job_id") or "") if output_blob else "",
        "detected_skill": str(payload.get("detected_skill") or "Unknown"),
        "pipeline_version": str(payload.get("pipeline_version") or ""),
        "source_coverage": dict(payload.get("source_coverage") or {}),
        "structure_state": str(payload.get("structure_state") or "NOT_RUN"),
        "question_count": int(payload.get("question_count") or 0),
        "solved_count": int(payload.get("solved_count") or 0),
        "explanation_count": int(payload.get("explanation_count") or 0),
        "validation_state": str(payload.get("validation_state") or "UNKNOWN"),
        "repair_count": int(payload.get("repair_count") or 0),
        "round_trip_state": str(payload.get("round_trip_state") or "NOT_RUN"),
        "media_count": int(payload.get("media_count") or 0),
        "media_round_trip_state": str(payload.get("media_round_trip_state") or "NOT_RUN"),
        "progress": dict(payload.get("progress") or {}),
        "error": _safe_pipeline_message(payload.get("error"), "The file did not complete.") if payload.get("error") else "",
        "publish_error": _safe_pipeline_message(payload.get("publish_error"), "") if payload.get("publish_error") else "",
        "diagnostics": _public_pipeline_diagnostics(payload.get("issues")),
        "output_blob": output_blob,
        "result_blob": result_blob,
        "parser_blob": parser_blob,
        "issues_blob": issues_blob,
    }


def _publish_pipeline_quiz(result: Any, batch_id: str, delivery_mode: str, publication_policy: str, actor_email: str, pipeline: Any) -> None:
    """Catalog import remains fail-closed and is independent from other files."""
    payload = result.to_dict()
    payload["batch_id"] = batch_id
    database = _firebase_admin_firestore_client()
    quiz = _pipeline_quiz_for_catalog(payload, delivery_mode, publication_policy, {"email": actor_email})
    database_quiz = _quiz_collection(database).document(quiz["id"])
    existing = database_quiz.get()
    if existing.exists:
        previous = existing.to_dict() or {}
        if int(previous.get("revision") or 0) > 1:
            raise ValueError("Generated assessment was changed after import; refusing to overwrite it.")
        quiz["revision"] = int(previous.get("revision") or 0) + 1
    database_quiz.set(quiz)
    result.delivery_mode = delivery_mode
    result.publication_policy = publication_policy
    result.published = publication_policy == "publish_when_ready"
    if result.published:
        pipeline._transition(result.job_id, "APPROVED", {"publication": "AUTO_APPROVED", "batch_id": batch_id})
        pipeline._transition(result.job_id, "PUBLISHED", {"publication": "AUTO_PUBLISHED", "batch_id": batch_id})
        result.status = "PUBLISHED"


def _durable_lease_heartbeat_interval(lease_ms: int) -> float:
    """Renew a durable worker lease often enough to survive a blocked provider call."""
    return max(5.0, min(30.0, max(1.0, float(lease_ms) / 3_000.0)))


def _run_durable_exam_generation_file(store: Any, batch_id: str, worker_id: str, claim: Optional[Dict[str, Any]] = None) -> bool:
    """Claim and transform one file using /tmp only as disposable worker scratch space."""
    from exam_generator.pipeline import ExamGenerationPipeline, PipelineConfig

    lease_ms = max(90_000, min(15 * 60_000, int(os.environ.get("EXAM_GENERATION_LEASE_MS", "180000"))))
    claim = claim or store.claim_next_file(worker_id, wanted_batch_id=batch_id, max_active_workers=2, lease_ms=lease_ms)
    if not claim:
        return False
    row = dict(claim.get("row") or {})
    row_id = str(claim.get("row_id") or "")
    original_filename = str(row.get("original_filename") or "document.docx")
    job_id = str(row.get("job_id") or "")
    source_blob = str(row.get("source_blob") or "")
    if not row_id or not job_id or not source_blob:
        store.complete_file(claim["batch_id"], row_id, worker_id, {
            "status": "FAILED", "validation_state": "FAIL", "round_trip_state": "NOT_RUN",
            "error": "The durable source record is incomplete.", "diagnostics": [{"severity": "FAIL", "code": "DURABLE_SOURCE"}],
            "progress": {"stage": "FAILED"},
        })
        return True

    last_heartbeat = 0.0
    progress_lock = threading.Lock()
    lease_update_lock = threading.Lock()
    heartbeat_stop = threading.Event()
    lease_lost = threading.Event()
    latest_progress: Dict[str, Any] = {"stage": "PROCESSING"}
    heartbeat_interval_s = _durable_lease_heartbeat_interval(lease_ms)

    def progress_snapshot() -> Dict[str, Any]:
        with progress_lock:
            return dict(latest_progress)

    def renew_lease(progress: Optional[Dict[str, Any]] = None) -> Optional[bool]:
        """Return True when renewed, False when ownership was lost, None on a transient store error."""
        if lease_lost.is_set():
            return False
        try:
            with lease_update_lock:
                if lease_lost.is_set():
                    return False
                renewed = bool(store.update_progress(
                    claim["batch_id"], row_id, worker_id,
                    dict(progress or progress_snapshot()), lease_ms=lease_ms,
                ))
        except Exception:
            # A brief Firestore outage must not incorrectly mark a healthy worker
            # stale. A strict renewal is required before any durable side effect.
            return None
        if not renewed:
            lease_lost.set()
        return renewed

    def ensure_current_lease() -> bool:
        return renew_lease(progress_snapshot()) is True

    def heartbeat() -> None:
        while not heartbeat_stop.wait(heartbeat_interval_s):
            if renew_lease(progress_snapshot()) is False:
                return

    heartbeat_thread = threading.Thread(
        target=heartbeat,
        name=f"exam-generation-lease-{job_id[:12]}",
        daemon=True,
    )

    def stop_heartbeat() -> bool:
        heartbeat_stop.set()
        if heartbeat_thread.is_alive() and heartbeat_thread is not threading.current_thread():
            heartbeat_thread.join(timeout=5.0)
        return not heartbeat_thread.is_alive()

    def complete_current(patch: Dict[str, Any]) -> bool:
        # Fence terminal writes behind one final successful renewal, then stop the
        # concurrent heartbeat so it cannot race the lease-clearing transaction.
        if not ensure_current_lease() or not stop_heartbeat() or lease_lost.is_set():
            return False
        return bool(store.complete_file(claim["batch_id"], row_id, worker_id, patch))

    def report(progress: Dict[str, Any]) -> None:
        nonlocal last_heartbeat
        update = dict(progress or {})
        with progress_lock:
            latest_progress.update(update)
            snapshot = dict(latest_progress)
        now = time.monotonic()
        completed = int(update.get("question_completed") or 0)
        total = int(update.get("question_total") or 0)
        stage = str(update.get("stage") or "PROCESSING")
        if now - last_heartbeat >= 0.7 or (total and completed >= total) or stage in {"READY_FOR_REVIEW", "MANUAL_REVIEW", "FAILED"}:
            if renew_lease(snapshot) is True:
                last_heartbeat = now

    heartbeat_thread.start()
    try:
        report({"stage": "SOURCE_DOWNLOAD"})
        if not ensure_current_lease():
            return False
        source_generation = str(row.get("source_generation") or "")
        raw_source = (
            store.download_source(source_blob, source_generation)
            if source_generation
            else store.download_source(source_blob)
        )
        checkpoint = store.load_json(row['checkpoint_blob']) if row.get('checkpoint_blob') else None
        def persist_checkpoint(payload):
            if not ensure_current_lease():
                raise RuntimeError('Worker ownership was lost while checkpointing.')
            blob = store.upload_json(claim['batch_id'], job_id, 'checkpoint-' + uuid.uuid4().hex, payload)
            if not store.set_checkpoint(claim['batch_id'], row_id, worker_id, blob):
                raise RuntimeError('Checkpoint ownership changed; another worker will resume.')
        safe_filename = re.sub(r"[^A-Za-z0-9._-]+", "-", original_filename.replace("\\", "/").split("/")[-1]).strip("-.") or "source.docx"
        with tempfile.TemporaryDirectory(prefix="ielts-os-generation-") as work_root:
            work_path = Path(work_root)
            source_path = work_path / safe_filename
            source_path.write_bytes(raw_source)
            config = PipelineConfig(
                state_dir=work_path / "state",
                max_workers=1,
                question_workers=max(1, min(4, int(os.environ.get("EXAM_GENERATION_QUESTION_WORKERS", "2")))),
                media_base_url=str(claim.get("media_base_url") or ""),
            )
            pipeline = ExamGenerationPipeline(config=config)
            result = pipeline.generate(
                str(source_path),
                {
                    "delivery_mode": str(claim.get("delivery_mode") or "exam"),
                    "publication_policy": str(claim.get("publication_policy") or "draft"),
                    "batch_id": claim["batch_id"],
                },
                job_id=job_id,
                use_cache=False,
                on_progress=report,
                checkpoint=checkpoint,
                on_checkpoint=persist_checkpoint,
                work_budget_seconds=240,
            )
            if not ensure_current_lease():
                return False
            if result.status == 'QUEUED':
                if not stop_heartbeat():
                    return False
                return bool(store.defer_file(claim['batch_id'], row_id, worker_id, result.progress))
            output_blob = ""
            if result.output_path:
                output_path = Path(result.output_path)
                if output_path.suffix.lower() != ".docx" or not output_path.is_file():
                    raise ValueError("The pipeline returned an invalid DOCX output.")
                output_blob = store.upload_output(claim["batch_id"], job_id, f"{job_id}-IELTS-OS.docx", output_path.read_bytes())
                if not ensure_current_lease():
                    return False
            if result.status == "READY_FOR_REVIEW":
                try:
                    report({"stage": "PERSISTING_MEDIA"})
                    if not ensure_current_lease():
                        return False
                    store.persist_media(claim["batch_id"], str(pipeline.store.root / "media"))
                    report({"stage": "CATALOG_IMPORT"})
                    if not ensure_current_lease():
                        return False
                    _publish_pipeline_quiz(
                        result,
                        claim["batch_id"],
                        str(claim.get("delivery_mode") or "exam"),
                        str(claim.get("publication_policy") or "draft"),
                        str(claim.get("actor") or ""),
                        pipeline,
                    )
                except Exception as exc:
                    result.status = "MANUAL_REVIEW"
                    result.publish_error = "Catalog import or managed-media publication failed; the generated DOCX remains unpublished."
                    result.progress = {**dict(result.progress or {}), "stage": "MANUAL_REVIEW"}
                    result.issues = list(result.issues or []) + [{
                        "severity": "FAIL", "code": "CATALOG_OR_MEDIA", "message": _redact_exception(exc),
                    }]
            payload = result.to_dict()
            payload["batch_id"] = claim["batch_id"]
            payload["source_blob"] = source_blob
            payload.pop("output_path", None)
            if not ensure_current_lease():
                return False
            result_blob = store.upload_json(claim["batch_id"], job_id, "result", payload)
            parser_blob = store.upload_json(claim["batch_id"], job_id, "parser", result.parser_quiz) if isinstance(result.parser_quiz, dict) else ""
            issues_blob = store.upload_json(claim["batch_id"], job_id, "issues", {"issues": result.issues})
            if not ensure_current_lease():
                return False
            store.put_job(job_id, {
                "batch_id": claim["batch_id"], "original_filename": original_filename,
                "status": result.status, "output_blob": output_blob, "result_blob": result_blob,
                "parser_blob": parser_blob, "issues_blob": issues_blob,
            })
            patch = _pipeline_row_patch(
                result, original_filename, output_blob=output_blob, result_blob=result_blob,
                parser_blob=parser_blob, issues_blob=issues_blob,
            )
            return complete_current(patch)
    except Exception as exc:
        # The old worker must never terminally overwrite a row after its lease was
        # claimed elsewhere. Let the current/future owner resume it instead.
        if heartbeat_stop.is_set() or lease_lost.is_set() or not ensure_current_lease():
            return False
        print(f"Durable AI DOCX worker failed for {original_filename}: {exc}")
        traceback.print_exc()
        diagnostic_blob = ""
        try:
            diagnostic_blob = store.upload_json(claim["batch_id"], job_id, "worker-failure", {"error": _redact_exception(exc)})
            store.put_job(job_id, {"batch_id": claim["batch_id"], "status": "FAILED", "issues_blob": diagnostic_blob})
        except Exception:
            pass
        return complete_current({
            "status": "FAILED", "validation_state": "FAIL", "round_trip_state": "NOT_RUN",
            "error": "The isolated file worker stopped before producing a verified document.",
            "diagnostics": [{"severity": "FAIL", "code": "WORKER_FAILURE"}],
            "issues_blob": diagnostic_blob, "progress": {"stage": "FAILED"},
        })
    finally:
        stop_heartbeat()


@app.post("/api/exam-generation/batches/direct")
async def create_direct_exam_generation_batch(request: Request, payload: Dict[str, Any] = Body(...)):
    """Reserve rows and return origin/size/path-bound Storage upload sessions."""
    actor = _require_exam_manager(request)
    if not isinstance(payload, dict):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Direct-upload metadata is required.")
    delivery_mode = str(payload.get("delivery_mode") or "exam").strip().lower()
    publication_policy = str(payload.get("publication_policy") or "draft").strip().lower()
    if delivery_mode not in {"exam", "practice"} or publication_policy not in {"draft", "publish_when_ready"}:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid delivery mode or publication policy.")
    raw_files = payload.get("files")
    if not isinstance(raw_files, list) or not raw_files or len(raw_files) > MAX_DOCX_BATCH_FILES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="A batch accepts 1-20 DOCX files.")
    files = [_direct_docx_metadata(value, index) for index, value in enumerate(raw_files)]
    try:
        batch_id = _safe_idempotency_key(payload.get("idempotency_key"))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=_redact_exception(exc)) from exc
    origin = _trusted_direct_upload_origin(request)
    fingerprint = _direct_upload_fingerprint(files, delivery_mode, publication_policy)
    try:
        store = _firebase_exam_generation_store()
        existing = await asyncio.to_thread(store.load_batch, batch_id)
    except Exception as exc:
        print(f"Could not initialize direct raw DOCX upload: {exc}")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Durable upload storage is temporarily unavailable.") from exc
    idempotent_replay = bool(existing)
    if existing:
        if (
            str(existing.get("upload_kind") or "") != "DIRECT"
            or str(existing.get("upload_fingerprint") or "") != fingerprint
            or str(existing.get("actor") or "").casefold() != str(actor.get("email") or "").casefold()
        ):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Idempotency key was already used for a different upload.")
        batch = existing
    else:
        now = int(time.time() * 1000)
        rows: List[Dict[str, Any]] = []
        for index, metadata in enumerate(files):
            row_id = f"row_{index + 1}_{uuid.uuid4().hex[:16]}"
            source_blob = store.source_blob_name(batch_id, index, row_id, metadata["name"])
            rows.append({
                "index": index,
                "row_id": row_id,
                "job_id": uuid.uuid4().hex,
                "original_filename": metadata["name"],
                "source_blob": source_blob,
                "source_size": metadata["size"],
                "source_content_type": metadata["content_type"],
                "upload_kind": "DIRECT",
                "status": "STAGING",
                "progress": {"stage": "DIRECT_UPLOAD", "updatedAt": now},
                "attempt_count": 0,
                "updatedAt": now,
            })
        batch = {
            "batch_id": batch_id,
            "status": "STAGING",
            "upload_kind": "DIRECT",
            "upload_fingerprint": fingerprint,
            "delivery_mode": delivery_mode,
            "publication_policy": publication_policy,
            "actor": actor.get("email", ""),
            "actor_uid": actor.get("uid", ""),
            "media_base_url": _trusted_exam_generation_media_base_url(request),
            "createdAt": now,
            "updatedAt": now,
            "totalCount": len(rows),
            "completedCount": 0,
            "results": rows,
        }
        try:
            await asyncio.to_thread(store.create_batch, batch)
        except Exception as create_exc:
            try:
                existing = await asyncio.to_thread(store.load_batch, batch_id)
            except Exception as load_exc:
                raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Durable upload storage is temporarily unavailable.") from load_exc
            if not existing:
                raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="The durable upload batch could not be reserved.") from create_exc
            if (
                str(existing.get("upload_kind") or "") != "DIRECT"
                or str(existing.get("upload_fingerprint") or "") != fingerprint
                or str(existing.get("actor") or "").casefold() != str(actor.get("email") or "").casefold()
            ):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Idempotency key was already used for a different upload.")
            batch = existing
            idempotent_replay = True

    rows = sorted(
        [dict(row) for row in batch.get("results", []) if isinstance(row, dict)],
        key=lambda row: int(row.get("index") or 0),
    )
    semaphore = asyncio.Semaphore(4)

    async def prepare(row: Dict[str, Any]) -> Dict[str, Any]:
        descriptor: Dict[str, Any] = {
            "index": int(row.get("index") or 0),
            "row_id": str(row.get("row_id") or ""),
            "state": str(row.get("status") or "").upper(),
        }
        if descriptor["state"] != "STAGING":
            descriptor["state"] = "FINALIZED"
            return descriptor
        try:
            async with semaphore:
                session = await asyncio.to_thread(store.create_source_upload_session, batch_id, row, origin)
            descriptor["state"] = str(session.get("state") or "READY")
            upload_url = str(session.get("upload_url") or "")
            if upload_url:
                size_bytes = int(row.get("source_size") or 0)
                descriptor.update({
                    "method": "PUT",
                    "upload_url": upload_url,
                    "headers": {
                        "Content-Type": str(row.get("source_content_type") or "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
                        "Content-Range": f"bytes 0-{size_bytes - 1}/{size_bytes}",
                    },
                })
        except Exception as exc:
            message, code = _direct_upload_failure(exc)
            try:
                await asyncio.to_thread(store.stage_file, batch_id, descriptor["row_id"], {
                    "status": "FAILED",
                    "source_blob": "",
                    "error": message,
                    "diagnostics": [{"severity": "FAIL", "code": code, "stage": "DIRECT_UPLOAD"}],
                    "progress": {"stage": "FAILED"},
                })
            except Exception:
                pass
            descriptor.update({"state": "FAILED", "error": message})
        return descriptor

    uploads = await asyncio.gather(*(prepare(row) for row in rows))
    try:
        stored = await asyncio.to_thread(store.load_batch, batch_id)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="The upload batch was reserved, but its latest status is temporarily unavailable.") from exc
    response = {
        "success": True,
        "idempotent_replay": idempotent_replay,
        "batch": _public_exam_batch(store, stored or batch),
        "uploads": uploads,
    }
    return JSONResponse(content=response, headers={"Cache-Control": "no-store, private"})


@app.post("/api/exam-generation/batches/{batch_id}/finalize-upload")
async def finalize_direct_exam_generation_batch(batch_id: str, request: Request, payload: Dict[str, Any] = Body(...)):
    """Validate each uploaded object and atomically make valid rows runnable."""
    actor = _require_exam_manager(request)
    if not re.fullmatch(r"[A-Za-z0-9_-]{12,160}", batch_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Batch not found.")
    try:
        store = _firebase_exam_generation_store()
        batch = await asyncio.to_thread(store.load_batch, batch_id)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Durable upload storage is temporarily unavailable.") from exc
    if not batch:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Batch not found.")
    if str(batch.get("upload_kind") or "") != "DIRECT":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This batch does not use direct upload.")
    if str(batch.get("actor") or "").casefold() != str(actor.get("email") or "").casefold():
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the batch owner can finalize these uploads.")
    rows = sorted(
        [dict(row) for row in batch.get("results", []) if isinstance(row, dict)],
        key=lambda row: int(row.get("index") or 0),
    )
    expected_row_ids = [str(row.get("row_id") or "") for row in rows]
    supplied_row_ids = payload.get("row_ids") if isinstance(payload, dict) else None
    if not isinstance(supplied_row_ids, list) or [str(value) for value in supplied_row_ids] != expected_row_ids:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Finalize must include every reserved row in its original order.")
    semaphore = asyncio.Semaphore(4)

    async def finalize(row: Dict[str, Any]) -> Dict[str, Any]:
        row_id = str(row.get("row_id") or "")
        index = int(row.get("index") or 0)
        current_status = str(row.get("status") or "").upper()
        if current_status != "STAGING":
            return {"index": index, "row_id": row_id, "state": current_status}
        try:
            async with semaphore:
                raw, generation = await asyncio.to_thread(store.inspect_source_upload, batch_id, row)
                await asyncio.to_thread(
                    _validated_docx_bytes,
                    raw,
                    str(row.get("original_filename") or "document.docx"),
                    str(row.get("source_content_type") or ""),
                )
            activated = await asyncio.to_thread(store.stage_file, batch_id, row_id, {
                "status": "QUEUED",
                "source_generation": generation,
                "progress": {"stage": "QUEUED"},
            })
            if not activated:
                latest = await asyncio.to_thread(store.load_batch, batch_id) or {}
                latest_row = next((item for item in latest.get("results", []) if str(item.get("row_id") or "") == row_id), {})
                state = str(latest_row.get("status") or "").upper()
                if state == "STAGING":
                    raise RuntimeError("The verified source row could not be activated.")
                return {"index": index, "row_id": row_id, "state": state}
            return {"index": index, "row_id": row_id, "state": "QUEUED"}
        except HTTPException as exc:
            message, code = str(exc.detail), "SOURCE_VALIDATION"
        except Exception as exc:
            message, code = _direct_upload_failure(exc)
        try:
            await asyncio.to_thread(store.stage_file, batch_id, row_id, {
                "status": "FAILED",
                "source_blob": "",
                "error": message,
                "diagnostics": [{"severity": "FAIL", "code": code, "stage": "DIRECT_UPLOAD_VALIDATION"}],
                "progress": {"stage": "FAILED"},
            })
        except Exception:
            pass
        return {"index": index, "row_id": row_id, "state": "FAILED", "error": message}

    finalized = await asyncio.gather(*(finalize(row) for row in rows))
    try:
        stored = await asyncio.to_thread(store.load_batch, batch_id)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Upload verification could not persist its latest state; retrying is safe.") from exc
    if any(str(row.get("status") or "").upper() == "STAGING" for row in (stored or {}).get("results", []) if isinstance(row, dict)):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Upload verification is temporarily incomplete; retrying is safe.")
    return JSONResponse(
        content={"success": True, "batch": _public_exam_batch(store, stored or batch), "finalized": finalized},
        headers={"Cache-Control": "no-store, private"},
    )


@app.post("/api/exam-generation/batches")
async def create_exam_generation_batch(
    request: Request,
    files: List[UploadFile] = File(...),
    delivery_mode: str = Form("exam"),
    publication_policy: str = Form("draft"),
    idempotency_key: str = Form(""),
):
    actor = _require_exam_manager(request)
    delivery_mode = delivery_mode.strip().lower()
    publication_policy = publication_policy.strip().lower()
    if delivery_mode not in {"exam", "practice"} or publication_policy not in {"draft", "publish_when_ready"}:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid delivery mode or publication policy.")
    if not files or len(files) > MAX_DOCX_BATCH_FILES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="A batch accepts 1-20 DOCX files.")
    try:
        store = _firebase_exam_generation_store()
        batch_id = _safe_idempotency_key(idempotency_key) if idempotency_key else f"batch_{int(time.time() * 1000)}_{os.urandom(6).hex()}"
        existing = await asyncio.to_thread(store.load_batch, batch_id)
        if existing:
            if existing.get("delivery_mode") != delivery_mode or existing.get("publication_policy") != publication_policy:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Idempotency key was already used with different batch settings.")
            return {"success": True, "idempotent_replay": True, "batch": _public_exam_batch(store, existing)}
        media_base_url = _trusted_exam_generation_media_base_url(request)
        now = int(time.time() * 1000)
        rows = [{
            "index": index,
            "row_id": f"row_{index + 1}_{uuid.uuid4().hex[:16]}",
            "job_id": uuid.uuid4().hex,
            "original_filename": str(file.filename or f"document-{index + 1}.docx").replace("\\", "/").split("/")[-1],
            "status": "STAGING",
            "progress": {"stage": "STAGING", "updatedAt": now},
            "attempt_count": 0,
            "updatedAt": now,
        } for index, file in enumerate(files)]
        batch = {
            "batch_id": batch_id,
            "status": "QUEUED",
            "delivery_mode": delivery_mode,
            "publication_policy": publication_policy,
            "actor": actor.get("email", ""),
            "media_base_url": media_base_url,
            "createdAt": now,
            "updatedAt": now,
            "totalCount": len(rows),
            "completedCount": 0,
            "results": rows,
        }
        try:
            await asyncio.to_thread(store.create_batch, batch)
        except Exception:
            existing = await asyncio.to_thread(store.load_batch, batch_id)
            if not existing:
                raise
            if existing.get("delivery_mode") != delivery_mode or existing.get("publication_policy") != publication_policy:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Idempotency key was already used with different batch settings.")
            return {"success": True, "idempotent_replay": True, "batch": _public_exam_batch(store, existing)}
        for index, file in enumerate(files):
            row = rows[index]
            try:
                _, raw = await read_validated_docx_upload(file, include_raw=True)
                source_blob = await asyncio.to_thread(store.upload_source, batch_id, index, row["original_filename"], raw)
                staged = await asyncio.to_thread(store.stage_file, batch_id, row["row_id"], {
                    "status": "QUEUED", "source_blob": source_blob, "progress": {"stage": "QUEUED"},
                })
                if not staged:
                    raise RuntimeError("The durable source row could not be activated.")
            except HTTPException as exc:
                await asyncio.to_thread(store.stage_file, batch_id, row["row_id"], {
                    "status": "FAILED", "error": str(exc.detail),
                    "diagnostics": [{"severity": "FAIL", "code": "SOURCE_VALIDATION"}], "progress": {"stage": "FAILED"},
                })
            except Exception as exc:
                print(f"Durable raw DOCX upload failed for {row['original_filename']}: {exc}")
                traceback.print_exc()
                message, code = _durable_upload_failure(exc)
                await asyncio.to_thread(store.stage_file, batch_id, row["row_id"], {
                    "status": "FAILED", "error": message,
                    "diagnostics": [{"severity": "FAIL", "code": code}], "progress": {"stage": "FAILED"},
                })
        stored = await asyncio.to_thread(store.load_batch, batch_id)
        return {"success": True, "batch": _public_exam_batch(store, stored or batch)}
    except HTTPException:
        raise
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_redact_exception(exc)) from exc
    except Exception as exc:
        print(f"Could not create durable raw DOCX batch: {exc}")
        traceback.print_exc()
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Durable batch storage is temporarily unavailable. No raw DOCX job was started.") from exc


@app.post("/api/exam-generation/batches/{batch_id}/advance")
async def advance_exam_generation_batch(batch_id: str, request: Request, background_tasks: BackgroundTasks):
    """Claim one durable file and start a best-effort worker; leases make every retry safe."""
    actor = _require_exam_manager(request)
    if not re.fullmatch(r"[A-Za-z0-9_-]{12,160}", batch_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Batch not found.")
    try:
        store = _firebase_exam_generation_store()
        existing = await asyncio.to_thread(store.load_batch, batch_id)
        if not existing:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Batch not found.")
        worker_id = f"browser_{uuid.uuid4().hex}"
        lease_ms = max(90_000, min(15 * 60_000, int(os.environ.get("EXAM_GENERATION_LEASE_MS", "180000"))))
        claim = await asyncio.to_thread(store.claim_next_file, worker_id, wanted_batch_id=batch_id, max_active_workers=2, lease_ms=lease_ms)
        claimed = bool(claim)
        if claim:
            try:
                await asyncio.to_thread(_reserve_generation_budget, actor, batch_id, claim)
            except HTTPException:
                await asyncio.to_thread(store.complete_file, batch_id, str(claim.get("row_id") or ""), worker_id, {
                    "status": "QUEUED", "progress": {"stage": "BUDGET_WAIT"},
                })
                raise
            background_tasks.add_task(_run_durable_exam_generation_file, store, batch_id, worker_id, claim)
        batch = await asyncio.to_thread(store.load_batch, batch_id)
        return {"success": True, "claimed": claimed, "batch": _public_exam_batch(store, batch or existing)}
    except HTTPException:
        raise
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_redact_exception(exc)) from exc
    except Exception as exc:
        if _is_firestore_transaction_contention(exc):
            current = await asyncio.to_thread(store.load_batch, batch_id)
            return {"success": True, "claimed": False, "batch": _public_exam_batch(store, current or existing), "retry_after_ms": 2500}
        print(f"Could not advance durable raw DOCX batch {batch_id}: {exc}")
        traceback.print_exc()
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="The durable file worker is temporarily unavailable; retrying is safe.") from exc


@app.post("/api/exam-generation/batches/{batch_id}/retry")
async def retry_exam_generation_batch(batch_id: str, request: Request):
    """Requeue only provider failures; parser/manual-format failures remain fail-closed."""
    _require_exam_manager(request)
    if not re.fullmatch(r"[A-Za-z0-9_-]{12,160}", batch_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Batch not found.")
    try:
        store = _firebase_exam_generation_store()
        existing = await asyncio.to_thread(store.load_batch, batch_id)
        if not existing:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Batch not found.")
        retried = await asyncio.to_thread(store.retry_retriable_files, batch_id)
        batch = await asyncio.to_thread(store.load_batch, batch_id)
        return {"success": True, "retried": retried, "batch": _public_exam_batch(store, batch or existing)}
    except HTTPException:
        raise
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_redact_exception(exc)) from exc
    except Exception as exc:
        print(f"Could not retry durable raw DOCX batch {batch_id}: {exc}")
        traceback.print_exc()
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="The durable file retry is temporarily unavailable; retrying is safe.") from exc


@app.get("/api/exam-generation/batches/{batch_id}")
async def get_exam_generation_batch(batch_id: str, request: Request):
    _require_exam_manager(request)
    if not re.fullmatch(r"[A-Za-z0-9_-]{12,160}", batch_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Batch not found.")
    try:
        store = _firebase_exam_generation_store()
        batch = await asyncio.to_thread(store.load_batch, batch_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_redact_exception(exc)) from exc
    if not batch:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Batch not found.")
    return {"success": True, "batch": _public_exam_batch(store, batch)}


@app.post("/api/exam-generation/batches/{batch_id}/reprocess")
async def reprocess_exam_generation_batch(batch_id: str, request: Request):
    actor = _require_exam_manager(request)
    if not re.fullmatch(r"[A-Za-z0-9_-]{12,160}", batch_id):
        raise HTTPException(status_code=404, detail='Batch not found.')
    from exam_generator.pipeline import PIPELINE_VERSION
    store = _firebase_exam_generation_store()
    existing = await asyncio.to_thread(store.load_batch, batch_id)
    if not existing:
        raise HTTPException(status_code=404, detail='Batch not found.')
    count = await asyncio.to_thread(store.reprocess_failed_files, batch_id, PIPELINE_VERSION, actor=str(actor.get('email') or ''))
    batch = await asyncio.to_thread(store.load_batch, batch_id)
    return {'success': True, 'reprocessed': count, 'batch': _public_exam_batch(store, batch or existing)}


@app.get("/api/exam-generation/jobs/{job_id}/docx")
async def download_exam_generation_docx(job_id: str, request: Request):
    """Authenticated Storage download; no server-side output path is ever returned."""
    _require_exam_manager(request)
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Generated document not found.")
    try:
        store = _firebase_exam_generation_store()
        state = await asyncio.to_thread(store.load_job, job_id) or {}
        output_blob = str(state.get("output_blob") or "")
        if not output_blob:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Generated document not found.")
        raw = await asyncio.to_thread(store.download_blob, output_blob)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Generated document storage is temporarily unavailable.") from exc
    return StreamingResponse(
        io.BytesIO(raw),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{job_id}-IELTS-OS.docx"'},
    )

def _decode_audio_key(audio_key: str):
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,2048}", str(audio_key or "")):
        raise ValueError("invalid audio key")
    raw = audio_key.replace("-", "+").replace("_", "/")
    raw += "=" * (-len(raw) % 4)
    decoded = base64.b64decode(raw.encode("ascii"), validate=True).decode("utf-8")
    storage_path, token = decoded.split("|", 1)
    # Keep old Firebase-client paths playable while constraining every decoded
    # segment. New signed uploads use two private path segments; legacy uploads
    # use one quiz-id segment.
    if not re.fullmatch(r"exam-audio/(?:[A-Za-z0-9_-]{1,160}/){1,2}[A-Za-z0-9._-]{1,160}", storage_path) or not re.fullmatch(r"[A-Za-z0-9_-]{16,256}", token):
        raise ValueError("invalid audio key")
    return storage_path, token


def _encode_audio_key(storage_path: str, token: str) -> str:
    return base64.urlsafe_b64encode(f"{storage_path}|{token}".encode("utf-8")).decode("ascii").rstrip("=")


def _audio_uploads_collection(database):
    return database.collection("ielts_workspace").document("trung_linh_data").collection("audioUploads")


def _canonical_audio_content_type(value: Any) -> str:
    content_type = str(value or "").split(";", 1)[0].strip().lower()
    return _AUDIO_CONTENT_TYPE_ALIASES.get(content_type, content_type)


def _validate_audio_upload_metadata(filename: Any, content_type: Any, size: Any) -> Dict[str, Any]:
    """Validate the signed-upload contract before a browser can obtain a URL."""
    raw_name = str(filename or "").strip()
    if not raw_name or len(raw_name) > 160 or any(char in raw_name for char in ("/", "\\", "\x00")):
        raise ValueError("fileName must be a simple audio filename")
    suffix = Path(raw_name).suffix.lower()
    expected_type = _AUDIO_UPLOAD_CONTENT_TYPES.get(suffix)
    if not expected_type:
        raise ValueError("Unsupported audio file type")
    canonical_type = _canonical_audio_content_type(content_type)
    if canonical_type != expected_type:
        raise ValueError("contentType does not match the audio file extension")
    if isinstance(size, bool):
        raise ValueError("sizeBytes must be an integer")
    try:
        byte_size = int(size)
    except (TypeError, ValueError) as exc:
        raise ValueError("sizeBytes must be an integer") from exc
    if byte_size < 1 or byte_size > MAX_AUDIO_UPLOAD_BYTES:
        raise ValueError(f"Audio must be between 1 byte and {MAX_AUDIO_UPLOAD_BYTES} bytes")
    # Storage paths and HTTP Content-Disposition use this value; keep it portable.
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "-", raw_name).strip(".-")
    if not safe_stem or safe_stem.rsplit(".", 1)[-1].lower() != suffix.removeprefix("."):
        raise ValueError("fileName is not safe for managed audio storage")
    return {"filename": safe_stem[:128], "content_type": canonical_type, "size": byte_size}


def _audio_upload_cors_origins() -> List[str]:
    configured = os.environ.get("AUDIO_UPLOAD_CORS_ORIGINS", "")
    values = [*ALLOWED_ORIGINS, *(item.strip().rstrip("/") for item in configured.split(",") if item.strip())]
    origins: List[str] = []
    for origin in values:
        parsed = urllib.parse.urlparse(origin)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.path not in {"", "/"}:
            continue
        normalized = f"{parsed.scheme}://{parsed.netloc}"
        if normalized not in origins:
            origins.append(normalized)
    return origins


def _ensure_storage_bucket_cors(bucket) -> None:
    """Auto-ensure bucket CORS configuration once per process."""
    global _BUCKET_CORS_CONFIGURED, _AUDIO_CORS_READY
    if _BUCKET_CORS_CONFIGURED:
        return
    with _AUDIO_CORS_LOCK:
        if _BUCKET_CORS_CONFIGURED:
            return
        try:
            allowed_origins = _audio_upload_cors_origins() or list(ALLOWED_ORIGINS)
            bucket.cors = [{
                "origin": allowed_origins,
                "method": ["GET", "HEAD", "PUT", "POST", "OPTIONS"],
                "responseHeader": [
                    "Content-Type", "Content-Length", "Content-Range",
                    "Range", "ETag", "x-goog-resumable", "x-goog-meta-*"
                ],
                "maxAgeSeconds": 3600,
            }]
            bucket.patch()
        except Exception as exc:
            logger.warning("Could not patch storage bucket CORS: %s", exc)
        finally:
            _BUCKET_CORS_CONFIGURED = True
            _AUDIO_CORS_READY = True


def _ensure_audio_upload_cors(bucket) -> None:
    """Backward compatibility alias for tests and existing callers."""
    _ensure_storage_bucket_cors(bucket)


def _firebase_audio_bucket():
    if not firebase_storage:
        raise RuntimeError("Firebase Storage support is unavailable; install firebase-admin server dependencies.")
    firebase_app = _firebase_admin_app()
    return firebase_storage.bucket(name=FIREBASE_STORAGE_BUCKET, app=firebase_app)


def _generate_audio_upload_url(
    blob,
    content_type: str,
    byte_size: Optional[int] = None,
    origin: Optional[str] = None,
) -> str:
    """Generate an upload URL using an origin-bound resumable session or signed PUT fallback."""
    if origin and hasattr(blob, "create_resumable_upload_session"):
        try:
            return blob.create_resumable_upload_session(
                content_type=content_type,
                size=byte_size,
                origin=origin,
            )
        except Exception as exc:
            logger.warning("create_resumable_upload_session failed, falling back to signed PUT: %s", exc)
    return blob.generate_signed_url(
        version="v4",
        expiration=datetime_module.timedelta(seconds=AUDIO_UPLOAD_TTL_SECONDS),
        method="PUT",
        content_type=content_type,
    )


def _trusted_audio_origins() -> set[str]:
    configured = [
        os.environ.get("AUDIO_PUBLIC_ORIGIN", "").strip(),
        os.environ.get("API_PUBLIC_ORIGIN", "").strip(),
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ]
    return set(_audio_upload_cors_origins() + [item.rstrip("/") for item in configured if item])


def _managed_audio_source_from_url(audio_url: Any) -> Optional[Dict[str, str]]:
    """Resolve only a first-party managed proxy URL; this function never fetches it."""
    raw_url = str(audio_url or "").strip()
    if not raw_url or len(raw_url) > 4096:
        return None
    parsed = urllib.parse.urlparse(raw_url)
    if parsed.scheme:
        origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
        if parsed.scheme not in {"http", "https"} or origin not in _trusted_audio_origins():
            return None
    elif parsed.netloc or not raw_url.startswith("/"):
        return None
    match = re.fullmatch(r"/api/audio/([A-Za-z0-9_-]{16,2048})/([^/?#]+)", parsed.path)
    if not match:
        return None
    try:
        storage_path, token = _decode_audio_key(match.group(1))
        filename = urllib.parse.unquote(match.group(2))
        # Validates filename without trusting the URL content type or byte size.
        if any(char in filename for char in ("/", "\\", "\x00")) or not filename:
            return None
    except (UnicodeError, ValueError):
        return None
    return {"storage_path": storage_path, "token": token, "filename": filename}


def _looks_like_internal_audio_route(audio_url: Any) -> bool:
    raw_url = str(audio_url or "").strip()
    if not raw_url or len(raw_url) > 4096:
        return False
    parsed = urllib.parse.urlparse(raw_url)
    if parsed.scheme and parsed.scheme not in {"http", "https"}:
        return False
    if not parsed.scheme and (parsed.netloc or not raw_url.startswith("/")):
        return False
    return re.fullmatch(r"/api/audio/[A-Za-z0-9_-]{1,2048}/[^/?#]+", parsed.path) is not None


def _audio_header_looks_valid(header: bytes, filename: str) -> bool:
    suffix = Path(filename).suffix.lower()
    if suffix == ".wav":
        return header.startswith(b"RIFF") and header[8:12] == b"WAVE"
    if suffix in {".ogg", ".oga"}:
        return header.startswith(b"OggS")
    if suffix == ".flac":
        return header.startswith(b"fLaC")
    if suffix == ".webm":
        return header.startswith(b"\x1aE\xdf\xa3")
    if suffix == ".m4a":
        return len(header) >= 12 and header[4:8] == b"ftyp"
    if suffix == ".aac":
        return len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xF6) == 0xF0
    if suffix == ".mp3":
        return header.startswith(b"ID3") or (len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0)
    return False


@app.post("/api/exam-audio/uploads")
async def create_exam_audio_upload(request: Request, payload: Dict[str, Any] = Body(...)):
    """Create a bounded, teacher-owned GCS signed PUT ticket for one Listening file."""
    actor = _require_exam_manager(request)
    quiz_id = str(payload.get("quizId") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", quiz_id):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="quizId is invalid.")
    try:
        metadata = _validate_audio_upload_metadata(payload.get("fileName"), payload.get("contentType"), payload.get("sizeBytes"))
        database = _firebase_admin_firestore_client()
        bucket = await asyncio.to_thread(_firebase_audio_bucket)
        await asyncio.to_thread(_ensure_audio_upload_cors, bucket)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=_redact_exception(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Managed audio Storage is unavailable.") from exc

    request_headers = getattr(request, "headers", None)
    raw_origin = ""
    if hasattr(request_headers, "get"):
        raw_origin = str(
            request_headers.get("origin")
            or request_headers.get("Origin")
            or ""
        ).strip().rstrip("/")
    allowed_cors_origins = set(_audio_upload_cors_origins())
    is_localhost = bool(raw_origin and re.fullmatch(r"http://(?:localhost|127\.0\.0\.1)(?::\d+)?", raw_origin))
    request_origin = raw_origin if (raw_origin in allowed_cors_origins or is_localhost) else None

    upload_id = "audio_" + uuid.uuid4().hex
    uid_hash = hashlib.sha256(str(actor.get("uid") or actor.get("email") or "unknown").encode("utf-8")).hexdigest()[:24]
    storage_path = f"exam-audio/{uid_hash}/{upload_id}/{metadata['filename']}"
    expires_at = int((time.time() + AUDIO_UPLOAD_TTL_SECONDS) * 1000)
    ticket = {
        "status": "PENDING",
        "ownerUid": str(actor.get("uid") or ""),
        "ownerEmail": str(actor.get("email") or ""),
        "quizId": quiz_id,
        "storagePath": storage_path,
        "filename": metadata["filename"],
        "contentType": metadata["content_type"],
        "sizeBytes": metadata["size"],
        "createdAt": int(time.time() * 1000),
        "expiresAt": expires_at,
    }
    try:
        blob = bucket.blob(storage_path)
        upload_url = await asyncio.to_thread(
            _generate_audio_upload_url,
            blob,
            metadata["content_type"],
            metadata["size"],
            request_origin,
        )
        await asyncio.to_thread(_audio_uploads_collection(database).document(upload_id).set, ticket)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Could not prepare the managed audio upload. Retry safely.") from exc
    return {
        "success": True,
        "uploadId": upload_id,
        "uploadUrl": upload_url,
        "storagePath": storage_path,
        "contentType": metadata["content_type"],
        "method": "PUT",
        "requiredHeaders": {"Content-Type": metadata["content_type"]},
        "expiresAt": expires_at,
        "maxBytes": MAX_AUDIO_UPLOAD_BYTES,
    }


@app.post("/api/exam-audio/uploads/{upload_id}/complete")
async def complete_exam_audio_upload(upload_id: str, request: Request, payload: Dict[str, Any] = Body(default={})):
    """Verify a signed upload and issue the stable first-party audio proxy URL."""
    del payload  # The completion body is intentionally empty; ticket state is authoritative.
    actor = _require_exam_manager(request)
    if not re.fullmatch(r"audio_[a-f0-9]{32}", upload_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Audio upload was not found.")
    try:
        database = _firebase_admin_firestore_client()
        ticket_ref = _audio_uploads_collection(database).document(upload_id)
        snapshot = await asyncio.to_thread(ticket_ref.get)
        ticket = snapshot.to_dict() if snapshot.exists else None
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Managed audio Storage is temporarily unavailable.") from exc
    if not isinstance(ticket, dict) or ticket.get("ownerUid") != str(actor.get("uid") or ""):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Audio upload was not found.")
    if str(ticket.get("status") or "") == "COMPLETE" and str(ticket.get("audioUrl") or ""):
        return {"success": True, "audioUrl": ticket["audioUrl"], "sizeBytes": ticket.get("uploadedBytes"), "contentType": ticket.get("contentType")}
    if int(ticket.get("expiresAt") or 0) < int(time.time() * 1000):
        await asyncio.to_thread(ticket_ref.set, {"status": "EXPIRED", "expiredAt": int(time.time() * 1000)}, merge=True)
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="The audio upload ticket expired. Start the upload again.")
    if str(ticket.get("status") or "") not in {"PENDING", "FINALIZING"}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This audio upload cannot be completed.")

    try:
        bucket = await asyncio.to_thread(_firebase_audio_bucket)
        blob = bucket.blob(str(ticket["storagePath"]))
        await asyncio.to_thread(blob.reload)
        uploaded_bytes = int(getattr(blob, "size", 0) or 0)
        verified = _validate_audio_upload_metadata(ticket.get("filename"), getattr(blob, "content_type", None), uploaded_bytes)
        if uploaded_bytes != int(ticket.get("sizeBytes") or -1):
            raise ValueError("Uploaded byte count does not match the approved file")
        header = await asyncio.to_thread(blob.download_as_bytes, start=0, end=255)
        if not _audio_header_looks_valid(header, verified["filename"]):
            raise ValueError("Uploaded file is not valid audio data")
        token = uuid.uuid4().hex
        next_metadata = dict(getattr(blob, "metadata", None) or {})
        next_metadata.update({
            "firebaseStorageDownloadTokens": token,
            "ieltsOsManagedAudio": "1",
            "ieltsOsQuizId": str(ticket["quizId"]),
        })
        blob.metadata = next_metadata
        blob.content_type = verified["content_type"]
        blob.cache_control = "public, max-age=31536000, s-maxage=31536000, immutable"
        await asyncio.to_thread(blob.patch)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=_redact_exception(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Could not verify the uploaded audio. Retry the completion step safely.") from exc

    key = _encode_audio_key(str(ticket["storagePath"]), token)
    audio_url = f"/api/audio/{key}/{urllib.parse.quote(verified['filename'])}"
    completed = {
        "status": "COMPLETE",
        "audioUrl": audio_url,
        "uploadedBytes": uploaded_bytes,
        "contentType": verified["content_type"],
        "completedAt": int(time.time() * 1000),
    }
    try:
        await asyncio.to_thread(ticket_ref.set, completed, merge=True)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Audio uploaded, but its managed link could not be saved. Retry completion; it is safe.") from exc
    return {"success": True, "audioUrl": audio_url, "sizeBytes": uploaded_bytes, "contentType": verified["content_type"]}

@app.api_route("/api/audio/{audio_key}/{filename}", methods=["GET", "HEAD"])
async def hosted_audio(request: Request, audio_key: str, filename: str):
    try:
        storage_path, token = _decode_audio_key(audio_key)
        target = (
            "https://firebasestorage.googleapis.com/v0/b/"
            + urllib.parse.quote(FIREBASE_STORAGE_BUCKET, safe="")
            + "/o/"
            + urllib.parse.quote(storage_path, safe="")
            + "?alt=media&token="
            + urllib.parse.quote(token, safe="")
        )
        # Keep the Firebase URL out of the DOM and preserve native byte ranges.
        # Edge may lose Range after a cross-origin 307 while Meet owns tab audio,
        # which leaves duration at 0:00 and prevents playback from starting.
        upstream_headers = {"User-Agent": "Mozilla/5.0"}
        client_range = request.headers.get("range")
        if client_range:
            upstream_headers["Range"] = client_range
        # Opening a large remote audio stream is blocking I/O. Offload just the
        # connection handshake so one slow 80 MB recording cannot stall other API
        # requests in the same serverless worker.
        upstream = await asyncio.to_thread(
            urllib.request.urlopen,
            urllib.request.Request(target, headers=upstream_headers),
            timeout=20,
        )
        response_headers = {
            "Cache-Control": "public, max-age=31536000, s-maxage=31536000, immutable",
            "Accept-Ranges": upstream.headers.get("Accept-Ranges", "bytes") or "bytes",
        }
        for header in ("Content-Type", "Content-Length", "Content-Range", "ETag", "Last-Modified"):
            value = upstream.headers.get(header)
            if value:
                response_headers[header] = value

        if request.method == "HEAD":
            upstream.close()
            return StreamingResponse(iter(()), status_code=upstream.status, headers=response_headers)

        def stream_audio():
            try:
                while chunk := upstream.read(64 * 1024):
                    yield chunk
            finally:
                upstream.close()

        return StreamingResponse(stream_audio(), status_code=upstream.status, headers=response_headers)
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:300] if hasattr(exc, "read") else b""
        return JSONResponse(status_code=exc.code, content={"success": False, "error": "Không thể tải audio an toàn.", "detail": detail.decode("utf-8", "ignore")})
    except Exception:
        return JSONResponse(status_code=400, content={"success": False, "error": "Audio link không hợp lệ hoặc đã bị đổi."})


@app.api_route("/api/audio/{audio_key}", methods=["GET", "HEAD"])
async def hosted_audio_short(request: Request, audio_key: str):
    return await hosted_audio(request, audio_key, "audio.mp3")


import threading
import hashlib

_AI_EXPLAIN_CACHE: Dict[str, Dict[str, Any]] = {}
_AI_EXPLAIN_CACHE_LOCK = threading.Lock()

try:
    import requests as _requests
    _HTTP_SESSION = _requests.Session()
    _adapter = _requests.adapters.HTTPAdapter(pool_connections=25, pool_maxsize=50, max_retries=0)
    _HTTP_SESSION.mount("https://", _adapter)
    _HTTP_SESSION.mount("http://", _adapter)
except Exception:
    _HTTP_SESSION = None
def _oai_chat_once(base_url, api_key, model, sys_prompt, user_prompt, max_tokens, temperature, json_mode, reasoning_effort, timeout_s=12):
    """1 lần gọi API OpenAI-compatible (Groq/Cerebras). Trả (text, err). err: 'RATE_LIMIT'/'AUTH'/chi tiết."""
    body = {
        "model": model,
        "messages": [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
        "max_tokens": max_tokens, "temperature": temperature,
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    if reasoning_effort and "gpt-oss" in model:
        body["reasoning_effort"] = reasoning_effort
    try:
        timeout_s = max(0.1, float(timeout_s))
    except (TypeError, ValueError):
        timeout_s = 12.0

    url = base_url.rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36",
    }

    if _HTTP_SESSION is not None:
        try:
            resp = _HTTP_SESSION.post(url, json=body, headers=headers, timeout=timeout_s)
            if resp.status_code == 200:
                data = resp.json()
                choice = (data.get("choices") or [{}])[0]
                if choice.get("finish_reason") == "length":
                    return "", "PROVIDER_TRUNCATED_OUTPUT"
                text = ((choice.get("message") or {}).get("content") or "").strip()
                text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
                return (text, "") if text else ("", f"{model}: rỗng")
            detail = resp.text[:400]
            if resp.status_code == 400 and ("response_format" in detail.lower() or "json_object" in detail.lower()) and "response_format" in body:
                body_retry = dict(body)
                body_retry.pop("response_format", None)
                try:
                    resp_retry = _HTTP_SESSION.post(url, json=body_retry, headers=headers, timeout=timeout_s)
                    if resp_retry.status_code == 200:
                        data_retry = resp_retry.json()
                        choice = (data_retry.get("choices") or [{}])[0]
                        if choice.get("finish_reason") == "length":
                            return "", "PROVIDER_TRUNCATED_OUTPUT"
                        text = ((choice.get("message") or {}).get("content") or "").strip()
                        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
                        return (text, "") if text else ("", f"{model}: rỗng")
                except Exception:
                    pass
            if resp.status_code in (429, 413):
                return "", "RATE_LIMIT"
            if resp.status_code in (401, 403):
                return "", "AUTH"
            if resp.status_code == 404 or (resp.status_code == 400 and any(p in detail.lower() for p in ("model_not_found", "does not exist", "unknown model", "no longer available"))):
                return "", "BAD_MODEL"
            if resp.status_code == 400:
                if any(param_kw in detail.lower() for param_kw in ("parameter", "field", "unsupported", "invalid argument", "response_format")):
                    return "", "UNSUPPORTED_PARAMETER"
                return "", "BAD_REQUEST"
            if resp.status_code in (500, 502, 503, 504):
                return "", "PROVIDER_UNAVAILABLE"
            return "", f"{model} -> {resp.status_code}: {detail}"
        except _requests.Timeout:
            return "", "PROVIDER_TIMEOUT"
        except Exception as e:
            return "", f"{model} -> {_redact_exception(e)}"

    import json as _json
    import urllib.request as _urlreq
    import urllib.error as _urlerr
    try:
        req = _urlreq.Request(
            url,
            data=_json.dumps(body).encode("utf-8"), method="POST",
            headers=headers,
        )
        with _urlreq.urlopen(req, timeout=timeout_s) as resp:
            data = _json.loads(resp.read().decode("utf-8"))
        choice = (data.get("choices") or [{}])[0]
        if choice.get("finish_reason") == "length":
            return "", "PROVIDER_TRUNCATED_OUTPUT"
        text = ((choice.get("message") or {}).get("content") or "").strip()
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        return (text, "") if text else ("", f"{model}: rỗng")
    except _urlerr.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8")[:400]
        except Exception:
            pass
        if e.code == 400 and ("response_format" in detail.lower() or "json_object" in detail.lower()) and "response_format" in body:
            body_retry = dict(body)
            body_retry.pop("response_format", None)
            try:
                req_retry = _urlreq.Request(url, data=_json.dumps(body_retry).encode("utf-8"), method="POST", headers=headers)
                with _urlreq.urlopen(req_retry, timeout=timeout_s) as resp_retry:
                    data_retry = _json.loads(resp_retry.read().decode("utf-8"))
                choice = (data_retry.get("choices") or [{}])[0]
                if choice.get("finish_reason") == "length":
                    return "", "PROVIDER_TRUNCATED_OUTPUT"
                text = ((choice.get("message") or {}).get("content") or "").strip()
                text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
                return (text, "") if text else ("", f"{model}: rỗng")
            except Exception:
                pass
        if e.code in (429, 413):
            return "", "RATE_LIMIT"
        if e.code in (401, 403):
            return "", "AUTH"
        if e.code == 404 or (e.code == 400 and any(p in detail.lower() for p in ("model_not_found", "does not exist", "unknown model", "no longer available"))):
            return "", "BAD_MODEL"
        if e.code == 400:
            if any(param_kw in detail.lower() for param_kw in ("parameter", "field", "unsupported", "invalid argument", "response_format")):
                return "", "UNSUPPORTED_PARAMETER"
            return "", "BAD_REQUEST"
        if e.code in (500, 502, 503, 504):
            return "", "PROVIDER_UNAVAILABLE"
        return "", f"{model} -> {e.code}: {detail}"
    except Exception as e:
        return "", f"{model} -> {_redact_exception(e)}"


def _openai_responses_once(api_key, model, sys_prompt, user_prompt, max_tokens, reasoning_effort,
                           json_mode=False, timeout_s=30):
    """OpenAI Responses API for higher-precision vocab extraction/classification."""
    import json as _json
    import urllib.request as _urlreq
    import urllib.error as _urlerr
    body = {
        "model": model,
        "input": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "max_output_tokens": max_tokens,
        "store": False,
    }
    if json_mode:
        body["text"] = {"format": {"type": "json_object"}}
    if reasoning_effort and reasoning_effort != "none":
        body["reasoning"] = {"effort": reasoning_effort}
    try:
        req = _urlreq.Request(
            "https://api.openai.com/v1/responses",
            data=_json.dumps(body).encode("utf-8"), method="POST",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json",
                     "Accept": "application/json", "User-Agent": "IELTS-OS/1.0"},
        )
        with _urlreq.urlopen(req, timeout=timeout_s) as resp:
            data = _json.loads(resp.read().decode("utf-8"))
        text = (data.get("output_text") or "").strip()
        if not text:
            chunks = []
            for out in data.get("output") or []:
                for part in out.get("content") or []:
                    if part.get("type") in ("output_text", "text") and part.get("text"):
                        chunks.append(part.get("text"))
            text = "\n".join(chunks).strip()
        return (text, "") if text else ("", f"{model}: rỗng")
    except _urlerr.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8")[:300]
        except Exception:
            pass
        if e.code == 429:
            return "", "RATE_LIMIT"
        if e.code in (401, 403):
            return "", "AUTH"
        return "", f"{model} -> {e.code}: {detail}"
    except Exception as e:
        return "", f"{model} -> {_redact_exception(e)}"


def _gemini_chat_once(api_key, model, sys_prompt, user_prompt, max_tokens, temperature, json_mode, timeout_s=12, image_inputs=None, thinking_budget: int = 0, image_part: Optional[Dict[str, str]] = None):
    """1 lần gọi Google Gemini (định dạng riêng). Hỗ trợ thinking budget trên 2.5/3.x và multimodal image inputs."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    effective_max_tokens = max_tokens
    gen = {"temperature": temperature}
    if json_mode:
        gen["responseMimeType"] = "application/json"

    model_lower = str(model or "").lower()
    if thinking_budget > 0:
        tb = max(1024, thinking_budget) if "pro" in model_lower else thinking_budget
        gen["thinkingConfig"] = {"thinkingBudget": tb}
        effective_max_tokens = max_tokens + tb
    elif any(tag in model_lower for tag in ("2.5", "3.", "flash")):
        gen["thinkingConfig"] = {"thinkingBudget": 0}

    gen["maxOutputTokens"] = effective_max_tokens
    user_parts = [{"text": user_prompt}]
    combined_images = []
    if image_part and isinstance(image_part, dict):
        combined_images.append(image_part)
    if image_inputs and isinstance(image_inputs, list):
        combined_images.extend(image_inputs)

    for image in combined_images[:4]:
        if not isinstance(image, dict):
            continue
        mime_type = str(image.get("mime_type") or "").strip().lower()
        encoded = str(image.get("data") or "").strip()
        if mime_type.startswith("image/") and encoded and len(encoded) <= 16_000_000:
            user_parts.append({"inlineData": {"mimeType": mime_type, "data": encoded}})
    body = {
        "systemInstruction": {"parts": [{"text": sys_prompt}]},
        "contents": [{"role": "user", "parts": user_parts}],
        "generationConfig": gen,
    }
    try:
        timeout_s = max(0.1, float(timeout_s))
    except (TypeError, ValueError):
        timeout_s = 12.0

    headers = {"Content-Type": "application/json"}

    if _HTTP_SESSION is not None:
        try:
            resp = _HTTP_SESSION.post(url, json=body, headers=headers, timeout=timeout_s)
            if resp.status_code == 200:
                data = resp.json()
                cands = data.get("candidates") or []
                text = ""
                if cands:
                    if cands[0].get("finishReason") == "MAX_TOKENS":
                        return "", "PROVIDER_TRUNCATED_OUTPUT"
                    parts = ((cands[0].get("content") or {}).get("parts") or [])
                    text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
                return (text, "") if text else ("", f"gemini {model}: rỗng")
            detail = resp.text[:400]
            if resp.status_code == 400 and ("thinkingConfig" in gen or "responseMimeType" in gen):
                body_retry = dict(body)
                gen_retry = dict(gen)
                detail_l = detail.lower()
                if ("thinking" in detail_l or "budget" in detail_l) and "thinkingConfig" in gen_retry:
                    gen_retry.pop("thinkingConfig", None)
                elif ("mime" in detail_l or "json" in detail_l or "response" in detail_l) and "responseMimeType" in gen_retry:
                    gen_retry.pop("responseMimeType", None)
                else:
                    gen_retry.pop("thinkingConfig", None)
                    gen_retry.pop("responseMimeType", None)
                body_retry["generationConfig"] = gen_retry
                try:
                    resp_retry = _HTTP_SESSION.post(url, json=body_retry, headers=headers, timeout=timeout_s)
                    if resp_retry.status_code == 200:
                        data_retry = resp_retry.json()
                        cands_retry = data_retry.get("candidates") or []
                        text_retry = ""
                        if cands_retry:
                            if cands_retry[0].get("finishReason") == "MAX_TOKENS":
                                return "", "PROVIDER_TRUNCATED_OUTPUT"
                            parts_retry = ((cands_retry[0].get("content") or {}).get("parts") or [])
                            text_retry = "".join(p.get("text", "") for p in parts_retry if not p.get("thought")).strip()
                        text_retry = re.sub(r"<think>.*?</think>", "", text_retry, flags=re.S).strip()
                        return (text_retry, "") if text_retry else ("", f"gemini {model}: rỗng")
                except Exception:
                    pass
            if resp.status_code in (429, 413):
                return "", "RATE_LIMIT"
            if resp.status_code in (401, 403):
                return "", "AUTH"
            if resp.status_code == 404 or (resp.status_code == 400 and any(p in detail.lower() for p in ("not found", "does not exist", "unknown model", "no longer available"))):
                return "", "BAD_MODEL"
            if resp.status_code == 400:
                if any(param_kw in detail.lower() for param_kw in ("parameter", "field", "unsupported", "invalid argument", "thinking", "mime")):
                    return "", "UNSUPPORTED_PARAMETER"
                return "", "BAD_REQUEST"
            if resp.status_code in (500, 502, 503, 504):
                return "", "PROVIDER_UNAVAILABLE"
            return "", f"gemini {model} -> {resp.status_code}: {detail}"
        except _requests.Timeout:
            return "", "PROVIDER_TIMEOUT"
        except Exception as e:
            return "", f"gemini {model} -> {_redact_exception(e)}"

    import json as _json
    import urllib.request as _urlreq
    import urllib.error as _urlerr
    try:
        req = _urlreq.Request(url, data=_json.dumps(body).encode("utf-8"), method="POST", headers=headers)
        with _urlreq.urlopen(req, timeout=timeout_s) as resp:
            data = _json.loads(resp.read().decode("utf-8"))
        cands = data.get("candidates") or []
        text = ""
        if cands:
            if cands[0].get("finishReason") == "MAX_TOKENS":
                return "", "PROVIDER_TRUNCATED_OUTPUT"
            parts = ((cands[0].get("content") or {}).get("parts") or [])
            text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        return (text, "") if text else ("", f"gemini {model}: rỗng")
    except _urlerr.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8")[:400]
        except Exception:
            pass
        if e.code == 400 and ("thinkingConfig" in gen or "responseMimeType" in gen):
            body_retry = dict(body)
            gen_retry = dict(gen)
            detail_l = detail.lower()
            if ("thinking" in detail_l or "budget" in detail_l) and "thinkingConfig" in gen_retry:
                gen_retry.pop("thinkingConfig", None)
            elif ("mime" in detail_l or "json" in detail_l or "response" in detail_l) and "responseMimeType" in gen_retry:
                gen_retry.pop("responseMimeType", None)
            else:
                gen_retry.pop("thinkingConfig", None)
                gen_retry.pop("responseMimeType", None)
            body_retry["generationConfig"] = gen_retry
            try:
                req_retry = _urlreq.Request(url, data=_json.dumps(body_retry).encode("utf-8"), method="POST", headers=headers)
                with _urlreq.urlopen(req_retry, timeout=timeout_s) as resp_retry:
                    data_retry = _json.loads(resp_retry.read().decode("utf-8"))
                cands_retry = data_retry.get("candidates") or []
                text_retry = ""
                if cands_retry:
                    if cands_retry[0].get("finishReason") == "MAX_TOKENS":
                        return "", "PROVIDER_TRUNCATED_OUTPUT"
                    parts_retry = ((cands_retry[0].get("content") or {}).get("parts") or [])
                    text_retry = "".join(p.get("text", "") for p in parts_retry if not p.get("thought")).strip()
                text_retry = re.sub(r"<think>.*?</think>", "", text_retry, flags=re.S).strip()
                return (text_retry, "") if text_retry else ("", f"gemini {model}: rỗng")
            except Exception:
                pass
        if e.code in (429, 413):
            return "", "RATE_LIMIT"
        if e.code in (401, 403):
            return "", "AUTH"
        if e.code == 404 or (e.code == 400 and any(p in detail.lower() for p in ("not found", "does not exist", "unknown model", "no longer available"))):
            return "", "BAD_MODEL"
        if e.code == 400:
            if any(param_kw in detail.lower() for param_kw in ("parameter", "field", "unsupported", "invalid argument", "thinking", "mime")):
                return "", "UNSUPPORTED_PARAMETER"
            return "", "BAD_REQUEST"
        if e.code in (500, 502, 503, 504):
            return "", "PROVIDER_UNAVAILABLE"
        return "", f"gemini {model} -> {e.code}: {detail}"
    except Exception as e:
        return "", f"gemini {model} -> {_redact_exception(e)}"


def _vertex_gemini_generate(
    prompt_or_contents: Any,
    system_instruction: str = "",
    model: str = "gemini-2.5-pro",
    temperature: float = 0.15,
    max_output_tokens: int = 8192,
    thinking_budget: int = 4096,
    response_mime_type: Optional[str] = None,
    image_part: Optional[Dict[str, str]] = None,
    location: Optional[str] = None,
    timeout_s: float = 60.0,
) -> Tuple[str, str]:
    """1 lần gọi Google Cloud Vertex AI REST API cho Gemini (sử dụng credit GCP).
    Có cost guardrail: daily counter cap và fallback tự động sang free API keys.
    """
    flag = os.environ.get("ENABLE_GCP_VERTEX", "1").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return "", "VERTEX_DISABLED"

    token, project_id = _get_gcp_access_token_and_project()
    if not token or not project_id:
        return "", "VERTEX_UNCONFIGURED"

    if not _check_and_increment_gcp_quota():
        return "", "GCP_DAILY_CAP_REACHED"

    loc = location or os.environ.get("GCP_VERTEX_LOCATION", "us-central1")
    url = f"https://{loc}-aiplatform.googleapis.com/v1/projects/{project_id}/locations/{loc}/publishers/google/models/{model}:generateContent"

    gen_config: Dict[str, Any] = {"temperature": temperature}
    if response_mime_type:
        gen_config["responseMimeType"] = response_mime_type

    effective_max_tokens = max_output_tokens
    model_lower = str(model or "").lower()
    if thinking_budget > 0:
        tb = max(1024, thinking_budget) if "pro" in model_lower else thinking_budget
        gen_config["thinkingConfig"] = {"thinkingBudget": tb}
        effective_max_tokens = max_output_tokens + tb
    elif any(tag in model_lower for tag in ("2.5", "3.", "flash")):
        gen_config["thinkingConfig"] = {"thinkingBudget": 0}

    gen_config["maxOutputTokens"] = effective_max_tokens

    if isinstance(prompt_or_contents, list):
        contents = prompt_or_contents
    else:
        user_parts: List[Dict[str, Any]] = [{"text": str(prompt_or_contents)}]
        if image_part and isinstance(image_part, dict):
            m_type = str(image_part.get("mime_type") or "").strip().lower()
            b64_data = str(image_part.get("data") or "").strip()
            if m_type and b64_data:
                user_parts.append({"inlineData": {"mimeType": m_type, "data": b64_data}})
        contents = [{"role": "user", "parts": user_parts}]

    body: Dict[str, Any] = {
        "contents": contents,
        "generationConfig": gen_config,
    }
    if system_instruction:
        body["systemInstruction"] = {"parts": [{"text": system_instruction}]}

    try:
        timeout_s = max(1.0, float(timeout_s))
    except (TypeError, ValueError):
        timeout_s = 60.0

    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            }
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        cands = data.get("candidates") or []
        if not cands:
            return "", f"vertex {model}: empty response"
        if cands[0].get("finishReason") == "MAX_TOKENS":
            return "", "PROVIDER_TRUNCATED_OUTPUT"
        parts = ((cands[0].get("content") or {}).get("parts") or [])
        text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        return (text, "") if text else ("", f"vertex {model}: rỗng")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8")[:200]
        except Exception:
            pass
        if exc.code == 429:
            return "", "RATE_LIMIT"
        if exc.code in (401, 403):
            return "", "AUTH"
        return "", f"vertex {model} -> {exc.code}: {detail}"
    except Exception as exc:
        return "", f"vertex {model} -> {_redact_exception(exc)}"


def _groq_chat(
    sys_prompt: str,
    user_prompt: str,
    max_tokens: int = 2048,
    temperature: float = 0.7,
    json_mode: bool = False,
    model: str = None,
    reasoning_effort: str = None,
    *,
    deadline_monotonic: float = None,
    per_request_timeout_s: float = None,
    image_inputs: Optional[List[Dict[str, str]]] = None,
):
    """ĐA-PROVIDER tự xoay khi rate-limit: Groq (nhiều key) -> Cerebras -> Gemini.
    Giữ nguyên tên & signature cũ để mọi caller dùng được. Trả (text, error).
    Env: GROQ_API_KEY(S)/GROQ_API_KEY_2..., CEREBRAS_API_KEY(S), GEMINI_API_KEY(S)/GOOGLE_API_KEY(S)."""
    GROQ_BASE = "https://api.groq.com/openai/v1"
    CEREBRAS_BASE = "https://api.cerebras.ai/v1"
    groq_keys = _rotated_api_keys("groq_chat", _api_key_pool("GROQ_API_KEY"))
    cerebras_keys = _rotated_api_keys("cerebras_chat", _api_key_pool("CEREBRAS_API_KEY"))
    gemini_keys = _rotated_api_keys("gemini_chat", _api_key_pool("GEMINI_API_KEY", "GOOGLE_API_KEY"))
    image_inputs = [item for item in (image_inputs or []) if isinstance(item, dict)]
    if image_inputs and not gemini_keys:
        return "", "VISION_PROVIDER_UNAVAILABLE"
    if not (groq_keys or cerebras_keys or gemini_keys):
        return "", "Server chưa cấu hình GROQ_API_KEY / CEREBRAS_API_KEY / GEMINI_API_KEY."

    preferred = model or os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile")
    groq_models = [preferred] + [m for m in ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"] if m != preferred]
    cerebras_models = list(dict.fromkeys([os.environ.get("CEREBRAS_MODEL", "gpt-oss-120b"), "llama-3.3-70b"]))
    gemini_models = list(dict.fromkeys([
        os.environ.get("GEMINI_MODEL", "gemini-3-flash-preview"),
        "gemini-3-flash-preview",
        "gemini-3.5-flash",
        "gemini-flash-latest",
    ]))

    # Existing routes retain their legacy 55-second, provider-first behavior.
    # The raw-DOCX adapter is the only caller which provides a deadline; it gets
    # a bounded per-request window and fair provider-family rotation.
    try:
        request_timeout = max(0.1, min(55.0, float(per_request_timeout_s))) if per_request_timeout_s is not None else 12.0
    except (TypeError, ValueError):
        request_timeout = 12.0
    try:
        router_deadline = float(deadline_monotonic) if deadline_monotonic is not None else None
    except (TypeError, ValueError):
        router_deadline = None
    if router_deadline is not None and router_deadline != router_deadline:  # NaN is not a usable deadline.
        router_deadline = None

    def remaining_timeout():
        if router_deadline is None:
            return request_timeout
        remaining = router_deadline - time.monotonic()
        return min(request_timeout, remaining) if remaining > 0 else 0.0

    from collections import deque
    families = [
        {
            "name": "groq",
            "queue": deque((key, selected_model) for key in groq_keys for selected_model in groq_models),
            "base_url": GROQ_BASE,
        },
        {
            "name": "cerebras",
            "queue": deque((key, selected_model) for key in cerebras_keys for selected_model in cerebras_models),
            "base_url": CEREBRAS_BASE,
        },
        {
            "name": "gemini",
            "queue": deque((key, selected_model) for key in gemini_keys for selected_model in gemini_models),
            "base_url": "",
        },
    ]
    if image_inputs:
        # Configured Gemini is the only current router family whose selected
        # models accept inline image data. Sending these calls to text-only
        # Groq/Cerebras models would waste retries and could silently ignore a chart.
        families = [family for family in families if family["name"] == "gemini"]

    def run_one(family):
        timeout_s = remaining_timeout()
        if timeout_s <= 0:
            return "", "PROVIDER_TIMEOUT"
        key, selected_model = family["queue"].popleft()
        if family["name"] == "gemini":
            gemini_kwargs = {"timeout_s": timeout_s}
            if image_inputs:
                gemini_kwargs["image_inputs"] = image_inputs
            text, err = _gemini_chat_once(
                key, selected_model, sys_prompt, user_prompt, max_tokens, temperature, json_mode,
                **gemini_kwargs,
            )
        else:
            text, err = _oai_chat_once(
                family["base_url"], key, selected_model, sys_prompt, user_prompt, max_tokens,
                temperature, json_mode, reasoning_effort, timeout_s=timeout_s,
            )
        # A rejected/rate-limited key cannot help with its other models. Keep
        # ordinary transient failures eligible for its next model as before.
        if err in {"RATE_LIMIT", "AUTH"}:
            remaining = [item for item in family["queue"] if item[0] != key]
            family["queue"].clear()
            family["queue"].extend(remaining)
        elif err in {"BAD_MODEL", "UNSUPPORTED_PARAMETER"}:
            remaining = [item for item in family["queue"] if item[1] != selected_model]
            family["queue"].clear()
            family["queue"].extend(remaining)
        return text, err

    last_err = ""
    any_rate = False
    fair_rotation = router_deadline is not None
    while any(family["queue"] for family in families):
        active_families = families if fair_rotation else [next(family for family in families if family["queue"])]
        for family in active_families:
            if not family["queue"]:
                continue
            text, err = run_one(family)
            if text:
                return text, ""
            if err == "PROVIDER_TIMEOUT":
                if router_deadline is not None and time.monotonic() >= router_deadline:
                    return "", "PROVIDER_TIMEOUT"
                last_err = err
                continue
            last_err = err
            if err == "RATE_LIMIT":
                any_rate = True
        # Legacy callers exhaust one provider family before trying the next.
        # Deadline-aware raw-DOCX calls try at most one candidate per family per round.

    if any_rate:
        return "", "RATE_LIMIT"
    if last_err == "AUTH":
        return "", "API key không hợp lệ hoặc chưa kích hoạt."
    return "", last_err or "Không tạo được nội dung."


# Tương thích ngược: các nơi cũ gọi _gemini_generate -> chuyển sang Groq (bỏ tham số đa phương thức/Gemini).
def _gemini_generate(sys_prompt, user_prompt, max_tokens=2048, response_mime=None, extra_parts=None, temperature=0.7, timeout_s=45):
    return _groq_chat(sys_prompt, user_prompt, max_tokens=max_tokens, temperature=temperature, json_mode=bool(response_mime))


def _extract_json_object(text: str) -> Optional[Dict[str, Any]]:
    """Extract and parse a JSON object from text, stripping markdown code blocks or surrounding commentary."""
    if not text:
        return None
    raw = str(text).strip()
    if "```" in raw:
        match = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", raw, re.IGNORECASE)
        if match:
            raw = match.group(1).strip()
    match = re.search(r"\{[\s\S]*\}", raw)
    if match:
        raw = match.group(0).strip()
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _pedagogical_ai_call(
    sys_prompt: str,
    user_prompt: str,
    max_tokens: int = 2048,
    temperature: float = 0.2,
    json_mode: bool = False,
    thinking_budget: int = 0,
    model: str = "gemini-3-flash-preview",
    timeout_s: float = 45.0,
) -> Tuple[str, str]:
    """Route pedagogical AI calls to Vertex AI first, with automatic fallback to AI Studio / Groq / Cerebras."""
    text, err = _vertex_gemini_generate(
        user_prompt,
        system_instruction=sys_prompt,
        model=model,
        temperature=temperature,
        max_output_tokens=max_tokens,
        thinking_budget=thinking_budget,
        response_mime_type="application/json" if json_mode else None,
        timeout_s=timeout_s,
    )
    if text:
        return text, ""

    gemini_keys = _rotated_api_keys("gemini_pedagogical", _api_key_pool("GEMINI_API_KEY", "GOOGLE_API_KEY"))
    for k in gemini_keys[:3]:
        try:
            g_text, g_err = _gemini_chat_once(
                k,
                model=model or "gemini-3-flash-preview",
                sys_prompt=sys_prompt,
                user_prompt=user_prompt,
                max_tokens=max_tokens,
                temperature=temperature,
                json_mode=json_mode,
                timeout_s=timeout_s,
                thinking_budget=thinking_budget,
            )
            if g_text:
                return g_text, ""
        except Exception:
            pass

    groq_text, groq_err = _groq_chat(
        sys_prompt,
        user_prompt,
        max_tokens=max_tokens,
        temperature=temperature,
        json_mode=json_mode,
    )
    if groq_text:
        return groq_text, ""

    return "", err or groq_err or "AI_GENERATION_FAILED"


def _vocab_chat(sys_prompt: str, user_prompt: str, max_tokens: int = 4096, json_mode: bool = False,
                model: str = None, reasoning_effort: str = "medium"):
    """Vocab-only model router. Prefer OpenAI if configured; keep legacy free providers as fallback."""
    openai_key = os.environ.get("OPENAI_API_KEY")
    if openai_key:
        requested_openai_model = model if model and str(model).startswith("gpt-") else None
        openai_model = os.environ.get("OPENAI_VOCAB_MODEL") or os.environ.get("OPENAI_MODEL") or requested_openai_model or "gpt-5.6-terra"
        openai_effort = os.environ.get("OPENAI_VOCAB_REASONING", reasoning_effort or "medium")
        provider_timeout = max(15, min(40, int(os.environ.get("VOCAB_PROVIDER_TIMEOUT", "30") or 30)))
        text, err = _openai_responses_once(
            openai_key, openai_model, sys_prompt, user_prompt, max_tokens, openai_effort,
            json_mode=json_mode, timeout_s=provider_timeout,
        )
        if text:
            return text, ""
        # Do not burn the entire serverless invocation on a second provider after a timeout.
        # The route can return a normal JSON error and the student can retry instead.
        if "timed out" in str(err).lower() or "timeout" in str(err).lower():
            return "", "AI service timed out while generating vocabulary."
        # Bad OpenAI config should not break class. Fall back to existing providers if present.
        if err not in ("AUTH", "RATE_LIMIT"):
            print("OpenAI vocab model failed; falling back:", err)
    return _groq_chat(sys_prompt, user_prompt, max_tokens=max_tokens, temperature=0.2,
                      json_mode=json_mode, model=model, reasoning_effort=reasoning_effort)


def _resolve_image_base64_part(url: str, timeout_s: float = 4.0) -> Optional[Dict[str, str]]:
    """Quickly resolves a chart/visual image URL to {'mime_type': str, 'data': str (base64)} for multimodal LLMs."""
    clean_url = str(url or "").strip()
    if not clean_url:
        return None

    # 1. Already a data URL?
    if clean_url.startswith("data:image/"):
        try:
            header, data = clean_url.split(",", 1)
            mime = header.split(";")[0].replace("data:", "").strip().lower()
            return {"mime_type": mime or "image/png", "data": data.strip()}
        except Exception:
            return None

    # 2. Internal asset media_[a-f0-9]{24}
    media_match = re.search(r"media_[a-f0-9]{24}", clean_url)
    if media_match:
        try:
            asset_id = media_match.group(0)
            store = _firebase_exam_generation_store()
            asset = store.load_media(asset_id)
            blob_name = str((asset or {}).get("blob") or "")
            mime_type = str((asset or {}).get("mime_type") or "image/png")
            if blob_name:
                raw = store.download_blob(blob_name)
                b64 = base64.b64encode(raw).decode("ascii")
                return {"mime_type": mime_type, "data": b64}
        except Exception:
            pass

    # 3. HTTP / HTTPS fetch with short timeout
    target_url = clean_url
    if not (clean_url.startswith("http://") or clean_url.startswith("https://")):
        target_url = f"https://ielts-os-sandy.vercel.app{clean_url if clean_url.startswith('/') else '/' + clean_url}"

    try:
        req = urllib.request.Request(
            target_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
            },
        )
        with _open_safe_external_url(req, timeout=timeout_s) as resp:
            data = resp.read(25 * 1024 * 1024)
            ct = resp.headers.get("Content-Type", "")
            parsed_path = urllib.parse.urlparse(target_url).path.lower()
            mime = _detect_valid_image_mime(data, ct, parsed_path)
            if not mime:
                return None
            b64_str = base64.b64encode(data).decode("ascii")
            return {"mime_type": mime, "data": b64_str}
    except Exception:
        return None


def _ielts_round_band(avg: float) -> float:
    """Official IELTS overall band rounding protocol.
    Fractional parts:
      < 0.25 -> round down (e.g. 6.125 -> 6.0)
      >= 0.25 and < 0.75 -> round to half band (e.g. 6.25 -> 6.5, 6.5 -> 6.5, 6.625 -> 6.5)
      >= 0.75 -> round up to next whole band (e.g. 6.75 -> 7.0)
    """
    import math
    base = math.floor(avg)
    rem = avg - base
    if rem < 0.24999:
        return float(base)
    elif rem < 0.74999:
        return float(base + 0.5)
    else:
        return float(base + 1.0)


def _writing_eval_chat(
    sys_prompt: str,
    user_prompt: str,
    max_tokens: int = 4096,
    temperature: float = 0.15,
    json_mode: bool = True,
    image_part: Optional[Dict[str, str]] = None,
) -> Tuple[str, str]:
    """Dedicated high-intelligence router for IELTS Writing evaluation and critique.
    Strictly prioritized:
      Tier 0 (Primary GCP Credit): Google Cloud Vertex AI Gemini 2.5 Pro (thinking_budget=4096, temp=0.1)
      Tier 1: Google Gemini Reasoning & Multimodal (GEMINI_API_KEY, GEMINI_API_KEY_2, GOOGLE_API_KEY)
              gemini-2.5-pro / gemini-2.5-flash with thinking_budget=2048 and optional image_part.
      Tier 2: Groq Reasoning Models (GROQ_API_KEY pool)
              GROQ_REASON_MODEL, openai/gpt-oss-120b, llama-3.3-70b-versatile (strictly excluding 8b).
      Tier 3: Cerebras 120B Reasoning (CEREBRAS_API_KEY pool)
              CEREBRAS_MODEL, gpt-oss-120b, llama-3.3-70b.
    """
    last_err = ""

    # Tier 0 (Primary GCP Credit): Vertex AI Gemini 2.5 Pro
    vertex_model = os.environ.get("VERTEX_WRITING_MODEL", "gemini-2.5-pro")
    text, err = _vertex_gemini_generate(
        user_prompt,
        system_instruction=sys_prompt,
        model=vertex_model,
        temperature=0.1,
        max_output_tokens=max_tokens,
        thinking_budget=4096,
        response_mime_type="application/json" if json_mode else None,
        image_part=image_part,
        timeout_s=60.0,
    )
    if text:
        return text, ""
    last_err = err

    GROQ_BASE = "https://api.groq.com/openai/v1"
    CEREBRAS_BASE = "https://api.cerebras.ai/v1"

    gemini_keys = _rotated_api_keys("gemini_writing", _api_key_pool("GEMINI_API_KEY", "GOOGLE_API_KEY"))
    groq_keys = _rotated_api_keys("groq_writing", _api_key_pool("GROQ_API_KEY"))
    cerebras_keys = _rotated_api_keys("cerebras_writing", _api_key_pool("CEREBRAS_API_KEY"))

    # Tier 1: Gemini Reasoning & Multimodal
    writing_gemini_models = list(dict.fromkeys([
        os.environ.get("GEMINI_WRITING_MODEL", "gemini-2.5-pro"),
        "gemini-3-flash-preview",
        "gemini-3.5-flash",
    ]))
    for key in gemini_keys:
        for model in writing_gemini_models:
            text, err = _gemini_chat_once(
                key, model, sys_prompt, user_prompt, max_tokens, temperature, json_mode,
                timeout_s=50, thinking_budget=2048, image_part=image_part
            )
            if text:
                return text, ""
            last_err = err
            if err in ("RATE_LIMIT", "AUTH"):
                break

    # Tier 2: Groq Reasoning Models (strictly excluding 8B)
    reason_model = os.environ.get("GROQ_REASON_MODEL", "openai/gpt-oss-120b")
    writing_groq_models = list(dict.fromkeys([
        reason_model,
        "openai/gpt-oss-120b",
        "llama-3.3-70b-versatile",
    ]))
    for key in groq_keys:
        for gm in writing_groq_models:
            text, err = _oai_chat_once(
                GROQ_BASE, key, gm, sys_prompt, user_prompt, max_tokens, temperature, json_mode,
                reasoning_effort="high", timeout_s=45
            )
            if text:
                return text, ""
            last_err = err
            if err in ("RATE_LIMIT", "AUTH"):
                break

    # Tier 3: Cerebras 120B Reasoning
    writing_cerebras_models = list(dict.fromkeys([
        os.environ.get("CEREBRAS_MODEL", "gpt-oss-120b"),
        "gpt-oss-120b",
        "llama-3.3-70b",
    ]))
    for key in cerebras_keys:
        for cm in writing_cerebras_models:
            text, err = _oai_chat_once(
                CEREBRAS_BASE, key, cm, sys_prompt, user_prompt, max_tokens, temperature, json_mode,
                reasoning_effort="high", timeout_s=45
            )
            if text:
                return text, ""
            last_err = err
            if err in ("RATE_LIMIT", "AUTH"):
                break

    return "", last_err or "Writing evaluation models currently unavailable."


def _friendly_err(err: str, lang: str) -> str:
    err_str = str(err or "").strip()
    if err_str == "RATE_LIMIT":
        return ("Rate limit reached (too many requests in a short time). Please wait a moment and try again."
                if lang == "en" else
                "Đạt giới hạn tốc độ (quá nhiều yêu cầu trong thời gian ngắn). Vui lòng đợi chút rồi thử lại.")
    if err_str == "PROVIDER_TIMEOUT":
        return ("The AI service took too long to respond. Please try again."
                if lang == "en" else
                "Hệ thống AI phản hồi chậm hoặc quá thời gian. Vui lòng thử lại sau giây lát.")
    if err_str in {"BAD_MODEL", "BAD_REQUEST", "UNSUPPORTED_PARAMETER", "PROVIDER_UNAVAILABLE", "AI_GENERATION_FAILED"}:
        return ("Unable to generate explanation at this time. Please try again in a moment."
                if lang == "en" else
                "Không thể tạo giải thích lúc này. Vui lòng thử lại sau giây lát.")
    if err_str == "AUTH":
        return ("AI service authentication error. Please check configuration."
                if lang == "en" else
                "Lỗi xác thực hệ thống AI. Vui lòng kiểm tra cấu hình.")
    if err_str == "PROVIDER_REFUSAL":
        return ("The AI provider declined to generate content for this item."
                if lang == "en" else
                "Bộ lọc an toàn của nhà cung cấp AI đã từ chối nội dung câu hỏi này.")
    if any(technical_cue in err_str.lower() for technical_cue in ("traceback", "status_code", "gemini-", "llama-", "http", "bad_model", "connection")):
        return ("Unable to generate explanation at this time. Please try again in a moment."
                if lang == "en" else
                "Không thể tạo giải thích lúc này. Vui lòng thử lại sau giây lát.")
    return err_str


def _clean_and_parse_critique_json(raw_text: str) -> Optional[Dict[str, Any]]:
    if not raw_text or not isinstance(raw_text, str):
        return None
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.S).strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    cleaned = cleaned.strip()

    try:
        data = json.loads(cleaned)
        if isinstance(data, dict):
            return data
    except Exception:
        pass

    match = re.search(r"\{.*\}", cleaned, flags=re.S)
    if match:
        try:
            data = json.loads(match.group(0))
            if isinstance(data, dict):
                return data
        except Exception:
            pass

    match_ng = re.search(r"\{.*?\}", cleaned, flags=re.S)
    if match_ng:
        try:
            data = json.loads(match_ng.group(0))
            if isinstance(data, dict):
                return data
        except Exception:
            pass

    return None


async def _execute_selection_critique(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Execute bulletproof per-sentence AI selection critique for Writing Grading Studio.
    Defensively extracts all parameter aliases, retries multi-provider LLM without json_mode on failure,
    and returns a normalized schema supporting all frontend variants.
    """
    selected_text = str(
        payload.get("selectedText")
        or payload.get("selected_text")
        or payload.get("quote")
        or payload.get("anchorQuote")
        or payload.get("sentence")
        or payload.get("text")
        or ""
    ).strip()
    full_essay = str(
        payload.get("essayText")
        or payload.get("essay_text")
        or payload.get("fullText")
        or payload.get("essay")
        or payload.get("response")
        or payload.get("context")
        or payload.get("context_text")
        or payload.get("contextText")
        or ""
    ).strip()
    task_prompt = str(
        payload.get("taskPrompt")
        or payload.get("prompt")
        or payload.get("question")
        or ""
    ).strip()
    task_number = int(payload.get("taskNumber") or payload.get("task_number") or payload.get("task") or 1)
    requested_category = str(
        payload.get("category")
        or payload.get("tag")
        or payload.get("type")
        or ""
    ).strip().lower()
    target_band = str(payload.get("targetBand") or payload.get("band") or "8.0").strip()
    lang = str(payload.get("lang") or "vi").lower()

    if not selected_text:
        return {
            "success": False,
            "error": "Vui lòng chọn một câu hoặc đoạn văn để AI nhận xét." if lang == "vi" else "Please select a sentence or phrase to critique."
        }

    target_lang = "Vietnamese" if lang == "vi" else "English"
    sys_prompt = (
        "You are an expert official IELTS Writing Examiner and master pedagogical coach adhering strictly to the Official IELTS Public Band Descriptors (May 2023 update).\n"
        f"Analyze ONLY the selected text excerpt from an IELTS Writing Task {task_number} essay in context.\n"
        "Evaluate this specific excerpt according to the 4 official criteria:\n"
        "- Grammatical Range & Accuracy (GRA)\n"
        "- Lexical Resource (LR)\n"
        "- Coherence & Cohesion (CC)\n"
        "- Task Achievement (Task 1) / Task Response (Task 2) (TA_TR)\n\n"
        "STRICT TAXONOMY & ANTI-DEFLATION RULES:\n"
        "1. 'criterion': MUST be strictly one of: 'GRA', 'LR', 'CC', 'TA_TR'.\n"
        "2. 'category': MUST be strictly one of:\n"
        "   - 'error': ONLY for objective errors (grammar, subject-verb agreement, verb tense, preposition, spelling, wrong word formation, false collocation, or false data claim).\n"
        "   - 'awkward': grammatically acceptable and understandable, but slightly wordy, clumsy, unnatural, or non-idiomatic.\n"
        "   - 'upgrade': the candidate's original phrasing is ALREADY CORRECT and acceptable; the rewrite is an optional stylistic elevation to Band 8.0-8.5.\n"
        "   - 'praise': highlights high-level lexical or structural excellence.\n"
        "3. 'replacement': concise minimal English correction preserving the student's voice and intended meaning.\n"
        "4. 'highBandRewrite': natural Band 8.0-8.5 native academic English phrasing.\n"
        f"5. 'comment': 1-2 concise, clear sentences in {target_lang} explaining the feedback and rule to the student.\n\n"
        "Return ONLY a JSON object with this exact structure:\n"
        "{\n"
        '  "criterion": "GRA" | "LR" | "CC" | "TA_TR",\n'
        '  "category": "error" | "awkward" | "upgrade" | "praise",\n'
        '  "replacement": "<concise English correction>",\n'
        '  "highBandRewrite": "<Band 8.0-8.5 native academic phrasing>",\n'
        '  "comment": "<concise explanation in requested language>"\n'
        "}"
    )

    user_prompt = (
        f"--- TASK PROMPT ---\n{task_prompt or '(IELTS Writing task)'}\n\n"
        f"--- SURROUNDING ESSAY CONTEXT ---\n{full_essay or selected_text}\n\n"
        f"--- SELECTED EXCERPT TO CRITIQUE ---\n{selected_text}\n\n"
        "Provide critique in JSON format."
    )

    raw_text = ""
    err_msg = ""
    # 1. Primary Attempt: _writing_eval_chat with json_mode=True
    text, err = await asyncio.to_thread(
        _writing_eval_chat, sys_prompt, user_prompt, max_tokens=1024, temperature=0.15, json_mode=True
    )
    if text and not err:
        raw_text = text
    else:
        err_msg = err or "Primary router returned empty text"
        # 2. Critical Fallback 1: _writing_eval_chat with json_mode=False
        text_fb, err_fb = await asyncio.to_thread(
            _writing_eval_chat, sys_prompt, user_prompt, max_tokens=1024, temperature=0.2, json_mode=False
        )
        if text_fb and not err_fb:
            raw_text = text_fb
        else:
            # 3. Critical Fallback 2: _groq_chat with json_mode=False
            text_groq, err_groq = await asyncio.to_thread(
                _groq_chat, sys_prompt, user_prompt, max_tokens=1024, temperature=0.3, json_mode=False
            )
            if text_groq and not err_groq:
                raw_text = text_groq
            else:
                err_msg = err_groq or err_fb or err_msg

    data = _clean_and_parse_critique_json(raw_text) if raw_text else None

    # Fallback heuristic parsing if JSON extraction failed but raw text exists
    if not data and raw_text:
        lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
        rep_candidate = ""
        cmt_candidate = ""
        for line in lines:
            lower = line.lower()
            if any(k in lower for k in ("replacement:", "rewrite:", "correction:", "suggested:")):
                rep_candidate = re.sub(r"^[^:]+:\s*", "", line).strip(' "')
            elif any(k in lower for k in ("comment:", "critique:", "explanation:", "feedback:")):
                cmt_candidate = re.sub(r"^[^:]+:\s*", "", line).strip(' "')
        data = {
            "criterion": "GRA",
            "category": requested_category or "awkward",
            "replacement": rep_candidate or selected_text,
            "comment": cmt_candidate or raw_text[:200].strip(),
        }

    if not data:
        return {
            "success": False,
            "error": _friendly_err(err_msg or "AI model did not return output", lang),
            "raw": (raw_text or err_msg)[:300],
        }

    # Normalize criterion
    crit_raw = str(data.get("criterion") or data.get("criteria") or "GRA").upper().strip()
    if any(k in crit_raw for k in ("TA", "TR", "TASK")):
        norm_crit = "TA_TR"
    elif any(k in crit_raw for k in ("CC", "COHER", "COHES")):
        norm_crit = "CC"
    elif any(k in crit_raw for k in ("LR", "LEXIC", "VOCAB")):
        norm_crit = "LR"
    else:
        norm_crit = "GRA"

    # Normalize category
    cat_raw = str(data.get("category") or data.get("type") or data.get("label") or "").lower().strip()
    req_norm = requested_category
    if "error" in req_norm or "correct" in req_norm:
        req_norm = "error"
    elif "awkward" in req_norm or "natural" in req_norm:
        req_norm = "awkward"
    elif "upgrade" in req_norm or "band" in req_norm:
        req_norm = "upgrade"
    elif "praise" in req_norm or "strength" in req_norm:
        req_norm = "praise"
    else:
        req_norm = ""

    if any(k in cat_raw for k in ("error", "correct", "sai", "lỗi")):
        norm_cat = "error"
    elif any(k in cat_raw for k in ("awkward", "natural", "clumsy", "chưa tự nhiên")):
        norm_cat = "awkward"
    elif any(k in cat_raw for k in ("upgrade", "nâng", "improve", "better", "band")):
        norm_cat = "upgrade"
    elif any(k in cat_raw for k in ("praise", "khen", "strength", "sáng")):
        norm_cat = "praise"
    else:
        norm_cat = req_norm or "awkward"

    replacement = str(
        data.get("replacement")
        or data.get("suggestedText")
        or data.get("revisedText")
        or data.get("revised")
        or data.get("fix")
        or data.get("highBandRewrite")
        or ""
    ).strip()
    if not replacement:
        replacement = selected_text

    high_band = str(
        data.get("highBandRewrite")
        or data.get("highBand")
        or data.get("advancedRewrite")
        or replacement
    ).strip()

    comment = str(
        data.get("comment")
        or data.get("critique")
        or data.get("explanation")
        or data.get("reason")
        or data.get("feedback")
        or data.get("note")
        or ""
    ).strip()
    if not comment:
        comment = "Đã chỉnh sửa để câu văn tự nhiên và chuẩn học thuật hơn." if lang == "vi" else "Revised for clarity, natural flow, and academic precision."

    cat_label = "Correction" if norm_cat == "error" else ("Less Natural" if norm_cat == "awkward" else ("Band 8.0+ Upgrade" if norm_cat == "upgrade" else "Praise"))

    return {
        "success": True,
        "criterion": norm_crit,
        "category": norm_cat,
        "type": norm_cat,
        "label": cat_label,
        "tag": norm_cat,
        "original": selected_text,
        "anchorQuote": selected_text,
        "replacement": replacement,
        "suggestedText": replacement,
        "revisedText": replacement,
        "highBandRewrite": high_band,
        "comment": comment,
        "critique": comment,
        "explanation": comment,
        "note": comment,
        "tags": data.get("tags") if isinstance(data.get("tags"), list) else [],
    }


@app.post("/api/ai_critique")
@app.post("/api/writing/critique")
@app.post("/api/writing_critique")
async def ai_critique(payload: Dict[str, Any] = Body(...), request: Request = None):
    """Dedicated endpoint for per-sentence AI selection critique in Writing Grading Studio."""
    _verify_api_request_guard(request, teacher_only=False, rate_bucket="ai_critique", max_per_minute=45)
    return await _execute_selection_critique(payload)


@app.post("/api/ai_feedback")
async def ai_feedback(
    payload: Dict[str, Any] = Body(...),
    request: Request = None,
):
    """Sinh nhận xét cho học viên (Groq / Llama). Cần GROQ_API_KEY.
    Hỗ trợ 2 chế độ:
    1. Structured Writing Grading (AI Co-pilot cho Writing Task 1 & 2): khi payload có structured=True hoặc (task_number và essay).
    2. Legacy Reading/Listening/General feedback text cho học sinh.
    """
    _verify_api_request_guard(request, teacher_only=False, rate_bucket="ai_feedback", max_per_minute=30)
    lang = str(payload.get("lang") or "vi").lower()
    mode = str(payload.get("mode") or "").strip().lower()
    selected_text = str(
        payload.get("selectedText")
        or payload.get("selected_text")
        or payload.get("quote")
        or payload.get("anchorQuote")
        or payload.get("sentence")
        or ""
    ).strip()
    is_selection_critique = mode in ("selection_critique", "critique") or (bool(selected_text) and not payload.get("structured"))

    if is_selection_critique:
        return await _execute_selection_critique(payload)

    is_structured = bool(payload.get("structured")) or bool(payload.get("writing")) or ("task_number" in payload and "essay" in payload)

    if is_structured:
        task_num = int(payload.get("task_number") or payload.get("taskNumber") or 2)
        task_title = payload.get("task_title") or payload.get("taskTitle") or f"Task {task_num}"
        prompt = str(payload.get("prompt") or payload.get("taskPrompt") or "").strip()
        essay = str(payload.get("essay") or payload.get("studentEssay") or "").strip()
        media_url = html.unescape(str(payload.get("media_url") or payload.get("mediaUrl") or payload.get("chart_url") or payload.get("chartUrl") or "")).replace("&amp;", "&").strip()

        if not essay:
            return {
                "success": False,
                "error": "Chưa có bài viết học sinh để chấm." if lang == "vi" else "No student essay provided for grading."
            }

        task_type_label = "Task 1 (Report/Letter, minimum 150 words)" if task_num == 1 else "Task 2 (Discursive Essay, minimum 250 words)"
        c1_name = "Task Achievement (TA)" if task_num == 1 else "Task Response (TR)"
        target_lang = "Vietnamese" if lang == "vi" else "English"

        # Attempt to resolve Task 1 visual chart image if available
        image_part = None
        if task_num == 1 and media_url:
            try:
                image_part = await asyncio.to_thread(_resolve_image_base64_part, media_url, 4.0)
            except Exception:
                image_part = None

        sys_prompt = (
            "You are a Senior Official IELTS Writing Examiner and master pedagogical coach adhering strictly to the Official IELTS Public Band Descriptors (May 2023 update).\n"
            f"Analyze the student's IELTS Writing {task_type_label} with rigorous, calibrated, and fair standards.\n\n"
            "OFFICIAL IELTS SCORING PROTOCOL (MAY 2023 PROTOCOL - CALIBRATE FIRST):\n"
            "Evaluate each of the four criteria INDEPENDENTLY based on its true descriptor level BEFORE compiling annotations:\n"
            "- Band 9.0: Full flexibility, precise control, natural sophisticated language, complete task fulfilment; minor slips are extremely rare and do not detract from meaning.\n"
            "- Band 8.0:\n"
            f"  * {c1_name}: Covers all requirements sufficiently and appropriately; presents a clear, well-developed position (Task 2) or skillful selection and comparison of key features with a clear, insightful overview (Task 1).\n"
            "  * CC: Information and ideas logically sequenced; cohesion is well-managed; paragraphing is used sufficiently and appropriately.\n"
            "  * LR: Wide vocabulary used fluently and flexibly to convey precise meanings; skillful use of uncommon/idiomatic items with occasional inaccuracies/slips in word choice and collocation.\n"
            "  * GRA: Wide range of structures used with full flexibility; the MAJORITY of sentences are completely ERROR-FREE; rare minor slips.\n"
            "- Band 7.0:\n"
            f"  * {c1_name}: Addresses all parts of the task with a clear overview/position throughout; main ideas extended and supported.\n"
            "  * CC: Logically organises information and ideas with clear progression; flexible use of cohesive devices, though may have slight under/over-use.\n"
            "  * LR: Sufficient vocabulary to allow flexibility and precision; some awareness of style and collocation, producing occasional inappropriate word choices.\n"
            "  * GRA: Uses a variety of complex structures; produces FREQUENT error-free sentences; has good grammatical control with a few errors.\n"
            "- Band 6.0:\n"
            f"  * Noticeable limitations: e.g. mechanical cohesion, restricted lexical precision/repetitive vocabulary, complex structures significantly less accurate than simple sentences, or ideas underdeveloped.\n\n"
            "STRICT ANTI-DEFLATION GUARDRAILS (DO NOT ARTIFICIALLY DEFLATE HIGH-BAND ESSAYS):\n"
            "1. Calibrate independently: If an essay displays a wide range of complex sentences with 80%+ error-free clauses and precise academic vocabulary, it is BAND 8.0 or 8.5 on GRA and LR. DO NOT deflate it to Band 6.0 out of stylistic preference!\n"
            "2. Do NOT penalize standard discourse markers: Words like 'However', 'Furthermore', 'In conclusion', 'Overall' are natural and standard in formal academic English.\n"
            "3. Do NOT penalize necessary domain vocabulary: In Task 1 or Task 2, repeating key technical nouns from the prompt/chart (e.g. 'renewable energy', 'car manufacturing', 'fossil fuels') is necessary for precision and is NOT an error.\n"
            "4. STRICT TAXONOMY FOR ANNOTATIONS:\n"
            "   - 'error' (Objective Error): ONLY true grammatical errors (subject-verb agreement, wrong tense, missing/wrong preposition, run-on sentence, fragment), wrong spelling, wrong word formation, or factually false data.\n"
            "   - 'awkward' (Acceptable but Less Natural): Grammatically sound and understandable, but wordy, clunky, or slightly non-idiomatic.\n"
            "   - 'upgrade' (Optional High-Band Alternative): The candidate's original phrasing is ALREADY CORRECT and acceptable. The suggested rewrite is purely an optional C1/C2 elevation. NEVER lower a candidate's band score based on 'upgrade' annotations!\n"
            "   - 'praise' (Strength): Commend sophisticated collocations, flexible structures, or insightful analysis.\n"
            "5. NO QUOTA OF ERRORS (Proportional Annotation Rule): For a strong essay (Band 7.5–9.0), DO NOT invent artificial errors to fill a quota! If the essay has very few objective errors, output mostly 'praise' and 'upgrade' annotations and award the high Band score (7.5, 8.0, 8.5, or 9.0) that matches the official descriptors.\n\n"
            "JSON SCHEMA REQUIREMENT (pure valid JSON, no markdown codeblocks, no commentary):\n"
            "{\n"
            '  "criteria": {\n'
            f'    "TA_TR": {{ "band": <number 1.0-9.0>, "why_current": "Detailed justification in {target_lang}", "limiting_feature": "Key bottleneck preventing the next band in {target_lang}" }},\n'
            f'    "CC": {{ "band": <number 1.0-9.0>, "why_current": "Detailed justification in {target_lang}", "limiting_feature": "Key bottleneck in {target_lang}" }},\n'
            f'    "LR": {{ "band": <number 1.0-9.0>, "why_current": "Detailed justification in {target_lang}", "limiting_feature": "Key bottleneck in {target_lang}" }},\n'
            f'    "GRA": {{ "band": <number 1.0-9.0>, "why_current": "Detailed justification in {target_lang}", "limiting_feature": "Key bottleneck in {target_lang}" }}\n'
            "  },\n"
            '  "estimated_task_band": <number 1.0-9.0>,\n'
            '  "bottlenecks": [\n'
            f'    "Concise actionable limitation 1 in {target_lang}",\n'
            f'    "Concise actionable limitation 2 in {target_lang}",\n'
            f'    "Concise actionable limitation 3 in {target_lang}"\n'
            "  ],\n"
            '  "strengths": [\n'
            f'    "Concrete strength 1 in {target_lang}",\n'
            f'    "Concrete strength 2 in {target_lang}"\n'
            "  ],\n"
            '  "annotations": [\n'
            "    {\n"
            '      "anchorQuote": "EXACT character-for-character substring from the student essay",\n'
            '      "criterion": "TA_TR" | "CC" | "LR" | "GRA",\n'
            '      "category": "error" | "awkward" | "upgrade" | "praise",\n'
            '      "replacement": "clean minimal correction in English",\n'
            '      "highBandRewrite": "optional natural Band 8.5+ alternative in English",\n'
            f'      "comment": "Concise rule/explanation in {target_lang} explaining the feedback"\n'
            "    }\n"
            "  ],\n"
            '  "corrected_essay": "Full clean, minimally corrected version in English preserving the student voice",\n'
            '  "sample_essay": "A Band 8.5-9.0 model answer in English addressing the exact prompt"\n'
            "}\n\n"
            "STRICT RULES:\n"
            "1. Each 'anchorQuote' in 'annotations' MUST be a VERBATIM, EXACT character-for-character substring present in the student's essay. Never change spelling or punctuation in 'anchorQuote'.\n"
            "2. 'criterion' MUST be strictly one of: 'TA_TR', 'CC', 'LR', 'GRA'.\n"
            "3. 'category' MUST be strictly one of: 'error', 'awkward', 'upgrade', 'praise'.\n"
            "4. Provide 4 to 10 high-value inline annotations targeting impactful moments. If the essay is already high band, prioritize 'praise' and 'upgrade'.\n"
            "5. 'bottlenecks' must contain exactly 3 concise, practical bullet points.\n"
            "6. 'strengths' must contain 2-3 genuine bullet points.\n"
            "7. Bands for each criterion must be whole or half numbers between 1.0 and 9.0 (e.g. 6.5, 7.0, 7.5, 8.0, 8.5).\n"
            "8. Respond with pure JSON."
        )

        user_prompt = (
            f"--- TASK INFORMATION ---\n"
            f"Task: {task_title} ({task_type_label})\n"
            f"Prompt: {prompt or '(General IELTS Writing prompt)'}\n"
        )
        if image_part:
            user_prompt += "\n(Task 1 visual chart image is attached. Cross-verify candidate data and descriptions directly against the visual chart.)\n"
        elif media_url:
            user_prompt += f"\nMedia/Visual URL: {media_url}\n"

        user_prompt += f"\n--- STUDENT ESSAY ---\n{essay}\n\nEvaluate fairly according to official May 2023 Band Descriptors and return JSON."

        text, err = _writing_eval_chat(sys_prompt, user_prompt, max_tokens=4096, temperature=0.15, json_mode=True, image_part=image_part)
        if err:
            return {"success": False, "error": _friendly_err(err, lang)}

        try:
            clean_text = text.strip()
            if clean_text.startswith("```json"):
                clean_text = clean_text[7:]
            elif clean_text.startswith("```"):
                clean_text = clean_text[3:]
            if clean_text.endswith("```"):
                clean_text = clean_text[:-3]
            clean_text = clean_text.strip()
            data = json.loads(clean_text)
        except Exception:
            first_brace = text.find("{")
            last_brace = text.rfind("}")
            if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
                try:
                    data = json.loads(text[first_brace:last_brace + 1])
                except Exception:
                    return {"success": False, "error": "Không thể phân tích dữ liệu AI trả về.", "raw": text[:500]}
            else:
                return {"success": False, "error": "Không thể phân tích dữ liệu AI trả về.", "raw": text[:500]}

        # Validate & calibrate annotations against essay
        validated_annotations = []
        now_ms = int(time.time() * 1000)
        raw_annotations = data.get("annotations") or []
        for item in raw_annotations:
            if not isinstance(item, dict):
                continue
            quote = str(item.get("anchorQuote") or "").strip()
            if not quote:
                continue
            idx = essay.find(quote)
            if idx == -1:
                lower_essay = essay.lower()
                lower_quote = quote.lower()
                idx = lower_essay.find(lower_quote)
                if idx != -1:
                    quote = essay[idx:idx + len(quote)]
                else:
                    # Whitespace-tolerant regex match
                    tokens = [re.escape(t) for t in quote.split() if t]
                    if tokens:
                        pattern = re.compile(r'\s+'.join(tokens), re.IGNORECASE)
                        m = pattern.search(essay)
                        if m:
                            idx = m.start()
                            quote = essay[m.start():m.end()]
            if idx != -1:
                start_offset = idx
                end_offset = idx + len(quote)
                criterion = str(item.get("criterion") or "GRA").upper()
                if criterion not in ("TA_TR", "CC", "LR", "GRA"):
                    criterion = "GRA"
                category = str(item.get("category") or "error").lower()
                if category not in ("error", "awkward", "upgrade", "praise"):
                    category = "error"
                validated_annotations.append({
                    "id": f"ai_ann_{len(validated_annotations) + 1}_{now_ms}",
                    "anchorQuote": quote,
                    "startOffset": start_offset,
                    "endOffset": end_offset,
                    "criterion": criterion,
                    "category": category,
                    "replacement": str(item.get("replacement") or ""),
                    "highBandRewrite": str(item.get("highBandRewrite") or ""),
                    "comment": str(item.get("comment") or ""),
                    "createdAt": now_ms
                })

        criteria = data.get("criteria") or {}
        bands = []
        for k in ["TA_TR", "CC", "LR", "GRA"]:
            c_item = criteria.get(k) or {}
            try:
                b_val = float(c_item.get("band") or 0)
                if 0 <= b_val <= 9:
                    bands.append(b_val)
            except Exception:
                pass

        if len(bands) == 4:
            calc_band = _ielts_round_band(sum(bands) / 4.0)
        else:
            calc_band = float(data.get("estimated_task_band") or 6.0)

        return {
            "success": True,
            "structured": True,
            "criteria": criteria,
            "estimated_task_band": calc_band,
            "bottlenecks": data.get("bottlenecks") or [],
            "strengths": data.get("strengths") or [],
            "annotations": validated_annotations,
            "corrected_essay": data.get("corrected_essay") or "",
            "sample_essay": data.get("sample_essay") or ""
        }
    student = payload.get("studentName", "học viên")
    quiz = payload.get("quizTitle", "bài thi")
    qtype = payload.get("type", "")
    score = payload.get("score", "")
    total = payload.get("total", "")
    band = payload.get("band", "")
    weak = payload.get("weakness", "")
    wrong_count = payload.get("wrongCount", "")
    details = payload.get("details", "")

    if lang == "en":
        sys_prompt = (
            "You are an experienced IELTS examiner and coach. Based on the per-question data, write a detailed, "
            "warm, and genuinely useful feedback report for the student (and parent). Structure it as 3 short paragraphs:\n"
            "1) Open with specific encouragement tied to their band and what they did well.\n"
            "2) ANALYSE the actual mistakes: group the wrong answers, point out concrete patterns from the data "
            "(e.g. spelling/plurals in completion, confusing TRUE vs NOT GIVEN, distractors in multiple choice, "
            "paraphrase/synonym traps in matching). Reference a couple of specific wrong items as examples.\n"
            "3) Give 2-3 concrete, actionable practice steps targeting those exact weaknesses.\n"
            "Warm, professional, plain text (no markdown). About 180-260 words. Finish your final sentence."
        )
        user_prompt = (
            f"Student: {student}\nTest: {quiz} ({qtype})\nScore: {score}/{total} (Band {band}), wrong: {wrong_count}\n"
            f"Accuracy by question type: {weak}\n\nWrong answers (student vs correct):\n{details or '(none provided)'}\n\nWrite in English."
        )
    else:
        sys_prompt = (
            "Bạn là giám khảo kiêm gia sư IELTS giàu kinh nghiệm. Dựa trên dữ liệu TỪNG CÂU, viết bản nhận xét "
            "chi tiết, ấm áp, hữu ích cho học viên (và phụ huynh). Bố cục 3 đoạn ngắn:\n"
            "1) Khích lệ cụ thể, gắn với band và điểm làm tốt.\n"
            "2) PHÂN TÍCH lỗi thật: gom nhóm câu sai, chỉ quy luật cụ thể từ dữ liệu "
            "(sai chính tả/số nhiều khi điền từ; nhầm TRUE với NOT GIVEN; bẫy phương án nhiễu ở trắc nghiệm; "
            "bẫy từ đồng nghĩa/paraphrase khi nối thông tin). Dẫn vài câu sai cụ thể làm ví dụ.\n"
            "3) 2-3 bước luyện tập cụ thể, làm được ngay, nhắm đúng điểm yếu.\n"
            "Văn ấm áp, chuyên nghiệp, văn xuôi thuần (không markdown). Khoảng 180-260 từ. Viết trọn câu cuối."
        )
        user_prompt = (
            f"Học viên: {student}\nĐề: {quiz} ({qtype})\nĐiểm: {score}/{total} (Band {band}), số câu sai: {wrong_count}\n"
            f"Tỉ lệ đúng theo dạng câu: {weak}\n\nCác câu sai (HV trả lời vs đáp án đúng):\n{details or '(không có)'}\n\nViết bằng tiếng Việt."
        )

    text, err = _gemini_generate(sys_prompt, user_prompt, 2048)
    if err:
        return {"success": False, "error": _friendly_err(err, lang)}
    return {"success": True, "feedback": text}


def _clean_option_text(raw: Any) -> str:
    s = str(raw or "").strip()
    while re.match(r"^\s*\(?[A-Za-z0-9]+[\.\)\:]\s*", s):
        s = re.sub(r"^\s*\(?[A-Za-z0-9]+[\.\)\:]\s*", "", s).strip()
    return s


def _parse_paragraph_label(val: Any, options: Any = None) -> str:
    s = str(val or "").strip()
    if not s:
        return ""
    if s.isdigit():
        idx = int(s)
        opt_list = options if isinstance(options, list) else [o.strip() for o in str(options).split("|") if o.strip()]
        if opt_list and 0 <= idx < len(opt_list):
            s = opt_list[idx]
        elif 0 <= idx < 26:
            return chr(ord('A') + idx)
    m = re.search(r'\b(?:paragraph|section|đoạn)?\s*([A-I])\b', s, re.I)
    if m:
        return m.group(1).upper()
    m2 = re.match(r'^([A-I])(?:\.|\:|\)|$)', s, re.I)
    if m2:
        return m2.group(1).upper()
    return ""


def split_passage_into_labeled_paragraphs(passage: str) -> Dict[str, str]:
    if not passage or not passage.strip():
        return {}

    raw = str(passage).strip()

    def _strip_tags(html: str) -> str:
        return re.sub(r"<[^>]+>", " ", html).replace("&nbsp;", " ").strip()

    # 1. Look for explicit paragraph headings / markers:
    pattern = re.compile(
        r"(?:^|[\r\n]+|<(?:p|div|h[1-6]|section|article)[^>]*>)\s*"
        r"(?:<(?:strong|b|em|span|i)[^>]*>)?\s*"
        r"(?:(?:Paragraph|Section|Đoạn)\s+)?([A-I])"
        r"(?:\.|\:|\s*[-–—]\s*|\s+)"
        r"(?:<\/(?:strong|b|em|span|i)>)?",
        re.IGNORECASE,
    )

    matches = list(pattern.finditer(raw))
    found_letters = [m.group(1).upper() for m in matches]

    if len(matches) >= 2 and len(set(found_letters)) >= 2:
        result: Dict[str, str] = {}
        for i, match in enumerate(matches):
            label = match.group(1).upper()
            start_pos = match.end()
            end_pos = matches[i + 1].start() if i + 1 < len(matches) else len(raw)
            chunk = raw[start_pos:end_pos]
            clean_chunk = re.sub(r"\s+", " ", _strip_tags(chunk)).strip()
            if label not in result or len(clean_chunk) > len(result[label]):
                result[label] = clean_chunk
        if len(result) >= 2:
            return result

    # 2. Fallback: split by HTML paragraph / div blocks
    html_blocks = re.findall(r"<(?:p|div|section|article)[^>]*>([\s\S]*?)<\/(?:p|div|section|article)>", raw, re.IGNORECASE)
    cleaned_blocks = [re.sub(r"\s+", " ", _strip_tags(b)).strip() for b in html_blocks]
    cleaned_blocks = [b for b in cleaned_blocks if len(b) >= 30 and not re.match(r"^(reading passage|part \d|test \d)", b, re.I)]

    if len(cleaned_blocks) >= 2:
        result = {}
        for idx, block in enumerate(cleaned_blocks):
            if idx < 26:
                label = chr(ord("A") + idx)
                m_start = re.match(r"^(?:(?:Paragraph|Section|Đoạn)\s+)?([A-I])(?:\.|\:|\s+)\s*(.*)", block, re.I)
                if m_start:
                    lbl = m_start.group(1).upper()
                    result[lbl] = m_start.group(2).strip()
                else:
                    result[label] = block
        if result:
            return result

    # 3. Fallback: split by double newlines
    lines = [re.sub(r"\s+", " ", _strip_tags(p)).strip() for p in re.split(r"\n\s*\n+", raw)]
    lines = [p for p in lines if len(p) >= 30 and not re.match(r"^(reading passage|part \d|test \d)", p, re.I)]
    result = {}
    for idx, line in enumerate(lines):
        if idx < 26:
            label = chr(ord("A") + idx)
            m_start = re.match(r"^(?:(?:Paragraph|Section|Đoạn)\s+)?([A-I])(?:\.|\:|\s+)\s*(.*)", line, re.I)
            if m_start:
                lbl = m_start.group(1).upper()
                result[lbl] = m_start.group(2).strip()
            else:
                result[label] = line
    return result


def _find_best_sentence_in_paragraph(paragraph_text: str, question: str, correct: str) -> str:
    if not paragraph_text:
        return ""
    clean_p = re.sub(r"[\s\u200b]+", " ", str(paragraph_text)).strip()
    sentences = [
        re.sub(r"\s+", " ", s).strip(" -\t\r\n")
        for s in re.split(r"(?<=[.!?])\s+|\n+", clean_p)
        if len(s.strip()) >= 15
    ]
    if not sentences:
        return clean_p[:280].rsplit(" ", 1)[0] if len(clean_p) > 280 else clean_p

    def _ev_words(val: str) -> set:
        return {
            w for w in re.findall(r"[A-Za-z][A-Za-z'-]{2,}", str(val or "").lower())
            if w not in {"the", "and", "for", "with", "that", "this", "from", "which", "what", "answer", "passage", "paragraph", "section"}
        }

    q_words = _ev_words(question) | _ev_words(correct)

    def _score(s: str) -> tuple:
        swords = _ev_words(s)
        overlap = len(swords & q_words)
        return (overlap, -abs(len(s) - 140))

    best_s = max(sentences, key=_score)
    if len(best_s) > 300:
        best_s = best_s[:300].rsplit(" ", 1)[0].strip()
    return best_s



@app.post("/api/ai_explain")
async def ai_explain(
    payload: Dict[str, Any] = Body(...),
    request: Request = None,
):
    """Giải thích ngắn vì sao 1 câu đúng/sai (dùng trong màn Review)."""
    _verify_api_request_guard(request, teacher_only=False, rate_bucket="ai_explain", max_per_minute=45)
    # Quy tắc: từ nay toàn bộ giải thích viết bằng tiếng Việt tự nhiên (trừ evidence), bất kể ngôn ngữ web của học viên
    lang = "vi"
    question = payload.get("question", "")
    options = payload.get("options", "")
    correct = payload.get("correct", "")
    student_ans = payload.get("studentAnswer", "")
    context = (payload.get("context", "") or "")[:7500]
    reading_passage = (payload.get("readingPassage", "") or "")[:9000]
    has_ctx = bool(context.strip())
    answer_sequence = payload.get("answerSequence")
    timestamp_hints = str(payload.get("timestampHints", "") or "")[:8000]
    question_index_raw = payload.get("questionIndex")
    try:
        question_index = int(question_index_raw) if question_index_raw is not None else None
    except (TypeError, ValueError):
        question_index = None
    try:
        question_count = int(payload.get("questionCount")) if payload.get("questionCount") is not None else None
    except (TypeError, ValueError):
        question_count = None
    question_type = str(payload.get("questionType", "") or "")
    question_subtype = str(payload.get("questionSubType", "") or "")
    category_id = str(payload.get("categoryId", "") or "").upper()
    matching_kind = str(payload.get("matchingKind", "") or "")
    matching_target_label = str(payload.get("matchingTargetLabel", "") or "").strip().upper()
    matching_target_text = str(payload.get("matchingTargetText", "") or "")[:4500]
    wrong_choice_label = str(payload.get("wrongChoiceLabel", "") or "").strip().upper()
    wrong_choice_text = str(payload.get("wrongChoiceText", "") or "")[:4500]

    is_heading_task = (
        question_type in ("DRAG_DROP_HEADING",)
        or matching_kind == "headings"
        or "heading" in str(question_subtype or "").lower()
        or "main idea" in str(question_subtype or "").lower()
        or "heading" in str(question or "").lower()
    )

    is_matching_info_or_features = (
        (
            matching_kind in ("paragraph_information", "features", "matching_info_features")
            or question_type in ("R_MATCHING_INFO", "R_MATCHING_FEATURES")
            or category_id in ("R_MATCHING_INFO", "R_MATCHING_FEATURES")
            or any(cat in str(question_subtype or "").upper() for cat in ("R_MATCHING_INFO", "R_MATCHING_FEATURES", "MATCHING INFORMATION", "MATCHING FEATURES", "PARAGRAPH_INFORMATION"))
            or ("which paragraph" in str(question).lower() or "which section" in str(question).lower())
        )
        and not is_heading_task
    )

    # Answer-bound target paragraph resolution for Matching Information / Features
    if is_matching_info_or_features:
        parsed_target = _parse_paragraph_label(correct, options)
        if parsed_target:
            matching_target_label = parsed_target
        parsed_wrong = _parse_paragraph_label(student_ans, options)
        if parsed_wrong and parsed_wrong != matching_target_label:
            wrong_choice_label = parsed_wrong

        if (not matching_target_text or not wrong_choice_text) and reading_passage:
            passage_paragraphs = split_passage_into_labeled_paragraphs(reading_passage)
            if not matching_target_text and matching_target_label:
                matching_target_text = passage_paragraphs.get(matching_target_label, "")
            if not wrong_choice_text and wrong_choice_label:
                wrong_choice_text = passage_paragraphs.get(wrong_choice_label, "")

    is_paragraph_information_matching = is_matching_info_or_features and bool(matching_target_text.strip())

    evidence_passage = (
        matching_target_text
        if (is_paragraph_information_matching or (is_heading_task and matching_target_text.strip()))
        else reading_passage
    )
    integrated_part = int(payload.get("integratedPart", 0) or 0)
    is_vietnamese_high_school_integrated = bool(payload.get("isVietnameseHighSchoolIntegrated")) and 2 <= integrated_part <= 7
    is_listening_item = bool(payload.get("isListening"))
    is_listening = is_listening_item and bool(_TS_MARKER_RE.search(context))
    is_reading_evidence = bool(reading_passage.strip()) and not is_listening_item

    # STEP 4: In-memory LRU cache check (< 5ms response)
    cache_tuple = (
        str(lang).strip().lower(),
        str(question).strip(),
        str(options).strip(),
        str(correct).strip(),
        str(student_ans).strip(),
        str(context[:1000]).strip(),
        str(reading_passage[:1000]).strip(),
        str(matching_target_label).strip(),
    )
    cache_key = hashlib.sha256(repr(cache_tuple).encode("utf-8")).hexdigest()

    with _AI_EXPLAIN_CACHE_LOCK:
        if cache_key in _AI_EXPLAIN_CACHE:
            cached_res = dict(_AI_EXPLAIN_CACHE[cache_key])
            cached_res["cached"] = True
            return cached_res

    is_unanswered = (
        not str(student_ans or "").strip()
        or str(student_ans or "").strip().lower() in [
            "(trống)", "(bỏ trống)", "(blank)", "no answer", "blank", "none", "null", "undefined"
        ]
    )
    no_audio_guard_en = (
        " NO-AUDIO FORBIDDEN: If transcript or source text is absent, NEVER state 'no audio was provided'. "
        "Analyze question prompt and options pedagogically, focusing on qualifying terms and traps."
    )
    no_audio_guard_vi = (
        " CẤM BÁO THIẾU AUDIO: Nếu không có transcript hoặc văn bản nguồn, TUYỆT ĐỐI KHÔNG ghi 'không có audio' hay 'thiếu file nghe'. "
        "Hãy phân tích sư phạm dựa vào dữ liệu câu hỏi và phương án, chỉ rõ bẫy từ khóa."
    )
    unanswered_rule_en = (
        " UNANSWERED STRATEGY: The student left this item blank. Provide an actionable signpost cue strategy on how to catch the answer."
    ) if is_unanswered else ""
    unanswered_rule_vi = (
        " CHIẾN THUẬT CÂU BỎ TRỐNG: Học viên bỏ trống câu này. Hướng dẫn chiến thuật đón đầu từ khóa (signpost cues) để không bị trôi mất đáp án."
    ) if is_unanswered else ""
    ts_rule_en = (
        " TIMESTAMP RULE: use the transcript only to reason from the exact answer-bearing utterance. Do not print timestamps or ranges."
    ) if is_listening else ""
    ts_rule_vi = (
        " LUẬT MỐC THỜI GIAN: dùng transcript có mốc để đối chiếu đúng lời thoại chứa đáp án. Không tự in mốc giờ hoặc khoảng giờ."
    ) if is_listening else ""

    listening_language_en = (
        " LISTENING TERMINOLOGY RULE: this is an audio task. Refer to evidence as the audio, recording, speaker, or transcript. Never call it a passage."
    ) if is_listening_item else ""
    listening_language_vi = (
        " QUY TẮC GỌI NGUỒN LISTENING: đây là bài nghe. Gọi dẫn chứng là bài nghe, audio, lời thoại, người nói hoặc transcript; không gọi là bài đọc."
    ) if is_listening_item else ""

    evidence_rule_en = (
        " READING EVIDENCE RULE: when citing evidence from the reading passage, include a short, continuous verbatim excerpt wrapped as [[EVIDENCE: exact excerpt]]."
    ) if is_reading_evidence else ""
    evidence_rule_vi = (
        " LUẬT DẪN CHỨNG READING: khi trích dẫn từ bài đọc, phải đưa đoạn trích ngắn, liên tục, đúng từng từ bọc dạng [[EVIDENCE: đoạn trích chính xác]]."
    ) if is_reading_evidence else ""
    matching_rule_en = (
        f" MATCHING INFORMATION RULE: matched to paragraph {matching_target_label}. Evidence must be an exact excerpt from that target paragraph below."
    ) if is_paragraph_information_matching else ""
    matching_rule_vi = (
        f" QUY TẮC MATCHING INFORMATION / MATCHING FEATURES:\n"
        f"- ĐÁP ÁN ĐÚNG LÀ ĐOẠN {matching_target_label}. Dẫn chứng (evidence.quote) BẮT BUỘC trích nguyên văn tiếng Anh từ ĐOẠN {matching_target_label} ở trên. TUYỆT ĐỐI KHÔNG trích dẫn từ bất kỳ đoạn nào khác.\n"
        f"- Vị trí dẫn chứng (evidence.location) BẮT BUỘC ghi là 'Đoạn {matching_target_label}'.\n"
        f"- detailedExplanation: 1-2 câu tiếng Việt tự nhiên chứng minh tại sao thông tin trong ĐOẠN {matching_target_label} khớp với câu hỏi.\n"
        f"- trapAnalysis: 1-2 câu tiếng Việt tự nhiên giải thích vì sao lựa chọn của học viên"
        + (f" (Đoạn {wrong_choice_label})" if wrong_choice_label else "")
        + " là bẫy/chưa chính xác so với câu hỏi.\n"
    ) if is_paragraph_information_matching else ""

    integrated_rule_en = (
        " This is Integrated Part %d English exam. Explain the exam trap directly."
    ) % integrated_part if is_vietnamese_high_school_integrated else ""
    integrated_rule_vi = (
        " Đây là Integrated Part %d tiếng Anh THPT. Giải thích bẫy trực tiếp."
    ) % integrated_part if is_vietnamese_high_school_integrated else ""

    heading_rule_en = (
        " MATCHING HEADINGS RULE: This task tests paragraph main ideas. 'paraphrasePairs' MUST be []. Do NOT output word-level synonyms. 'detailedExplanation' must state the core thesis of the paragraph and why it proves the correct heading. 'trapAnalysis' must explain in 1 sentence why the student's chosen heading was a distractor/trap."
    ) if is_heading_task else ""
    heading_rule_vi = (
        " QUY TẮC MATCHING HEADINGS: Dạng bài này kiểm tra ý chính toàn đoạn văn. 'paraphrasePairs' BẮT BUỘC LÀ []. TUYỆT ĐỐI KHÔNG xuất từ đồng nghĩa cấp độ từ lẻ tẻ. 'detailedExplanation' tập trung giải thích luận điểm cốt lõi của đoạn chứng minh heading đúng. 'trapAnalysis' giải thích ngắn gọn trong 1 câu vì sao heading học viên chọn là bẫy/chưa chính xác."
    ) if is_heading_task else ""

    # STEP 1.2: Build single deduplicated source_block
    norm_ctx = re.sub(r"\s+", " ", context).strip().lower()
    norm_reading = re.sub(r"\s+", " ", reading_passage).strip().lower()

    if is_paragraph_information_matching:
        source_label = f"ĐOẠN MỤC TIÊU ĐÁP ÁN ĐÚNG (ĐOẠN {matching_target_label})"
        source_block = f"{source_label}:\n{matching_target_text[:4500]}"
        if wrong_choice_text and wrong_choice_label and wrong_choice_label != matching_target_label:
            source_block += f"\n\nĐOẠN HỌC VIÊN CHỌN SAI (ĐOẠN {wrong_choice_label} — DÙNG ĐỂ GIẢI THÍCH VÌ SAO SAI/BẪY):\n{wrong_choice_text[:3500]}"
        if norm_ctx and norm_ctx not in norm_reading and norm_ctx not in matching_target_text.lower():
            group_label = "BỐI CẢNH NHÓM CÂU HỎI"
            source_block += f"\n\n{group_label}:\n{context[:2500]}"
    elif is_heading_task and matching_target_text.strip():
        source_label = f"ĐOẠN MỤC TIÊU ({matching_target_label})" if matching_target_label else "ĐOẠN MỤC TIÊU"
        source_block = f"{source_label}:\n{matching_target_text[:4500]}"
        if norm_ctx and norm_ctx not in norm_reading and norm_ctx not in matching_target_text.lower():
            group_label = "BỐI CẢNH NHÓM CÂU HỎI"
            source_block += f"\n\n{group_label}:\n{context[:2500]}"
    elif is_reading_evidence:
        source_label = "BÀI ĐỌC"
        source_block = f"{source_label}:\n{reading_passage[:8500]}"
        if norm_ctx and norm_ctx not in norm_reading:
            group_label = "BỐI CẢNH NHÓM CÂU HỎI"
            source_block += f"\n\n{group_label}:\n{context[:2500]}"
    else:
        source_label = "AUDIO TRANSCRIPT" if lang == "en" else "TRANSCRIPT BÀI NGHE"
        source_block = f"{source_label}:\n{context[:7500] if has_ctx else ('(no transcript provided)' if lang == 'en' else '(không có transcript)')}"

    sys_prompt = (
        "Bạn là chuyên gia luyện thi IELTS 8.5+. Hãy phân tích câu hỏi thi theo cấu trúc sư phạm siêu tinh gọn (3 câu súc tích), loại bỏ hoàn toàn từ thừa.\n"
        "Toàn bộ lời giải thích (detailedExplanation), phân tích bẫy (trapTitle, trapReason) và vị trí dẫn chứng (location) BẮT BUỘC viết 100% bằng TIẾNG VIỆT TỰ NHIÊN, mạch lạc, dễ hiểu.\n"
        "RIÊNG PHẦN DẪN CHỨNG (evidence.quote) và CỤM TỪ ĐỒNG NGHĨA (questionTerm, passageTerm) BẮT BUỘC giữ nguyên văn tiếng Anh từ đề bài và bài đọc/bài nghe (tuyệt đối không dịch sang tiếng Việt).\n"
        "Trả về DUY NHẤT một JSON object theo đúng cấu trúc sau:\n"
        "{\n"
        '  "paraphrasePairs": [\n'
        '    { "questionTerm": "cụm từ trong câu hỏi/phương án (tiếng Anh)", "passageTerm": "cụm từ tương đương trong bài đọc/bài nghe (tiếng Anh)", "note": "ghi chú ngắn gọn bằng tiếng Việt nếu cần" }\n'
        '  ],\n'
        '  "evidence": {\n'
        '    "location": "ví dụ: Đoạn E, dòng 7 hoặc Lời thoại [01:23]",\n'
        '    "quote": "Đoạn trích NGUYÊN VĂN tiếng Anh từ nguồn chứng minh đáp án (10-250 ký tự)."\n'
        '  },\n'
        '  "detailedExplanation": "1-2 câu tiếng Việt tự nhiên, trực diện giải thích bản chất logic vì sao dẫn chứng chứng minh đáp án đúng.",\n'
        '  "trapAnalysis": {\n'
        '    "trapTitle": "Tên bẫy bằng tiếng Việt tự nhiên (ví dụ: Bẫy phạm vi khẳng định / Bẫy từ khóa gây nhiễu / Chiến thuật bắt nhịp từ khóa)",\n'
        '    "trapReason": "1-2 câu tiếng Việt tự nhiên chỉ rõ tại sao phương án học viên chọn bị sai, hoặc hướng dẫn chiến thuật đón đầu từ khóa nếu học viên bỏ trống. TUYỆT ĐỐI KHÔNG phân tích các phương án học viên không chọn."\n'
        '  }\n'
        "}\n"
        "QUY TẮC BẮT BUỘC:\n"
        "1. KHÔNG DÙNG CÂU DẪN RƯỜM RÀ: Không bao giờ mở đầu bằng 'Câu hỏi kiểm tra...', 'Bài đọc đề cập...'. Không chép lại dẫn chứng trong detailedExplanation.\n"
        "2. CHỈ TẬP TRUNG LỖI HỌC VIÊN: Chỉ giải thích đáp án đúng và phân tích lý do sai của phương án học viên chọn; không liệt kê các lựa chọn khác.\n"
        "3. DẪN CHỨNG NGUYÊN VĂN: evidence.quote BẮT BUỘC là trích đoạn liên tục, đúng từng từ tiếng Anh từ nguồn (tuyệt đối không dịch sang tiếng Việt).\n"
        "4. NGÔN NGỮ: Toàn bộ giải thích, tên bẫy, lý do bẫy, vị trí dẫn chứng BẮT BUỘC viết bằng tiếng Việt tự nhiên, bất kể ngôn ngữ giao diện của học viên.\n"
        + heading_rule_vi + integrated_rule_vi + ts_rule_vi + listening_language_vi + evidence_rule_vi + matching_rule_vi + no_audio_guard_vi + unanswered_rule_vi
    )
    user_prompt = (
        f"{source_block}\n\n"
        f"Dạng câu: {question_type or '(chưa xác định)'}; Dạng phụ: {question_subtype or '(không có)'}\n"
        f"Câu hỏi: {question}\nLựa chọn: {options or '(không có)'}\n"
        f"Đáp án đúng: {correct}\nHọc viên chọn: {student_ans or '(bỏ trống)'}\n\nChỉ xuất ra duy nhất JSON object theo cấu trúc quy định, giải thích hoàn toàn bằng tiếng Việt tự nhiên (trừ evidence trích nguyên văn tiếng Anh)."
    )

    raw_response, err = await asyncio.to_thread(
        _groq_chat,
        sys_prompt,
        user_prompt,
        max_tokens=380,
        temperature=0.2,
        json_mode=True,
        per_request_timeout_s=12.0,
    )
    if not raw_response and err:
        return {"success": False, "error": _friendly_err(err, lang)}

    parsed_json = _extract_json_object(raw_response) if raw_response else None
    if not isinstance(parsed_json, dict):
        parsed_json = {}

    # Extract & clean paraphrasePairs with strict Rule A & Rule B validation
    cleaned_pairs = []
    if not is_heading_task:
        raw_pairs = []
        for p in parsed_json.get("paraphrasePairs") or []:
            if isinstance(p, dict):
                q_term = str(p.get("questionTerm") or p.get("questionPhrase") or "").strip()
                p_term = str(p.get("passageTerm") or p.get("sourcePhrase") or "").strip()
                p_note = str(p.get("note") or p.get("explanation") or "").strip()
                if q_term and p_term and q_term != "-" and p_term != "-":
                    raw_pairs.append({"questionTerm": q_term, "passageTerm": p_term, "note": p_note})

        norm_q_stem = re.sub(r"[^\w\s]", " ", f"{question} {correct} {options}").lower()
        norm_source = re.sub(r"[^\w\s]", " ", f"{evidence_passage} {context}").lower()
        stop_words = {"the", "a", "an", "of", "to", "in", "for", "on", "with", "at", "by", "from", "and", "or"}

        for p in raw_pairs:
            q_term = str(p.get("questionTerm") or "").strip()
            p_term = str(p.get("passageTerm") or "").strip()
            note = str(p.get("note") or "").strip()
            if not q_term or not p_term:
                continue

            nq = re.sub(r"[^\w\s]", " ", q_term).lower().strip()
            np = re.sub(r"[^\w\s]", " ", p_term).lower().strip()

            # Auto-swap if inverted
            if nq not in norm_q_stem and nq in norm_source and np in norm_q_stem and np not in norm_source:
                q_term, p_term = p_term, q_term
                nq, np = np, nq

            # Rule A: True Source Membership
            q_words = [w for w in nq.split() if w not in stop_words and len(w) >= 3]
            p_words = [w for w in np.split() if w not in stop_words and len(w) >= 3]
            q_in_stem = (nq in norm_q_stem) or (len(q_words) >= 2 and all(w in norm_q_stem for w in q_words)) if norm_q_stem else True
            p_in_source = (np in norm_source) or (len(p_words) >= 2 and all(w in norm_source for w in p_words)) if norm_source else True

            if not (q_in_stem and p_in_source):
                continue

            # Rule B: No Identical or Trivial Substring Echoes
            clean_q = " ".join([w for w in nq.split() if w not in stop_words])
            clean_p = " ".join([w for w in np.split() if w not in stop_words])
            if clean_q == clean_p:
                continue

            words_q = set(clean_q.split())
            words_p = set(clean_p.split())
            if not words_q or not words_p:
                continue
            common = words_q & words_p
            max_len = max(len(words_q), len(words_p))
            min_len = min(len(words_q), len(words_p))
            if max_len > 0 and len(common) / max_len >= 0.7:
                continue
            if min_len > 0 and len(common) / min_len >= 0.85 and (clean_q in clean_p or clean_p in clean_q):
                continue

            cleaned_pairs.append({"questionTerm": q_term, "passageTerm": p_term, "note": note})

    # Extract & clean evidence
    raw_ev = parsed_json.get("evidence")
    if not isinstance(raw_ev, dict):
        raw_ev = {}
    ev_loc = str(raw_ev.get("location") or "").strip()
    ev_quote = str(raw_ev.get("quote") or "").strip()
    if not ev_quote and raw_response:
        q_m = (
            re.search(r"\[\[EVIDENCE:\s*\"?([\s\S]*?)\"?\s*\]\]", raw_response, re.I)
            or re.search(r"“([^”\n]{8,260})”", raw_response)
            or re.search(r'"([^"\n]{8,260})"', raw_response)
        )
        if q_m:
            ev_quote = q_m.group(1).strip()

    # Audio evidence calculation
    audio_evidence_segments = _audio_evidence_segments(
        context,
        correct if is_listening_item else "",
        answer_sequence if is_listening_item else None,
        question_index if is_listening_item else None,
        timestamp_hints if is_listening_item else "",
        question_count if is_listening_item else None,
        model_explanation=raw_response if is_listening_item else "",
    ) if is_listening_item else []

    audio_evidence = (
        {"timestamp": audio_evidence_segments[0]["timestamp"], "quote": audio_evidence_segments[0]["quote"]}
        if audio_evidence_segments else None
    )

    if is_listening_item and audio_evidence and not ev_loc:
        ev_loc = f"Lời thoại [{audio_evidence['timestamp']}]" if lang == "vi" else f"Audio [{audio_evidence['timestamp']}]"

    # Reading passage evidence verification (deterministic verbatim fuzzy window + fast ranker in <1ms)
    if is_reading_evidence or is_paragraph_information_matching:
        def _clean_str(val: str) -> str:
            return re.sub(r"[\s\u200b]+", " ", str(val or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')).strip()

        def _norm_ev(val: str) -> str:
            return _clean_str(val).lower()

        passage_clean = _clean_str(evidence_passage)
        passage_norm = passage_clean.lower()
        ev_norm = _norm_ev(ev_quote)

        matched_verbatim = ""
        # 1. Exact or normalized continuous match in evidence_passage
        if ev_norm and 10 <= len(ev_norm) <= 350 and ev_norm in passage_norm:
            p_idx = passage_norm.find(ev_norm)
            if p_idx >= 0:
                matched_verbatim = passage_clean[p_idx:p_idx + len(ev_norm)]

        # 2. Contiguous 6+ word window fuzzy substring match in evidence_passage
        if not matched_verbatim and ev_norm:
            words = ev_norm.split()
            for window_size in range(min(len(words), 12), 5, -1):
                found = False
                for start_idx in range(len(words) - window_size + 1):
                    sub = " ".join(words[start_idx:start_idx + window_size])
                    if len(sub) >= 25 and sub in passage_norm:
                        p_idx = passage_norm.find(sub)
                        s_start = passage_clean.rfind(".", 0, p_idx)
                        s_start = 0 if s_start == -1 else s_start + 1
                        s_end = passage_clean.find(".", p_idx + len(sub))
                        s_end = len(passage_clean) if s_end == -1 else s_end + 1
                        cand = passage_clean[s_start:s_end].strip()
                        if 15 <= len(cand) <= 350:
                            matched_verbatim = cand
                            found = True
                            break
                if found:
                    break

        if matched_verbatim:
            ev_quote = matched_verbatim
        elif is_paragraph_information_matching:
            # Enforce that for matching information, quote MUST come from target paragraph!
            # Never fall back to whole reading passage.
            best_s = _find_best_sentence_in_paragraph(evidence_passage, question, correct)
            ev_quote = best_s if best_s else ""
        else:
            # 3. Deterministic Python sentence ranker (_score_evidence in <1ms) for normal reading
            def _ev_words(val: str) -> set:
                return {
                    w for w in re.findall(r"[A-Za-z][A-Za-z'-]{2,}", str(val or "").lower())
                    if w not in {"the", "and", "for", "with", "that", "this", "from", "which", "what", "answer", "passage", "paragraph", "section"}
                }
            query_words = _ev_words(ev_quote) | _ev_words(question) | _ev_words(correct)
            sentences = [
                re.sub(r"\s+", " ", s).strip(" -\t\r\n")
                for s in re.split(r"(?<=[.!?])\s+|\n+", evidence_passage)
                if len(_norm_ev(s)) >= 6
            ]
            if sentences:
                def _score_s(s: str) -> tuple:
                    swords = _ev_words(s)
                    overlap = len(swords & query_words)
                    exact_ans = int(bool(not is_heading_task and correct and len(correct) > 2 and _norm_ev(correct) in _norm_ev(s)))
                    return (exact_ans, overlap, -abs(len(s) - 140))
                best_s = max(sentences, key=_score_s)
                if len(best_s) > 300:
                    best_s = best_s[:300].rsplit(" ", 1)[0].strip()
                if len(_norm_ev(best_s)) >= 6:
                    ev_quote = best_s

    # Clean detailed explanation
    detailed_exp = str(parsed_json.get("detailedExplanation") or "").strip()
    detailed_exp = re.sub(r"^(Câu hỏi (này )?(kiểm tra|yêu cầu|đòi hỏi)|The question (tests|asks|requires))\s*[^.]*\.\s*", "", detailed_exp, flags=re.I).strip()
    if not detailed_exp and raw_response:
        for line in raw_response.splitlines():
            clean_l = re.sub(r"^[•*-]\s*", "", line).strip()
            if clean_l and not clean_l.startswith("{") and not clean_l.startswith('"') and len(clean_l) > 20:
                detailed_exp = clean_l
                break

    # Clean trapAnalysis
    raw_trap = parsed_json.get("trapAnalysis")
    if not isinstance(raw_trap, dict):
        raw_trap = {}
    trap_title = str(raw_trap.get("trapTitle") or "").strip()
    trap_reason = str(raw_trap.get("trapReason") or "").strip()

    if not trap_title or re.search(r"no audio|without (the )?audio|kh[oô]ng c[oó] audio|thi[eế]u audio", trap_title, re.IGNORECASE):
        trap_title = (
            ("Chiến thuật bắt nhịp từ khóa (Signpost Cue Strategy)" if is_unanswered else "Bẫy từ khóa gây nhiễu (Keyword Distractor Trap)")
            if lang == "vi"
            else ("Signpost Cue Strategy" if is_unanswered else "Keyword Distractor Trap")
        )

    if not trap_reason or re.search(r"student('s)? answer is blank|h[oọ]c sinh (b[oỏ] tr[oố]ng|ch[uư]a tr[aả] l[oờ]i)|c[aâ]u n[aà]y b[oỏ] tr[oố]ng|without (the )?audio|kh[oô]ng c[oó] audio", trap_reason, re.IGNORECASE):
        if is_unanswered:
            trap_reason = (
                "Cần chú ý các từ nối chuyển ý (signpost words) và nắm bắt thông tin chính trước khi người nói/bài đọc chuyển sang phân đoạn tiếp theo."
                if lang == "vi"
                else "Anticipate key signpost words and predict answer forms to catch the cue window before the speaker moves on."
            )
        else:
            trap_reason = (
                "Phương án này chứa từ khóa gây nhiễu hoặc sai lệch về phạm vi khẳng định so với dẫn chứng thực tế."
                if lang == "vi"
                else "This option contains a distractor keyword or an unwarranted scope shift compared to the actual evidence."
            )

    # Sanitize listening terminology
    if is_listening_item:
        detailed_exp = re.sub(r"\bsource text\b", "the transcript" if lang == "en" else "transcript bài nghe", detailed_exp, flags=re.I)
        detailed_exp = re.sub(r"\bthe passage\b", "the recording" if lang == "en" else "bài nghe", detailed_exp, flags=re.I)
        detailed_exp = re.sub(r"\bthe text\b", "the transcript" if lang == "en" else "transcript bài nghe", detailed_exp, flags=re.I)
        if lang == "vi":
            detailed_exp = re.sub(r"\bbài đọc\b|\bđoạn văn\b|\bvăn bản\b", "bài nghe", detailed_exp, flags=re.I)
            trap_reason = re.sub(r"\bbài đọc\b|\bđoạn văn\b|\bvăn bản\b", "bài nghe", trap_reason, flags=re.I)

    # Build backward-compatible markdown text
    text_lines = []
    if cleaned_pairs:
        text_lines.append("• " + ("Đối chiếu từ đồng nghĩa:" if lang == "vi" else "Paraphrase matching:"))
        for p in cleaned_pairs:
            n_str = f" ({p['note']})" if p.get("note") else ""
            text_lines.append(f"  - \"{p['questionTerm']}\" ⇄ \"{p['passageTerm']}\"{n_str}")
    if ev_quote:
        loc_str = f"{ev_loc}: " if ev_loc else ""
        text_lines.append(f"• {('Dẫn chứng:' if lang == 'vi' else 'Evidence:')} {loc_str}[[EVIDENCE: \"{ev_quote}\"]]")
    if detailed_exp:
        text_lines.append(f"• {('Giải thích chi tiết:' if lang == 'vi' else 'Detailed explanation:')} {detailed_exp}")
    if trap_reason:
        t_str = f"{trap_title}: " if trap_title else ""
        text_lines.append(f"• {('Phân tích:' if lang == 'vi' else 'Trap analysis:')} {t_str}{trap_reason}")
    text = "\n".join(text_lines)

    if is_paragraph_information_matching and matching_target_label:
        ev_loc = f"Đoạn {matching_target_label}"

    ev_para = matching_target_label if (is_paragraph_information_matching and matching_target_label) else (matching_target_label or "")

    structured_data = {
        "paraphrasePairs": cleaned_pairs,
        "evidence": {
            "paragraph": ev_para,
            "location": ev_loc,
            "quote": ev_quote,
        },
        "detailedExplanation": detailed_exp,
        "trapAnalysis": {
            "trapTitle": trap_title,
            "trapReason": trap_reason,
        },
    }

    response_payload = {
        "success": True,
        "explanation": text,
        "audioEvidence": audio_evidence,
        "audioEvidenceSegments": audio_evidence_segments,
        "deconstruction": {
            "trapType": trap_title,
            "whyStudentWrong": trap_reason,
            "paraphrasePairs": cleaned_pairs,
        },
        "structured": structured_data,
    }
    with _AI_EXPLAIN_CACHE_LOCK:
        if len(_AI_EXPLAIN_CACHE) >= 500:
            try:
                oldest_key = next(iter(_AI_EXPLAIN_CACHE))
                _AI_EXPLAIN_CACHE.pop(oldest_key, None)
            except Exception:
                pass
        _AI_EXPLAIN_CACHE[cache_key] = response_payload

    return response_payload


def _clean_trap_detail(text: str) -> str:
    """Sanitizes pedagogical trap explanations to ensure zero citation of isolated questions,
    paragraph numbers (e.g. Paragraph 14), or raw numeric/letter indices (e.g. '2' instead of '0').
    Enforces deep, conceptual explanation of error mechanics.
    """
    if not text:
        return ""
    t = str(text).strip()

    # 1. Remove standalone sentences or trailing clauses introduced by For instance / For example / Ví dụ / Chẳng hạn...
    t = re.sub(
        r'(?i)\b(?:for instance|for example|ví dụ(?: như)?|chẳng hạn(?: như)?|tiêu biểu(?: là)?)\b[^.!?\n]*?(?:instead of|thay vì|chose|chosen|chọn|đoạn|paragraph)[^.!?\n]*([.!?]|\Z)',
        '',
        t,
    )

    # 2. Filter out sentences that are purely isolated question/choice citations
    sentences = re.split(r'(?<=[.!?])\s+', t)
    kept_sentences = []
    for s in sentences:
        s_clean = s.strip()
        if not s_clean:
            continue
        is_isolated_citation = bool(
            re.search(r'(?i)(?:was|is)\s+chosen\s+as\s+[\'"]?\w+[\'"]?\s+instead\s+of\b', s_clean) or
            re.search(r'(?i)(?:được|bị)\s+chọn\s+(?:làm|thành)\s+[\'"]?\w+[\'"]?\s+thay\s+vì\b', s_clean) or
            re.search(r'(?i)\b(?:for instance|for example|ví dụ|chẳng hạn)\b.*?\b(?:paragraph|đoạn|câu|question)\s+\d+\b', s_clean) or
            re.search(r'(?i)[\'"]?\d+[\'"]?\s*(?:thay vì|instead of)\s*[\'"]?\d+[\'"]?', s_clean) or
            re.search(r'(?i)\b(?:paragraph|đoạn)\s+\d+\b.*?(?:instead of|thay vì)', s_clean)
        )
        if is_isolated_citation:
            continue

        # Clean sub-clauses inside valid sentences:
        s_clean = re.sub(r'(?i),\s*(?:where|như khi)\s+(?:the student|she|he|học sinh|bạn)\s+chose?[^.!?\n]*', '', s_clean)
        s_clean = re.sub(r'(?i)\([^)]*?(?:instead of|thay vì|chosen as|chọn làm|\b[0-9]\s*thay vì)[^)]*?\)', '', s_clean)
        s_clean = re.sub(r'(?i)\b(?:for|in|at|ở|trong)\s+(?:paragraph|đoạn|câu|question)\s+\d+\b', '', s_clean)
        s_clean = re.sub(r'(?i)[\'"]?(?:[0-9]|[ivxlcdm]+)[\'"]?\s*(?:thay vì|instead of)\s*[\'"]?(?:[0-9]|[ivxlcdm]+)[\'"]?', '', s_clean)

        s_clean = re.sub(r'\s{2,}', ' ', s_clean)
        s_clean = re.sub(r'\s+([,.:;!?])', r'\1', s_clean)
        s_clean = re.sub(r'[,;]\s*([.!?])', r'\1', s_clean)
        s_clean = re.sub(r'^[,\s;.:-]+', '', s_clean).strip()
        if s_clean and len(s_clean) > 5:
            kept_sentences.append(s_clean)

    result = " ".join(kept_sentences).strip()
    return result


@app.post("/api/analyze_error_dna")
async def analyze_error_dna(payload: Dict[str, Any] = Body(...), request: Request = None):
    """Automatic Error DNA & Weakness Diagnostic Engine.
    Analyzes student's real wrong answers, question types, and accuracy breakdown to diagnose cognitive traps.
    """
    _verify_api_request_guard(request, teacher_only=False, rate_bucket="analyze_error_dna", max_per_minute=20)
    student_name = str(payload.get("studentName") or "Học viên")
    target_band = float(payload.get("targetBand") or 7.0)
    type_accuracy = payload.get("typeAccuracy") or []
    recent_mistakes = payload.get("recentMistakes") or []

    sys_prompt = (
        "You are an expert IELTS Pedagogical Diagnostician and Chief Academic Officer. "
        "Analyze the student's actual wrong answers, question-type accuracy data, and test performance. "
        "Diagnose their cognitive errors, systemic weaknesses, and psychological traps in IELTS Reading & Listening.\n"
        "Return ONLY a valid JSON object with this exact structure:\n"
        "{\n"
        '  "categoryBreakdown": { "lexicalGap": <number 0-100>, "distractorTrap": <number 0-100>, "scopeMisread": <number 0-100> },\n'
        '  "recurringTraps": [\n'
        '    {\n'
        '      "titleVi": "<Short diagnostic trap name in Vietnamese>",\n'
        '      "titleEn": "<Short diagnostic trap name in English>",\n'
        '      "detailVi": "<In-depth diagnostic analysis of cognitive error and trap mechanics in Vietnamese>",\n'
        '      "detailEn": "<In-depth diagnostic analysis of cognitive error and trap mechanics in English>",\n'
        '      "severity": "high" | "medium"\n'
        '    }\n'
        '  ],\n'
        '  "actionPlanVi": ["<Concrete study action step 1 in Vietnamese>", "<Step 2>", "<Step 3>"],\n'
        '  "actionPlanEn": ["<Concrete step 1 in English>", "<Step 2>", "<Step 3>"]\n'
        "}\n"
        "Rules:\n"
        "1. categoryBreakdown: lexicalGap (thiếu từ vựng/paraphrase), distractorTrap (dính bẫy thông tin nhiễu), scopeMisread (đọc lệch phạm vi & từ hạn định). Must sum to 100.\n"
        "2. recurringTraps: 2-4 real, specific cognitive traps observed from their mistake patterns.\n"
        "3. CRITICAL PEDAGOGICAL INSTRUCTION FOR recurringTraps:\n"
        "   - Focus 100% on deep, conceptual diagnosis of the student's cognitive weaknesses, habitual thinking errors, and how IELTS traps operate.\n"
        "   - DO NOT cite isolated question prompts, question numbers, paragraph numbers (e.g. NEVER write 'Paragraph 14' or 'Đoạn 3'), or specific answer choices/indices (NEVER write '2 instead of 0', 'i instead of vi', 'lighting instead of electricity'). Students will not remember individual past questions, and numeric option indices like '0' and '2' are completely meaningless to them.\n"
        "   - Explain the error MECHANICS (cơ chế bẫy) and the student's thinking pattern (tư duy sai lầm), such as scanning for verbatim words while missing qualifying words, confusing supporting details with main ideas, or jumping to conclusions before evaluating all options.\n"
        "4. Provide 3 actionable, highly specific study actions in actionPlanVi and actionPlanEn.\n"
        "5. No markdown formatting outside JSON."
    )

    user_prompt = (
        f"Student Name: {student_name}\n"
        f"Target Band: {target_band}\n\n"
        f"Accuracy By IELTS Task Type:\n{json.dumps(type_accuracy, ensure_ascii=False, indent=2)}\n\n"
        f"Recent Wrong Answers (Sample up to 25):\n{json.dumps(recent_mistakes[:25], ensure_ascii=False, indent=2)}\n\n"
        "Diagnose this student's error DNA now in JSON."
    )

    text, err = await asyncio.to_thread(
        _pedagogical_ai_call,
        sys_prompt,
        user_prompt,
        max_tokens=2500,
        temperature=0.2,
        json_mode=True,
        model="gemini-3-flash-preview",
    )

    if not text:
        return {
            "success": True,
            "categoryBreakdown": {"lexicalGap": 40, "distractorTrap": 40, "scopeMisread": 20},
            "recurringTraps": [
                {
                    "titleVi": "Bẫy từ khóa trùng lặp bề nổi (Superficial Keyword Matching)",
                    "titleEn": "Superficial Keyword Matching Distractor",
                    "detailVi": "Học sinh chọn đáp án chứa từ vựng giống hệt bài đọc nhưng ngữ cảnh bị phủ định hoặc lệch phạm vi.",
                    "detailEn": "Student selects options sharing verbatim keywords with the passage while overlooking qualifying scope or negation.",
                    "severity": "high",
                }
            ],
            "actionPlanVi": [
                "Luyện tập gạch chân từ khóa biến đổi (paraphrase) thay vì tìm từ giống hệt.",
                "Đọc kỹ các từ hạn định (always, mostly, rarely) trong câu hỏi TFNG.",
            ],
            "actionPlanEn": [
                "Focus on identifying paraphrased concepts rather than matching exact lexical items.",
                "Pay strict attention to qualifying scope words (always, mostly, rarely) in TFNG questions.",
            ],
        }

    parsed = _extract_json_object(text)
    if not parsed or not isinstance(parsed, dict):
        parsed = {}

    cat = parsed.get("categoryBreakdown") or {}
    lex = int(cat.get("lexicalGap", 40))
    dist = int(cat.get("distractorTrap", 40))
    scope = int(cat.get("scopeMisread", 20))
    tot = lex + dist + scope
    if tot > 0 and tot != 100:
        lex = round((lex / tot) * 100)
        dist = round((dist / tot) * 100)
        scope = max(0, 100 - lex - dist)

    raw_traps = parsed.get("recurringTraps") or []
    cleaned_traps = []
    for trap in raw_traps:
        if not isinstance(trap, dict):
            continue
        title_vi = str(trap.get("titleVi") or "").strip()
        title_en = str(trap.get("titleEn") or "").strip()
        detail_vi = _clean_trap_detail(str(trap.get("detailVi") or ""))
        detail_en = _clean_trap_detail(str(trap.get("detailEn") or ""))
        if not detail_vi and title_vi:
            detail_vi = f"Học viên có xu hướng vấp phải {title_vi.lower()}, cần đọc kỹ ngữ cảnh và phạm vi hạn định để tránh bẫy gây nhiễu."
        if not detail_en and title_en:
            detail_en = f"Student tends to fall into {title_en.lower()}, requiring closer contextual reading and attention to scope modifiers."
        cleaned_traps.append({
            "titleVi": title_vi or "Bẫy nhận diện thông tin",
            "titleEn": title_en or "Information Recognition Trap",
            "detailVi": detail_vi,
            "detailEn": detail_en,
            "severity": "high" if trap.get("severity") == "high" else "medium",
        })

    return {
        "success": True,
        "categoryBreakdown": {
            "lexicalGap": lex,
            "distractorTrap": dist,
            "scopeMisread": scope,
        },
        "recurringTraps": cleaned_traps,
        "actionPlanVi": parsed.get("actionPlanVi") or [],
        "actionPlanEn": parsed.get("actionPlanEn") or [],
    }


@app.post("/api/review_copilot")
async def review_copilot(payload: Dict[str, Any] = Body(...), request: Request = None):
    """Interactive 1-on-1 IELTS Tutor Review Copilot.
    Supports both question-focused mode and free-form exam review mode with full context.
    """
    _verify_api_request_guard(request, teacher_only=False, rate_bucket="review_copilot", max_per_minute=40)
    lang = "vi"  # Toàn bộ phản hồi giải thích viết bằng tiếng Việt tự nhiên (trừ evidence trích dẫn)
    quiz_title = str(payload.get("quizTitle") or "IELTS Practice Test")
    quiz_type = str(payload.get("quizType") or "Reading")
    passage_or_transcript = str(payload.get("passageOrTranscript") or payload.get("passage") or payload.get("transcript") or "")[:20000]
    active_question = payload.get("activeQuestion") or payload.get("question") or {}
    exam_overview = payload.get("examOverview") or {}

    raw_messages = payload.get("messages") or []
    if not raw_messages and payload.get("userMessage"):
        history = payload.get("chatHistory") or []
        raw_messages = [
            {"role": "user" if h.get("role") == "user" else "assistant", "content": h.get("text", "")}
            for h in history
        ]
        raw_messages.append({"role": "user", "content": payload.get("userMessage", "")})

    latest_user_message = ""
    for msg in reversed(raw_messages):
        if msg.get("role") in ("user", "student"):
            latest_user_message = str(msg.get("content") or msg.get("text") or "").strip()
            if latest_user_message:
                break
    if latest_user_message and review_guard.is_off_topic_review_message(latest_user_message, passage_or_transcript):
        return {"success": True, "reply": review_guard.REVIEW_OFF_TOPIC_REFUSAL, "offTopicBlocked": True}

    has_active_q = bool(active_question and (active_question.get("text") or active_question.get("question") or active_question.get("id")))

    if has_active_q:
        sys_prompt = (
            review_guard.REVIEW_SCOPE_GUARDRAIL_EN +
            "You are an elite, warm, highly encouraging and intellectually sharp IELTS 8.5+ Personal Master Tutor. "
            f"You are working 1-on-1 with a student reviewing their '{quiz_title}' ({quiz_type}) exam, focusing on a specific question.\n\n"
            "STRICT PEDAGOGICAL RULES:\n"
            "1. Ground your explanation strictly in the provided passage or audio transcript below. Never invent external facts.\n"
            "2. When citing verbatim evidence from the passage/transcript, enclose the exact phrase (at least 3-4 words) in straight double quotes, e.g., \"annual revenue grew by 15%\". Do NOT put double quotes around generic labels, question terms, or concepts like Problem, Solution, or Option A (use bold **Problem** or single quotes instead).\n"
            "3. If this is a Listening test and timestamps are present in the transcript, cite timestamps in [mm:ss] format (e.g. [02:15]), which allows the student to seek audio directly.\n"
            "4. Tone: Inspiring, conversational, sharp, and easy to understand (like ChatGPT/Claude with deep pedagogical mastery). Avoid robotic jargon. Give clear takeaways, explain the cognitive traps, and provide actionable tips.\n"
            f"5. Reply in natural Vietnamese. Keep verbatim quotations from the passage/transcript in English.\n"
        )
        context_block = (
            f"--- PASSAGE / TRANSCRIPT ---\n{passage_or_transcript}\n\n"
            f"--- CURRENT FOCUSED QUESTION ---\n"
            f"Question Number: {active_question.get('questionNumber', 'N/A')}\n"
            f"Question Type: {active_question.get('type', 'N/A')}\n"
            f"Question Text: {active_question.get('text') or active_question.get('question', '')}\n"
            f"Options: {active_question.get('options', '')}\n"
            f"Student's Answer: {active_question.get('studentAnswer', '(blank)')}\n"
            f"Correct Answer: {active_question.get('correctAnswer', '')}\n"
            f"Teacher Manual Explanation: {active_question.get('manualExplanation', '')}\n"
            "--------------------------------\n"
        )
    else:
        sys_prompt = (
            review_guard.REVIEW_SCOPE_GUARDRAIL_EN +
            "You are an elite, warm, highly encouraging and intellectually sharp IELTS 8.5+ Personal Master Tutor. "
            f"You are conversing freely with a student reviewing their entire '{quiz_title}' ({quiz_type}) exam performance.\n\n"
            "STRICT PEDAGOGICAL RULES:\n"
            "1. You have omniscient knowledge of the student's exam results, their mistakes, and the complete passage/transcript.\n"
            "2. When the student asks general questions, summarize their weaknesses, identify recurring cognitive traps, recommend score-boosting strategies, or highlight Band 8+ academic collocations.\n"
            "3. If the student asks about any specific question number (e.g., 'câu 14' or 'question 8'), use the exam overview and passage below to locate that question and analyze why they got it right or wrong.\n"
            "4. When citing verbatim evidence from the passage/transcript, enclose the exact phrase (at least 3-4 words) in straight double quotes, e.g., \"annual revenue grew by 15%\". Do NOT put double quotes around generic labels, question terms, or concepts like Problem, Solution, or Option A (use bold **Problem** or single quotes instead).\n"
            "5. If this is a Listening test and timestamps are present in the transcript, cite timestamps in [mm:ss] format (e.g. [02:15]), which allows the student to seek audio directly.\n"
            "6. Tone: Natural, friendly, razor-sharp like a world-class mentor. Format with clean bullet points and bolding for readability.\n"
            f"7. Reply in natural Vietnamese. Keep verbatim quotations from the passage/transcript in English.\n"
        )
        wrong_summary_lines = []
        for w in (exam_overview.get("wrongQuestions") or []):
            wrong_summary_lines.append(f"- Q{w.get('number')}: Type={w.get('type')}, Student='{w.get('studentAnswer')}', Correct='{w.get('correctAnswer')}'. Prompt: {str(w.get('text') or '')[:80]}")
        wrong_summary_text = "\n".join(wrong_summary_lines) or "(All questions correct or no mistakes recorded)"

        context_block = (
            f"--- PASSAGE / TRANSCRIPT ---\n{passage_or_transcript}\n\n"
            f"--- EXAM OVERVIEW ---\n"
            f"Total Questions: {exam_overview.get('totalQuestions', 'N/A')}\n"
            f"Number of Incorrect Questions: {exam_overview.get('wrongCount', 'N/A')}\n"
            f"Student Mistakes Breakdown:\n{wrong_summary_text}\n"
            "--------------------------------\n"
        )

    convo_parts = [context_block]
    for msg in raw_messages[-8:]:
        role = "Student" if msg.get("role") in ("user", "student") else "Tutor"
        content = str(msg.get("content") or msg.get("text") or "").strip()
        if content:
            convo_parts.append(f"{role}: {content}")

    user_prompt = "\n\n".join(convo_parts) + "\n\nTutor:"

    reply_text, err = await asyncio.to_thread(
        _pedagogical_ai_call,
        sys_prompt,
        user_prompt,
        max_tokens=1200,
        temperature=0.3,
        json_mode=False,
        model="gemini-3-flash-preview",
    )

    if not reply_text:
        fallback = (
            "Rất tiếc, gia sư AI đang bận xử lý dữ liệu. Em vui lòng thử lại sau ít giây nhé!"
            if lang == "vi" else
            "Sorry, the AI tutor is currently busy. Please try asking again in a moment!"
        )
        return {"success": False, "reply": fallback, "error": err}

    safe_reply, blocked = review_guard.sanitize_review_ai_reply(reply_text)
    return {"success": True, "reply": safe_reply, **({"offTopicBlocked": True} if blocked else {})}


@app.post("/api/ai_review_chat")
async def ai_review_chat(payload: Dict[str, Any] = Body(...), request: Request = None):
    """Minimalist free-form AI Review Assistant for the Review Workbench drawer."""
    _verify_api_request_guard(request, teacher_only=False, rate_bucket="ai_review_chat", max_per_minute=40)
    lang = "vi"  # Toàn bộ phản hồi giải thích viết bằng tiếng Việt tự nhiên (trừ evidence trích dẫn)
    message = str(payload.get("message") or payload.get("userMessage") or "").strip()
    history = payload.get("history") or payload.get("chatHistory") or []
    quiz_title = str(payload.get("quizTitle") or "IELTS Practice Test").strip()
    quiz_type = str(payload.get("quizType") or "Reading").strip()
    source_text = str(payload.get("sourceText") or payload.get("passageOrTranscript") or payload.get("passage") or payload.get("transcript") or "")[:24000]
    questions_summary = str(payload.get("questionsSummary") or "")[:12000]

    if not message:
        return {"success": False, "error": "Empty message"}

    if review_guard.is_off_topic_review_message(message, source_text):
        return {"success": True, "reply": review_guard.REVIEW_OFF_TOPIC_REFUSAL, "offTopicBlocked": True}

    sys_prompt = (
        review_guard.REVIEW_SCOPE_GUARDRAIL_VI +
        "Bạn là Trợ lý AI học thuật chuyên sâu luyện thi IELTS 8.5+.\n"
        f"Bạn đang hỗ trợ học viên sửa bài thi '{quiz_title}' ({quiz_type}).\n\n"
        "QUY TẮC BẮT BUỘC:\n"
        "1. Đi thẳng vào câu trả lời ngay dòng đầu tiên. TUYỆT ĐỐI KHÔNG mở đầu bằng lời chào rườm rà, không tự giới thiệu, và TUYỆT ĐỐI KHÔNG lặp lại nguyên xi dòng dữ liệu kiểu 'Q1: ... | Student=... | Correct=...'. Nếu cần nêu tiêu đề câu, hãy trình bày đẹp mắt bằng in đậm (ví dụ: **Câu 1 — Đáp án đúng: A. TRUE**).\n"
        "2. Dựa hoàn toàn vào dữ liệu văn bản nguồn (Passage/Transcript) và bảng tóm tắt câu hỏi/đáp án bên dưới để giải thích chính xác từng câu học viên hỏi (ví dụ: 'câu 5 tại sao sai?', 'câu 12 dịch nghĩa là gì?').\n"
        "3. Khi trích dẫn bằng chứng nguyên văn từ Passage/Transcript, đặt cụm từ tiếng Anh trong dấu ngoặc kép thẳng \"...\" (tối thiểu 3-4 từ) để học viên bấm đối chiếu. Nếu là bài Listening và có mốc thời gian trong transcript, luôn đính kèm [MM:SS] (ví dụ [02:15]).\n"
        "4. Trình bày ngắn gọn, súc tích (tối đa 90-120 từ cho một câu hỏi đơn), gạch đầu dòng rõ ràng:\n"
        "   • **Bản chất:** ...\n"
        "   • **Dẫn chứng & Paraphrase:** ...\n"
        "   • **Kết luận:** ...\n"
        f"5. Ngôn ngữ trả lời: Luôn trả lời 100% bằng Tiếng Việt tự nhiên, giải thích cặn kẽ, sư phạm. Riêng các dẫn chứng từ văn bản nguồn thì trích dẫn NGUYÊN VĂN tiếng Anh trong ngoặc kép.\n"
    )

    convo_parts = [
        f"--- VĂN BẢN NGUỒN (PASSAGE / TRANSCRIPT) ---\n{source_text or '(Không có văn bản đính kèm)'}\n\n"
        f"--- DANH SÁCH CÂU HỎI & BÀI LÀM CỦA HỌC VIÊN ---\n{questions_summary or '(Không có dữ liệu câu hỏi)'}\n"
        "------------------------------------------------"
    ]
    for h in history[-8:]:
        role = "Student" if h.get("role") in ("user", "student") else "Assistant"
        content = str(h.get("text") or h.get("content") or "").strip()
        if content:
            convo_parts.append(f"{role}: {content}")
    convo_parts.append(f"Student: {message}\n\nAssistant:")
    user_prompt = "\n\n".join(convo_parts)

    reply_text, err = await asyncio.to_thread(
        _pedagogical_ai_call,
        sys_prompt,
        user_prompt,
        max_tokens=900,
        temperature=0.25,
        json_mode=False,
        model="gemini-3-flash-preview",
    )

    if not reply_text:
        fallback = (
            "Hiện tại hệ thống AI đang bận, bạn vui lòng thử lại sau giây lát."
            if lang == "vi" else
            "The AI assistant is momentarily busy. Please try again shortly."
        )
        return {"success": False, "reply": fallback, "error": err}

    safe_reply, blocked = review_guard.sanitize_review_ai_reply(reply_text)
    return {"success": True, "reply": safe_reply, **({"offTopicBlocked": True} if blocked else {})}


@app.post("/api/writing_sandbox_coach")
async def writing_sandbox_coach(payload: Dict[str, Any] = Body(...), request: Request = None):
    """Writing Brainstorm & Outline Sandbox.
    Supports two modes: 'brainstorm' (Socratic angles + C1/C2 topic collocations) and 'critique_outline' (logic check).
    Always generates output strictly in 100% natural, idiomatic Band 8.5+ Academic English.
    """
    _verify_api_request_guard(request, teacher_only=False, rate_bucket="writing_sandbox_coach", max_per_minute=30)
    mode = str(payload.get("mode") or "brainstorm").strip().lower()
    task_number = 1 if "1" in str(payload.get("taskType") or payload.get("taskNumber") or "") else 2
    prompt_text = str(payload.get("promptText") or payload.get("taskPrompt") or "")

    if mode == "brainstorm":
        task_guidance = (
            "- If the prompt is IELTS Academic Writing Task 1 (chart, graph, table, map, or process diagram): provide 2–3 sharp analytical angles covering the overall trend (Overview) and logical data groupings/comparisons (e.g., \"**Dominance & Shift in Key Partners:** Japan and China remained the primary export markets throughout the period, though China's share surged dramatically while Japan's declined.\").\n"
            if task_number == 1 else
            "- If the prompt is Writing Task 2 (essay): provide 2–3 well-reasoned argument angles with clear topic-sentence logic and concrete supporting mechanisms (max 2 sentences per perspective; avoid wordy filler).\n"
        )
        sys_prompt = (
            "You are a Senior IELTS Writing Examiner and Master Coach (Band 9.0). "
            f"You are providing Socratic brainstorming scaffolding for IELTS Writing Task {task_number}.\n"
            "CRITICAL INSTRUCTION: Do NOT write full essay paragraphs or model answers! Provide thought-provoking angles and vocabulary tools to empower the student to write their own response.\n"
            "LANGUAGE MANDATE: Write ALL perspectives, analytical angles, titles, and explanations strictly in natural, concise Band 8.5–9.0 Academic English (NEVER in Vietnamese).\n"
            f"{task_guidance}"
            "- Provide 6–8 natural, topic-specific Band 8+ academic collocations or lexical chunks in English that can be directly used in the response.\n\n"
            "Return ONLY a JSON object with this exact structure:\n"
            "{\n"
            '  "perspectives": [\n'
            '    {\n'
            '      "angleTitle": "<Concise title of angle/thesis 1 in English>",\n'
            '      "coreArgument": "<1-2 sentence core reasoning or analytical observation in English>",\n'
            '      "realWorldExampleHint": "<A concrete real-world example, data grouping, or scenario to develop in English>"\n'
            '    },\n'
            '    {\n'
            '      "angleTitle": "<Concise title of contrasting angle/thesis 2 in English>",\n'
            '      "coreArgument": "<1-2 sentence core reasoning or analytical observation in English>",\n'
            '      "realWorldExampleHint": "<A concrete real-world example, data grouping, or scenario to develop in English>"\n'
            '    }\n'
            '  ],\n'
            '  "collocations": [\n'
            '    {\n'
            '      "phrase": "<Band 8+ collocation or lexical chunk in English>",\n'
            '      "meaningEn": "<Brief definition or nuance in English>",\n'
            '      "meaningVi": "<Meaning in English (strictly English)>",\n'
            '      "usageHint": "<Brief grammatical or contextual usage tip in English>"\n'
            '    }\n'
            '  ],\n'
            '  "structureChecklist": [\n'
            '    "<Key Task Response/Achievement requirement 1 in English>",\n'
            '    "<Key requirement 2 in English>"\n'
            '  ]\n'
            "}\n"
            "Rules:\n"
            "1. perspectives must contain 2 to 3 distinct, high-scoring analytical angles or thesis positions.\n"
            "2. collocations must contain 6 to 8 sophisticated, topic-specific Band 8+ collocations in English.\n"
            "3. All text must be in natural, idiomatic Academic English. Do not include any Vietnamese text."
        )
        user_prompt = f"IELTS Writing Task {task_number} Prompt:\n{prompt_text}\n\nGenerate brainstorming sandbox tools in JSON."
        text, err = await asyncio.to_thread(
            _pedagogical_ai_call,
            sys_prompt,
            user_prompt,
            max_tokens=2000,
            temperature=0.3,
            json_mode=True,
            model="gemini-3-flash-preview",
        )
        parsed = _extract_json_object(text) if text else None
        if not parsed or not isinstance(parsed, dict):
            return {
                "success": False,
                "error": err or "Could not generate brainstorming perspectives.",
            }
        raw_perspectives = parsed.get("perspectives") or []
        normalized_perspectives = []
        for p in raw_perspectives:
            title = str(p.get("angleTitle") or p.get("nameEn") or p.get("nameVi") or "")
            arg = str(p.get("coreArgument") or p.get("argumentEn") or p.get("argumentVi") or "")
            normalized_perspectives.append({
                "angleTitle": title,
                "nameVi": title,
                "nameEn": title,
                "coreArgument": arg,
                "argumentVi": arg,
                "argumentEn": arg,
                "realWorldExampleHint": str(p.get("realWorldExampleHint") or "")
            })
        raw_collocations = parsed.get("collocations") or []
        normalized_collocations = []
        for c in raw_collocations:
            phrase = str(c.get("phrase") or "").strip()
            meaning = str(c.get("meaningEn") or c.get("meaningVi") or c.get("meaning") or "").strip()
            usage = str(c.get("usageHint") or c.get("usage") or "").strip()
            normalized_collocations.append({
                "phrase": phrase,
                "meaningEn": meaning,
                "meaningVi": meaning,
                "usageHint": usage,
                "usage": usage,
            })
        return {
            "success": True,
            "perspectives": normalized_perspectives,
            "collocations": normalized_collocations,
            "structureChecklist": parsed.get("structureChecklist") or [],
        }

    elif mode == "critique_outline":
        student_outline = payload.get("studentOutline") or {}
        outline_text = str(payload.get("outlineText") or "").strip()
        thesis = str(student_outline.get("thesis") or "")
        body1 = str(student_outline.get("body1") or "")
        body2 = str(student_outline.get("body2") or "")

        sys_prompt = (
            "You are a Senior IELTS Writing Examiner and Socratic Tutor (Band 9.0). "
            f"Evaluate the student's essay outline for IELTS Writing Task {task_number}.\n"
            "LANGUAGE MANDATE: Write all outline feedback, coherence checks, thesis/overview evaluation, and improvement suggestions strictly in clear, concise, constructive Academic English (NEVER in Vietnamese). Keep each point brief, direct, and actionable.\n"
            "Evaluate:\n"
            "- Prompt coverage: Did they address all parts of the question prompt?\n"
            "- Logical progression & coherence: Do body paragraphs flow logically from the thesis/overview?\n"
            "- Warnings against overgeneralization, sweeping claims, or off-topic drift.\n"
            "- 2-3 concrete Socratic suggestions/questions to sharpen their arguments.\n\n"
            "Return ONLY a JSON object with this exact structure:\n"
            "{\n"
            '  "promptCoverage": "<1-2 sentences assessing how fully the outline covers the prompt in English>",\n'
            '  "coverageRating": "<Good | Adequate | Incomplete>",\n'
            '  "logicalProgression": "<1-2 sentences on coherence between thesis and body arguments in English>",\n'
            '  "warnings": [\n'
            '    "<Concrete risk, logic gap, or overgeneralization to avoid in English 1>"\n'
            '  ],\n'
            '  "suggestions": [\n'
            '    "<Socratic question or constructive argument improvement in English 1>"\n'
            '  ]\n'
            "}\n"
            "Rules:\n"
            "1. All feedback must be in natural, idiomatic Academic English. Do not include any Vietnamese text."
        )

        outline_display = outline_text if outline_text else (
            f"- Thesis / Overview: {thesis or '(blank)'}\n"
            f"- Body Paragraph 1 (Main Idea & Support): {body1 or '(blank)'}\n"
            f"- Body Paragraph 2 (Main Idea & Support): {body2 or '(blank)'}"
        )

        user_prompt = (
            f"Task {task_number} Prompt:\n{prompt_text}\n\n"
            f"Student's Outline:\n{outline_display}\n\n"
            "Critique this outline in JSON."
        )

        text, err = await asyncio.to_thread(
            _pedagogical_ai_call,
            sys_prompt,
            user_prompt,
            max_tokens=1500,
            temperature=0.2,
            json_mode=True,
            model="gemini-3-flash-preview",
        )
        parsed = _extract_json_object(text) if text else None
        if not parsed or not isinstance(parsed, dict):
            return {
                "success": False,
                "error": err or "Could not critique outline.",
            }
        cov = parsed.get("promptCoverage") or ""
        prog = parsed.get("logicalProgression") or ""
        sug = parsed.get("suggestions") or []
        warn = parsed.get("warnings") or []
        return {
            "success": True,
            "promptCoverage": cov,
            "coverageRating": parsed.get("coverageRating") or "Good",
            "coverageFeedbackVi": cov,
            "coverageFeedbackEn": cov,
            "logicalProgression": prog,
            "progressionFeedbackVi": prog,
            "progressionFeedbackEn": prog,
            "warnings": warn,
            "suggestions": sug,
            "socraticQuestions": parsed.get("socraticQuestions") or sug,
        }

    else:
        raise HTTPException(status_code=400, detail="Invalid mode. Must be 'brainstorm' or 'critique_outline'.")


def _parse_ai_items(text: str):
    """Bóc danh sách item từ output AI: chấp nhận {items:[...]}, mảng thuần, hoặc [ ... ] lẫn trong văn bản."""
    import json as _json
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.lower().startswith("json"):
            raw = raw[4:]
    try:
        parsed = _json.loads(raw)
        if isinstance(parsed, list):
            return parsed
        if isinstance(parsed, dict):
            arr = parsed.get("items") or next((v for v in parsed.values() if isinstance(v, list)), None)
            if isinstance(arr, list):
                return arr
    except Exception:
        pass
    s, e = raw.find("["), raw.rfind("]")
    if s != -1 and e != -1 and e > s:
        try:
            arr = _json.loads(raw[s:e + 1])
            if isinstance(arr, list):
                return arr
        except Exception:
            pass
    return None


# GIAI ĐOẠN B — cây quyết định + few-shot cho model reasoning phân loại CHÍNH XÁC.
_VOCAB_CLASSIFY_SYS = (
    "You are an expert IELTS lexicographer. Analyze EACH candidate into observable lexical FEATURES. "
    "Do not jump straight to a category. Reason silently, output ONLY the JSON.\n"
    "STEP 1 — THE KEEP TEST. Set keep=false (DROP) if the item is ANY of:\n"
    "- an AD-HOC word combination that is NOT an established expression found in a dictionary/coursebook — just words that "
    "happen to sit next to each other, e.g. 'carved deep', 'retreating glaciers', 'kettle ponds', 'low-lying areas'.\n"
    "- a NOVEL or LITERARY metaphor coined in the passage (NOT a real, widely-used idiom), e.g. 'formative hothouse'.\n"
    "- a bare verb conjugated in a tense, e.g. 'have been grown', 'are generally cultivated', 'have made', 'was developed'.\n"
    "- a sentence fragment, a proper noun, or a trivial A1/A2 word ('people', 'because', 'important').\n"
    "RULE: if a combo is ad-hoc but contains a valuable single word, DROP the combo (the single word is handled separately). "
    "When unsure whether a multi-word phrase is truly established, prefer keep=false. Precision over quantity.\n"
    "STEP 2 — CATEGORY for KEPT items, by DECISION TREE (stop at first match):\n"
    "1) SINGLE word, no spaces => \"word\".\n"
    "2) ABSTRACT grammatical template with a fillable slot — 'not only ... but also', 'the more ... the more', cleft "
    "'It was X that ...', inversion 'Never had he ...', reporting 'is said to ...', conditionals => \"grammar\".\n"
    "3) BASE VERB + a TRUE ADVERBIAL particle (up/out/down/off/away/back/over/through/along/around/apart/aside; plus on/in/into/onto "
    "WHEN adverbial) forming an ESTABLISHED phrasal verb where the verb's meaning is changed/completed idiomatically OR the particle "
    "can move after a noun object ('carry out the plan'='carry the plan out') — 'carry out', 'put up with', 'set off', 'point out', "
    "'give up', 'bring about', 'go into', 'look into', 'turn into' => \"phrasal_verb\".\n"
    "   !! NOT a phrasal verb: a PREPOSITIONAL VERB = verb keeps its literal meaning + a DEPENDENT PREPOSITION that cannot move "
    "('depend on', 'rely on', 'focus on', 'insist on', 'consist of', 'approve of', 'refer to', 'adhere to', 'contribute to', "
    "'react to', 'cope with', 'comply with', 'differ from', 'refrain from', 'account for', 'believe in', 'result in', 'embark on', "
    "'delve into', 'preside over', 'worry about', 'guard against') => these are \"collocation\", NOT phrasal_verb. "
    "Also 'look at'/'listen to'/'wait for' (basic verb + prep) are worthless => keep:false.\n"
    "4) ESTABLISHED idiom — a FIXED, dictionary-attested FIGURATIVE expression ('a blessing in disguise', 'break new ground', "
    "'the tip of the iceberg'). A metaphor invented in the text is NOT an idiom. "
    "HARD RULE: most verb-led phrases that END IN A PREPOSITION/PARTICLE ('look forward to', 'get to', 'make a note of', "
    "'come up with') are NOT idioms — they are phrasal_verb or collocation. EXCEPTION: dictionary-attested figurative idioms "
    "such as 'keep an eye on' and 'turn a blind eye to' remain idiom.\n"
    "5) OTHERWISE a multi-word LITERAL collocation / linking phrase / prepositional verb ('in terms of', 'as a result of', "
    "'pose a threat', 'play a vital role', 'heavily reliant on', 'depend on', 'consist of') => \"collocation\".\n"
    "WORKED EXAMPLES (word -> category, keep): meticulous->word,true | formative->word,true | hothouse->word,true | "
    "carve->word,true | carry out->phrasal_verb,true | put up with->phrasal_verb,true | go into->phrasal_verb,true | "
    "look into->phrasal_verb,true | give up->phrasal_verb,true | look at->(any),false | refer to->collocation,true | "
    "depend on->collocation,true | rely on->collocation,true | consist of->collocation,true | focus on->collocation,true | "
    "in terms of->collocation,true | pose a threat->collocation,true | break new ground->idiom,true | "
    "not only ... but also->grammar,true | carved deep->(any),false | formative hothouse->(any),false | "
    "retreating glaciers->(any),false | have been grown->(any),false | are generally cultivated->(any),false\n"
    "OUTPUT: a JSON array, one object per input item IN THE SAME ORDER. I parse it programmatically. "
    "Use EXACTLY these keys: word, keep, established, lexical_type, canonical_form, figurative, confidence. "
    "lexical_type MUST be one of single_word|grammar_template|phrasal_verb|prepositional_verb|collocation|idiom|not_lexical. "
    "canonical_form is the dictionary head form (e.g. input 'burn off excess energy' => 'burn off'; "
    "input 'you're in luck' => 'be in luck'). figurative is true ONLY when the WHOLE expression has a conventional "
    "non-literal meaning. confidence MUST be high|medium|low. Example: "
    "[{\"word\":\"up to date\",\"keep\":true,\"established\":true,\"lexical_type\":\"collocation\","
    "\"canonical_form\":\"up to date\",\"figurative\":false,\"confidence\":\"high\"}]. "
    "Output the JSON array and nothing after it."
)


def _is_abstract_grammar(word: str) -> bool:
    """True nếu 'word' là TEMPLATE ngữ pháp trừu tượng (có slot), False nếu chỉ là instance chia thì.
    Chặn rác kiểu 'have been grown', 'must act', 'is said to have' lọt vào nhóm grammar."""
    w = str(word or "").strip()
    if not w:
        return False
    # dấu hiệu template: ellipsis, dấu +, gạch chéo lựa chọn
    if any(m in w for m in ("...", "…", " + ", "+", "/")):
        return True
    # placeholder ký hiệu: S / V / O / N / sb / sth / sth's / adj / inf
    if re.search(r"\b(S|V|O|N|sb|sth|adj|inf|to-infinitive|infinitive)\b", w):
        return True
    # tên/loại cấu trúc được gọi tên rõ ràng
    if re.search(r"(inversion|passive|cleft|conditional|comparative|correlative|relative clause|"
                 r"reported speech|subjunctive|gerund|đảo ngữ|bị động|điều kiện|so sánh)", w, re.I):
        return True
    return False


# Bộ dò ngữ pháp TẤT ĐỊNH: quét material bằng regex, sinh grammar item dạng pattern chuẩn.
# Mỗi entry: (key, regex, pattern_word_en, pos, meaning_vi, meaning_en)
_GRAMMAR_PATTERNS = [
    ("not_only",
     re.compile(r"\bnot only\b[^.?!]*\bbut\b[^.?!]*\balso\b", re.I),
     "Not only + auxiliary + S ..., but S also ... (inversion)",
     "đảo ngữ nhấn mạnh",
     "Đảo ngữ với 'Not only ... but ... also' để nhấn mạnh hai vế. Sau 'Not only' đảo trợ động từ lên trước chủ ngữ.",
     "Inversion with 'Not only ... but ... also' for emphasis; the auxiliary comes before the subject after 'Not only'."),
    ("neg_inversion",
     re.compile(r"\b(never|rarely|seldom|hardly|scarcely|no sooner|nowhere|little)\s+(had|has|have|did|does|was|were|is|are|will|would|can|could)\s+\w+", re.I),
     "Negative adverbial + auxiliary + S + V (inversion)",
     "đảo ngữ phủ định",
     "Đảo ngữ sau trạng từ phủ định đầu câu (Never/Rarely/Seldom/Hardly...): đưa trợ động từ lên trước chủ ngữ.",
     "Inversion after a fronted negative adverbial (Never/Rarely/Seldom/Hardly...): the auxiliary precedes the subject."),
    ("passive_report",
     re.compile(r"\b(is|are|was|were|has been|have been)\s+(said|believed|thought|reported|known|expected|considered|claimed|estimated|alleged|presumed|rumou?red)\s+to\b", re.I),
     "S + be + said/believed/thought + to-infinitive (passive reporting)",
     "bị động tường thuật",
     "Bị động tường thuật: 'S + be + said/believed/thought + to + V' để truyền đạt thông tin một cách khách quan.",
     "Passive reporting structure 'S + be + said/believed/thought + to-infinitive' to report information impersonally."),
    ("cleft_it",
     re.compile(r"\bit\s+(is|was)\b[\w\s,'-]{1,45}?\b(that|who|which)\b", re.I),
     "It + be + emphasised part + that/who ... (cleft sentence)",
     "câu chẻ nhấn mạnh",
     "Câu chẻ (cleft) 'It is/was ... that/who ...' để nhấn mạnh một thành phần trong câu.",
     "Cleft sentence 'It is/was ... that/who ...' used to emphasise one element of the clause."),
    ("correlative_comp",
     re.compile(r"\bthe\s+\w+(?:er|more|less|better|worse)\b[^.?!]*\bthe\s+\w+(?:er|more|less|better|worse)\b", re.I),
     "The + comparative ..., the + comparative ... (correlative)",
     "so sánh tương quan",
     "Cấu trúc 'The + so sánh hơn ..., the + so sánh hơn ...' (càng ... càng ...).",
     "Correlative comparative 'The + comparative ..., the + comparative ...' (the more ... the more ...)."),
    ("third_cond",
     re.compile(r"\bif\b[^.?!]*\bhad\b[^.?!]*\bwould have\b", re.I),
     "If + S + had + V3, S + would have + V3 (third conditional)",
     "câu điều kiện loại 3",
     "Câu điều kiện loại 3: 'If + S + had + V3, S + would have + V3' nói về điều trái với quá khứ.",
     "Third conditional 'If + had + past participle, ... would have + past participle' for unreal past situations."),
]


def _detect_grammar(source: str, lang="vi", max_items: int = 4):
    """Quét material, trả về các grammar item dạng pattern chuẩn (đã grounded sẵn bằng câu khớp)."""
    if not source:
        return []
    meaning_key = "meaning_vi" if lang == "vi" else "meaning_en"
    # tách câu thô để gắn source_sentence
    sentences = re.split(r"(?<=[.?!])\s+", source)
    out = []
    for key, rx, pat_word, pos, mvi, men in _GRAMMAR_PATTERNS:
        m = rx.search(source)
        if not m:
            continue
        seg = m.group(0)
        sent = next((s.strip() for s in sentences if seg[:25].lower() in s.lower()), seg.strip())
        item = {
            "word": pat_word, "category": "grammar", "cefr": "B2", "pos": pos,
            "phonetic": "", "source_sentence": sent[:300], "example": sent[:300],
            meaning_key: (mvi if lang == "vi" else men), "_grammar_key": key,
        }
        out.append(item)
        if len(out) >= max_items:
            break
    return out


def _classify_vocab_items(items, lang="vi"):
    """GIAI ĐOẠN B: phân loại lại từng candidate bằng model reasoning của Groq.
    An toàn: lỗi/parse-fail -> trả nguyên items (giữ category thô từ giai đoạn A)."""
    cand = [it for it in items if isinstance(it, dict) and str(it.get("word", "")).strip()]
    if not cand:
        return items
    lines = []
    for i, it in enumerate(cand, 1):
        ctx = re.sub(r"\s+", " ", str(it.get("source_sentence") or it.get("example") or "")).strip()[:180]
        lines.append(f'{i}. "{str(it.get("word")).strip()}" — context: {ctx or "(none)"}')
    user_p = (
        "Classify EVERY item below. Use the context only to judge whether a multi-word phrase is figurative (idiom) "
        "or literal (collocation). Items:\n" + "\n".join(lines) +
        "\n\nReturn the JSON array now, one object per item, in the SAME order."
    )
    model = os.environ.get("VOCAB_CLASSIFY_MODEL") or os.environ.get("GROQ_REASON_MODEL", "openai/gpt-oss-120b")
    text, err = _vocab_chat(_VOCAB_CLASSIFY_SYS, user_p, max_tokens=3072, json_mode=False,
                            model=model, reasoning_effort=os.environ.get("VOCAB_CLASSIFY_REASONING", "medium"))
    if err or not text:
        return items
    arr = _parse_ai_items(text)
    if not isinstance(arr, list) or not arr:
        return items
    valid_types = {
        "single_word", "grammar_template", "phrasal_verb", "prepositional_verb",
        "collocation", "idiom", "not_lexical",
    }

    def _norm_bool(value, default=None):
        if isinstance(value, bool):
            return value
        normalized = str(value or "").strip().lower()
        if normalized in {"true", "1", "yes"}:
            return True
        if normalized in {"false", "0", "no"}:
            return False
        return default

    def _norm_type(value):
        normalized = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
        aliases = {
            "word": "single_word", "grammar": "grammar_template", "fixed_phrase": "collocation",
            "prepositional_phrase": "collocation", "expression": "collocation", "drop": "not_lexical",
        }
        normalized = aliases.get(normalized, normalized)
        return normalized if normalized in valid_types else None

    def _norm_form(value):
        return re.sub(r"\s+", " ", str(value or "").strip().lower())

    def _form_is_grounded(form, item):
        if not form or len(form.split()) < 2 or len(form.split()) > 5:
            return False
        context = _norm_form(item.get("source_sentence") or item.get("example") or "")
        context = re.sub(r"[^a-z0-9' ]", " ", context)
        context = re.sub(r"\s+", " ", context).strip()
        return bool(context and re.search(rf"(?<![a-z0-9]){re.escape(form)}(?![a-z0-9])", context))

    by_word = {}
    for o in arr:
        if isinstance(o, dict):
            w = re.sub(r"\s+", " ", str(o.get("word", "")).strip().lower())
            if w:
                by_word[w] = o
    ordered = [o for o in arr if isinstance(o, dict)]
    use_order = (len(ordered) == len(cand))
    for idx, it in enumerate(cand):
        w = re.sub(r"\s+", " ", str(it.get("word", "")).strip().lower())
        entry = by_word.get(w)
        if entry is None and use_order:
            entry = ordered[idx]
        if entry is None:
            continue
        keep = _norm_bool(entry.get("keep"), True)
        established = _norm_bool(entry.get("established"), None)
        figurative = _norm_bool(entry.get("figurative"), None)
        lexical_type = _norm_type(entry.get("lexical_type") or entry.get("category"))
        confidence = str(entry.get("confidence") or "medium").strip().lower()
        if confidence not in {"high", "medium", "low"}:
            confidence = "medium"

        if not keep or established is False or lexical_type == "not_lexical":
            it["category"] = "__drop__"
            continue

        category_by_type = {
            "single_word": "word", "grammar_template": "grammar", "phrasal_verb": "phrasal_verb",
            "prepositional_verb": "collocation", "collocation": "collocation", "idiom": "idiom",
        }
        category = category_by_type.get(lexical_type)
        if category:
            # An idiom requires positive figurative evidence. Literal fixed phrases are collocations.
            if category == "idiom" and figurative is not True:
                category = "collocation"
            # Low-confidence particle analysis falls back to the broader literal bucket.
            if category == "phrasal_verb" and confidence == "low":
                category = "collocation"
            it["category"] = category

        canonical = _norm_form(entry.get("canonical_form"))
        if lexical_type == "phrasal_verb" and _form_is_grounded(canonical, it):
            it["word"] = canonical
        it["_classifier_figurative"] = figurative
        it["_classifier_established"] = established
        it["_classifier_confidence"] = confidence
    return items


# ===== Hằng số phân loại (module-scope để cả pass chính & pass bù dùng chung) =====
_VALID_CATS = {"word", "phrasal_verb", "idiom", "collocation", "grammar"}
_CAT_ALIAS = {
    "phrasal verb": "phrasal_verb", "phrasalverb": "phrasal_verb", "phrasal": "phrasal_verb",
    "idioms": "idiom",
    "expression": "collocation", "fixed expression": "collocation", "fixed_expression": "collocation",
    "collocations": "collocation", "prepositional phrase": "collocation", "linking phrase": "collocation",
    "grammar structure": "grammar", "structure": "grammar",
    "single word": "word", "vocabulary": "word", "vocab": "word",
}
_PREP_NOT_PARTICLE = {"to", "at", "for", "from", "of", "with", "against", "upon"}
# 'into'/'onto' LÀ particle phrasal verb thật ('go into', 'look into', 'run into', 'turn into', 'bump into').
_PARTICLES = {"up", "out", "down", "off", "on", "in", "into", "onto", "away", "back", "over", "through",
              "along", "around", "about", "apart", "aside", "forward", "forth", "across",
              "by", "past", "under", "together", "ahead", "round"}
_TRANSPARENT_CONNECTORS = {
    "in response to", "in terms of", "as a result of", "with regard to", "with respect to",
    "in addition to", "in contrast to", "on the basis of", "in relation to", "in line with",
    "in accordance with", "by means of", "in favour of", "in favor of", "in the context of",
    "as opposed to", "due to", "owing to", "prior to", "regardless of", "apart from",
    "in comparison with", "in comparison to", "with the aim of", "for the purpose of",
    "on behalf of", "in the absence of", "in the event of", "by virtue of",
}
_TRUE_PHRASAL_VERBS = {
    "break down", "bring about", "burn off", "carry out", "come across", "come up with",
    "cut down on", "find out", "get away with", "give up", "go into", "go through", "look into",
    "look forward to", "make up for", "point out", "put off", "put up with", "run into", "set off",
    "set up", "take on", "take over", "turn into", "turn out", "work out", "stumble upon",
}
_IDIOM_WHITELIST = {
    "a blessing in disguise", "a double-edged sword", "a drop in the ocean", "a piece of cake",
    "be in luck", "break new ground", "bear fruit", "in luck", "keep an eye on", "the tip of the iceberg",
    "turn a blind eye to", "under the weather", "when it comes to", "you are in luck", "you're in luck",
}
_LITERAL_FIXED_PHRASES = {
    "come close to doing", "make a note of", "up to date",
}
# Giới từ TRƠN (gần như không bao giờ là particle phrasal verb).
_TRIVIAL_PREPS = {"at", "to", "for", "of", "from"}
# Động từ cơ bản A1/A2: 'verb + giới từ trơn' (vd 'look at', 'listen to', 'wait for') = vô giá trị flashcard -> loại.
_BASIC_VERBS = {
    "look", "listen", "wait", "talk", "speak", "think", "go", "come", "get", "put", "take",
    "make", "see", "give", "find", "want", "like", "need", "know", "say", "tell", "ask",
    "work", "play", "live", "feel", "leave", "keep", "let", "run", "move", "turn", "start",
    "stop", "help", "try", "call", "use", "show", "walk", "sit", "stand", "hear", "watch",
    "read", "write", "buy", "sell", "eat", "drink", "open", "close", "send", "meet", "pay",
    "hope", "mean", "hold", "add", "point",
}
# PREPOSITIONAL VERBS = động từ + GIỚI TỪ phụ thuộc (verb GIỮ NGHĨA gốc), KHÔNG phải phrasal verb.
# Bẫy kinh điển: giới từ 'on/in/into/over/about/upon' nằm trong _PARTICLES nên 'depend on', 'rely on'... bị
# gán nhầm phrasal_verb. Whitelist này KHOÁ chúng về collocation, chặn các luật particle bên dưới lật ngược.
# CHỈ liệt kê những combo giới-từ RÕ RÀNG (verb không đổi nghĩa); các combo idiomatic thật ('bring about',
# 'go through', 'take over', 'count on', 'catch on', 'carry on'...) CỐ Ý để ngoài -> vẫn là phrasal verb.
_PREP_VERBS = {
    # + on
    "depend on", "rely on", "focus on", "insist on", "concentrate on", "embark on", "dwell on",
    "capitalize on", "border on", "prey on", "hinge on", "thrive on", "feed on", "impose on", "reflect on",
    # + in
    "believe in", "result in", "specialize in", "invest in", "engage in", "participate in", "persist in",
    "confide in", "indulge in", "revel in", "partake in", "culminate in",
    # + into
    "delve into", "tap into", "inquire into",
    # + over
    "preside over", "brood over", "mull over", "pore over", "gloss over",
    # + about
    "worry about", "complain about", "fret about", "quibble about",
    # + upon
    "rely upon", "embark upon", "touch upon", "reflect upon", "frown upon", "stumble upon", "depend upon",
    "prey upon", "seize upon", "dwell upon", "hinge upon",
    # + to (giới từ trơn — bổ sung để chắc chắn ra collocation, không phải phrasal)
    "adhere to", "conform to", "aspire to", "allude to", "succumb to", "object to", "resort to",
    "amount to", "subscribe to", "contribute to", "react to", "respond to", "relate to", "revert to",
    "pertain to", "testify to", "attest to", "cater to", "refer to",
    # + from
    "refrain from", "abstain from", "deviate from", "stem from", "derive from", "benefit from",
    "suffer from", "recover from", "differ from",
    # + with
    "cope with", "comply with", "interfere with", "sympathize with", "cooperate with", "collide with",
    "tamper with", "dispense with", "grapple with", "reckon with", "meddle with",
    # + for
    "account for", "cater for", "provide for", "compete for", "yearn for", "long for", "atone for",
    "vouch for", "clamour for", "clamor for", "opt for",
    # + of
    "consist of", "approve of", "dispose of", "conceive of", "boast of", "despair of",
    # + at
    "hint at", "marvel at", "excel at", "balk at", "gaze at",
    # + against
    "protest against", "guard against", "discriminate against", "rebel against", "militate against",
}


def _normalize_vocab_items(items):
    """Chuẩn hóa + siết phân loại 5 loại (precision cao). Đánh dấu '__drop__' item rác.
    Tách ra hàm để cả pass chính lẫn pass bù phủ-loại đều dùng được."""
    for it in items:
        if not isinstance(it, dict):
            continue
        c = str(it.get("category", "") or "").strip().lower().replace("-", "_")
        if c != "__drop__":
            c = c if c in _VALID_CATS else _CAT_ALIAS.get(c.replace("_", " "), _CAT_ALIAS.get(c, "word"))
        w = re.sub(r"\s+", " ", str(it.get("word", "") or "").strip().lower())
        classifier_figurative = it.pop("_classifier_figurative", None)
        classifier_established = it.pop("_classifier_established", None)
        classifier_confidence = str(it.pop("_classifier_confidence", "") or "").lower()
        if c == "__drop__":
            it["category"] = c
            continue
        # Canonicalise a phrasal verb that the extraction pass returned together with its object.
        phrasal_head = next((pv for pv in sorted(_TRUE_PHRASAL_VERBS, key=len, reverse=True)
                             if w == pv or w.startswith(pv + " ")), None)
        if phrasal_head:
            c = "phrasal_verb"
            if w != phrasal_head:
                w = phrasal_head
                it["word"] = phrasal_head
        # KHOÁ prepositional verb -> collocation TRƯỚC mọi luật particle (nếu không 'depend on' sẽ bị lật thành phrasal).
        _prep_locked = (w in _PREP_VERBS or (w.startswith("to ") and w[3:] in _PREP_VERBS)) and w not in _TRUE_PHRASAL_VERBS
        if _prep_locked:
            c = "collocation"
        elif w in _LITERAL_FIXED_PHRASES:
            c = "collocation"
        elif w in _IDIOM_WHITELIST:
            c = "idiom"
        elif w in _TRUE_PHRASAL_VERBS:
            c = "phrasal_verb"
        elif w in _TRANSPARENT_CONNECTORS:
            c = "collocation"
        elif w and " " not in w and c in ("idiom", "collocation"):
            c = "word"
        elif c == "grammar" and w and len(w.split()) <= 4 and re.match(r"^(in|on|at|by|with|for|as|of|to|from|due|owing|prior|apart|regardless)\b", w):
            c = "collocation"
        # Multi-word bị gán nhầm 'word' -> định tuyến lại theo hình thái.
        if c == "word" and " " in w:
            _mt = w.split()
            if len(_mt) == 2 and _mt[1] in _PARTICLES:
                c = "phrasal_verb"
            elif len(_mt) == 3 and _mt[1] in _PARTICLES and _mt[2] in ("with", "to", "for", "on"):
                c = "phrasal_verb"
            else:
                c = "collocation"
        # ====== IDIOM GATE (chống LLM gán 'idiom' bừa) ======
        # Idiom THẬT là cụm HÌNH TƯỢNG, cố định, thường KẾT THÚC BẰNG DANH TỪ/nội dung
        # ('break new ground', 'the tip of the iceberg', 'a blessing in disguise', 'bear fruit').
        # Ngược lại, cụm động từ KẾT THÚC BẰNG GIỚI TỪ/PARTICLE ('look forward to', 'get to',
        # 'make a note of', 'keep an eye on', 'come up with') KHÔNG phải idiom -> hạ về collocation,
        # rồi để tầng collocation/phrasal bên dưới tinh chỉnh tiếp (thành phrasal_verb hoặc drop nếu rác).
        if c == "idiom":
            _idt = w.split()
            _last = _idt[-1] if _idt else ""
            _first = _idt[0] if _idt else ""
            if w in _IDIOM_WHITELIST:
                c = "idiom"
            elif (classifier_figurative is True and classifier_established is not False
                  and classifier_confidence != "low"):
                c = "idiom"
            elif len(_idt) == 2 and _first not in ("the", "a", "an", "in", "on", "at", "by") and _last in _PARTICLES:
                c = "phrasal_verb"
            elif (len(_idt) >= 2
                  and (_last in _PARTICLES or _last in _PREP_NOT_PARTICLE or _last in _TRIVIAL_PREPS)):
                # Kết thúc bằng giới từ/particle => KHÔNG phải idiom.
                c = "collocation"
            else:
                # If the specialist pass is unavailable, never promote an unverified literal phrase to idiom.
                c = "collocation"
        # 'look at', 'listen to', 'wait for'... = prepositional verb cơ bản, KHÔNG phải collocation -> loại.
        # _prep_locked (depend on, rely on...) = prepositional verb hợp lệ -> GIỮ collocation, KHÔNG lật thành phrasal.
        if c == "collocation" and not _prep_locked:
            _ct = w.split()
            if len(_ct) == 2 and _ct[1] in _TRIVIAL_PREPS and _ct[0] in _BASIC_VERBS:
                c = "__drop__"
            # 2 từ kết thúc bằng particle thật ('go into', 'look into', 'carry out') = phrasal verb bị gán nhầm collocation.
            elif len(_ct) == 2 and _ct[1] in _PARTICLES:
                c = "phrasal_verb"
            # Phrasal-prepositional 3 từ ('come up with', 'look forward to', 'get away with') gán nhầm collocation.
            elif len(_ct) == 3 and _ct[1] in _PARTICLES and _ct[2] in ("with", "to", "for", "on", "of", "from"):
                c = "phrasal_verb"
        if c == "phrasal_verb":
            _wt = w.split()
            # Bỏ 'to ' đầu ('to carry out' -> 'carry out')
            if _wt and _wt[0] == "to" and len(_wt) >= 3:
                _wt = _wt[1:]; w = " ".join(_wt); it["word"] = w
            if w in _TRUE_PHRASAL_VERBS:
                c = "phrasal_verb"
            elif (_wt and _wt[0] in ("being", "been", "be", "is", "are", "was", "were")) or len(_wt) < 2:
                c = "__drop__"
            elif not any(p in _PARTICLES for p in _wt[1:]):
                # 'deal with', 'adhere to', 'rely upon'... = prepositional verb: KHÔNG vứt, chuyển collocation.
                # Riêng động từ cơ bản + giới từ trơn ('look at') vẫn loại vì vô giá trị flashcard.
                if _wt[0] in _BASIC_VERBS and _wt[1] in _TRIVIAL_PREPS:
                    c = "__drop__"
                else:
                    c = "collocation"
        _mean = str(it.get("meaning_en") or it.get("meaning_vi") or it.get("meaning") or "").lower()
        _w0 = w.split()[0] if w.split() else ""
        if (c in ("collocation", "word", "idiom")
                and _w0 in ("have", "has", "had", "is", "are", "was", "were", "am", "be", "been", "being", "will", "would")
                and (" tense" in _mean or "passive voice" in _mean or "passive tense" in _mean
                     or "thì " in _mean or "bị động" in _mean or "thể bị động" in _mean)):
            c = "__drop__"
        if c == "grammar" and not _is_abstract_grammar(it.get("word", "")):
            c = "__drop__"
        it["category"] = c
    return [it for it in items if not (isinstance(it, dict) and it.get("category") == "__drop__")]


def _ground_vocab_items(items, source):
    """Chống bịa: CHÍNH cụm từ (hoặc trích dẫn grammar) phải nằm trong material. Trả (verified, dropped)."""
    def _norm(s: str) -> str:
        return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", str(s or "").lower())).strip()
    src_norm = _norm(source)
    if not src_norm:
        return items, 0
    src_tokens = src_norm.split()

    def _tok_match(a: str, b: str) -> bool:
        if a == b:
            return True
        if len(a) >= 4 and len(b) >= 4:
            if b.startswith(a[:max(4, len(a) - 2)]) or a.startswith(b[:max(4, len(b) - 2)]):
                return True
        return False

    def _phrase_in_source(wt) -> bool:
        n = len(wt)
        if n == 0:
            return False
        if n == 1:
            return any(_tok_match(wt[0], st) for st in src_tokens)
        for i in range(len(src_tokens) - n + 1):
            if all(_tok_match(wt[j], src_tokens[i + j]) for j in range(n)):
                return True
        return False

    def _loose_seq_in_source(wt) -> bool:
        # Phrasal verb TÁCH RỜI: 'carry it out', 'set them off', 'put the plan into action'.
        # Khớp động từ rồi các particle theo THỨ TỰ, cho xen tối đa ~4 từ giữa các phần.
        n = len(wt)
        if n < 2:
            return _phrase_in_source(wt)
        for i in range(len(src_tokens)):
            if not _tok_match(wt[0], src_tokens[i]):
                continue
            pos, ok = i, True
            for tok in wt[1:]:
                found = -1
                for j in range(pos + 1, min(len(src_tokens), pos + 6)):
                    if _tok_match(tok, src_tokens[j]):
                        found = j
                        break
                if found == -1:
                    ok = False
                    break
                pos = found
            if ok:
                return True
        return False

    def _quote_in_source(ss: str) -> bool:
        toks = ss.split()
        return len(toks) >= 5 and (ss in src_norm or " ".join(toks[:5]) in src_norm or " ".join(toks[-5:]) in src_norm)

    def _grounded(it: dict) -> bool:
        if not isinstance(it, dict):
            return False
        cat = it.get("category", "word")
        if cat == "grammar":
            return _quote_in_source(_norm(it.get("source_sentence", "")))
        wt = _norm(it.get("word", "")).split()
        if cat == "phrasal_verb":
            return _loose_seq_in_source(wt)   # cho phép tách rời
        return _phrase_in_source(wt)

    verified = [it for it in items if _grounded(it)]
    return verified, len(items) - len(verified)


@app.post("/api/ai_vocab")
async def ai_vocab(
    payload: Dict[str, Any] = Body(...),
    request: Request = None,
):
    """Trích & chọn lọc từ vựng cần học từ các đề học viên đã làm (trả JSON)."""
    _verify_api_request_guard(request, teacher_only=False, rate_bucket="ai_vocab", max_per_minute=25)
    import json as _json
    lang = (payload.get("lang") or "vi").lower()
    # SỐ LƯỢNG: count = yêu cầu HV; min_count = sàn tối thiểu (mặc định 15). Trích nhắm tới max(count, min_count).
    min_count = int(payload.get("minCount", 15) or 15)
    count = int(payload.get("count", 0) or 0)
    target_count = max(count, min_count, 15)
    target = payload.get("target", "")
    source_limit = int(os.environ.get("VOCAB_SOURCE_CHARS") or (60000 if os.environ.get("OPENAI_API_KEY") else 18000))
    source = (payload.get("source", "") or "")[:max(8000, min(source_limit, 120000))]
    wrong = (payload.get("wrongContext", "") or "")[:1500]  # vùng liên quan câu sai
    # Từ đã có trong sổ — yêu cầu AI TRÁNH để mỗi lần ra từ MỚI (không cạn dần).
    _excl_in = payload.get("exclude") or []
    exclude = [str(x).strip().lower() for x in _excl_in if str(x).strip()][:200]

    # Loại mục HV muốn AI ưu tiên (mặc định cả 5). Lọc về danh sách hợp lệ.
    _ALL_KINDS = ["word", "phrasal_verb", "idiom", "collocation", "grammar"]
    _kinds_in = payload.get("kinds") or _ALL_KINDS
    kinds = [k for k in _ALL_KINDS if k in set(str(x).strip().lower().replace("-", "_") for x in _kinds_in)]
    if not kinds:
        kinds = _ALL_KINDS

    if not source.strip():
        return {"success": False, "error": "Chưa có dữ liệu đề để trích từ vựng."}

    # ĐỊNH NGHĨA: LUÔN tiếng Anh bất kể ngôn ngữ giao diện (yêu cầu sư phạm).
    meaning_key = "meaning_en"
    meaning_field = "short, clear English definition (learner-dictionary style)"
    _CAT_LABEL = {"word": "single words", "phrasal_verb": "phrasal verbs", "idiom": "idioms",
                  "collocation": "collocations / fixed phrases", "grammar": "grammar patterns"}
    _excl_clause = ""
    if exclude:
        _excl_clause = ("\nALREADY IN THE STUDENT'S NOTEBOOK — do NOT return any of these (return only NEW items):\n"
                        + ", ".join(exclude[:300]) + "\n")

    def _build_sys(kinds_list, n_target):
        all_set = (len(kinds_list) == 5)
        kinds_csv = ", ".join(kinds_list)
        if all_set:
            kinds_clause = (
                "You MUST return a BALANCED MIX across ALL FIVE categories (word, phrasal_verb, idiom, collocation, grammar) "
                "whenever the material allows. ACTIVELY HUNT for PHRASAL VERBS and COLLOCATIONS — do NOT return an all-single-words "
                "list. Target at least 2 phrasal verbs and 2 collocations if any genuinely appear in the material")
        else:
            kinds_clause = (
                f"Return ONLY items whose category is one of: {kinds_csv}. Do NOT return any item of any other category. "
                f"Spread items across just these chosen categories (aim for several of EACH)")
        return (
            "You are an IELTS language coach. Your ONLY source is the MATERIAL text the student actually studied (given below). "
            f"EXTRACT AT LEAST {n_target} (ideally {n_target + 6}) genuine language items worth memorising for IELTS. {kinds_clause}. "
            "READ THE WHOLE MATERIAL (it may contain several passages/tests) and mine ALL of it, not just the start.\n"
            "DO NOT EXTRACT (these are NOT lexical items, they are just a sentence's verb in some tense):\n"
            "- Bare verb conjugations / tense instances, e.g. 'have been grown', 'are generally cultivated', 'have made', "
            "'has been owned', 'was developed', 'is being built'. These have ZERO value as flashcards — SKIP them.\n"
            "- If a TENSE or STRUCTURE is genuinely worth learning, output it ONCE as a \"grammar\" item using an ABSTRACT "
            "PATTERN (e.g. 'have/has been + past participle (present perfect passive)') and quote the real sentence in source_sentence.\n"
            "A 'collocation' must be a REUSABLE lexical chunk (verb+noun like 'pose a threat', adj+noun, noun+preposition), "
            "NOT the main verb of a sentence in a particular tense.\n"
            "- AD-HOC COMBINATIONS: do NOT extract two words just because they sit next to each other. "
            "'carved deep', 'retreating glaciers', 'kettle ponds', 'low-lying areas', 'formative hothouse' are NOT vocabulary "
            "items. If such a phrase contains a valuable WORD, extract the SINGLE WORD instead (from 'carved deep' -> 'carve').\n"
            "- Only extract a MULTI-WORD item if it is an ESTABLISHED expression you could look up in a dictionary (a real phrasal "
            "verb, a real idiom, or a standard collocation/linking phrase).\n"
            "- Do NOT extract a word only meaningful as part of a fixed compound here (e.g. 'kettle' from 'kettle pond').\n"
            "PHRASAL VERBS — look hard: a base verb + a true ADVERBIAL PARTICLE (up/out/down/off/on/in/into/onto/away/back/over/through...) "
            "forming a dictionary headword ('carry out', 'set off', 'point out', 'put up with', 'break down', 'take on', 'bring about', "
            "'go into', 'look into', 'run into', 'turn into'). 'into'/'onto' ARE particles.\n"
            "PHRASAL VERB vs COLLOCATION — the #1 mistake, decide with THIS TEST:\n"
            "  (a) If the verb keeps its LITERAL meaning and the second word is a DEPENDENT PREPOSITION fixed to it, it is a "
            "PREPOSITIONAL VERB => category is \"collocation\", NOT phrasal_verb. Examples: 'depend on', 'rely on', 'focus on', "
            "'insist on', 'consist of', 'approve of', 'refer to', 'adhere to', 'contribute to', 'react to', 'cope with', "
            "'comply with', 'differ from', 'refrain from', 'account for', 'believe in', 'result in', 'specialise in', "
            "'embark on', 'delve into', 'preside over', 'worry about', 'guard against'. Here the particle CANNOT move after a "
            "noun object (you CANNOT say 'depend him on').\n"
            "  (b) It is a true PHRASAL VERB only if the particle is ADVERBIAL — it changes/completes the meaning idiomatically "
            "('give up' != give, 'carry out', 'put off', 'bring about') OR the particle can move after a noun object "
            "('carry out the plan' = 'carry the plan out'). Then category = phrasal_verb.\n"
            "IDIOM vs PHRASAL/COLLOCATION — classify as idiom only when the whole expression is figurative and dictionary-attested. "
            "Examples: 'keep an eye on', 'turn a blind eye to', 'break new ground', 'the tip of the iceberg'. "
            "Do NOT call normal verb+preposition chunks idioms.\n"
            "Verb + plain preposition ('refer to', 'belong to', 'look at') is NOT a phrasal verb — it is a collocation (or, if a "
            "basic A1/A2 verb like 'look at'/'listen to', drop it as worthless).\n"
            "GRAMMAR — ACTIVELY look for notable structures (inversion after a negative adverbial, passive reporting "
            "'be said/believed to + verb', cleft 'It was X that ...', correlative comparatives 'the more ... the more ...', "
            "conditionals, reduced relative/participle clauses). Output the ABSTRACT pattern as 'word' and quote the real sentence.\n"
            "Give a ROUGH \"category\" guess. A second specialist pass REFINES & VALIDATES it, so extract faithfully.\n"
            "ABSOLUTE RULES (anti-fabrication) — violating ANY makes the item INVALID:\n"
            "- The 'word' itself MUST be a verbatim substring of the MATERIAL (allow only normal inflection -s/-ed/-ing). "
            "The 'source_sentence' you quote MUST CONTAIN that exact 'word'.\n"
            "- Do NOT output a phrase because a SYNONYM appears (text 'pioneered' -> do NOT output 'break new ground'). "
            "If the full expression is not literally in the MATERIAL, it does not exist for you.\n"
            "- For grammar, the pattern MUST be evidenced by a real sentence in the MATERIAL.\n"
            "- NEVER invent, guess or pull from general knowledge.\n"
            "- Every item MUST include \"source_sentence\": a VERBATIM 6-25 word quote from the MATERIAL containing the exact 'word'.\n"
            "Prioritise items linked to questions the student got wrong, and high IELTS reuse value. Avoid trivial A1/A2 words and proper nouns.\n"
            "Respond as a JSON object {\"items\": [ ... ]} and nothing else. Each item MUST have keys: "
            "\"category\" (word|phrasal_verb|idiom|collocation|grammar), \"word\", \"source_sentence\", "
            "\"phonetic\" (IPA — may be empty for collocations/idioms/grammar), \"pos\", "
            f"\"{meaning_key}\" (the {meaning_field}. For a COLLOCATION, give a CONCRETE definition of the WHOLE chunk and how it is "
            "used — what it means + typical context/partner words (e.g. 'pose a threat = to be a danger to sb/sth; used with risks, "
            "species, security'); NEVER leave it vague, circular or empty. For grammar & idiom, explain the meaning AND when to use it), "
            "\"example\" (a natural English sentence using the item), \"cefr\" (B1/B2/C1...)."
        )

    _ext_model = os.environ.get("GROQ_EXTRACT_MODEL", "openai/gpt-oss-120b")
    _err_holder = [""]   # giữ lỗi Groq thật để báo cho HV (RATE_LIMIT, key sai, v.v.)

    def _extract(kinds_list, n_target, extra_exclude=None, classify=True):
        """Một lượt trích (giai đoạn A) -> classify -> normalize. Trả list item đã chuẩn hóa (chưa ground).
        None = lỗi Groq (xem _err_holder[0]); [] = chạy được nhưng rỗng."""
        sysp = _build_sys(kinds_list, n_target)
        dynamic_exclude = []
        for value in [*(exclude or []), *(extra_exclude or [])]:
            normalized = re.sub(r"\s+", " ", str(value or "").strip().lower())
            if normalized and normalized not in dynamic_exclude:
                dynamic_exclude.append(normalized)
        dynamic_clause = ""
        if dynamic_exclude:
            dynamic_clause = ("\nDO NOT REPEAT ANY ITEM ALREADY RETURNED OR ALREADY IN THE NOTEBOOK. "
                              "Treat the following normalized forms as unavailable:\n"
                              + ", ".join(dynamic_exclude[:500]) + "\n")
        userp = (
            f"Target band: {target}\n\nMATERIAL THE STUDENT STUDIED (your ONLY allowed source):\n\"\"\"\n{source}\n\"\"\"\n\n"
            f"AREAS LINKED TO MISTAKES:\n{wrong or '(none)'}\n{_excl_clause}{dynamic_clause}\n"
            f"Return the JSON object now with AT LEAST {n_target} items, all quotable verbatim from the MATERIAL above."
        )
        # A large chain of high-reasoning calls exceeds the 60-second serverless window.
        # One focused extraction still has enough room for every requested flashcard.
        max_tokens = max(4096, min(7000, int(n_target) * 220))
        txt, e = _vocab_chat(
            sysp, userp, max_tokens, json_mode=True, model=_ext_model,
            reasoning_effort=os.environ.get("VOCAB_EXTRACT_REASONING", "medium"),
        )
        if e:
            _err_holder[0] = e
            return None
        if not txt:
            return []
        arr = _parse_ai_items(txt)
        if not isinstance(arr, list):
            return []
        # Pass classify riêng tăng precision phrasal/collocation/idiom. Tắt bằng VOCAB_CLASSIFY_PASS=0 nếu cần tiết kiệm.
        if classify and os.environ.get("VOCAB_CLASSIFY_PASS", "1").strip().lower() not in ("0", "false", "off", "no"):
            arr = _classify_vocab_items(arr, lang)
        return _normalize_vocab_items(arr)

    # ===== PASS CHÍNH =====
    started_at = time.monotonic()
    items = _extract(kinds, target_count)
    if items is None:
        msg = _friendly_err(_err_holder[0] or "AI service error", lang)
        if _err_holder[0] == "RATE_LIMIT":
            # Chẩn đoán: server có NHẬN được key của provider nào không (giúp biết đã set env + redeploy chưa).
            provs = []
            counts = _provider_counts()
            if counts["groq"]: provs.append(f"groq×{counts['groq']}")
            if counts["cerebras"]: provs.append(f"cerebras×{counts['cerebras']}")
            if counts["gemini"]: provs.append(f"gemini×{counts['gemini']}")
            if counts["openai"]: provs.insert(0, f"openai×{counts['openai']}")
            msg += f"  ·  providers loaded: {', '.join(provs) if provs else 'chưa thấy provider key — kiểm tra env + redeploy'}"
        return {"success": False, "error": msg}

    def _wkey(it):
        return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", str(it.get("word", "") or "").strip().lower())).strip()

    def _dedupe(items):
        unique = []
        seen = set()
        for item in items or []:
            if not isinstance(item, dict):
                continue
            key = _wkey(item)
            if not key or key in seen:
                continue
            seen.add(key)
            unique.append(item)
        return unique

    def _ground_unique(items):
        grounded, rejected = _ground_vocab_items(items, source)
        unique = _dedupe(grounded)
        return unique, rejected + max(0, len(grounded) - len(unique))

    items = _dedupe(items)

    # ===== PASS BÙ PHỦ LOẠI: đẩy mạnh phrasal/collocation/idiom (hay bị lép so với từ đơn) =====
    # Bù khi loại được yêu cầu mà còn DƯỚI ngưỡng — không chỉ khi = 0.
    from collections import Counter as _Counter
    _need = {"phrasal_verb": 2, "collocation": 2, "idiom": 1}
    _cnt = _Counter(it.get("category") for it in items if isinstance(it, dict))
    under = [k for k, m in _need.items() if k in kinds and _cnt.get(k, 0) < m]
    if under and os.environ.get("VOCAB_CATEGORY_REFILL", "0").strip().lower() in ("1", "true", "on", "yes"):
        extra = _extract(under, max(6, len(under) * 4)) or []
        seen = {_wkey(it) for it in items}
        for it in extra:
            if isinstance(it, dict) and it.get("category") in under and _wkey(it) and _wkey(it) not in seen:
                seen.add(_wkey(it)); items.append(it)

    # Nếu HV chọn nhóm con: tuyệt đối không trả lẫn nhóm khác. Thiếu thì báo shortfall trung thực.
    if len(kinds) < 5:
        _kept = [it for it in items if isinstance(it, dict) and it.get("category") in set(kinds)]
        items = _kept

    # ===== BỘ DÒ NGỮ PHÁP TẤT ĐỊNH (định nghĩa English) =====
    if "grammar" in kinds and source:
        _existing_keys = set()
        for it in items:
            if isinstance(it, dict) and it.get("category") == "grammar":
                _w = str(it.get("word", "")).lower()
                for _k, _rx, *_ in _GRAMMAR_PATTERNS:
                    if _rx.search(_w):
                        _existing_keys.add(_k)
        for g in _detect_grammar(source, "en"):
            if g.get("_grammar_key") not in _existing_keys:
                _existing_keys.add(g.pop("_grammar_key", None))
                items.append(g)

    # ===== CHỐNG BỊA + BÙ ĐỦ SỐ LƯỢNG =====
    # Grounding/classification có thể loại nhiều candidate. Gọi thêm vài lượt với danh sách
    # loại trừ động để không trả 1 item khi học viên yêu cầu 25, nhưng vẫn không bịa ngoài đề.
    verified, dropped = _ground_unique(items)
    items = verified
    max_refill_attempts = max(0, min(2, int(os.environ.get("VOCAB_MAX_REFILL_ATTEMPTS", "1") or 1)))
    for _attempt in range(max_refill_attempts):
        if len(items) >= target_count:
            break
        # Leave time for FastAPI/Vercel to serialize a proper response instead of hard timing out.
        if time.monotonic() - started_at > 28:
            break
        deficit = target_count - len(items)
        # Never let refill candidates bypass the specialist classifier. If that provider fails,
        # _normalize_vocab_items still applies the conservative deterministic fallback.
        refill = _extract(kinds, max(6, deficit + 6), extra_exclude=[_wkey(it) for it in items], classify=True)
        if not refill:
            break
        refill, refill_dropped = _ground_unique(refill)
        dropped += refill_dropped
        existing_keys = {_wkey(it) for it in items}
        additions = [it for it in refill if _wkey(it) not in existing_keys]
        if not additions:
            break
        items.extend(additions)

    # Refill cũng phải qua đúng bộ lọc nhóm; không để candidate bị phân loại lại lọt sang tab khác.
    if len(kinds) < 5:
        items = [it for it in items if isinstance(it, dict) and it.get("category") in set(kinds)]

    return {
        "success": True,
        "items": items[:target_count],
        "requested": target_count,
        "returned": min(len(items), target_count),
        "shortfall": max(0, target_count - len(items)),
        "dropped": dropped,
    }

def _normalize_audio_url(url: str) -> str:
    """Chuyển link Google Drive 'xem' thành link tải trực tiếp."""
    m = re.search(r"drive\.google\.com/file/d/([^/]+)", url)
    if m:
        return f"https://drive.google.com/uc?export=download&id={m.group(1)}"
    m = re.search(r"drive\.google\.com/open\?id=([^&]+)", url)
    if m:
        return f"https://drive.google.com/uc?export=download&id={m.group(1)}"
    return url


def _build_multipart(fields: dict, file_field: str, filename: str, file_bytes: bytes, file_mime: str):
    """Tạo body multipart/form-data thủ công cho upload audio."""
    import uuid as _uuid
    boundary = "----IELTSOS" + _uuid.uuid4().hex
    pre = []
    for k, v in fields.items():
        pre.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n")
    head = "".join(pre).encode("utf-8")
    file_head = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; "
                 f"filename=\"{filename}\"\r\nContent-Type: {file_mime}\r\n\r\n").encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
    body = head + file_head + file_bytes + tail
    return body, boundary


def _fmt_ts(sec: float) -> str:
    """Giây -> 'm:ss' hoặc 'h:mm:ss' (khớp format mốc transcript docx gốc)."""
    s = max(0, int(sec))
    h, m, ss = s // 3600, (s % 3600) // 60, s % 60
    return f"{h}:{m:02d}:{ss:02d}" if h else f"{m}:{ss:02d}"


def _plan_audio_transcription_chunks(duration_seconds: Any, max_chunk_seconds: Any = WHISPER_CHUNK_SECONDS) -> List[Tuple[int, int]]:
    """Return contiguous source-time windows without hidden overlaps or gaps."""
    if isinstance(duration_seconds, bool) or isinstance(max_chunk_seconds, bool):
        raise ValueError("Audio duration and chunk length must be numeric")
    try:
        duration = int(float(duration_seconds))
        chunk_cap = int(float(max_chunk_seconds))
    except (TypeError, ValueError) as exc:
        raise ValueError("Audio duration and chunk length must be numeric") from exc
    if duration < 0 or chunk_cap < 1:
        raise ValueError("Audio duration must be non-negative and chunk length must be positive")
    return [(start, min(chunk_cap, duration - start)) for start in range(0, duration, chunk_cap)]


_MARKED_TRANSCRIPT_RANGE_RE = re.compile(r"\((\d{1,2}(?::\d{2}){1,2})\s*-\s*(\d{1,2}(?::\d{2}){1,2})\)")


def _marked_timestamp_seconds(value: str) -> int:
    units = [int(unit) for unit in value.split(":")]
    if len(units) == 2:
        return units[0] * 60 + units[1]
    if len(units) == 3:
        return units[0] * 3600 + units[1] * 60 + units[2]
    raise ValueError("Invalid transcript timestamp")


def _shift_marked_transcript(text: str, offset_seconds: Any = 0) -> str:
    """Offset only real Whisper range markers after deterministic chunking."""
    if isinstance(offset_seconds, bool):
        raise ValueError("Transcript offset must be numeric")
    try:
        offset = int(float(offset_seconds))
    except (TypeError, ValueError) as exc:
        raise ValueError("Transcript offset must be numeric") from exc
    if not offset:
        return str(text or "")

    def replace(match):
        return f"({_fmt_ts(_marked_timestamp_seconds(match.group(1)) + offset)} - {_fmt_ts(_marked_timestamp_seconds(match.group(2)) + offset)})"

    return _MARKED_TRANSCRIPT_RANGE_RE.sub(replace, str(text or ""))


def _segments_to_marked_transcript(segments, block_sec: float = 5.0) -> str:
    """Ghép segment Whisper (verbose_json) thành transcript CÓ MỐC THỜI GIAN TUYỆT ĐỐI:
    (m:ss - m:ss)\\ntext... — mốc lấy thẳng từ máy, không phải AI đoán."""
    blocks = []
    cur_start, cur_end, cur_texts = None, None, []
    for seg in segments or []:
        try:
            st, en = float(seg.get("start", 0)), float(seg.get("end", 0))
        except Exception:
            continue
        txt = str(seg.get("text", "") or "").strip()
        if not txt:
            continue
        if cur_start is None:
            cur_start, cur_end, cur_texts = st, en, [txt]
        elif (en - cur_start) > block_sec:
            blocks.append((cur_start, cur_end, " ".join(cur_texts)))
            cur_start, cur_end, cur_texts = st, en, [txt]
        else:
            cur_end = en
            cur_texts.append(txt)
    if cur_start is not None:
        blocks.append((cur_start, cur_end, " ".join(cur_texts)))
    return "\n\n".join(f"({_fmt_ts(a)} - {_fmt_ts(b)})\n{t}" for a, b, t in blocks)


def _groq_transcribe_once(api_key: str, raw: bytes, mime: str, model: str, timeout_s: float = 170):
    import json as _json
    import urllib.request as _urlreq
    import urllib.error as _urlerr
    body, boundary = _build_multipart(
        {"model": model, "response_format": "verbose_json", "language": "en", "temperature": "0"},
        "file", "audio.mp3", raw, mime,
    )
    try:
        req = _urlreq.Request(
            "https://api.groq.com/openai/v1/audio/transcriptions", data=body, method="POST",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
                "Accept": "application/json",
            },
        )
        with _urlreq.urlopen(req, timeout=max(1, float(timeout_s))) as r:
            raw_resp = r.read().decode("utf-8").strip()
        try:
            parsed = _json.loads(raw_resp)
            segs = parsed.get("segments") or []
            text = _segments_to_marked_transcript(segs) if segs else str(parsed.get("text", "") or "").strip()
        except Exception:
            text = raw_resp
        return (text, "") if text else ("", "EMPTY")
    except _urlerr.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8")[:300]
        except Exception:
            pass
        if e.code == 429:
            return "", "RATE_LIMIT"
        if e.code in (401, 403):
            return "", "AUTH"
        return "", f"Lỗi Groq {e.code}: {detail}"
    except Exception as e:
        return "", f"Lỗi chép lời Groq: {e}"


def _gemini_transcribe_once(api_key: str, raw: bytes, mime: str, model: str, timeout_s: float = 170):
    import json as _json
    import urllib.request as _urlreq
    import urllib.error as _urlerr
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    body = {
        "contents": [{
            "role": "user",
            "parts": [
                {"text": "Transcribe this IELTS Listening audio in English. Return only the transcript text, no commentary."},
                {"inlineData": {"mimeType": mime, "data": base64.b64encode(raw).decode("ascii")}},
            ],
        }],
        "generationConfig": {"maxOutputTokens": 8192, "temperature": 0},
    }
    if "2.5" in model:
        body["generationConfig"]["thinkingConfig"] = {"thinkingBudget": 0}
    try:
        req = _urlreq.Request(url, data=_json.dumps(body).encode("utf-8"), method="POST",
                              headers={"Content-Type": "application/json", "Accept": "application/json"})
        with _urlreq.urlopen(req, timeout=max(1, float(timeout_s))) as resp:
            data = _json.loads(resp.read().decode("utf-8"))
        candidates = data.get("candidates") or []
        if candidates and str(candidates[0].get("finishReason") or "").upper() in {"MAX_TOKENS", "LENGTH"}:
            return "", "PROVIDER_TRUNCATED_OUTPUT"
        parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
        text = "".join(part.get("text", "") for part in parts).strip()
        return (text, "") if text else ("", "EMPTY")
    except _urlerr.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8")[:300]
        except Exception:
            pass
        if e.code == 429:
            return "", "RATE_LIMIT"
        if e.code in (401, 403):
            return "", "AUTH"
        return "", f"Lỗi Gemini {e.code}: {detail}"
    except Exception as e:
        return "", f"Lỗi chép lời Gemini: {e}"


def _transcribe_audio_bytes(raw: bytes, mime: str, lang: str, *, timeout_s: float = 170,
                            max_provider_attempts: Optional[int] = None) -> Tuple[str, str, bool]:
    """Use bounded provider attempts for one already-validated local audio payload."""
    groq_keys = _rotated_api_keys("groq_whisper", _api_key_pool("GROQ_API_KEY"))
    gemini_keys = _rotated_api_keys("gemini_audio", _api_key_pool("GEMINI_API_KEY", "GOOGLE_API_KEY"))
    if not (groq_keys or gemini_keys):
        return "", "TRANSCRIPTION_PROVIDER_NOT_CONFIGURED", False
    if max_provider_attempts is not None:
        attempts = max(1, int(max_provider_attempts))
        groq_keys = groq_keys[:attempts]
        gemini_keys = gemini_keys[:attempts]

    model = os.environ.get("GROQ_WHISPER_MODEL", "whisper-large-v3-turbo")
    text = ""
    last_err = ""
    any_rate = False
    for key in groq_keys:
        text, err = _groq_transcribe_once(key, raw, mime, model, timeout_s=timeout_s)
        if text:
            return text, "", any_rate
        last_err = err
        if err == "RATE_LIMIT":
            any_rate = True

    # Gemini is an explicit bounded fallback. It can return a plain transcript
    # (without Whisper ranges), so Groq remains the timestamp source of record.
    gemini_models = list(dict.fromkeys([
        os.environ.get("GEMINI_TRANSCRIBE_MODEL") or os.environ.get("GEMINI_MODEL", "gemini-3-flash-preview"),
        "gemini-3-flash-preview",
    ]))
    for key in gemini_keys:
        for gem_model in gemini_models:
            text, err = _gemini_transcribe_once(key, raw, mime, gem_model, timeout_s=timeout_s)
            if text:
                return text, "", any_rate
            last_err = err
            if err == "RATE_LIMIT":
                any_rate = True
                break
            if err == "AUTH":
                break
    return "", last_err or "EMPTY", any_rate


def _storage_error_is_not_found(exc: Exception) -> bool:
    detail = str(exc or "").casefold()
    name = exc.__class__.__name__.casefold()
    return "notfound" in name or "not found" in detail or "404" in detail


def _load_managed_audio_blob(source: Dict[str, str]) -> Tuple[Any, Dict[str, Any]]:
    """Re-validate the opaque proxy token against the actual private Storage object."""
    blob = _firebase_audio_bucket().blob(source["storage_path"])
    try:
        blob.reload()
    except Exception as exc:
        if _storage_error_is_not_found(exc):
            raise FileNotFoundError(source["storage_path"]) from exc
        raise
    byte_size = int(getattr(blob, "size", 0) or 0)
    metadata = dict(getattr(blob, "metadata", None) or {})
    issued_tokens = {item.strip() for item in str(metadata.get("firebaseStorageDownloadTokens") or "").split(",") if item.strip()}
    if source["token"] not in issued_tokens:
        raise PermissionError("Managed audio token is no longer valid")
    verified = _validate_audio_upload_metadata(source["filename"], getattr(blob, "content_type", None), byte_size)
    return blob, verified


def _external_audio_mime(audio_url: str, response_mime: Any) -> str:
    mime = _canonical_audio_content_type(response_mime)
    suffix = Path(urllib.parse.urlparse(audio_url).path).suffix.lower()
    inferred = _AUDIO_UPLOAD_CONTENT_TYPES.get(suffix)
    if mime in set(_AUDIO_UPLOAD_CONTENT_TYPES.values()):
        return mime
    if inferred:
        return inferred
    if "octet" in mime or not mime or any(token in mime for token in ("audio", "mpeg", "ogg", "wav", "mp4", "m4a", "webm")):
        return "audio/mpeg"
    return ""


def _audio_suffix_for_mime(mime: str) -> str:
    m = str(mime or "").lower()
    if "mpeg" in m or "mp3" in m:
        return ".mp3"
    if "wav" in m:
        return ".wav"
    if "ogg" in m:
        return ".ogg"
    if "mp4" in m or "m4a" in m or "aac" in m:
        return ".m4a"
    if "flac" in m:
        return ".flac"
    if "webm" in m:
        return ".webm"
    return ".mp3"


def _download_external_audio_to_file(audio_url: Any, destination_path: str) -> Tuple[int, str, str]:
    """Download an external audio URL into a local file in 64 KB chunks, allowing up to 384 MB."""
    raw_url = str(audio_url or "").strip()
    if not raw_url or len(raw_url) > 4096:
        return 0, "", "AUDIO_URL_REQUIRED"
    download_url = _normalize_audio_url(raw_url)
    parsed = urllib.parse.urlparse(download_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return 0, "", "EXTERNAL_AUDIO_DOWNLOAD_FAILED"
    try:
        request = urllib.request.Request(download_url, headers={"User-Agent": "Mozilla/5.0"})
        with _open_safe_external_url(request, timeout=EXTERNAL_AUDIO_DOWNLOAD_TIMEOUT_SECONDS) as response:
            content_length = str(response.headers.get("Content-Length") or "").strip()
            if content_length.isdigit() and int(content_length) > MAX_AUDIO_TRANSCRIPTION_SOURCE_BYTES:
                return 0, "", "AUDIO_SOURCE_TOO_LARGE"
            mime = _external_audio_mime(download_url, response.headers.get("Content-Type"))
            total_bytes = 0
            with open(destination_path, "wb") as out_f:
                while chunk := response.read(64 * 1024):
                    total_bytes += len(chunk)
                    if total_bytes > MAX_AUDIO_TRANSCRIPTION_SOURCE_BYTES:
                        return 0, "", "AUDIO_SOURCE_TOO_LARGE"
                    out_f.write(chunk)
        if total_bytes == 0:
            return 0, "", "EXTERNAL_AUDIO_DOWNLOAD_FAILED"
        return total_bytes, mime or "audio/mpeg", ""
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", None)
        if isinstance(reason, (TimeoutError, socket.timeout)) or "timed out" in _redact_exception(exc).casefold():
            return 0, "", "EXTERNAL_AUDIO_TIMEOUT"
        return 0, "", "EXTERNAL_AUDIO_DOWNLOAD_FAILED"
    except (TimeoutError, socket.timeout):
        return 0, "", "EXTERNAL_AUDIO_TIMEOUT"
    except Exception as exc:
        if "timed out" in _redact_exception(exc).casefold():
            return 0, "", "EXTERNAL_AUDIO_TIMEOUT"
        return 0, "", "EXTERNAL_AUDIO_DOWNLOAD_FAILED"


def _download_external_audio_bytes(audio_url: Any) -> Tuple[bytes, str, str]:
    raw_url = str(audio_url or "").strip()
    if not raw_url or len(raw_url) > 4096:
        return b"", "", "AUDIO_URL_REQUIRED"
    download_url = _normalize_audio_url(raw_url)
    parsed = urllib.parse.urlparse(download_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return b"", "", "EXTERNAL_AUDIO_DOWNLOAD_FAILED"
    try:
        request = urllib.request.Request(download_url, headers={"User-Agent": "Mozilla/5.0"})
        with _open_safe_external_url(request, timeout=EXTERNAL_AUDIO_DOWNLOAD_TIMEOUT_SECONDS) as response:
            content_length = str(response.headers.get("Content-Length") or "").strip()
            if content_length.isdigit() and int(content_length) > MAX_WHISPER_TRANSCRIPTION_BYTES:
                return b"", "", "AUDIO_SOURCE_TOO_LARGE"
            raw = response.read(MAX_WHISPER_TRANSCRIPTION_BYTES + 1)
            if len(raw) > MAX_WHISPER_TRANSCRIPTION_BYTES:
                return b"", "", "AUDIO_SOURCE_TOO_LARGE"
            mime = _external_audio_mime(download_url, response.headers.get("Content-Type"))
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", None)
        if isinstance(reason, (TimeoutError, socket.timeout)) or "timed out" in _redact_exception(exc).casefold():
            return b"", "", "EXTERNAL_AUDIO_TIMEOUT"
        return b"", "", "EXTERNAL_AUDIO_DOWNLOAD_FAILED"
    except (TimeoutError, socket.timeout):
        return b"", "", "EXTERNAL_AUDIO_TIMEOUT"
    except Exception as exc:
        if "timed out" in _redact_exception(exc).casefold():
            return b"", "", "EXTERNAL_AUDIO_TIMEOUT"
        return b"", "", "EXTERNAL_AUDIO_DOWNLOAD_FAILED"
    if not raw:
        return b"", "", "EXTERNAL_AUDIO_DOWNLOAD_FAILED"
    if not mime:
        return b"", "", "EXTERNAL_AUDIO_DOWNLOAD_FAILED"
    return raw, mime, ""


def _find_ffmpeg_binary() -> Optional[str]:
    configured = os.environ.get("FFMPEG_BINARY", "").strip()
    if configured and os.path.isfile(configured):
        return configured
    system_binary = shutil.which("ffmpeg")
    if system_binary:
        return system_binary
    try:
        import imageio_ffmpeg  # Bundled in api/requirements.txt for Vercel's Python runtime.
        bundled = imageio_ffmpeg.get_ffmpeg_exe()
        return bundled if bundled and os.path.isfile(bundled) else None
    except Exception:
        return None


def _find_ffprobe_binary(ffmpeg_binary: str) -> Optional[str]:
    configured = os.environ.get("FFPROBE_BINARY", "").strip()
    if configured and os.path.isfile(configured):
        return configured
    sibling = Path(ffmpeg_binary).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
    if sibling.is_file():
        return str(sibling)
    return shutil.which("ffprobe")


def _probe_audio_duration_seconds(source_path: str, ffmpeg_binary: str) -> int:
    ffprobe_binary = _find_ffprobe_binary(ffmpeg_binary)
    if ffprobe_binary:
        completed = subprocess.run(
            [ffprobe_binary, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", source_path],
            check=False,
            capture_output=True,
            text=True,
            timeout=25,
        )
        duration_text = str(completed.stdout or "").strip() if completed.returncode == 0 else ""
    else:
        # imageio-ffmpeg intentionally bundles only ffmpeg. Its `-i` probe exits
        # non-zero after printing metadata, so parse just the authoritative
        # Duration field without treating that exit status as a conversion error.
        completed = subprocess.run(
            [ffmpeg_binary, "-hide_banner", "-i", source_path],
            check=False,
            capture_output=True,
            text=True,
            timeout=25,
        )
        match = re.search(r"Duration:\s*(\d{2}:\d{2}:\d{2}(?:\.\d+)?)", str(completed.stderr or ""))
        duration_text = match.group(1) if match else ""
    try:
        if ":" in duration_text:
            hours, minutes, seconds = duration_text.split(":", 2)
            duration = int(float(hours) * 3600 + float(minutes) * 60 + float(seconds))
        else:
            duration = int(float(duration_text))
    except (TypeError, ValueError) as exc:
        raise RuntimeError("AUDIO_DURATION_UNAVAILABLE") from exc
    if duration < 1:
        raise RuntimeError("AUDIO_DURATION_UNAVAILABLE")
    return duration


def _transcode_whisper_chunk(ffmpeg_binary: str, source_path: str, start_seconds: int,
                             duration_seconds: int, destination_path: str) -> bytes:
    completed = subprocess.run(
        [
            ffmpeg_binary, "-hide_banner", "-loglevel", "error", "-nostdin",
            "-ss", str(start_seconds), "-t", str(duration_seconds), "-i", source_path,
            "-vn", "-sn", "-dn", "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "48k",
            "-f", "mp3", "-y", destination_path,
        ],
        check=False,
        capture_output=True,
        timeout=120,
    )
    if completed.returncode != 0 or not os.path.isfile(destination_path):
        completed = subprocess.run(
            [
                ffmpeg_binary, "-hide_banner", "-loglevel", "error", "-nostdin",
                "-ss", str(start_seconds), "-t", str(duration_seconds), "-i", source_path,
                "-vn", "-sn", "-dn", "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "48k",
                "-f", "mp3", "-y", destination_path,
            ],
            check=False,
            capture_output=True,
            timeout=120,
        )
    if completed.returncode != 0 or not os.path.isfile(destination_path):
        raise RuntimeError("AUDIO_CHUNK_TRANSCODE_FAILED")
    with open(destination_path, "rb") as handle:
        raw = handle.read(MAX_WHISPER_TRANSCRIPTION_BYTES + 1)
    if not raw or len(raw) > MAX_WHISPER_TRANSCRIPTION_BYTES:
        raise RuntimeError("AUDIO_CHUNK_EXCEEDS_WHISPER_LIMIT")
    return raw


def _gemini_file_api_request(api_key: str, method: str, path: str, body: Optional[bytes] = None,
                             headers: Optional[Dict[str, str]] = None, timeout_s: float = 90):
    connection = http.client.HTTPSConnection("generativelanguage.googleapis.com", timeout=max(1, float(timeout_s)))
    request_headers = {"x-goog-api-key": api_key, "Accept": "application/json", **(headers or {})}
    try:
        connection.request(method, path, body=body, headers=request_headers)
        response = connection.getresponse()
        raw = response.read()
        return response.status, {str(key).lower(): value for key, value in response.getheaders()}, raw
    finally:
        connection.close()


def _gemini_file_upload_and_transcribe_once(api_key: str, source_path: str, verified: Dict[str, Any]) -> Tuple[str, str]:
    """Use Gemini's temporary File API for a verified large Storage object.

    It is intentionally server-to-server, bounded by the source size policy,
    and deletes the temporary Gemini file in a finally block. This is the
    production fallback when a serverless image does not bundle FFmpeg.
    """
    byte_size = int(verified["size"])
    mime = str(verified["content_type"])
    display_name = str(verified["filename"])
    metadata = json.dumps({"file": {"display_name": display_name}}).encode("utf-8")
    start_path = "/upload/v1beta/files"
    try:
        status_code, headers, raw = _gemini_file_api_request(
            api_key,
            "POST",
            start_path,
            body=metadata,
            headers={
                "Content-Type": "application/json",
                "X-Goog-Upload-Protocol": "resumable",
                "X-Goog-Upload-Command": "start",
                "X-Goog-Upload-Header-Content-Length": str(byte_size),
                "X-Goog-Upload-Header-Content-Type": mime,
            },
            timeout_s=45,
        )
        upload_url = headers.get("x-goog-upload-url")
        if status_code not in {200, 201} or not upload_url:
            return "", "GEMINI_FILE_UPLOAD_START_FAILED"
        parsed = urllib.parse.urlparse(upload_url)
        if parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.endswith("googleapis.com"):
            return "", "GEMINI_FILE_UPLOAD_URL_INVALID"

        target = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        connection = http.client.HTTPSConnection(parsed.hostname, parsed.port or 443, timeout=120)
        try:
            connection.putrequest("POST", target)
            connection.putheader("Content-Length", str(byte_size))
            connection.putheader("X-Goog-Upload-Offset", "0")
            connection.putheader("X-Goog-Upload-Command", "upload, finalize")
            connection.putheader("Content-Type", mime)
            connection.endheaders()
            with open(source_path, "rb") as handle:
                while chunk := handle.read(256 * 1024):
                    connection.send(chunk)
            response = connection.getresponse()
            uploaded_raw = response.read()
            if response.status not in {200, 201}:
                return "", "GEMINI_FILE_UPLOAD_FAILED"
        finally:
            connection.close()
        uploaded = json.loads(uploaded_raw.decode("utf-8"))
        file_record = uploaded.get("file") if isinstance(uploaded, dict) else None
        file_name = str((file_record or {}).get("name") or "")
        file_uri = str((file_record or {}).get("uri") or "")
        if not re.fullmatch(r"files/[a-z0-9-]{1,40}", file_name) or not file_uri:
            return "", "GEMINI_FILE_UPLOAD_RESPONSE_INVALID"
        try:
            # Audio processing can briefly remain PROCESSING after finalization.
            for _attempt in range(10):
                state_status, _state_headers, state_raw = _gemini_file_api_request(api_key, "GET", f"/v1beta/{file_name}", timeout_s=25)
                if state_status != 200:
                    return "", "GEMINI_FILE_STATE_UNAVAILABLE"
                state_doc = json.loads(state_raw.decode("utf-8"))
                state = str((state_doc.get("state") or "")).upper()
                if state in {"ACTIVE", ""}:
                    file_uri = str(state_doc.get("uri") or file_uri)
                    break
                if state == "FAILED":
                    return "", "GEMINI_FILE_PROCESSING_FAILED"
                time.sleep(1)
            else:
                return "", "GEMINI_FILE_PROCESSING_TIMEOUT"

            model = os.environ.get("GEMINI_FILE_TRANSCRIBE_MODEL") or os.environ.get("GEMINI_TRANSCRIBE_MODEL") or os.environ.get("GEMINI_MODEL", "gemini-3-flash-preview")
            prompt = (
                "Transcribe this IELTS Listening recording in English. Return only the spoken transcript, "
                "without headings, commentary, answer keys, or invented timestamps."
            )
            request_body = json.dumps({
                "contents": [{"role": "user", "parts": [
                    {"text": prompt},
                    {"file_data": {"mime_type": mime, "file_uri": file_uri}},
                ]}],
                "generationConfig": {"maxOutputTokens": 16384, "temperature": 0},
            }).encode("utf-8")
            generate_status, _generate_headers, generated_raw = _gemini_file_api_request(
                api_key,
                "POST",
                f"/v1beta/models/{urllib.parse.quote(model, safe='.-_')}:generateContent",
                body=request_body,
                headers={"Content-Type": "application/json"},
                timeout_s=150,
            )
            if generate_status != 200:
                return "", "GEMINI_FILE_TRANSCRIPTION_FAILED"
            generated = json.loads(generated_raw.decode("utf-8"))
            candidates = generated.get("candidates") or []
            if candidates and str(candidates[0].get("finishReason") or "").upper() in {"MAX_TOKENS", "LENGTH"}:
                return "", "GEMINI_FILE_TRANSCRIPT_TRUNCATED"
            parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
            transcript = "".join(str(part.get("text") or "") for part in parts if isinstance(part, dict)).strip()
            return (transcript, "") if transcript else ("", "EMPTY")
        finally:
            try:
                _gemini_file_api_request(api_key, "DELETE", f"/v1beta/{file_name}", timeout_s=20)
            except Exception:
                pass
    except (OSError, ValueError, json.JSONDecodeError, http.client.HTTPException, TimeoutError):
        return "", "GEMINI_FILE_TRANSCRIPTION_FAILED"


def _transcribe_large_audio_with_gemini_file(source_path: str, verified: Dict[str, Any]) -> Tuple[str, str, bool]:
    keys = _rotated_api_keys("gemini_file_audio", _api_key_pool("GEMINI_API_KEY", "GOOGLE_API_KEY"))[:2]
    if not keys:
        return "", "AUDIO_CHUNKER_UNAVAILABLE", False
    last_error = "GEMINI_FILE_TRANSCRIPTION_FAILED"
    for key in keys:
        text, error = _gemini_file_upload_and_transcribe_once(key, source_path, verified)
        if text:
            return text, "", False
        last_error = error or last_error
    return "", last_error, False


def _vertex_transcribe_audio_chunk(raw_chunk: bytes) -> Tuple[str, str]:
    """Transcribe an audio chunk using Vertex AI Gemini 2.5 Flash with timestamped format."""
    b64 = base64.b64encode(raw_chunk).decode("ascii")
    prompt = (
        "Transcribe this IELTS listening audio chunk accurately word for word. "
        "Group the transcript into sequential timestamped blocks in exact (mm:ss - mm:ss) format, for example:\n"
        "(00:00 - 00:25)\nSpoken transcript dialogue...\n"
        "Never invent content, never summarize, and do not use markdown code blocks or explanations."
    )
    contents = [{
        "role": "user",
        "parts": [
            {"text": prompt},
            {"inlineData": {"mimeType": "audio/mp3", "data": b64}}
        ]
    }]
    return _vertex_gemini_generate(
        contents,
        system_instruction="You are a professional IELTS listening audio transcriber.",
        model=os.environ.get("GEMINI_TRANSCRIBE_MODEL", "gemini-3-flash-preview"),
        temperature=0.1,
        max_output_tokens=4096,
        thinking_budget=0,
        timeout_s=60.0,
    )


def _transcribe_audio_file_chunks(source_path: str, verified: Dict[str, Any], lang: str) -> Tuple[str, str, bool]:
    """Transcode source audio file into compact 16kHz mono 48kbps MP3 chunks and transcribe via Whisper / Vertex AI."""
    source_size = int(verified["size"])
    if source_size > MAX_AUDIO_TRANSCRIPTION_SOURCE_BYTES:
        return "", "AUDIO_SOURCE_TOO_LARGE", False

    ffmpeg_binary = _find_ffmpeg_binary()
    if not ffmpeg_binary:
        return _transcribe_large_audio_with_gemini_file(source_path, verified)

    try:
        duration = _probe_audio_duration_seconds(source_path, ffmpeg_binary)
        if duration > MAX_AUDIO_TRANSCRIPTION_SECONDS:
            return "", "AUDIO_DURATION_EXCEEDS_LIMIT", False
        plan = _plan_audio_transcription_chunks(duration, WHISPER_CHUNK_SECONDS)
        if not plan or len(plan) > MAX_AUDIO_TRANSCRIPTION_CHUNKS:
            return "", "AUDIO_CHUNK_LIMIT_EXCEEDED", False
    except subprocess.TimeoutExpired:
        return _transcribe_large_audio_with_gemini_file(source_path, verified)
    except RuntimeError:
        return _transcribe_large_audio_with_gemini_file(source_path, verified)

    with tempfile.TemporaryDirectory(prefix="ielts-os-chunk-") as scratch:
        def run_chunk(index: int, start: int, length: int):
            destination = os.path.join(scratch, f"chunk-{index:03d}.mp3")
            try:
                raw = _transcode_whisper_chunk(ffmpeg_binary, source_path, start, length, destination)
                text, err, rate_limited = _transcribe_audio_bytes(
                    raw,
                    "audio/mpeg",
                    lang,
                    timeout_s=75,
                    max_provider_attempts=2,
                )
                if not text:
                    # Fallback to Vertex AI Gemini 2.5 Flash
                    v_text, v_err = _vertex_transcribe_audio_chunk(raw)
                    if v_text:
                        text = v_text
                        err = ""
                return index, _shift_marked_transcript(text, start) if text else "", err, rate_limited
            except subprocess.TimeoutExpired:
                return index, "", "AUDIO_CHUNK_TRANSCODE_TIMEOUT", False
            except RuntimeError as exc:
                return index, "", _redact_exception(exc), False
            except Exception:
                return index, "", "AUDIO_CHUNK_WORKER_FAILED", False
            finally:
                try:
                    os.remove(destination)
                except OSError:
                    pass

        outcomes: Dict[int, Tuple[str, str, bool]] = {}
        with ThreadPoolExecutor(max_workers=MAX_AUDIO_TRANSCRIPTION_WORKERS, thread_name_prefix="whisper-chunk") as executor:
            futures = [executor.submit(run_chunk, index, start, length) for index, (start, length) in enumerate(plan)]
            for future in as_completed(futures):
                index, text, err, rate_limited = future.result()
                outcomes[index] = (text, err, rate_limited)
        failures = [outcomes[index][1] for index in range(len(plan)) if not outcomes.get(index, ("", "MISSING", False))[0]]
        if failures:
            fallback_text, fallback_error, fallback_rate = _transcribe_large_audio_with_gemini_file(source_path, verified)
            if fallback_text:
                return fallback_text, "", fallback_rate
            return "", next((error for error in failures if error), fallback_error or "EMPTY"), any(result[2] for result in outcomes.values())
        return "\n\n".join(outcomes[index][0].strip() for index in range(len(plan)) if outcomes[index][0].strip()), "", any(result[2] for result in outcomes.values())


def _transcribe_managed_audio_chunks(blob, verified: Dict[str, Any], lang: str) -> Tuple[str, str, bool]:
    """Download only a verified Storage blob, transcode deterministic windows, and join in source order."""
    source_size = int(verified["size"])
    if source_size > MAX_AUDIO_TRANSCRIPTION_SOURCE_BYTES:
        return "", "AUDIO_SOURCE_TOO_LARGE", False
    with tempfile.TemporaryDirectory(prefix="ielts-os-transcribe-") as scratch:
        source_path = os.path.join(scratch, "source" + Path(verified["filename"]).suffix.lower())
        try:
            blob.download_to_filename(source_path, timeout=120)
        except Exception as exc:
            if _storage_error_is_not_found(exc):
                return "", "INTERNAL_AUDIO_NOT_FOUND", False
            return "", "FIREBASE_AUDIO_DOWNLOAD_FAILED", False
        if not os.path.isfile(source_path) or os.path.getsize(source_path) != source_size:
            return "", "AUDIO_SOURCE_DOWNLOAD_INCOMPLETE", False
        return _transcribe_audio_file_chunks(source_path, verified, lang)


def _transcribe_external_audio(audio_url: Any, lang: str) -> Tuple[str, str, bool]:
    """Download external audio in streaming chunks up to 384 MB and transcribe."""
    # Fast path for standard external audio (<= 25 MB)
    raw, mime, error = _download_external_audio_bytes(audio_url)
    if not error:
        return _transcribe_audio_bytes(raw, mime, lang)
    if error != "AUDIO_SOURCE_TOO_LARGE":
        return "", error, False

    # Large audio path (> 25 MB up to 384 MB)
    with tempfile.TemporaryDirectory(prefix="ielts-os-ext-transcribe-") as scratch:
        temp_audio_path = os.path.join(scratch, "external_audio.tmp")
        byte_count, mime, error = _download_external_audio_to_file(audio_url, temp_audio_path)
        if error:
            return "", error, False
        if byte_count <= MAX_WHISPER_TRANSCRIPTION_BYTES:
            with open(temp_audio_path, "rb") as f:
                raw = f.read()
            return _transcribe_audio_bytes(raw, mime, lang)
        verified = {
            "size": byte_count,
            "filename": "external_audio" + _audio_suffix_for_mime(mime),
            "content_type": mime,
        }
        return _transcribe_audio_file_chunks(temp_audio_path, verified, lang)


def _transcribe_managed_audio(source: Dict[str, str], lang: str) -> Tuple[str, str, bool]:
    blob, verified = _load_managed_audio_blob(source)
    if int(verified["size"]) <= MAX_WHISPER_TRANSCRIPTION_BYTES:
        try:
            raw = blob.download_as_bytes(timeout=75)
        except Exception as exc:
            if _storage_error_is_not_found(exc):
                return "", "INTERNAL_AUDIO_NOT_FOUND", False
            return "", "FIREBASE_AUDIO_DOWNLOAD_FAILED", False
        return _transcribe_audio_bytes(raw, verified["content_type"], lang)
    return _transcribe_managed_audio_chunks(blob, verified, lang)


def _transcribe_audio_source(audio_url: Any, lang: str) -> Tuple[str, str, bool]:
    """Resolve first-party managed audio locally; use HTTP only for genuine external URLs."""
    source = _managed_audio_source_from_url(audio_url)
    if source:
        try:
            return _transcribe_managed_audio(source, lang)
        except FileNotFoundError:
            return "", "INTERNAL_AUDIO_NOT_FOUND", False
        except PermissionError:
            return "", "INTERNAL_AUDIO_RESOLVE_FAILED", False
        except ValueError:
            return "", "INTERNAL_AUDIO_RESOLVE_FAILED", False
        except Exception as exc:
            if _storage_error_is_not_found(exc):
                return "", "INTERNAL_AUDIO_NOT_FOUND", False
            return "", "FIREBASE_AUDIO_DOWNLOAD_FAILED", False
    if _looks_like_internal_audio_route(audio_url):
        return "", "INTERNAL_AUDIO_RESOLVE_FAILED", False
    return _transcribe_external_audio(audio_url, lang)


_TS_MARKER_RE = re.compile(r"\((\d{1,2}):(\d{2})(?::(\d{2}))?\s*-\s*\d{1,2}:\d{2}(?::\d{2})?\)")
_TS_CITE_RE = re.compile(r"\s*\[(\d{1,2}):(\d{2})(?::(\d{2}))?\]")
_TS_RANGE_RE = re.compile(
    r"[\[(]\s*(\d{1,2}:\d{2}(?::\d{2})?)\s*(?:-|–|—|to)\s*\d{1,2}:\d{2}(?::\d{2})?\s*[\])]")
_TS_PAREN_CITE_RE = re.compile(r"\((\d{1,2}:\d{2}(?::\d{2})?)\)")
_TS_BLOCK_RE = re.compile(
    r"\((\d{1,2}):(\d{2})(?::(\d{2}))?\s*-\s*(\d{1,2}):(\d{2})(?::(\d{2}))?\)\s*\n?([\s\S]*?)(?=\n\s*\(\d{1,2}:\d{2}(?::\d{2})?\s*-|\Z)")
_PROCEDURAL_AUDIO_RE = re.compile(
    r"^(?:you\s+will\s+hear|first\s+you\s+have\s+some\s+time|now\s+you\s+have\s+some\s+time|"
    r"before\s+you\s+hear|look\s+at\s+questions?|read\s+questions?|turn\s+to\s+questions?)\b",
    re.I,
)


def _ts_to_sec(a: str, b: str, c) -> int:
    return (int(a) * 3600 + int(b) * 60 + int(c)) if c else (int(a) * 60 + int(b))


def _normalized_timestamp_text(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def _timestamped_transcript_blocks(context: str):
    """Return real, ordered transcript blocks; never manufacture a time position."""
    blocks = []
    for match in _TS_BLOCK_RE.finditer(context or ""):
        start = _ts_to_sec(match.group(1), match.group(2), match.group(3))
        raw = re.sub(r"\s+", " ", str(match.group(7) or "")).strip()
        if raw:
            blocks.append((start, raw, _normalized_timestamp_text(raw)))
    return blocks


def _timestamped_transcript_segments(context: str):
    """Return original Whisper ranges. Review controls may only seek these real ranges."""
    segments = []
    for match in _TS_BLOCK_RE.finditer(context or ""):
        start = _ts_to_sec(match.group(1), match.group(2), match.group(3))
        end = _ts_to_sec(match.group(4), match.group(5), match.group(6))
        raw = re.sub(r"\s+", " ", str(match.group(7) or "")).strip()
        if raw:
            segments.append({
                "start": start,
                "end": max(start, end),
                "raw": raw,
                "normalized": _normalized_timestamp_text(raw),
            })
    return segments


def _is_procedural_audio_block(raw: str) -> bool:
    """Ignore section directions: they never prove an answer to a review item."""
    return bool(_PROCEDURAL_AUDIO_RE.search(re.sub(r"\s+", " ", str(raw or "")).strip()))


def _evidence_transcript_blocks(context: str):
    """Use only spoken content, never the generic recorded test directions."""
    return [block for block in _timestamped_transcript_blocks(context) if not _is_procedural_audio_block(block[1])]


def _quoted_audio_anchor_seconds(context: str, explanation: str = ""):
    """Match a model's verbatim spoken quotation, never its paraphrase, to the transcript."""
    blocks = _evidence_transcript_blocks(context)
    if not blocks:
        return None
    quotes = []
    for quote in re.findall(r'["“]([^"”]{12,500})["”]', str(explanation or "")):
        normalized = _normalized_timestamp_text(quote)
        if len(normalized.split()) >= 3:
            quotes.append(normalized)
    for quote in sorted(set(quotes), key=len, reverse=True):
        exact = [start for start, _raw, normalized in blocks if quote in normalized]
        if len(exact) == 1:
            return exact[0]
        # Whisper can split one spoken sentence across neighbouring 5-second blocks.
        spanning = []
        for idx, (start, _raw, normalized) in enumerate(blocks[:-1]):
            if quote in (normalized + " " + blocks[idx + 1][2]):
                spanning.append(start)
        if len(spanning) == 1:
            return spanning[0]
    return None


def _answer_anchor_seconds(context: str, correct: str, answer_sequence=None, question_index=None):
    """Return only a transcript block that can be tied to the answer text and its listening order."""
    blocks = [(start, normalized) for start, _raw, normalized in _evidence_transcript_blocks(context)]
    if not blocks:
        return None

    candidates = {
        _normalized_timestamp_text(part)
        for part in re.split(r"\s*(?:/|;|\||\bor\b)\s*", str(correct or ""), flags=re.I)
    }
    candidates |= {re.sub(r"^(?:a|an|the)\s+", "", candidate) for candidate in candidates}
    candidates = {candidate for candidate in candidates if len(candidate) >= 3 and not candidate.isdigit()}
    for candidate in sorted(candidates, key=len, reverse=True):
        matches = [sec for sec, block in blocks if re.search(r"(?:^|\s)" + re.escape(candidate) + r"(?:\s|$)", block)]
        if len(matches) == 1:
            return matches[0]

    # When the same answer occurs more than once, use the ordered answer list from
    # the current listening part to select the first monotonic match for this item.
    # This prevents the model from choosing a later repeated occurrence.
    if isinstance(answer_sequence, list) and isinstance(question_index, int) and 0 <= question_index < len(answer_sequence):
        cursor = -1
        for idx, sequence_answer in enumerate(answer_sequence[:question_index + 1]):
            sequence_candidates = {
                _normalized_timestamp_text(part)
                for part in re.split(r"\s*(?:/|;|\||\bor\b)\s*", str(sequence_answer or ""), flags=re.I)
            }
            sequence_candidates = {candidate for candidate in sequence_candidates if len(candidate) >= 3 and not candidate.isdigit()}
            occurrences = [block_idx for block_idx, (_, block) in enumerate(blocks)
                           if any(re.search(r"(?:^|\s)" + re.escape(candidate) + r"(?:\s|$)", block)
                                  for candidate in sorted(sequence_candidates, key=len, reverse=True))]
            occurrences = [block_idx for block_idx in occurrences if block_idx > cursor]
            if not occurrences:
                continue
            cursor = occurrences[0]
            if idx == question_index:
                return blocks[cursor][0]
    return None


def _hint_anchor_seconds(context: str, hints: str = "", question_index=None, question_count=None):
    """Find the most relevant real transcript block for non-literal answers such as MCQ/matching."""
    blocks = [(start, normalized) for start, _raw, normalized in _evidence_transcript_blocks(context)]
    if not blocks:
        return None

    stop_words = {
        "about", "answer", "choose", "correct", "each", "following", "from", "have", "into", "most", "more", "option",
        "question", "that", "the", "their", "these", "this", "what", "which", "with", "would", "your"
    }
    hint_words = [word for word in re.findall(r"[a-z][a-z'-]{2,}", _normalized_timestamp_text(hints)) if word not in stop_words]
    if hint_words:
        unique_words = set(hint_words)
        scores = [(sum(1 for word in unique_words if re.search(r"(?:^|\s)" + re.escape(word) + r"(?:\s|$)", block)), sec)
                  for sec, block in blocks]
        best_score, best_sec = max(scores, key=lambda item: item[0])
        # One generic keyword is not evidence. Requiring two independent terms
        # prevents a later, merely related block from becoming a fake timestamp.
        if best_score >= min(2, len(unique_words)):
            return best_sec

    # Do not estimate from question order. A missing timestamp is honest; a wrong
    # one sends the learner to the wrong moment in the recording.
    return None


def _audio_evidence_excerpt(raw: str, correct: str = "", hints: str = "") -> str:
    """Return the smallest transcript sentence that proves a listening answer."""
    text = re.sub(r"\s+", " ", str(raw or "")).strip()
    if not text:
        return ""
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]
    if not sentences:
        return text[:700]

    stop_words = {
        "about", "answer", "choose", "correct", "each", "following", "from", "have", "into", "most", "more", "option",
        "question", "that", "the", "their", "these", "this", "what", "which", "with", "would", "your", "listening",
    }
    answer_terms = {
        _normalized_timestamp_text(part)
        for part in re.split(r"\s*(?:/|;|\||\bor\b)\s*", str(correct or ""), flags=re.I)
    }
    answer_terms = {term for term in answer_terms if len(term) >= 3 and not term.isdigit()}
    hint_terms = {
        word for word in re.findall(r"[a-z][a-z'-]{2,}", _normalized_timestamp_text(hints))
        if word not in stop_words
    }

    def _score(sentence: str):
        normalized = _normalized_timestamp_text(sentence)
        words = set(normalized.split())
        exact_answer = sum(1 for term in answer_terms if re.search(r"(?:^|\s)" + re.escape(term) + r"(?:\s|$)", normalized))
        return (exact_answer, len(words & hint_terms), -len(sentence))

    best = max(sentences, key=_score)
    exact_answer, hint_hits, _ = _score(best)
    # A generic adjacent sentence is not evidence. If no answer phrase or two
    # question-specific clues identify one sentence, retain the verified block.
    hint_threshold = 2 if len(hint_terms) >= 2 else (1 if hint_terms else 999)
    excerpt = best if exact_answer or hint_hits >= hint_threshold else text
    return excerpt[:700].rsplit(" ", 1)[0].strip() if len(excerpt) > 700 else excerpt


def _audio_evidence(context: str, correct: str = "", answer_sequence=None, question_index=None,
                    timestamp_hints: str = "", question_count=None, model_explanation: str = ""):
    """Resolve one verified transcript excerpt for the review UI's two evidence controls."""
    blocks = _evidence_transcript_blocks(context)
    if not blocks:
        return None
    anchor = _answer_anchor_seconds(context, correct, answer_sequence, question_index)
    if anchor is None:
        anchor = _quoted_audio_anchor_seconds(context, model_explanation)
    if anchor is None:
        anchor = _hint_anchor_seconds(context, timestamp_hints, question_index, question_count)
    if anchor is None:
        return None
    for start, raw, _normalized in blocks:
        if start == anchor:
            return {"timestamp": _fmt_ts(start), "quote": _audio_evidence_excerpt(raw, correct, timestamp_hints)}
    return None


def _audio_evidence_segments(context: str, correct: str = "", answer_sequence=None, question_index=None,
                             timestamp_hints: str = "", question_count=None, model_explanation: str = ""):
    """Produce the single strongest verified audio segment for one explanation.

    Every timestamp comes from a persisted Whisper marker. A block must either
    contain a unique answer anchor or match at least two specific item clues;
    this deliberately returns fewer controls rather than a plausible-but-wrong
    later timestamp.
    """
    segments = [segment for segment in _timestamped_transcript_segments(context)
                if not _is_procedural_audio_block(segment["raw"])]
    if not segments:
        return []

    anchor = _answer_anchor_seconds(context, correct, answer_sequence, question_index)
    if anchor is None:
        anchor = _quoted_audio_anchor_seconds(context, model_explanation)
    if anchor is None:
        anchor = _hint_anchor_seconds(context, timestamp_hints, question_index, question_count)

    stop_words = {
        "about", "answer", "choose", "correct", "each", "following", "from", "have", "into", "most", "more", "option",
        "question", "that", "the", "their", "these", "this", "what", "which", "with", "would", "your", "listening",
    }
    hint_words = {
        word for word in re.findall(r"[a-z][a-z'-]{2,}", _normalized_timestamp_text(timestamp_hints))
        if word not in stop_words
    }
    answer_terms = {
        _normalized_timestamp_text(part)
        for part in re.split(r"\s*(?:/|;|\||\bor\b)\s*", str(correct or ""), flags=re.I)
    }
    answer_terms = {term for term in answer_terms if len(term) >= 3 and not term.isdigit()}

    scored = []
    for segment in segments:
        normalized = segment["normalized"]
        exact_answer = sum(1 for term in answer_terms if re.search(r"(?:^|\s)" + re.escape(term) + r"(?:\s|$)", normalized))
        clue_hits = len(set(normalized.split()) & hint_words)
        is_anchor = anchor is not None and segment["start"] == anchor
        if not (is_anchor or exact_answer or clue_hits >= 2):
            continue
        role = "answer evidence" if (is_anchor or exact_answer) else "supporting context"
        scored.append((is_anchor, exact_answer, clue_hits, segment, role))

    scored.sort(key=lambda item: (not item[0], -item[1], -item[2], item[3]["start"]))
    chosen = []
    seen = set()
    for _is_anchor, _answer_hits, _clue_hits, segment, role in scored:
        if segment["start"] in seen:
            continue
        seen.add(segment["start"])
        chosen.append({
            "timestamp": _fmt_ts(segment["start"]),
            "endTimestamp": _fmt_ts(segment["end"]),
            "formattedRange": f"{_fmt_ts(segment['start'])} - {_fmt_ts(segment['end'])}",
            "quote": _audio_evidence_excerpt(segment["raw"], correct, timestamp_hints),
            "focusCue": "Exact answer cue" if role == "answer evidence" else "Supporting context",
            "role": role,
        })
        if len(chosen) == 1:
            break
    def _segment_start(item):
        units = [int(unit) for unit in str(item["timestamp"]).split(":")]
        return units[0] * 3600 + units[1] * 60 + units[2] if len(units) == 3 else units[0] * 60 + units[1]

    return sorted(chosen, key=_segment_start)


def _filter_fake_timestamps(answer: str, context: str, correct: str = "", lang: str = "vi", answer_sequence=None,
                            question_index=None, timestamp_hints: str = "", question_count=None) -> str:
    """Keep one real seek marker, including non-literal listening items such as MCQ and matching."""
    answer = _TS_RANGE_RE.sub(lambda m: "[" + m.group(1) + "]", answer or "")
    answer = _TS_PAREN_CITE_RE.sub(lambda m: "[" + m.group(1) + "]", answer)
    allowed = {_ts_to_sec(m.group(1), m.group(2), m.group(3)) for m in _TS_MARKER_RE.finditer(context or "")}
    if not allowed:
        return _TS_CITE_RE.sub("", answer)

    answer_anchor = _answer_anchor_seconds(context, correct, answer_sequence, question_index)
    if answer_anchor is None:
        # For MCQ/matching, question wording/options usually identify the spoken block
        # better than a generic model guess such as [0:00].
        answer_anchor = _hint_anchor_seconds(context, timestamp_hints, question_index, question_count)
    if answer_anchor is None:
        # A fabricated 0:00 is worse than no timestamp at all.
        return _TS_CITE_RE.sub("", answer)

    anchor = "[" + _fmt_ts(answer_anchor) + "]"
    if _TS_CITE_RE.search(answer):
        used_anchor = False
        def _replace_with_anchor(m):
            nonlocal used_anchor
            if used_anchor:
                return ""
            used_anchor = True
            token = m.group(0)
            leading_space = token[:len(token) - len(token.lstrip())]
            return leading_space + anchor
        return _TS_CITE_RE.sub(_replace_with_anchor, answer)
    return answer.rstrip() + ("\n\nListen again: " if lang == "en" else "\n\nNghe lại: ") + anchor


def _audio_transcription_error_message(code: str, lang: str) -> str:
    english = str(lang or "").lower().startswith("en")
    messages = {
        "AUDIO_URL_REQUIRED": (
            "This exam does not have an audio link yet.",
            "Đề này chưa có link audio.",
        ),
        "INTERNAL_AUDIO_NOT_FOUND": (
            "The uploaded IELTS OS audio file was not found in Storage. Re-upload the audio and retry.",
            "Không tìm thấy audio IELTS OS đã upload trong Storage. Hãy upload lại audio rồi thử lại.",
        ),
        "INTERNAL_AUDIO_RESOLVE_FAILED": (
            "This IELTS OS audio link is invalid or has expired. Re-upload the audio and retry.",
            "Link audio IELTS OS không hợp lệ hoặc đã hết hiệu lực. Hãy upload lại audio rồi thử lại.",
        ),
        "FIREBASE_AUDIO_DOWNLOAD_FAILED": (
            "The server could not read this uploaded audio directly from Storage. Retry safely.",
            "Server chưa đọc được audio đã upload trực tiếp từ Storage. Bạn có thể thử lại an toàn.",
        ),
        "EXTERNAL_AUDIO_TIMEOUT": (
            "The external audio URL took too long to respond. Upload the audio file directly instead.",
            "Link audio ngoài phản hồi quá lâu. Hãy upload file audio trực tiếp lên web.",
        ),
        "EXTERNAL_AUDIO_DOWNLOAD_FAILED": (
            "The external audio URL could not be downloaded. Check that it is a direct public audio file, or upload the file directly.",
            "Không tải được link audio ngoài. Hãy kiểm tra đó là file audio công khai trực tiếp, hoặc upload file lên web.",
        ),
        "TRANSCRIPTION_PROVIDER_NOT_CONFIGURED": (
            "The server has no transcription provider configured.",
            "Server chưa cấu hình nhà cung cấp chép lời.",
        ),
        "AUDIO_SOURCE_TOO_LARGE": (
            f"Audio exceeds the managed transcription limit ({MAX_AUDIO_TRANSCRIPTION_SOURCE_BYTES // (1024 * 1024)} MB).",
            f"Audio vượt giới hạn chép lời an toàn ({MAX_AUDIO_TRANSCRIPTION_SOURCE_BYTES // (1024 * 1024)} MB).",
        ),
        "AUDIO_DURATION_EXCEEDS_LIMIT": (
            f"Audio exceeds the managed transcription duration limit ({MAX_AUDIO_TRANSCRIPTION_SECONDS // 60} minutes). Split it into separate Listening parts.",
            f"Audio vượt giới hạn thời lượng chép lời an toàn ({MAX_AUDIO_TRANSCRIPTION_SECONDS // 60} phút). Hãy tách thành các phần Listening riêng.",
        ),
        "AUDIO_CHUNK_LIMIT_EXCEEDED": (
            "Audio needs too many transcription chunks. Split it into separate Listening parts.",
            "Audio cần quá nhiều đoạn chép lời. Hãy tách thành các phần Listening riêng.",
        ),
        "AUDIO_CHUNKER_UNAVAILABLE": (
            "Large-file transcription is temporarily unavailable because no server transcription path is configured.",
            "Chép lời file lớn đang tạm thời chưa khả dụng vì server chưa có đường xử lý phù hợp.",
        ),
        "AUDIO_SOURCE_DOWNLOAD_FAILED": (
            "The managed audio could not be read from Storage. Retry safely.",
            "Không thể đọc audio đã quản lý từ Storage. Bạn có thể thử lại an toàn.",
        ),
        "AUDIO_SOURCE_DOWNLOAD_INCOMPLETE": (
            "The managed audio download was incomplete. Retry safely.",
            "Tải audio từ Storage chưa đầy đủ. Bạn có thể thử lại an toàn.",
        ),
        "AUDIO_DURATION_UNAVAILABLE": (
            "The server could not read this audio duration. Re-upload a standard MP3, M4A, WAV, OGG, WebM, AAC, or FLAC file.",
            "Server không đọc được thời lượng audio. Hãy tải lại MP3, M4A, WAV, OGG, WebM, AAC hoặc FLAC chuẩn.",
        ),
        "GEMINI_FILE_TRANSCRIPTION_FAILED": (
            "The large-file transcription fallback did not complete. Retry safely.",
            "Đường dự phòng chép lời file lớn chưa hoàn tất. Bạn có thể thử lại an toàn.",
        ),
        "GEMINI_FILE_TRANSCRIPT_TRUNCATED": (
            "The large-file transcript would be incomplete. Split the recording into separate Listening parts and retry.",
            "Transcript file lớn sẽ bị thiếu. Hãy tách recording thành các phần Listening riêng rồi thử lại.",
        ),
        "PROVIDER_TRUNCATED_OUTPUT": (
            "The transcription provider would return an incomplete transcript. Split the recording and retry.",
            "Nhà cung cấp chép lời sẽ trả transcript thiếu. Hãy tách recording rồi thử lại.",
        ),
        "EMPTY": ("No spoken transcript was returned.", "Không nhận được lời thoại từ audio."),
    }
    selected = messages.get(str(code or ""))
    if selected:
        return selected[0] if english else selected[1]
    return "Transcription could not be completed. Retry safely." if english else "Không thể hoàn tất chép lời. Bạn có thể thử lại an toàn."


@app.post("/api/ai_transcribe")
async def ai_transcribe(request: Request, payload: Dict[str, Any] = Body(...)):
    """Transcribe uploaded IELTS OS audio directly from Storage, or a small public external URL."""
    _require_exam_manager(request)
    lang = (payload.get("lang") or "vi").lower()
    text, last_err, any_rate = await asyncio.to_thread(_transcribe_audio_source, payload.get("audioUrl"), lang)

    if text:
        return {"success": True, "transcript": text}
    if any_rate:
        return {"success": False, "error": _friendly_err("RATE_LIMIT", lang), "code": "RATE_LIMIT"}
    return {"success": False, "error": _audio_transcription_error_message(last_err, lang), "code": str(last_err or "EMPTY")}


@app.get("/api/exam-media/{asset_id}")
async def hosted_exam_media(asset_id: str):
    """Serve immutable content-addressed media from Firebase Storage, never a local path."""
    if not re.fullmatch(r"media_[a-f0-9]{24}", asset_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media asset not found.")
    try:
        store = _firebase_exam_generation_store()
        asset = await asyncio.to_thread(store.load_media, asset_id)
        blob_name = str((asset or {}).get("blob") or "")
        mime_type = str((asset or {}).get("mime_type") or "application/octet-stream")
        if not blob_name:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media asset not found.")
        raw = await asyncio.to_thread(store.download_blob, blob_name)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Managed media is unavailable.") from exc
    return StreamingResponse(io.BytesIO(raw), media_type=mime_type, headers={
        "Cache-Control": "public, max-age=31536000, s-maxage=31536000, immutable",
        "Accept-Ranges": "bytes",
        "X-Content-Type-Options": "nosniff",
    })


@app.get("/api/exam-generation/media/{media_key:path}")
async def hosted_exam_generation_media(media_key: str):
    """Serve immutable content-addressed media for exam generation with Edge CDN caching."""
    media_match = re.search(r"media_[a-f0-9]{24}", media_key)
    if not media_match:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media asset not found.")
    return await hosted_exam_media(media_match.group(0))


@app.get("/api/image_base64")
async def proxy_image_to_base64(url: str, request: Request = None):
    """Proxy and convert chart/visual images to base64 Data URLs, bypassing browser CORS restrictions for PDF generation."""
    _verify_api_request_guard(request, teacher_only=False, rate_bucket="image_base64", max_per_minute=60)
    clean_url = str(url or "").strip()
    if not clean_url:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A valid 'url' query parameter is required.")

    # If it is already a data URL, return immediately
    if clean_url.startswith("data:image/"):
        return {"dataUrl": clean_url}

    is_http = clean_url.startswith("http://") or clean_url.startswith("https://")
    is_media_path = clean_url.startswith("/api/exam-media/") or "/api/exam-media/" in clean_url
    if not is_http and not is_media_path:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="URL must start with http://, https://, or /api/exam-media/.",
        )

    # If it is an internal /api/exam-media/{asset_id} path, read directly from storage store
    media_match = re.search(r"media_[a-f0-9]{24}", clean_url)
    if media_match:
        asset_id = media_match.group(0)
        try:
            store = _firebase_exam_generation_store()
            asset = await asyncio.to_thread(store.load_media, asset_id)
            blob_name = str((asset or {}).get("blob") or "")
            mime_type = str((asset or {}).get("mime_type") or "image/png")
            if blob_name:
                raw = await asyncio.to_thread(store.download_blob, blob_name)
                b64 = base64.b64encode(raw).decode("ascii")
                return {"dataUrl": f"data:{mime_type};base64,{b64}"}
        except Exception as exc:
            print(f"[image_base64] Direct store read for {asset_id} failed: {exc}")

    # Fallback target URL for external HTTP/HTTPS or relative path
    target_url = clean_url
    if not is_http:
        target_url = f"https://ielts-os-sandy.vercel.app{clean_url if clean_url.startswith('/') else '/' + clean_url}"

    try:
        _validate_safe_external_url(target_url)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_redact_exception(exc)) from exc

    def _fetch_image(u: str) -> tuple[bytes, str]:
        req = urllib.request.Request(
            u,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
            },
        )
        with _open_safe_external_url(req, timeout=10) as resp:
            data = resp.read(25 * 1024 * 1024)
            ct = resp.headers.get("Content-Type", "")
            parsed_path = urllib.parse.urlparse(u).path.lower()
            mime = _detect_valid_image_mime(data, ct, parsed_path)
            if not mime:
                raise ValueError("Target URL did not return a valid image payload.")
            return data, mime

    try:
        raw_bytes, detected_mime = await asyncio.to_thread(_fetch_image, target_url)
        b64_str = base64.b64encode(raw_bytes).decode("ascii")
        return {"dataUrl": f"data:{detected_mime};base64,{b64_str}"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_redact_exception(exc),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to fetch image: {_redact_exception(exc)}",
        ) from exc


@app.post("/api/exams/bulk/mode")
async def bulk_exam_mode(request: Request, payload: Dict[str, Any] = Body(...)):
    actor = _require_exam_manager(request)
    exam_ids = payload.get("exam_ids") if isinstance(payload.get("exam_ids"), list) else []
    mode = str(payload.get("delivery_mode") or "").strip().lower()
    if not exam_ids or len(exam_ids) > 400 or mode not in {"exam", "practice"}:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Provide 1-400 exam_ids and delivery_mode exam or practice.")
    try:
        key = _safe_idempotency_key(payload.get("idempotency_key"))
        database = _firebase_admin_firestore_client()
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_redact_exception(exc)) from exc
    fingerprint = json.dumps({"action": "mode", "exam_ids": [str(item) for item in exam_ids], "mode": mode}, sort_keys=True)
    replay = _claim_bulk_operation(database, key, fingerprint, actor)
    if replay is not None:
        return {"success": True, "idempotent_replay": True, **replay}
    results = _apply_bulk_quiz_action(database, exam_ids, actor, "mode", mode)
    response = {"results": results, "succeeded": sum(1 for item in results if item["success"]), "failed": sum(1 for item in results if not item["success"])}
    _finish_bulk_operation(database, key, response)
    return {"success": True, **response}


@app.post("/api/exams/bulk/publish")
async def bulk_exam_publish(request: Request, payload: Dict[str, Any] = Body(...)):
    actor = _require_exam_manager(request)
    exam_ids = payload.get("exam_ids") if isinstance(payload.get("exam_ids"), list) else []
    publish = bool(payload.get("publish", True))
    if not exam_ids or len(exam_ids) > 400:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Provide 1-400 exam_ids.")
    try:
        key = _safe_idempotency_key(payload.get("idempotency_key"))
        database = _firebase_admin_firestore_client()
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_redact_exception(exc)) from exc
    action = "publish" if publish else "unpublish"
    fingerprint = json.dumps({"action": action, "exam_ids": [str(item) for item in exam_ids]}, sort_keys=True)
    replay = _claim_bulk_operation(database, key, fingerprint, actor)
    if replay is not None:
        return {"success": True, "idempotent_replay": True, **replay}
    results = _apply_bulk_quiz_action(database, exam_ids, actor, action)
    response = {"results": results, "succeeded": sum(1 for item in results if item["success"]), "failed": sum(1 for item in results if not item["success"])}
    _finish_bulk_operation(database, key, response)
    return {"success": True, **response}


@app.get("/api/maintenance/cleanup_attempts")
async def cleanup_expired_attempts(request: Request):
    """Vercel Cron target: compact expired attempts without exposing a public delete API."""
    cron_secret = os.environ.get("CRON_SECRET", "")
    supplied = str(request.headers.get("Authorization") or "")
    expected = f"Bearer {cron_secret}"
    if not cron_secret or not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized maintenance request")

    try:
        database = _firebase_admin_firestore_client()
        workspace = database.collection("ielts_workspace").document("trung_linh_data")
        now_epoch = int(time.time() * 1000)
        def clean_attempts(transaction):
            snapshot = workspace.get(transaction=transaction)
            if not snapshot.exists:
                return None
            payload = snapshot.to_dict() or {}
            results = payload.get("quizResults") if isinstance(payload.get("quizResults"), list) else []
            retained = [result for result in results if not isinstance(result, dict) or not _attempt_is_expired(result, now_epoch)]
            deleted_attempts = len(results) - len(retained)
            if deleted_attempts:
                transaction.update(workspace, {"quizResults": retained})
            return deleted_attempts

        deleted_attempts = _run_firestore_transaction(database, clean_attempts)
        if deleted_attempts is None:
            return {"success": True, "deletedAttempts": 0, "deletedDrafts": 0, "workspace": "missing"}

        expired_drafts = list(workspace.collection("writingDrafts").where("expiresAt", "<=", now_epoch).stream())
        deleted_drafts = 0
        for offset in range(0, len(expired_drafts), 400):
            batch = database.batch()
            for draft in expired_drafts[offset:offset + 400]:
                batch.delete(draft.reference)
                deleted_drafts += 1
            batch.commit()
        return {
            "success": True,
            "deletedAttempts": deleted_attempts,
            "deletedDrafts": deleted_drafts,
            "checkedAt": now_epoch,
        }
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_redact_exception(exc)) from exc


@app.get("/api/health")
async def health_check():
    return {"status": "ok", "timestamp": time.time()}


@app.get("/api/student/bootstrap")
async def student_bootstrap_route(request: Request):
    """Read the authenticated student's view and current published exam metadata."""
    identity = _verify_api_request_guard(request, rate_bucket="student_bootstrap", max_per_minute=60)
    try:
        return await asyncio.to_thread(student_bootstrap, _firebase_admin_firestore_client(), identity["uid"])
    except StudentViewNotReady as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def _run_student_command(request: Request, payload: Dict[str, Any], operation, *, transactional=True):
    identity = _verify_api_request_guard(request, rate_bucket="student_command", max_per_minute=60)
    try:
        args = (_firebase_admin_firestore_client(), identity["uid"], payload)
        if transactional:
            args += (_run_firestore_transaction,)
        return await asyncio.to_thread(operation, *args)
    except student_commands.StudentCommandError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@app.post("/api/student/attempts/start")
async def student_attempt_start(request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, payload, student_commands.start_attempt)


@app.post("/api/student/exams/{exam_id}/content")
async def student_exam_content(exam_id: str, request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, {**payload, "examId": exam_id},
                                      student_commands.read_exam_content, transactional=False)


@app.put("/api/student/attempts/{attempt_id}/draft")
async def student_attempt_draft(attempt_id: str, request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, {**payload, "attemptId": attempt_id}, student_commands.autosave_attempt)


@app.post("/api/student/attempts/{attempt_id}/submit")
async def student_attempt_submit(attempt_id: str, request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, {**payload, "attemptId": attempt_id}, student_commands.submit_attempt)


@app.get("/api/student/attempts/{attempt_id}/review")
async def student_attempt_review(attempt_id: str, request: Request):
    return await _run_student_command(request, {"attemptId": attempt_id}, student_commands.review_attempt, transactional=False)


@app.post("/api/student/rewards/daily")
async def student_reward_daily(request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, payload, student_rewards.claim_daily)


@app.post("/api/student/rewards/notifications/ack")
async def student_notification_ack(request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, payload, student_rewards.acknowledge_notification)


@app.post("/api/student/rewards/purchase")
async def student_reward_purchase(request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, payload, student_rewards.purchase_reward)


@app.post("/api/student/rewards/equip")
async def student_reward_equip(request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, payload, student_rewards.equip_reward)


@app.post("/api/student/rewards/use")
async def student_reward_use(request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, payload, student_rewards.use_reward)


@app.post("/api/student/rewards/vocabulary")
async def student_reward_vocabulary(request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, payload, student_rewards.award_vocabulary)


@app.post("/api/student/rewards/review")
async def student_reward_review(request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, payload, student_rewards.claim_review_reward)


@app.post("/api/student/rewards/gacha")
async def student_reward_gacha(request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, payload, student_rewards.spin_gacha)


@app.post("/api/student/rewards/vocab-game")
async def student_reward_vocab_game(request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, payload, student_rewards.award_vocab_game)


@app.post("/api/student/rewards/notifications/ack-all")
async def student_notification_ack_all(request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, payload, student_rewards.acknowledge_notifications_all)


@app.post("/api/student/profile/ack-debt")
async def student_profile_ack_debt(request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, payload, student_rewards.acknowledge_debt)


@app.post("/api/student/profile/session")
async def student_profile_session(request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, payload, student_rewards.update_session_presence)


@app.post("/api/student/profile/error-dna")
async def student_profile_error_dna(request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, payload, student_rewards.save_error_dna)


@app.post("/api/student/quest/start")
async def student_quest_start(request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, payload, student_quest.start_quest_node)


@app.post("/api/student/quest/complete")
async def student_quest_complete(request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, payload, student_quest.complete_quest_node)


@app.post("/api/student/packages/start")
async def student_package_start(request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, payload, student_quest.start_package_attempt)


@app.post("/api/student/arena/heartbeat")
async def student_arena_heartbeat(request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, payload, student_quest.arena_heartbeat)


@app.post("/api/student/arena/stop")
async def student_arena_stop(request: Request, payload: Dict[str, Any] = Body(...)):
    return await _run_student_command(request, payload, student_quest.arena_stop)


class _BoundFirebaseAuthClient:
    def __init__(self, app_instance):
        self._app = app_instance

    def get_user(self, uid):
        return firebase_auth.get_user(uid, app=self._app)

    def get_user_by_email(self, email):
        return firebase_auth.get_user_by_email(email, app=self._app)


def _firebase_admin_auth_client():
    if not firebase_auth:
        raise RuntimeError("Firebase Auth support is unavailable.")
    return _BoundFirebaseAuthClient(_firebase_admin_app())


@app.post("/api/teacher/projections/refresh")
async def teacher_refresh_projections(request: Request):
    """Refresh per-UID student projections from the authoritative teacher workspace."""
    identity = _verify_api_request_guard(request, teacher_only=True, rate_bucket="teacher_projection_refresh", max_per_minute=20)
    try:
        invalidate_quiz_catalog_cache()
        return await asyncio.to_thread(
            student_projection_refresh.refresh_student_projections,
            _firebase_admin_firestore_client(),
            _firebase_admin_auth_client(),
            identity["uid"],
            include_exam_copies=False,
        )
    except student_projection_refresh.ProjectionRefreshError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
