"""Collection-oriented AcqStore Web Dataset API for thin GUI clients."""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Query, Response
from fastapi.responses import JSONResponse
from pydantic import Field

from acqstore.acq_image.acq_image import AcqImage
from acqstore.acq_image.acq_image_list import AcqImageList, PathKind
from acqstore.acq_image.web_export import (
    analysis_plot_csv,
    analysis_peaks_csv,
    analysis_table_csv,
    build_acq_image_document,
    build_analysis_document,
    build_dataset_document,
    build_dataset_image_index_from_acq_image,
    completed_analyses,
    web_image_id,
)
from acqstore_server.dialogs import pick_acquisition_file, pick_acquisition_folder
from acqstore_server.v2.encoding import encode_raw_le
from acqstore_server.v2.schemas import ApiModel


class DatasetOpenRequest(ApiModel):
    """Open a server-visible file, folder, or CSV manifest."""

    path: str = Field(min_length=1)
    kind: Literal['file', 'folder', 'csv']
    folder_depth: int = Field(default=4, ge=1)


class DatasetPickRequest(ApiModel):
    """Open a native picker on the server machine."""

    kind: Literal['file', 'folder', 'csv']
    folder_depth: int = Field(default=4, ge=1)


@dataclass(slots=True)
class _DatasetEntry:
    images: AcqImageList
    by_id: dict[str, AcqImage]
    manifest: dict[str, object]
    image_locks: dict[str, threading.RLock] = field(default_factory=dict)
    expires_at: float | None = None
    closed: bool = False


class WebDatasetStore:
    """Thread-safe TTL store for loaded AcqImageList web sessions."""

    def __init__(self, ttl_seconds: float | None = None) -> None:
        if ttl_seconds is not None and ttl_seconds <= 0:
            raise ValueError('ttl_seconds must be positive or None')
        self.ttl_seconds = None if ttl_seconds is None else float(ttl_seconds)
        self._lock = threading.Lock()
        self._entries: dict[str, _DatasetEntry] = {}

    def create(self, path: str, *, kind: str, folder_depth: int) -> tuple[str, tuple[object, ...]]:
        def build_unloaded(file_path: str) -> AcqImage:
            image = AcqImage(
                file_path,
                load_images=False,
                load_analysis_csv=False,
            )
            # Some formats inspect reference attachments while reading headers.
            # Release those decoded caches before retaining the collection.
            image.images.unload_reference_data()
            return image

        result = AcqImageList.load_safe(
            path,
            kind=PathKind(kind),
            folder_depth=folder_depth,
            load_images=False,
            load_analysis_csv=False,
            file_factory=build_unloaded,
        )
        dataset_id = secrets.token_hex(16)
        source_root = result.acq_image_list.source_root_path
        by_id: dict[str, AcqImage] = {}
        rows: list[dict[str, object]] = []
        for image in result.acq_image_list:
            image_id = web_image_id(image, source_root=source_root)
            by_id[image_id] = image
            rows.append(
                build_dataset_image_index_from_acq_image(
                    image,
                    image_id=image_id,
                    href=f'/api/v2/datasets/{dataset_id}/images/{image_id}',
                )
            )
        name = Path(path).expanduser().name or 'AcqStore dataset'
        manifest = build_dataset_document(dataset_id=dataset_id, name=name, images=rows)
        entry = _DatasetEntry(
            images=result.acq_image_list,
            by_id=by_id,
            manifest=manifest,
            image_locks={image_id: threading.RLock() for image_id in by_id},
            expires_at=self._new_expiration(),
        )
        expired: list[_DatasetEntry]
        with self._lock:
            expired = self._take_expired_unlocked()
            self._entries[dataset_id] = entry
        self._cleanup_entries(expired)
        return dataset_id, tuple(result.warnings)

    def get(self, dataset_id: str) -> _DatasetEntry | None:
        expired: list[_DatasetEntry]
        with self._lock:
            expired = self._take_expired_unlocked()
            entry = self._entries.get(dataset_id)
            if entry is not None:
                entry.expires_at = self._new_expiration()
        self._cleanup_entries(expired)
        return entry

    def delete(self, dataset_id: str) -> bool:
        expired: list[_DatasetEntry]
        with self._lock:
            expired = self._take_expired_unlocked()
            entry = self._entries.pop(dataset_id, None)
            if entry is not None:
                entry.closed = True
        self._cleanup_entries(expired)
        if entry is None:
            return False
        self._cleanup_entry(entry)
        return True

    def _new_expiration(self) -> float | None:
        return None if self.ttl_seconds is None else time.monotonic() + self.ttl_seconds

    def _take_expired_unlocked(self) -> list[_DatasetEntry]:
        if self.ttl_seconds is None:
            return []
        now = time.monotonic()
        keys = [
            key
            for key, entry in self._entries.items()
            if entry.expires_at is not None and entry.expires_at <= now
        ]
        entries = [self._entries.pop(key) for key in keys]
        for entry in entries:
            entry.closed = True
        return entries

    @staticmethod
    def _cleanup_entry(entry: _DatasetEntry) -> None:
        entry.closed = True
        for image_id, image in entry.by_id.items():
            with entry.image_locks[image_id]:
                image.unload_lazy_data()
                image.images.unload_reference_data()

    @classmethod
    def _cleanup_entries(cls, entries: list[_DatasetEntry]) -> None:
        for entry in entries:
            cls._cleanup_entry(entry)


