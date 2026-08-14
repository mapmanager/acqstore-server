"""Static contract checks for native-dtype browser client assets."""

from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
LINESCAN = ROOT / 'docs-dev' / 'reference-clients' / 'neuronal_calcium_linescan'
GRAFT_JS = LINESCAN / 'acqstore-linescan-graft-packet' / 'graft-kit' / 'reference-view.js'
V3_CLIENT = LINESCAN / 'neuronal_calcium_linescan_analyzer_v1_19_trace_csv_export_acqstore_v3.html'


def _assert_dtype_transport(source: str) -> None:
    for dtype_name in (
        'uint8',
        'int8',
        'uint16',
        'int16',
        'uint32',
        'int32',
        'float32',
        'float64',
    ):
        assert f'{dtype_name}:' in source
    assert 'const TypedArray = constructors[resource.dtype]' in source
    assert "resource.byteOrder !== 'little'" in source
    assert "resource.encoding !== 'raw-le'" in source
    assert 'new values.constructor(values.length)' in source
    assert 'values.subarray(r * cols, (r + 1) * cols)' in source
    assert 'Float32Array.from(values.subarray' not in source


def test_canonical_graft_is_dtype_aware_and_zero_copy() -> None:
    _assert_dtype_transport(GRAFT_JS.read_text(encoding='utf-8'))


def test_v3_client_contains_the_canonical_transport_behavior() -> None:
    assert V3_CLIENT.is_file()
    _assert_dtype_transport(V3_CLIENT.read_text(encoding='utf-8'))
