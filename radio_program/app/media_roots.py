import os
from dataclasses import dataclass
from pathlib import Path

from app.sources_media import (
    MAX_FOLDER_DEPTH,
    SourceResolveError,
    list_media_folders,
    scan_audio_files,
    validate_media_subpath,
)


def _sanitize_alias(raw: str) -> str:
    """Normalize root alias into a safe single directory component."""
    cleaned = raw.strip().replace("/", "_").replace("\\", "_").lstrip(".")
    if not cleaned:
        raise SourceResolveError("invalid_path", "Empty media root alias")
    return cleaned


def _unique_alias(candidate: str, used: set[str]) -> str:
    """Return candidate or suffixed alias unique within used."""
    name = candidate
    idx = 2
    while name in used:
        name = f"{candidate}_{idx}"
        idx += 1
    used.add(name)
    return name


def _split_env_entry(entry: str) -> tuple[str, Path]:
    """Parse 'alias=/path' or '/path' into (alias, Path)."""
    if "=" in entry:
        alias_raw, path_raw = entry.split("=", maxsplit=1)
        path_str = path_raw.strip()
        if not path_str:
            raise SourceResolveError("invalid_path", "Empty media root path")
        return _sanitize_alias(alias_raw), Path(path_str)
    path = Path(entry)
    return _sanitize_alias(path.resolve().name or "media"), path


def _parse_root_entries(parts: list[str]) -> tuple[tuple[str, Path], ...]:
    """Parse multiple MEDIA_DIR entries with deduplicated aliases."""
    used: set[str] = set()
    entries: list[tuple[str, Path]] = []
    for part in parts:
        base_alias, path = _split_env_entry(part)
        entries.append((_unique_alias(base_alias, used), path))
    return tuple(entries)


def _split_alias(rel_path: str) -> tuple[str, str]:
    """Split 'alias/sub/path' into ('alias', 'sub/path')."""
    norm = rel_path.strip("/")
    if "/" in norm:
        alias, sub = norm.split("/", maxsplit=1)
        return alias, sub
    return norm, ""


@dataclass(frozen=True)
class MediaRoots:
    """One or more configured local media root directories."""

    primary: Path
    named_roots: tuple[tuple[str, Path], ...] = ()

    @property
    def is_multi(self) -> bool:
        """Return True when multiple or aliased roots are configured."""
        return bool(self.named_roots)

    @classmethod
    def from_path(cls, media_dir: Path) -> "MediaRoots":
        """Wrap a single media_dir Path without aliasing."""
        return cls(media_dir)

    @classmethod
    def from_env(cls, raw: str) -> "MediaRoots":
        """Parse MEDIA_DIR accepting single path or colon-separated list."""
        parts = [p.strip() for p in raw.split(os.pathsep) if p.strip()]
        if not parts:
            return cls(Path("/media"))
        if len(parts) == 1 and "=" not in parts[0]:
            return cls(Path(parts[0]))
        entries = _parse_root_entries(parts)
        return cls(entries[0][1], entries)

    def _root_for(self, alias: str) -> Path:
        """Return root Path matching alias or raise SourceResolveError."""
        for name, root in self.named_roots:
            if name == alias:
                return root
        raise SourceResolveError("invalid_path", f"Unknown root: {alias}")

    def validate_dir_path(self, rel_path: str | None) -> None:
        """Validate that a relative folder path stays inside its root."""
        if rel_path is None or Path(rel_path).is_absolute():
            raise SourceResolveError("invalid_path", "Relative path required")
        if not self.is_multi:
            validate_media_subpath(self.primary, rel_path)
            return
        if rel_path != "":
            alias, sub = _split_alias(rel_path)
            validate_media_subpath(self._root_for(alias), sub)

    def validate_file_path(self, rel_path: str | None) -> Path:
        """Validate and resolve a relative audio file path."""
        if not self.is_multi:
            return validate_media_subpath(self.primary, rel_path)
        if not rel_path or Path(rel_path).is_absolute():
            raise SourceResolveError("invalid_path", "Relative path required")
        alias, sub = _split_alias(rel_path)
        if not sub:
            raise SourceResolveError("invalid_path", "File path required")
        return validate_media_subpath(self._root_for(alias), sub)

    def resolve_dir_path(self, rel_path: str) -> Path | None:
        """Validate relative folder path; return Path or None for multi-all."""
        self.validate_dir_path(rel_path)
        if not self.is_multi:
            return validate_media_subpath(self.primary, rel_path)
        if rel_path == "":
            return None
        alias, sub = _split_alias(rel_path)
        return validate_media_subpath(self._root_for(alias), sub)

    def is_file_in_dir(self, file_rel: str, dir_rel: str, full: Path) -> bool:
        """Return True when resolved file stays within validated dir_rel."""
        src_root = self.resolve_dir_path(dir_rel)
        if src_root is None:
            return True
        if (
            self.is_multi
            and _split_alias(file_rel)[0] != _split_alias(dir_rel)[0]
        ):
            return False
        return full.is_relative_to(src_root)

    def scan_audio_files(self, rel_path: str) -> list[str]:
        """Scan one root/subfolder or all roots when rel_path is ''."""
        if not self.is_multi:
            return scan_audio_files(self.primary, rel_path)
        if rel_path == "":
            return self._scan_all_roots()
        alias, sub = _split_alias(rel_path)
        root = self._root_for(alias)
        return [f"{alias}/{f}" for f in scan_audio_files(root, sub)]

    def _scan_all_roots(self) -> list[str]:
        """Collect and sort audio paths across all configured roots."""
        found: list[str] = []
        for alias, root in self.named_roots:
            found.extend(f"{alias}/{f}" for f in scan_audio_files(root, ""))
        return sorted(found)

    def list_media_folders(self) -> list[str]:
        """List subdirectories across single or multi-root media setup."""
        if not self.is_multi:
            return list_media_folders(self.primary)
        folders = [""]
        for alias, root in self.named_roots:
            self._append_root_folders(alias, root, folders)
        return folders

    def _append_root_folders(
        self,
        alias: str,
        root: Path,
        folders: list[str],
    ) -> None:
        """Append alias and its subdirectories (up to total depth 3)."""
        if not root.is_dir():
            return
        folders.append(alias)
        sub_depth = MAX_FOLDER_DEPTH - 1
        for sub in list_media_folders(root, max_depth=sub_depth):
            if sub:
                folders.append(f"{alias}/{sub}")


def ensure_media_roots(media_dir: Path | MediaRoots) -> MediaRoots:
    """Normalize Path or MediaRoots into a MediaRoots instance."""
    if isinstance(media_dir, MediaRoots):
        return media_dir
    return MediaRoots.from_path(media_dir)
