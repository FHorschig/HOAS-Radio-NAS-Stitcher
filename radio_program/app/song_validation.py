from pathlib import Path

from app.db import Database
from app.errors import ApiError
from app.models import Source
from app.sources import SourceResolver
from app.sources_media import AUDIO_EXTENSIONS, SourceResolveError


def _resolve_root_file(db: Database, source: Source) -> Source | None:
    """Resolve a Music Content source to its root file source if needed."""
    if source.type != "file":
        return None
    if source.parent_source_id:
        parent = db.get_source(source.parent_source_id)
        if parent is not None and parent.type == "file":
            return parent
    return source


def _pick_default_file_source(db: Database) -> Source | None:
    """Pick active program's default file source, else first root file src."""
    prog = db.get_active_program()
    for sid in prog.source_ids:
        cand = db.get_source(sid)
        root = _resolve_root_file(db, cand) if cand is not None else None
        if root is not None:
            return root
    roots = db.list_root_sources()
    return next((s for s in roots if s.type == "file"), None)


def resolve_file_source(db: Database, source_id: str | None) -> Source | None:
    """Validate requested file source ID or choose default root file src."""
    if not source_id:
        return _pick_default_file_source(db)
    src = db.get_source(source_id)
    if src is None:
        raise ApiError(404, "source_not_found")
    if src.type != "file":
        raise ApiError(400, "invalid_source_type")
    return src


def _check_clean_rel_path(file_path: str) -> str:
    """Reject empty paths or hidden path components starting with dot."""
    fp = file_path.strip().replace("\\", "/")
    if not fp or any(part.startswith(".") for part in Path(fp).parts):
        raise ApiError(400, "validation_error", "valid file_path is required")
    return fp


def _check_in_source_scope(
    resolver: SourceResolver, source: Source, fp: str, full: Path
) -> None:
    """Raise 400 if resolved file escapes configured source folder."""
    try:
        inside = resolver.media_roots.is_file_in_dir(
            fp, source.path or "", full
        )
    except SourceResolveError as exc:
        raise ApiError(400, "validation_error", str(exc)) from exc
    if not inside:
        raise ApiError(400, "validation_error", "file outside source folder")


def _resolve_existing_audio(resolver: SourceResolver, fp: str) -> Path:
    """Resolve relative audio path and verify file exists with valid ext."""
    try:
        full = resolver.resolve_file_path(fp)
    except SourceResolveError as exc:
        raise ApiError(404, "file_not_found", str(exc)) from exc
    return _check_audio_file(full, fp)


def _check_audio_file(full: Path, fp: str) -> Path:
    """Raise 404/400 when target is missing or not a supported audio file."""
    if not full.is_file():
        raise ApiError(404, "file_not_found", fp)
    if full.suffix.lower() not in AUDIO_EXTENSIONS:
        raise ApiError(400, "validation_error", "unsupported audio file")
    return full


def validate_song_file(
    resolver: SourceResolver, source: Source, file_path: str
) -> tuple[str, Path]:
    """Validate relative audio file exists inside source's media folder."""
    fp = _check_clean_rel_path(file_path)
    full = _resolve_existing_audio(resolver, fp)
    _check_in_source_scope(resolver, source, fp, full)
    return fp, full


def _normalize_visible_folder(resolver: SourceResolver, raw: str) -> str:
    """Normalize folder_path, forbid hidden segments, and validate root."""
    norm = raw.strip().replace("\\", "/").strip("/")
    if any(part.startswith(".") for part in norm.split("/") if part):
        raise ApiError(400, "invalid_path", "Hidden folder path forbidden")
    try:
        resolver.media_roots.validate_dir_path(norm)
    except SourceResolveError as exc:
        raise ApiError(400, exc.code, exc.detail) from exc
    return norm


def _check_folder_in_source(source: Source, norm: str) -> None:
    """Ensure normalized MEDIA_DIR-relative folder stays inside source.path."""
    src_path = (source.path or "").strip().replace("\\", "/").strip("/")
    if not norm or not src_path:
        return
    if norm != src_path and not norm.startswith(f"{src_path}/"):
        raise ApiError(400, "validation_error", "folder outside source")


def check_folder_path(
    resolver: SourceResolver, source: Source, folder_path: str
) -> str:
    """Normalize folder_path and verify it stays inside source.path."""
    norm = _normalize_visible_folder(resolver, folder_path)
    _check_folder_in_source(source, norm)
    return norm


def match_folder_files(files: list[str], folder_path: str) -> list[str]:
    """Return files directly or recursively inside normalized folder_path."""
    norm = folder_path.strip().replace("\\", "/").strip("/")
    if not norm:
        return list(files)
    prefix = f"{norm}/"
    return [f for f in files if f.replace("\\", "/").startswith(prefix)]
