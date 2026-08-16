"""Tests for securely serving a selected static AcqStore Web Dataset."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from acqstore_server.app import create_app


def _export(root: Path) -> None:
    (root / 'images').mkdir()
    (root / 'dataset.json').write_text(
        json.dumps(
            {
                'format': 'acqstore-web-dataset',
                'format_version': 1,
                'id': 'export-1',
                'name': 'Export',
                'images': [],
            }
        ),
        encoding='utf-8',
    )
    (root / 'images' / 'chunk.bin').write_bytes(b'chunk')


def test_open_serves_relative_resources_and_close_removes_session(tmp_path: Path) -> None:
    _export(tmp_path)
    client = TestClient(create_app())

    opened = client.post('/api/v2/web-exports/open', json={'path': str(tmp_path)})
    assert opened.status_code == 200
    manifest_url = opened.json()['manifestUrl']
    assert client.get(manifest_url).json()['id'] == 'export-1'
    resource = client.get(manifest_url.replace('dataset.json', 'images/chunk.bin'))
    assert resource.content == b'chunk'
    ranged = client.get(
        manifest_url.replace('dataset.json', 'images/chunk.bin'),
        headers={'Range': 'bytes=0-1'},
    )
    assert ranged.status_code == 206
    assert ranged.content == b'ch'

    export_id = opened.json()['exportId']
    assert client.delete(f'/api/v2/web-exports/{export_id}').status_code == 200
    assert client.get(manifest_url).status_code == 404


def test_picker_and_path_containment(tmp_path: Path, monkeypatch) -> None:
    export_root = tmp_path / 'export'
    export_root.mkdir()
    _export(export_root)
    secret = tmp_path / 'secret.txt'
    secret.write_text('secret', encoding='utf-8')
    (export_root / 'images' / 'escaped.txt').symlink_to(secret)
    monkeypatch.setattr(
        'acqstore_server.v2.web_export_routes.pick_acquisition_folder',
        lambda: str(export_root),
    )
    client = TestClient(create_app())

    opened = client.post('/api/v2/web-exports/pick')
    assert opened.status_code == 200
    export_id = opened.json()['exportId']
    assert client.get(f'/api/v2/web-exports/{export_id}/%2e%2e/secret.txt').status_code == 404
    assert client.get(f'/api/v2/web-exports/{export_id}/images/escaped.txt').status_code == 404


def test_open_rejects_folder_without_valid_manifest(tmp_path: Path) -> None:
    response = TestClient(create_app()).post(
        '/api/v2/web-exports/open',
        json={'path': str(tmp_path)},
    )

    assert response.status_code == 400
