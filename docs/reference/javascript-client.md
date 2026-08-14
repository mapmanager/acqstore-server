# JavaScript client guide

This is the primary integration guide for JavaScript clients using **AcqStore Server API v2**.

AcqStore Server must already be running (normally the packaged desktop app).

The default local address is:

```text
http://127.0.0.1:8767
```

The server uses AcqStore and `AcqImage` to open the acquisition. The JavaScript client receives metadata as JSON and image planes as native-dtype binary data in canonical little-endian byte order.

## First checks

Verify the server and discover its runtime contract:

```javascript
const SERVER = 'http://127.0.0.1:8767';
const API = `${SERVER}/api/v2`;

const health = await requestJson(`${API}/health`);
const capabilities = await requestJson(`${API}/capabilities`);

console.log(health.api_version);                   // "v2"
console.log(capabilities.allowedImportExtensions); // runtime AcqStore formats
console.log(capabilities.binary.encoding);         // "raw-le"
```

`/health` uses snake_case (`api_version`). Other v2 JSON (including `/capabilities`) remains camelCase.

Do not hard-code the supported extension list. It is derived from the AcqStore installation used by the running server.

## Two ways to open an acquisition

### Native file picker

For a local browser client, this is normally the simplest workflow:

```javascript
const opened = await requestJson(`${API}/pick-and-open`, {
  method: 'POST',
  headers: {'Content-Type': 'application/json'},
  body: JSON.stringify({}),
});
```

The file dialog is displayed by the machine running AcqStore Server. Cancelling the dialog returns HTTP 200 with `ok: false` and `error: "cancelled"`; `requestJson()` below treats that as an error.

An optional request can restrict channels or the native picker extensions:

```javascript
{
  channelIndices: [0, 1],
  extensions: ['.oir', '.czi', '.tif']
}
```

### Server-visible path

Use this only when the client already knows an absolute path visible to the server process:

```javascript
const opened = await requestJson(`${API}/open`, {
  method: 'POST',
  headers: {'Content-Type': 'application/json'},
  body: JSON.stringify({
    path: '/absolute/path/to/acquisition.oir',
    channelIndices: [0, 1],
  }),
});
```

Omit `channelIndices` to request all channels. Requested channel order is preserved.

## Successful open response

A successful open creates a temporary in-memory session and returns:

- `sessionId`: session used by all binary URLs;
- `source`: source name, format, dtype, and channel count;
- `header`: normalized AcqStore acquisition header;
- `plane`: shape, axes, calibration, and row-major layout for source channels;
- `channels`: source-channel resources with `dtype`, `byteOrder`, and binary URLs;
- `reference`: optional reference-image plane, channels, and scan-path metadata.

The server returns two-dimensional channel planes. Each channel resource contains a `dataUrl` and exact `byteLength`.

## Complete reusable JavaScript client

The following code covers health, capabilities, native picking, path opening, dtype-aware decoding, optional display transpose, session inspection, and cleanup.

