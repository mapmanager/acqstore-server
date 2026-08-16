# Web Dataset API

The additive `/api/v2/datasets` API presents loaded AcqStore acquisitions using
the same AcqStore Web Dataset v1 documents produced by the static web exporter.
It is intended for thin browser clients such as CloudScope Web.

## Browser workflow

1. `POST /api/v2/datasets/pick` with `{"kind":"file"}`, `folder`, or `csv`.
   The server opens the native picker on the machine where AcqStore Server runs.
2. Read `manifestUrl` from the response.
3. Follow the manifest's image `href` values and the image document's resource
   links. JSON and CSV resources use the static-export shapes unchanged.
4. Fetch image planes from the image `href`, passing `channel`, `z`, `t`, and
   `level=0`. Plane bytes are little-endian and described by the
   `X-AcqStore-Dtype`, `X-AcqStore-Byte-Order`, and `X-AcqStore-Shape` headers.
5. Read each manifest row's optional `load_state` to show whether primary pixels
   and analysis CSV data are currently resident.
6. Explicitly release one image with
   `DELETE /api/v2/datasets/{dataset_id}/images/{image_id}/loaded-data`.
7. `DELETE /api/v2/datasets/{dataset_id}` when the client switches or closes the
   dataset.

`POST /api/v2/datasets/open` provides the same operation for trusted local
clients that already have a server-visible path. Browser picker responses expose
only an opaque dataset ID and resource URLs; they do not return the selected
local path.

Collection open reads file headers and JSON sidecars with primary pixels and
analysis CSV tables unloaded. Plane and analysis endpoints ensure their own
resources on demand. Loaded resources remain resident across image selection
changes until explicitly unloaded or the dataset is closed.

Dataset expiration is disabled by default because the local viewer uses explicit
resource ownership. Deployments that require abandoned-session eviction may set
`ACQSTORE_WEB_DATASET_TTL_SECONDS` to a positive sliding idle timeout. Setting it
to `0` or leaving it unset disables expiration.

## Existing web exports

`POST /api/v2/web-exports/pick` opens a native folder picker for an existing
AcqStore Web Dataset v1 export. The selected directory must contain
`dataset.json` directly. The response provides an opaque `manifestUrl`; relative
JSON, CSV, and OME-Zarr resources are served beneath that URL with byte-range
support. Requests are contained to the selected root, including after symlink
resolution. `DELETE /api/v2/web-exports/{export_id}` closes the serving session.
