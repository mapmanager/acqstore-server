# AcqStore Server Native-Dtype Transport Handoff

## Status

**Planning only. No repository changes are authorized by this document.**

Reading this document does **not** authorize implementation.

Do not edit, create, delete, rename, format, regenerate, or otherwise modify repository files.
Do not begin the roadmap.
Do not commit or stage changes.

First inspect the actual `acqstore-server` repository against this roadmap and report:

- whether the described current state matches the source;
- any conflicts or stale assumptions;
- any decisions still required;
- the proposed implementation boundary;
- the tests and generated/reference artifacts that would be affected.

Wait for an explicit subsequent instruction before modifying anything.

---

## Source of truth

Work from the actual local `acqstore-server/` repository.

The web-chat review that produced this handoff used the snapshot:

`acqstore-server-20260814-v1.zip`

The local repository is authoritative if it differs from that snapshot. Report differences; do not silently reconcile them.

Important reference clients in the repository:

```text
docs-dev/reference-clients/neuronal_calcium_linescan/
├── client_originals/
│   └── neuronal_calcium_linescan_analyzer_v1_19_trace_csv_export.html
└── neuronal_calcium_linescan_analyzer_v1_19_trace_csv_export_acqstore_v2.html
```

The first file is the collaborator original.
The second is the current AcqStore-modified client.

The AcqStore-modified client contains clearly delimited additive blocks such as:

```text
ACQSTORE ADDED ... BEGIN
...
ACQSTORE ADDED ... END
```

### Critical client rule

The collaborator original is not to be modified as part of this work.

The AcqStore integration must remain additive. Any proposed change outside AcqStore-owned additive blocks must be explicitly called out and discussed before implementation.

---

## Current architecture

### Desktop/runtime

Keep the current desktop/runtime architecture unchanged for this work.

Current packaging uses `nicegui-pack` / PyInstaller.

The packaged macOS app / Windows executable:

- contains Python and AcqStore dependencies;
- starts the AcqStore FastAPI/Uvicorn service on loopback;
- uses a very thin NiceGUI/pywebview control/status window;
- can serve a bundled static TypeScript/Vue client;
- can open the static viewer/editor in a browser;
- allows a newer hosted static web client to connect to the local loopback API.

NiceGUI is intentionally **out of scope** for this transport patch.

Earlier review found that NiceGUI is somewhat overpowered for the tiny launcher, but it is sufficiently isolated and working. A future migration to a smaller native Python launcher such as Tkinter may simplify lifecycle/packaging, but that is not a prerequisite for the server/client contract work.

Do not introduce Tauri for this work.

---

## Problem being solved

The current AcqStore Server v2 binary plane transport always converts image pixels to float32 before serving them to JavaScript.

This is wasteful for common microscopy data such as uint16.

Example:

```text
native uint16 plane
    ↓
server converts to float32
    ↓
4 bytes / pixel on wire
```

The target is:

```text
native uint16 plane
    ↓
server preserves numeric dtype
    ↓
2 bytes / pixel on wire
```

Likewise preserve supported native `uint8`, `int16`, `uint32`, `float32`, etc. rather than universally coercing to float32.

The numeric scientific values must be preserved.

---

## Verified collaborator-client compatibility

The collaborator client uses a 2-D numeric matrix interface:

```text
raw[y][x]
```

Its downstream analysis does not appear to require the raw matrix rows specifically to be `Float32Array`.

The collaborator code creates `Float32Array` outputs where floating-point derived quantities are actually needed, including:

- corrected images;
- F/F0 images;
- Gaussian-smoothed images;
- ROI traces;
- preprocessing/deconvolution arrays;
- prefix caches.

Therefore this is a valid intended handoff for a uint16 source:

```text
AcqStore uint16
    ↓
Uint16Array row views
    ↓
existing collaborator setImage(...)
    ↓
existing collaborator analysis
```

No collaborator analysis changes are planned.

### Collaborator display compatibility

The collaborator's display path is also numerically dtype-agnostic.

The important display functions read pixel values as:

```text
img[y][x]
```

They:

- calculate percentile-based display ranges;
- normalize values numerically;
- map normalized values through LUT functions;
- write RGBA values into browser `ImageData`.

They do not require `Float32Array` raw input and do not test `instanceof Float32Array` or `BYTES_PER_ELEMENT`.

A raw `Uint16Array` row is therefore expected to display correctly.

### The factor-of-4 caveat

There is one collaborator-side function:

```text
estimatedMatrixBytes(img)
```