```javascript
const SERVER = 'http://127.0.0.1:8767';
const API = `${SERVER}/api/v2`;

async function requestJson(url, options = {}) {
  const response = await fetch(url, options);
  const contentType = response.headers.get('content-type') || '';

  if (!contentType.includes('application/json')) {
    throw new Error(`Expected JSON from ${url}; received ${contentType || 'unknown content type'}`);
  }

  const payload = await response.json();
  if (!response.ok || payload.ok === false) {
    const error = new Error(`${payload.error || response.status}: ${payload.message || response.statusText}`);
    error.code = payload.error || `http_${response.status}`;
    error.status = response.status;
    error.details = payload.details || null;
    throw error;
  }
  return payload;
}

async function getHealth() {
  return requestJson(`${API}/health`);
}

async function getCapabilities() {
  return requestJson(`${API}/capabilities`);
}

async function pickAndOpen({channelIndices, extensions} = {}) {
  const body = {};
  if (channelIndices !== undefined) body.channelIndices = channelIndices;
  if (extensions !== undefined) body.extensions = extensions;

  return requestJson(`${API}/pick-and-open`, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body),
  });
}

async function openPath(path, {channelIndices} = {}) {
  const body = {path};
  if (channelIndices !== undefined) body.channelIndices = channelIndices;

  return requestJson(`${API}/open`, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body),
  });
}

function decodePlaneBuffer(buffer, resource) {
  const constructors = {
    uint8: Uint8Array, int8: Int8Array,
    uint16: Uint16Array, int16: Int16Array,
    uint32: Uint32Array, int32: Int32Array,
    float32: Float32Array, float64: Float64Array,
  };
  const TypedArray = constructors[resource.dtype];
  if (!TypedArray) throw new Error(`unsupported transport dtype: ${resource.dtype}`);
  if (resource.byteOrder !== 'little' || resource.encoding !== 'raw-le') {
    throw new Error(`unsupported binary contract: ${resource.encoding}/${resource.byteOrder}`);
  }
  if (buffer.byteLength % TypedArray.BYTES_PER_ELEMENT !== 0) {
    throw new Error(`byteLength is not aligned for dtype ${resource.dtype}`);
  }
  return new TypedArray(buffer);
}

async function fetchPlane(resource, plane) {
  const response = await fetch(`${SERVER}${resource.dataUrl}`, {cache: 'no-store'});
  if (!response.ok) {
    let message = `Binary fetch failed with HTTP ${response.status}`;
    const contentType = response.headers.get('content-type') || '';
    if (contentType.includes('application/json')) {
      const payload = await response.json();
      message = `${payload.error || response.status}: ${payload.message || message}`;
    }
    throw new Error(message);
  }

  const buffer = await response.arrayBuffer();
  if (buffer.byteLength !== resource.byteLength) {
    throw new Error(`byteLength mismatch: expected ${resource.byteLength}, got ${buffer.byteLength}`);
  }

  const values = decodePlaneBuffer(buffer, resource);
  const expectedSamples = plane.shape[0] * plane.shape[1];
  if (values.length !== expectedSamples) {
    throw new Error(`sample count mismatch: expected ${expectedSamples}, got ${values.length}`);
  }

  return {
    values,
    shape: [...plane.shape],
    axes: plane.axes,
  };
}

function transposePlane(values, shape) {
  const rows = shape[0];
  const columns = shape[1];
  const transposed = new values.constructor(values.length);

  for (let row = 0; row < rows; row += 1) {
    for (let column = 0; column < columns; column += 1) {
      transposed[column * rows + row] = values[row * columns + column];
    }
  }

  return {
    values: transposed,
    shape: [columns, rows],
  };
}

async function getSession(sessionId) {
  return requestJson(`${API}/sessions/${encodeURIComponent(sessionId)}`);
}

async function deleteSession(sessionId) {
  return requestJson(`${API}/sessions/${encodeURIComponent(sessionId)}`, {
    method: 'DELETE',
  });
}

async function example() {
  await getHealth();
  const capabilities = await getCapabilities();
  console.log('AcqStore formats:', capabilities.allowedImportExtensions);

  let opened = null;
  try {
    opened = await pickAndOpen();

    console.log('source:', opened.source);
    console.log('AcqStore header:', opened.header);
    console.log('source plane:', opened.plane);

    const sourceChannel = opened.channels[0];
    const sourcePlane = await fetchPlane(sourceChannel, opened.plane);

    // This transpose is a client display decision. The server returns the
    // original row-major AcqStore plane and never transposes it.
    const displayPlane = transposePlane(sourcePlane.values, sourcePlane.shape);
    console.log('display shape:', displayPlane.shape);

    if (opened.reference && opened.reference.channels.length > 0) {
      const referenceResource = opened.reference.channels[0];
      const referencePlane = await fetchPlane(referenceResource, opened.reference.plane);
      const referenceDisplay = transposePlane(referencePlane.values, referencePlane.shape);
      console.log('reference display shape:', referenceDisplay.shape);

      // scanPath: {x:[...], y:[...]}  ·  lineRoi: [x0,y0,x1,y1]
      // Coordinates are reference-plane pixels (x→dim1, y→dim0) before transpose.
      // Prefer scanPath when both exist. See the API contract for full examples.
      console.log('scan path:', opened.reference.scanPath);
      console.log('line ROI:', opened.reference.lineRoi);
    }

    console.log('session:', await getSession(opened.sessionId));
  } finally {
    if (opened?.sessionId) {
      await deleteSession(opened.sessionId);
    }
  }
}
```

## Binary contract

For every source or reference channel:

1. fetch `dataUrl` with `cache: 'no-store'`;
2. verify the response byte count equals `byteLength`;
3. validate `encoding` and `byteOrder`, then decode using the resource `dtype`;
4. verify sample count equals `plane.shape[0] * plane.shape[1]`;
5. reshape using `plane.shape` in row-major order;
6. apply any transpose only in the client immediately before display.

The server does not transpose image data.

## URL handling

The maintained demo is served by AcqStore Server, so its `dataUrl` values can be fetched directly as relative URLs. An external HTML page may be opened from another origin or from `file://`; prepend `http://127.0.0.1:8767` to relative `dataUrl` values as shown above.

The local server enables CORS for thin clients. It binds to localhost and is not intended to be exposed as a public network service.

## Session lifetime

Binary data is held in memory for a limited time. Read `sessionTtlSeconds` from `/capabilities` rather than assuming a fixed value.

Clients should explicitly delete sessions when finished, especially for large acquisitions. A missing, expired, or already-deleted session returns:

```json
{
  "ok": false,
  "error": "session_not_found",
  "message": "Session not found: ..."
}
```

## Error handling

All v2 JSON errors use:

```json
{
  "ok": false,
  "error": "stable_machine_code",
  "message": "Human-readable summary",
  "details": null
}
```

Validation failures include `details`. Branch on `error`, not the text of `message`.

See [API v2 errors](errors.md) for the stable codes.

## Reference implementation

The maintained working client is the built-in demo. When the server is running:

```text
http://127.0.0.1:8767/demo/v2/
```

Use that page to verify the server and compare **behavior** while developing another client. Application source code is not required.
