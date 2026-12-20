import hashlib
import os
import uuid
from pathlib import Path

from app.config import get_settings


class PrivatePDFStorage:
    """Manages immutable PDF files on a private local volume."""

    def __init__(self, root: Path | None = None):
        self.root = (root or get_settings().storage_path).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _safe_resolve(self, relative_path: str) -> Path:
        candidate = (self.root / relative_path).resolve()
        if not str(candidate).startswith(str(self.root)):
            raise ValueError("Invalid storage path outside private storage root.")
        return candidate

    def save_pdf(
        self,
        user_id: uuid.UUID,
        document_id: uuid.UUID,
        version_id: uuid.UUID,
        content: bytes,
    ) -> tuple[str, str, int]:
        return self.save_file(user_id, document_id, version_id, content, source_format="pdf")

    def save_file(
        self,
        user_id: uuid.UUID,
        document_id: uuid.UUID,
        version_id: uuid.UUID,
        content: bytes,
        source_format: str = "pdf",
    ) -> tuple[str, str, int]:
        """Write immutable document bytes atomically. Returns (relative_path, sha256, byte_size)."""
        fmt = source_format.lower().lstrip(".")
        if fmt not in ("pdf", "pptx", "md", "txt"):
            raise ValueError(f"Unsupported file format: .{fmt}. Supported: .pdf, .pptx, .md, .txt.")
        if not content:
            raise ValueError("Uploaded file is empty.")
        if fmt == "pdf" and not content.lstrip().startswith(b"%PDF"):
            raise ValueError("Uploaded file does not appear to be a valid PDF.")
        if fmt == "pptx" and not content[:2] == b"PK":
            raise ValueError("Uploaded file does not appear to be a valid PPTX deck.")

        rel_path = f"{user_id}/{document_id}/{version_id}.{fmt}"
        dest = self._safe_resolve(rel_path)
        dest.parent.mkdir(parents=True, exist_ok=True)

        tmp = dest.with_suffix(f".{fmt}.tmp")
        try:
            with open(tmp, "wb") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, dest)
        except Exception:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
            raise

        digest = hashlib.sha256(content).hexdigest()
        return rel_path, digest, len(content)

    def get_absolute_path(self, relative_path: str) -> Path:
        path = self._safe_resolve(relative_path)
        if not path.is_file():
            raise FileNotFoundError(f"Stored PDF artifact is missing: {relative_path}")
        return path

    def delete_file(self, relative_path: str) -> bool:
        try:
            path = self._safe_resolve(relative_path)
        except ValueError:
            return False
        if path.exists():
            path.unlink(missing_ok=True)
            # Clean up empty parent directories up to root
            parent = path.parent
            while parent != self.root:
                try:
                    parent.rmdir()
                except OSError:
                    break
                parent = parent.parent
            return True
        return False

    def list_orphans(self, known_relative_paths: set[str]) -> list[str]:
        orphans: list[str] = []
        if not self.root.exists():
            return orphans
        for file_path in self.root.rglob("*.pdf"):
            rel = file_path.relative_to(self.root).as_posix()
            if rel not in known_relative_paths:
                orphans.append(rel)
        return orphans