which currently returns:

```text
state.height * state.width * 4
```

This is only the Performance / Cache UI's estimated-memory reporting.

It does **not** decode, index, normalize, analyze, or render pixel values.

After AcqStore begins passing `Uint16Array` raw rows, this UI estimate will over-report the memory used by `state.raw` by 2x.

Other factor-of-4 usages are legitimate and should not be confused with this caveat:

- `ImageData` is RGBA and therefore uses 4 output bytes per displayed pixel;
- derived Float32 arrays genuinely use 4 bytes per element;
- RGBA indexing uses `pixelIndex * 4`.

Because the current policy is additive-only, do **not** silently edit the collaborator's `estimatedMatrixBytes()` function during the native-dtype transport work.

Document the inaccurate estimate as a known harmless UI caveat unless the user later explicitly authorizes a collaborator-code modification.

---

## Current AcqStore-added client transport

The current additive AcqStore JavaScript path effectively does:

```text
AcqStore server
    ↓
float32 binary plane
    ↓
AcqStoreReferenceView.fetchPlane()
    ↓
new Float32Array(buffer)
    ↓
planeToRowMajor()
    ↓
copies each row into a new Float32Array
    ↓
existing collaborator setImage(...)
```

The AcqStore reference-view display path separately performs a full physical transpose into another Float32Array for display orientation.

These are AcqStore-owned additions and may be changed without modifying collaborator code.

---

## Agreed first implementation scope

### 1. Keep NiceGUI unchanged

No launcher/runtime rewrite.

No Tauri.

No replacement packaging work.

### 2. Make server binary transport dtype-preserving

The server should no longer universally convert plane data to float32.

Initial supported transport dtypes:

```text
uint8
int8
uint16
int16
uint32
int32
float32
float64
```

Do not support int64, uint64, complex, or BigInt-based browser transport in this first contract.

Unsupported dtypes should fail clearly rather than silently coerce.

### 3. Normalize the transport contract

Expose a normalized transport dtype such as:

```text
dtype: uint16
byteOrder: little
```

Do not require clients to understand arbitrary NumPy dtype syntax such as `<u2`.

Keep the original/source dtype separately as informational metadata if the current API already exposes it.

All multi-byte binary transport should use canonical **little-endian** byte order.

This means a big-endian uint16 source remains uint16 numerically but is emitted as little-endian uint16 bytes.

### 4. Make AcqStore-added JavaScript dtype-aware

`fetchPlane()` should choose the appropriate typed-array constructor from the server transport metadata rather than always doing:

```text
new Float32Array(buffer)
```

Intended mappings include:

```text
uint8   -> Uint8Array
int8    -> Int8Array
uint16  -> Uint16Array
int16   -> Int16Array
uint32  -> Uint32Array
int32   -> Int32Array
float32 -> Float32Array
float64 -> Float64Array
```

Retain byte-length and sample-count validation.

### 5. Remove the row-copy in the additive client adapter

Current AcqStore-owned `planeToRowMajor()` creates new Float32Array rows.

Target behavior is row views over the original typed array using `subarray()`.

Conceptually:

```text
one ArrayBuffer
    ↓
one typed array
    ↓
row subarray views
```

No per-pixel copy.

The collaborator still receives the same logical interface:

```text
rows[y][x]
```

### 6. Treat reference-view transpose separately

The AcqStore-added reference viewer currently physically transposes the complete plane and hard-codes the result as Float32Array.

First preference: remove the physical transpose by representing orientation in viewer/display coordinate mapping.

However, this must be a bounded optimization.

If removing the transpose significantly complicates the existing viewport/axes/reference-view behavior, do not let that block native-dtype transport.

In that case, make the transpose dtype-preserving in the first patch, for example by allocating the same typed-array class as the source, and defer complete transpose removal to a subsequent optimization.

### 7. Preserve current AcqStore client v2 and create v3

Do not overwrite:

```text
docs-dev/reference-clients/neuronal_calcium_linescan/
neuronal_calcium_linescan_analyzer_v1_19_trace_csv_export_acqstore_v2.html
```

Create a new client after implementation:

```text
neuronal_calcium_linescan_analyzer_v1_19_trace_csv_export_acqstore_v3.html
```

The collaborator version remains v1.19.
The AcqStore integration suffix advances because the transport contract is materially changing.

### 8. Keep reusable graft sources synchronized

The monolithic reference client should not become the only implementation of the new dtype decoder.

Inspect the maintained graft-kit / reusable AcqStore-added source files and identify which are canonical.

