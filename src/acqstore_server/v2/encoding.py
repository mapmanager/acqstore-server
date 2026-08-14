"""Binary transport encoding for AcqStore Server API v2."""

from __future__ import annotations

import numpy as np

SUPPORTED_TRANSPORT_DTYPES: tuple[str, ...] = (
    'uint8',
    'int8',
    'uint16',
    'int16',
    'uint32',
    'int32',
    'float32',
    'float64',
)

_DTYPE_NAMES: dict[tuple[str, int], str] = {
    ('u', 1): 'uint8',
    ('i', 1): 'int8',
    ('u', 2): 'uint16',
    ('i', 2): 'int16',
    ('u', 4): 'uint32',
    ('i', 4): 'int32',
    ('f', 4): 'float32',
    ('f', 8): 'float64',
}


class UnsupportedTransportDtypeError(ValueError):
    """Raised when an array cannot be represented by the v2 binary contract."""


def transport_dtype_name(dtype: np.dtype[object]) -> str:
    """Return the normalized browser transport name for a NumPy dtype.

    Args:
        dtype: NumPy dtype to normalize.

    Returns:
        One of the supported browser-friendly dtype names.

    Raises:
        UnsupportedTransportDtypeError: If the dtype is outside the v2 contract.
    """
    normalized = np.dtype(dtype)
    name = _DTYPE_NAMES.get((normalized.kind, normalized.itemsize))
    if name is None:
        raise UnsupportedTransportDtypeError(
            f'Unsupported transport dtype {normalized}; supported dtypes: '
            f'{", ".join(SUPPORTED_TRANSPORT_DTYPES)}'
        )
    return name


def encode_raw_le(array: np.ndarray) -> tuple[bytes, str]:
    """Encode a 2-D array in its numeric dtype as row-major little-endian bytes.

    Args:
        array: Numeric two-dimensional NumPy-compatible array.

    Returns:
        Encoded bytes and the normalized transport dtype name.

    Raises:
        ValueError: If the input is not two-dimensional.
        UnsupportedTransportDtypeError: If its dtype is unsupported.
    """
    plane = np.asarray(array)
    if plane.ndim != 2:
        raise ValueError(f'Expected a 2-D plane, got shape {plane.shape}')
    dtype_name = transport_dtype_name(plane.dtype)
    wire_dtype = plane.dtype if plane.dtype.itemsize == 1 else plane.dtype.newbyteorder('<')
    encoded = np.asarray(plane, dtype=wire_dtype, order='C')
    return encoded.tobytes(order='C'), dtype_name
