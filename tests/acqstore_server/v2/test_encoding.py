"""Tests for API v2 native-dtype transport encoding."""

from __future__ import annotations

import numpy as np
import pytest

from acqstore_server.v2.encoding import (
    SUPPORTED_TRANSPORT_DTYPES,
    UnsupportedTransportDtypeError,
    encode_raw_le,
)


@pytest.mark.parametrize('dtype_name', SUPPORTED_TRANSPORT_DTYPES)
def test_encode_raw_le_preserves_supported_dtype_and_values(dtype_name: str) -> None:
    source = np.array([[1, 2], [3, 4]], dtype=dtype_name)
    payload, transport_dtype = encode_raw_le(source)

    decoded = np.frombuffer(payload, dtype=np.dtype(dtype_name).newbyteorder('<')).reshape(2, 2)
    assert transport_dtype == dtype_name
    assert len(payload) == source.size * source.dtype.itemsize
    np.testing.assert_array_equal(decoded, source)


@pytest.mark.parametrize('dtype_name', ['>u2', '>i4', '>f4', '>f8'])
def test_encode_raw_le_canonicalizes_big_endian_input(dtype_name: str) -> None:
    source = np.array([[1, 256], [1024, 4096]], dtype=dtype_name)
    payload, transport_dtype = encode_raw_le(source)
    wire_dtype = source.dtype.newbyteorder('<')

    assert transport_dtype == wire_dtype.name
    assert payload == source.astype(wire_dtype).tobytes(order='C')
    np.testing.assert_array_equal(np.frombuffer(payload, dtype=wire_dtype).reshape(2, 2), source)


def test_encode_raw_le_makes_noncontiguous_input_row_major() -> None:
    source = np.arange(24, dtype=np.uint16).reshape(4, 6)[:, ::2]
    payload, transport_dtype = encode_raw_le(source)

    assert transport_dtype == 'uint16'
    np.testing.assert_array_equal(np.frombuffer(payload, dtype='<u2').reshape(source.shape), source)


@pytest.mark.parametrize('dtype_name', ['bool', 'int64', 'uint64', 'complex64', 'complex128'])
def test_encode_rejects_unsupported_dtype(dtype_name: str) -> None:
    with pytest.raises(UnsupportedTransportDtypeError, match='Unsupported transport dtype'):
        encode_raw_le(np.zeros((2, 3), dtype=dtype_name))


def test_encode_rejects_non_2d_array() -> None:
    with pytest.raises(ValueError, match='Expected a 2-D plane'):
        encode_raw_le(np.zeros((2, 3, 4), dtype=np.uint16))