Expected relevant area includes the neuronal calcium line-scan graft kit, for example:

```text
acqstore-linescan-graft-packet/
└── graft-kit/
    ├── reference-view.js
    ├── load-wiring.template.js
    ├── reference-view.css
    ├── reference-host.html
    └── load-card.html
```

Confirm exact repository paths before implementation.

Update canonical reusable source first or in lockstep with the v3 monolith so the repository does not contain divergent implementations.

### 9. Update server/API tests and contract documentation

Inspect all affected tests before implementation.

Likely areas include:

```text
tests/acqstore_server/v2/
```

with tests covering:

- encoding;
- schemas;
- API responses;
- OpenAPI contract;
- client contract;
- demo/reference client behavior.

Exact affected files must be discovered from the local repository rather than assumed from this handoff.

Required server-side validation should include:

- dtype metadata;
- canonical little-endian output;
- byte length;
- sample count;
- exact pixel-value preservation for supported integer types;
- float32/float64 preservation;
- clear failure for unsupported transport dtypes.

### 10. Regression-test the collaborator handoff

Use a known uint16 acquisition.

Compare the old float32 transport path with the new native-uint16 transport path through the same collaborator analysis.

Representative checks should include:

```text
raw dimensions
selected raw pixel values
F0
F/F0
ROI traces
event count
representative event measurements
representative summary/AUC result
```

Expect identical scientific source values and identical or numerically equivalent downstream results.

The collaborator original must remain unchanged.

---

## Explicitly out of scope for the first patch

Do not mix these into the native-dtype patch:

### Session redesign

A later phase will evolve sessions from primarily storing pre-encoded binary plane bytes toward retaining the loaded scientific `AcqImage` / dataset state.

Conceptual target:

```text
session
   ↓
AcqImage
   ├── plane requests
   ├── ROI state
   └── analysis requests
```

### C/Z/T addressing

A later phase will add explicit channel / Z / T plane addressing for data such as:

```text
C/Y/X
C/Z/Y/X
possibly C/T/Z/Y/X
```

### Large-volume transport / pyramids

After native dtype and explicit plane addressing are stable, evaluate whole-plane versus tiled/pyramidal transport based on actual performance.

### Local API security changes

Hosted static clients connecting to loopback will eventually require tightening the current browser-origin/session security model. Do not silently fold that into this dtype patch unless explicitly requested.

### NiceGUI removal

Not part of this work.

---

## Agreed design decisions

The following questions were already resolved before handoff:

1. **Supported initial wire dtypes:** uint8, int8, uint16, int16, uint32, int32, float32, float64.
2. **Transport dtype representation:** normalized browser-friendly names, not arbitrary NumPy dtype syntax.
3. **Wire byte order:** canonical little-endian.
4. **Reference-view transpose:** try to remove cleanly, but do not let transpose removal block dtype-preserving transport.
5. **New reference-client filename:** `_acqstore_v3.html`.
6. **Old forced-float32 compatibility mode:** do not preserve it unless inspection discovers a known external consumer that depends on the existing `raw-f32` contract.

### Important remaining discovery

Before proposing implementation, inspect the repository for any external or internal clients outside the maintained reference/demo clients that depend on the current forced-float32 v2 wire format.

If such a consumer exists, report it. Do not guess and do not introduce a compatibility mode without discussion.

---

## Expected architectural result

For a common uint16 line-scan:

```text
local TIFF / OIR / CZI / ND2
        ↓
AcqStore
        ↓
NumPy uint16 plane
        ↓
AcqStore Server
        ↓
little-endian uint16 binary
        ↓
Uint16Array in browser
        ↓
zero-copy row subarray views
        ↓
existing collaborator setImage(...)
        ↓
existing collaborator analysis/display
```

Derived quantities that genuinely require floating point continue to use Float32Array in the collaborator code.

For a float32 acquisition, the same transport naturally remains Float32Array.

---

## Required first response from the local agent

Do not implement.

After reading this handoff and inspecting the repository, respond only with an orientation/review covering:

1. Whether the repository matches the current-state description.
2. The exact server files that implement the forced-float32 contract.
3. The exact canonical JavaScript/graft/demo/reference-client files that would need coordinated updates.
4. The exact tests and documentation that would need coordinated updates.
5. Any existing clients that depend on the forced-float32 contract.
6. Any conflicts, missing information, or design issues found.
7. Whether the proposed first implementation slice can preserve the collaborator original byte-for-byte.

Then stop and wait for explicit authorization to make changes.
