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
5. `DELETE /api/v2/datasets/{dataset_id}` when the client switches or closes the
   dataset. Idle sessions also expire.

`POST /api/v2/datasets/open` provides the same operation for trusted local
clients that already have a server-visible path. Browser picker responses expose
only an opaque dataset ID and resource URLs; they do not return the selected
local path.

The first implementation eagerly loads image and analysis data, matching static
export behavior. Lazy hydration, remote-server security, and broader session
redesign remain separate work.
