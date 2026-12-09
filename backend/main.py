"""FastAPI application for Fine-Print & Dark-Pattern Shield."""

from contextlib import asynccontextmanager
import hashlib
import json
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from auditor import AuditServiceError, extract_text_from_pdf, run_audit
from models import AuditLog, get_db, init_db
from schemas import (
    AuditHistoryItem,
    AuditResponse,
    AuditResult,
    OutputLanguage,
    TextAuditRequest,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
MAX_PDF_BYTES = 15 * 1024 * 1024  # 15 MB


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize database tables on startup."""
    init_db()
    yield


app = FastAPI(
    title="Fine-Print & Dark-Pattern Shield API",
    version="1.0.0",
    description="AI consumer-protection auditor for checkout pages, T&Cs, and PDF contracts.",
    lifespan=lifespan,
)

# Permissive CORS for local Chrome extension + web dropzone usage
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def _compute_content_hash(
    text: str,
    language: str,
    prechecked_items: list[str] | None = None,
) -> str:
    """Compute a deterministic SHA-256 hash for exact-match audit caching."""
    normalized_text = " ".join(text.split())
    payload = {
        "text": normalized_text,
        "language": language,
        "prechecked": sorted(prechecked_items or []),
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _find_cached_audit(db: Session, content_hash: str) -> tuple[AuditLog, AuditResult] | None:
    """Return the most recent cached audit matching content_hash, if valid."""
    cached = (
        db.query(AuditLog)
        .filter(AuditLog.content_hash == content_hash)
        .order_by(AuditLog.id.desc())
        .first()
    )
    if not cached:
        return None
    try:
        result = AuditResult.model_validate(json.loads(cached.summary_json))
        return cached, result
    except Exception:
        return None


def _persist_audit(
    db: Session,
    result: AuditResult,
    source_type: str,
    source_label: str | None,
    language: str,
    content_hash: str | None = None,
) -> AuditLog:
    """Save an audit result to the database and return the created record."""
    record = AuditLog(
        source_type=source_type,
        source_label=source_label,
        language=language,
        content_hash=content_hash,
        risk_score=result.risk_score,
        risk_level=result.risk_level,
        headline=result.headline[:512],
        summary_json=result.model_dump_json(),
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def _to_audit_response(
    record: AuditLog,
    result: AuditResult,
    cached: bool = False,
) -> AuditResponse:
    """Combine persisted metadata with the validated AuditResult."""
    return AuditResponse(
        audit_id=record.id,
        source_type=record.source_type,
        source_label=record.source_label,
        language=record.language,
        cached=cached,
        created_at=record.created_at,
        **result.model_dump(),
    )


@app.get("/", include_in_schema=False)
async def serve_index():
    """Serve the single-page PDF Dropzone UI."""
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        return JSONResponse({"status": "ok", "message": "Static UI not found."})
    return FileResponse(str(index_path))


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    """Serve an inline SVG shield favicon for the Web Dropzone."""
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
        '<rect width="64" height="64" rx="14" fill="#4f46e5"/>'
        '<path d="M32 10l18 8v13c0 12-7.8 21.5-18 25-10.2-3.5-18-13-18-25V18l18-8z" fill="#ffffff"/>'
        '<path d="M25 32l5 5 10-10" fill="none" stroke="#4f46e5" stroke-width="4.5" stroke-linecap="round" stroke-linejoin="round"/>'
        "</svg>"
    )
    return Response(content=svg, media_type="image/svg+xml")


@app.get("/health")
async def health_check():
    """Simple health probe."""
    return {"status": "healthy"}


@app.post("/api/v1/audit/text", response_model=AuditResponse)
async def audit_text(payload: TextAuditRequest, db: Session = Depends(get_db)):
    """Audit raw text or extracted webpage DOM content + pre-checked inputs."""
    content_hash = _compute_content_hash(
        text=payload.text,
        language=payload.language,
        prechecked_items=payload.prechecked_items,
    )
    cached_hit = _find_cached_audit(db=db, content_hash=content_hash)
    if cached_hit:
        record, result = cached_hit
        return _to_audit_response(record, result, cached=True)

    try:
        result = run_audit(
            text=payload.text,
            language=payload.language,
            prechecked_items=payload.prechecked_items,
        )
    except AuditServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    record = _persist_audit(
        db=db,
        result=result,
        source_type=payload.source_type,
        source_label=payload.source_label,
        language=payload.language,
        content_hash=content_hash,
    )
    return _to_audit_response(record, result)


@app.post("/api/v1/audit/pdf", response_model=AuditResponse)
async def audit_pdf(
    file: UploadFile = File(...),
    language: OutputLanguage = Form(default="English"),
    db: Session = Depends(get_db),
):
    """Extract text from an uploaded PDF contract/loan/rental agreement and audit it."""
    filename = file.filename or "document.pdf"
    if not filename.lower().endswith(".pdf") and file.content_type not in (
        "application/pdf",
        "application/octet-stream",
    ):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")

    pdf_bytes = await file.read()
    if len(pdf_bytes) > MAX_PDF_BYTES:
        raise HTTPException(status_code=413, detail="PDF exceeds 15 MB size limit.")

    try:
        extracted_text = extract_text_from_pdf(pdf_bytes)
    except AuditServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    content_hash = _compute_content_hash(text=extracted_text, language=language)
    cached_hit = _find_cached_audit(db=db, content_hash=content_hash)
    if cached_hit:
        record, result = cached_hit
        return _to_audit_response(record, result, cached=True)

    try:
        result = run_audit(text=extracted_text, language=language)
    except AuditServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    record = _persist_audit(
        db=db,
        result=result,
        source_type="pdf",
        source_label=filename[:255],
        language=language,
        content_hash=content_hash,
    )
    return _to_audit_response(record, result)


@app.get("/api/v1/history", response_model=list[AuditHistoryItem])
async def get_history(
    limit: int = Query(default=20, ge=1, le=100),
    source_type: Literal["text", "pdf", "webpage"] | None = Query(default=None),
    db: Session = Depends(get_db),
):
    """Return recent audit logs ordered newest first."""
    query = db.query(AuditLog)
    if source_type:
        query = query.filter(AuditLog.source_type == source_type)

    rows = query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit).all()

    items: list[AuditHistoryItem] = []
    for row in rows:
        parsed_summary = AuditResult.model_validate(json.loads(row.summary_json))
        items.append(
            AuditHistoryItem(
                id=row.id,
                source_type=row.source_type,
                source_label=row.source_label,
                language=row.language,
                risk_score=row.risk_score,
                risk_level=row.risk_level,
                headline=row.headline,
                summary=parsed_summary,
                created_at=row.created_at,
            )
        )
    return items