def _analysis_links(dataset_id: str, image_id: str, analysis: object) -> dict[str, object]:
    analysis_id = build_analysis_document(analysis)['id']
    base = f'/api/v2/datasets/{dataset_id}/images/{image_id}/analyses/{analysis_id}'
    return build_analysis_document(
        analysis,
        table_href=f'{base}/table.csv',
        plot_href=f'{base}/plot.csv',
        peaks_href=f'{base}/peaks.csv',
    )


def _image_document(dataset_id: str, image_id: str, image: AcqImage) -> dict[str, object]:
    analyses = [_analysis_links(dataset_id, image_id, analysis) for analysis in completed_analyses(image)]
    return build_acq_image_document(
        image,
        image_id=image_id,
        image_href=f'/api/v2/datasets/{dataset_id}/images/{image_id}/planes',
        reference_href=f'/api/v2/datasets/{dataset_id}/images/{image_id}/reference/planes',
        analyses=analyses,
    )


def create_dataset_router(store: WebDatasetStore) -> APIRouter:
    """Create the additive dataset router."""
    router = APIRouter(prefix='/api/v2/datasets', tags=['API v2 datasets'])

    def opened_response(dataset_id: str, warnings: tuple[object, ...]) -> dict[str, object]:
        return {
            'ok': True,
            'datasetId': dataset_id,
            'manifestUrl': f'/api/v2/datasets/{dataset_id}/manifest',
            'warnings': [getattr(warning, 'message', str(warning)) for warning in warnings],
        }

    @router.post('/open')
    def open_dataset(request: DatasetOpenRequest) -> dict[str, object]:
        dataset_id, warnings = store.create(
            request.path,
            kind=request.kind,
            folder_depth=request.folder_depth,
        )
        return opened_response(dataset_id, warnings)

    @router.post('/pick', response_model=None)
    def pick_dataset(request: DatasetPickRequest) -> dict[str, object] | JSONResponse:
        if request.kind == 'folder':
            selected = pick_acquisition_folder()
        else:
            extensions = ['.csv'] if request.kind == 'csv' else None
            selected = pick_acquisition_file(extensions)
        if selected is None:
            return JSONResponse({'ok': False, 'error': 'cancelled', 'message': 'User cancelled file dialog'})
        dataset_id, warnings = store.create(
            selected,
            kind=request.kind,
            folder_depth=request.folder_depth,
        )
        return opened_response(dataset_id, warnings)

    def entry_or_404(dataset_id: str) -> _DatasetEntry:
        entry = store.get(dataset_id)
        if entry is None:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail='Dataset session not found')
        return entry

    def image_or_404(dataset_id: str, image_id: str) -> tuple[_DatasetEntry, AcqImage]:
        entry = entry_or_404(dataset_id)
        image = entry.by_id.get(image_id)
        if image is None:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail='Image not found')
        return entry, image

    def load_state(image: AcqImage) -> dict[str, bool]:
        return {
            'pixels': image.images_loaded or image.images.reference_data_loaded,
            'analysisCsv': image.analysis_csv_loaded,
        }

    def ensure_analysis_csv(image: AcqImage) -> None:
        if not image.analysis_csv_loaded:
            image.load_analysis_csv()

    def ensure_open(entry: _DatasetEntry) -> None:
        if entry.closed:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail='Dataset session not found')

    @router.get('/{dataset_id}/manifest')
    def manifest(dataset_id: str) -> dict[str, object]:
        entry = entry_or_404(dataset_id)
        payload = dict(entry.manifest)
        payload['images'] = [
            {**row, 'load_state': load_state(entry.by_id[str(row['id'])])}
            for row in entry.manifest['images']
        ]
        return payload

    @router.get('/{dataset_id}/images/{image_id}')
    def image_document(dataset_id: str, image_id: str) -> dict[str, object]:
        entry, image = image_or_404(dataset_id, image_id)
        with entry.image_locks[image_id]:
            ensure_open(entry)
            ensure_analysis_csv(image)
            return {**_image_document(dataset_id, image_id, image), 'load_state': load_state(image)}

    @router.get('/{dataset_id}/images/{image_id}/planes')
    def plane(
        dataset_id: str,
        image_id: str,
        channel: int = Query(default=0, ge=0),
        z: int = Query(default=0, ge=0),
        t: int = Query(default=0, ge=0),
        level: int = Query(default=0, ge=0),
    ) -> Response:
        entry, image = image_or_404(dataset_id, image_id)
        with entry.image_locks[image_id]:
            ensure_open(entry)
            image.load_images()
            values = image.pixels.get_plane(t=t, c=channel, z=z, level=level)
            payload, dtype = encode_raw_le(values)
        return Response(
            payload,
            media_type='application/octet-stream',
            headers={
                'Content-Length': str(len(payload)),
                'X-AcqStore-Dtype': dtype,
                'X-AcqStore-Byte-Order': 'little',
                'X-AcqStore-Shape': f'{values.shape[0]},{values.shape[1]}',
            },
        )

    @router.get('/{dataset_id}/images/{image_id}/reference/planes')
    def reference_plane(
        dataset_id: str,
        image_id: str,
        channel: int = Query(default=0, ge=0),
    ) -> Response:
        entry, image = image_or_404(dataset_id, image_id)
        with entry.image_locks[image_id]:
            ensure_open(entry)
            reference = image.images.reference_image
            if reference is None:
                from fastapi import HTTPException

                raise HTTPException(status_code=404, detail='Reference image not found')
            values = reference.get_plane(channel=channel)
            payload, dtype = encode_raw_le(values)
        return Response(
            payload,
            media_type='application/octet-stream',
            headers={
                'Content-Length': str(len(payload)),
                'X-AcqStore-Dtype': dtype,
                'X-AcqStore-Byte-Order': 'little',
                'X-AcqStore-Shape': f'{values.shape[0]},{values.shape[1]}',
            },
        )

    @router.get('/{dataset_id}/images/{image_id}/analyses/{analysis_id}/plot.csv')
    def plot_csv(dataset_id: str, image_id: str, analysis_id: str) -> Response:
        entry, image = image_or_404(dataset_id, image_id)
        with entry.image_locks[image_id]:
            ensure_open(entry)
            ensure_analysis_csv(image)
            analysis = analysis_or_404(image, analysis_id)
            return Response(analysis_plot_csv(analysis), media_type='text/csv')

    def analysis_or_404(image: AcqImage, analysis_id: str) -> object:
        for analysis in completed_analyses(image):
            if build_analysis_document(analysis)['id'] == analysis_id:
                return analysis
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail='Analysis not found')

    @router.delete('/{dataset_id}/images/{image_id}/loaded-data')
    def unload_image_data(
        dataset_id: str,
        image_id: str,
        pixels: bool = True,
        analysis_csv: bool = Query(default=True, alias='analysisCsv'),
    ) -> dict[str, object]:
        entry, image = image_or_404(dataset_id, image_id)
        with entry.image_locks[image_id]:
            ensure_open(entry)
            if analysis_csv:
                image.unload_analysis_csv()
            if pixels:
                image.unload_images()
                image.images.unload_reference_data()
            state = load_state(image)
        return {'ok': True, 'datasetId': dataset_id, 'imageId': image_id, 'loadState': state}

    @router.get('/{dataset_id}/images/{image_id}/analyses/{analysis_id}/table.csv')
    def table_csv(dataset_id: str, image_id: str, analysis_id: str) -> Response:
        entry, image = image_or_404(dataset_id, image_id)
        with entry.image_locks[image_id]:
            ensure_open(entry)
            ensure_analysis_csv(image)
            analysis = analysis_or_404(image, analysis_id)
            return Response(analysis_table_csv(analysis), media_type='text/csv')

    @router.get('/{dataset_id}/images/{image_id}/analyses/{analysis_id}/peaks.csv')
    def peaks_csv(dataset_id: str, image_id: str, analysis_id: str) -> Response:
        entry, image = image_or_404(dataset_id, image_id)
        with entry.image_locks[image_id]:
            ensure_open(entry)
            ensure_analysis_csv(image)
            analysis = analysis_or_404(image, analysis_id)
            return Response(analysis_peaks_csv(analysis), media_type='text/csv')

    @router.delete('/{dataset_id}')
    def delete_dataset(dataset_id: str) -> dict[str, object]:
        if not store.delete(dataset_id):
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail='Dataset session not found')
        return {'ok': True, 'datasetId': dataset_id, 'deleted': True}

    return router
