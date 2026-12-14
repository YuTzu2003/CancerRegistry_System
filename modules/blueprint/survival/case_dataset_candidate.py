"""Short-lived, owner-bound Excel candidates created after recalculation."""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4


@dataclass(frozen=True)
class CaseDatasetCandidate:
    candidate_id: str
    owner_id: str
    original_file_name: str
    created_at: float
    path: Path


class CaseDatasetCandidateStore:
    def __init__(self, root: Path, *, ttl_seconds: int = 3600, clock=time.time):
        self.root = Path(root)
        self.ttl_seconds = max(1, int(ttl_seconds))
        self.clock = clock

    @staticmethod
    def _valid_id(candidate_id: str) -> str:
        try:
            parsed = UUID(str(candidate_id))
        except (ValueError, TypeError, AttributeError):
            raise ValueError("暫存憑證無效，請重新重算。") from None
        canonical = str(parsed)
        if canonical != str(candidate_id):
            raise ValueError("暫存憑證無效，請重新重算。")
        return canonical

    def _paths(self, candidate_id: str) -> tuple[Path, Path]:
        canonical = self._valid_id(candidate_id)
        return self.root / f"{canonical}.xlsx", self.root / f"{canonical}.json"

    def create(self, upload, *, owner_id: str) -> str:
        owner_id = str(owner_id or "").strip()
        original_name = os.path.basename(str(upload.filename or "").replace("\\", "/")).strip()
        if not owner_id:
            raise ValueError("無法確認目前使用者，請重新登入。")
        if not original_name or Path(original_name).suffix.lower() != ".xlsx":
            raise ValueError("請選擇 .xlsx 個案清單。")

        self.root.mkdir(parents=True, exist_ok=True)
        self.cleanup_expired()
        candidate_id = str(uuid4())
        excel_path, metadata_path = self._paths(candidate_id)
        metadata_temp = metadata_path.with_suffix(".json.tmp")
        try:
            try:
                upload.stream.seek(0)
            except (AttributeError, OSError):
                pass
            upload.save(excel_path)
            metadata_temp.write_text(
                json.dumps(
                    {
                        "owner_id": owner_id,
                        "original_file_name": original_name,
                        "created_at": float(self.clock()),
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            metadata_temp.replace(metadata_path)
            return candidate_id
        except Exception:
            excel_path.unlink(missing_ok=True)
            metadata_path.unlink(missing_ok=True)
            metadata_temp.unlink(missing_ok=True)
            raise

    def get(self, candidate_id: str, *, owner_id: str) -> CaseDatasetCandidate:
        excel_path, metadata_path = self._paths(candidate_id)
        if not excel_path.is_file() or not metadata_path.is_file():
            raise ValueError("找不到暫存檔，請重新重算。")
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            created_at = float(metadata["created_at"])
            stored_owner = str(metadata["owner_id"])
            original_name = str(metadata["original_file_name"])
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            self._unlink(excel_path, metadata_path)
            raise ValueError("暫存檔資料無效，請重新重算。") from None
        if self.clock() - created_at > self.ttl_seconds:
            self._unlink(excel_path, metadata_path)
            raise ValueError("暫存檔已失效，請重新重算。")
        if stored_owner != str(owner_id or ""):
            raise ValueError("此暫存檔不屬於目前使用者，請重新重算。")
        return CaseDatasetCandidate(
            candidate_id=str(candidate_id),
            owner_id=stored_owner,
            original_file_name=original_name,
            created_at=created_at,
            path=excel_path,
        )

    def delete(self, candidate_id: str, *, owner_id: str) -> None:
        excel_path, metadata_path = self._paths(candidate_id)
        if not metadata_path.is_file():
            return
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            stored_owner = str(metadata["owner_id"])
        except (OSError, TypeError, KeyError, json.JSONDecodeError):
            raise ValueError("暫存檔資料無效，請重新重算。") from None
        if stored_owner != str(owner_id or ""):
            raise ValueError("此暫存檔不屬於目前使用者，請重新重算。")
        self._unlink(excel_path, metadata_path)

    def cleanup_expired(self) -> None:
        if not self.root.exists():
            return
        now = float(self.clock())
        for metadata_path in self.root.glob("*.json"):
            excel_path = metadata_path.with_suffix(".xlsx")
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                expired = now - float(metadata["created_at"]) > self.ttl_seconds
            except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
                expired = True
            if expired:
                self._unlink(excel_path, metadata_path)

    @staticmethod
    def _unlink(excel_path: Path, metadata_path: Path) -> None:
        excel_path.unlink(missing_ok=True)
        metadata_path.unlink(missing_ok=True)
