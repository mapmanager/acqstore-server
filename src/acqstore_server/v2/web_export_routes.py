"""Serve a user-selected AcqStore Web Dataset directory through opaque URLs."""

from __future__ import annotations

import json
import secrets
import threading
from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import Field

from acqstore_server.dialogs import pick_acquisition_folder
from acqstore_server.v2.schemas import ApiModel


class WebExportOpenRequest(ApiModel):
    """Open a trusted local AcqStore Web Dataset directory."""

    path: str = Field(min_length=1)


@dataclass(frozen=True, slots=True)
class _WebExportEntry:
    root: Path


class WebExportStore:
    """Thread-safe map from opaque IDs to validated export roots."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[str, _WebExportEntry] = {}

    def create(self, path: str) -> str:
        root = Path(path).expanduser().resolve(strict=True)
        if not root.is_dir():
            raise ValueError('Selected web export is not a directory')
        manifest = root / 'dataset.json'
        try:
            document = json.loads(manifest.read_text(encoding='utf-8'))
        except FileNotFoundError as exc:
            raise ValueError('Selected folder does not contain dataset.json') from exc
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f'Could not read dataset.json: {exc}') from exc
        if (
            document.get('format') != 'acqstore-web-dataset'
            or document.get('format_version') != 1
        ):
            raise ValueError('dataset.json is not an AcqStore Web Dataset v1 manifest')
        export_id = secrets.token_hex(16)
        with self._lock:
            self._entries[export_id] = _WebExportEntry(root=root)
        return export_id

    def root(self, export_id: str) -> Path | None:
        with self._lock:
            entry = self._entries.get(export_id)
            return None if entry is None else entry.root

    def delete(self, export_id: str) -> bool:
        with self._lock:
            return self._entries.pop(export_id, None) is not None


def create_web_export_router(store: WebExportStore) -> APIRouter:
    """Create routes for selecting and serving static web exports."""
    router = APIRouter(prefix='/api/v2/web-exports', tags=['API v2 web exports'])

    def opened(export_id: str) -> dict[str, object]:
        return {
            'ok': True,
            'exportId': export_id,
            'manifestUrl': f'/api/v2/web-exports/{export_id}/dataset.json',
        }

    @router.post('/open')
    def open_export(request: WebExportOpenRequest) -> dict[str, object]:
        try:
            return opened(store.create(request.path))
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post('/pick', response_model=None)
    def pick_export() -> dict[str, object] | JSONResponse:
        selected = pick_acquisition_folder()
        if selected is None:
            return JSONResponse(
                {'ok': False, 'error': 'cancelled', 'message': 'User cancelled folder dialog'}
            )
        try:
            return opened(store.create(selected))
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete('/{export_id}')
    def close_export(export_id: str) -> dict[str, object]:
        if not store.delete(export_id):
            raise HTTPException(status_code=404, detail='Web export session not found')
        return {'ok': True, 'exportId': export_id, 'deleted': True}

    @router.get('/{export_id}/{resource_path:path}')
    def resource(export_id: str, resource_path: str) -> FileResponse:
        root = store.root(export_id)
        if root is None:
            raise HTTPException(status_code=404, detail='Web export session not found')
        target = (root / resource_path).resolve(strict=False)
        if not target.is_relative_to(root) or not target.is_file():
            raise HTTPException(status_code=404, detail='Web export resource not found')
        return FileResponse(target)

    return router
