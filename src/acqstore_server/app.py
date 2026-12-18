"""FastAPI / NiceGUI entry for AcqStore Server (API v2)."""

from __future__ import annotations

import os
import sys
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from acqstore_server.constants import (
    APP_NAME,
    APP_VERSION,
    DEFAULT_HOST,
    DEFAULT_PORT,
    DEFAULT_UI_PORT,
    PickFileFn,
)
from acqstore_server.dialogs import pick_acquisition_file
from acqstore_server.logging_setup import ensure_logging, get_logger, log_file_path
from acqstore_server.v2.demo import register_demo_routes as register_v2_demo_routes
from acqstore_server.v2.dataset_routes import WebDatasetStore, create_dataset_router
from acqstore_server.v2.open_service import open_acquisition
from acqstore_server.v2.routes import (
    OpenAcquisitionFn,
    create_router as create_v2_router,
)
from acqstore_server.v2.session_store import SessionStore
from acqstore_server.v2.web_export_routes import WebExportStore, create_web_export_router

_TRUE = {'1', 'true', 'yes', 'y', 'on'}

logger = get_logger('app')


def _env_true(name: str, default: str = '0') -> bool:
    return os.environ.get(name, default).strip().lower() in _TRUE


def _web_dataset_ttl_seconds() -> float | None:
    """Return the optional web-dataset idle TTL; disabled by default."""
    raw = os.environ.get('ACQSTORE_WEB_DATASET_TTL_SECONDS', '').strip()
    if not raw or raw == '0':
        return None
    value = float(raw)
    if value <= 0:
        raise ValueError('ACQSTORE_WEB_DATASET_TTL_SECONDS must be positive or 0')
    return value


def attach_api(
    app: Any,
    *,
    session_store: SessionStore | None = None,
    dataset_store: WebDatasetStore | None = None,
    web_export_store: WebExportStore | None = None,
    pick_file_fn: PickFileFn | None = None,
    open_fn: OpenAcquisitionFn = open_acquisition,
    include_root_json: bool = False,
    mount_demo: bool = True,
) -> SessionStore:
    """Attach API v2 routes (and optional demo / root JSON) to an ASGI app.

    Args:
        app: FastAPI or NiceGUI app.
        session_store: Optional in-memory session store (tests / embedding).
        pick_file_fn: Optional native file picker override.
        open_fn: Acquisition opener (tests may inject).
        include_root_json: When true, register ``GET /`` discovery JSON.
        mount_demo: When true, register ``/demo/v2/`` and ``/demo/`` redirect.

    Returns:
        The session store bound to the mounted router.
    """
    store = session_store or SessionStore()
    web_dataset_store = dataset_store or WebDatasetStore(
        ttl_seconds=_web_dataset_ttl_seconds()
    )
    export_store = web_export_store or WebExportStore()
    pick_file = pick_file_fn or pick_acquisition_file
    app.include_router(create_v2_router(store=store, pick_file=pick_file, open_fn=open_fn))
    app.include_router(create_dataset_router(web_dataset_store))
    app.include_router(create_web_export_router(export_store))
    if mount_demo:
        register_v2_demo_routes(app)
    if include_root_json:

        @app.get('/')
        def root() -> dict[str, object]:
            host = os.environ.get('ACQSTORE_SERVER_HOST', DEFAULT_HOST)
            port = int(os.environ.get('ACQSTORE_SERVER_PORT', str(DEFAULT_PORT)))
            return {
                'ok': True,
                'app': APP_NAME,
                'version': APP_VERSION,
                'bind': f'{host}:{port}',
                'api': '/api/v2',
                'health': '/api/v2/health',
                'docs': '/docs',
                'demo': '/demo/v2/',
                'hint': 'Clients: POST /api/v2/pick-and-open or /api/v2/open.',
            }

    return store


def create_app(
    *,
    session_store: SessionStore | None = None,
    dataset_store: WebDatasetStore | None = None,
    web_export_store: WebExportStore | None = None,
    pick_file_fn: PickFileFn | None = None,
    open_fn: OpenAcquisitionFn = open_acquisition,
) -> FastAPI:
    """Build the AcqStore Server ASGI app (API-only / CLI mode).

    Args:
        session_store: Optional store override (tests).
        pick_file_fn: Optional native/open picker override (tests).
        open_fn: Optional acquisition opener override (tests).

    Returns:
        Configured :class:`fastapi.FastAPI` instance.
    """
    ensure_logging()
    app = FastAPI(
        title='AcqStore Server',
        version=APP_VERSION,
        description=(
            'Local HTTP API for opening acquisition files with AcqStore and '
            'serving selected two-dimensional channel planes. Use /docs for '
            'interactive OpenAPI. Demo UI at /demo/v2/.'
        ),
        docs_url='/docs',
        redoc_url='/redoc',
        openapi_url='/openapi.json',
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=['*'],
        allow_credentials=False,
        allow_methods=['*'],
        allow_headers=['*'],
        expose_headers=[
            'X-AcqStore-Dtype',
            'X-AcqStore-Byte-Order',
            'X-AcqStore-Shape',
        ],
    )
    attach_api(
        app,
        session_store=session_store,
        dataset_store=dataset_store,
        web_export_store=web_export_store,
        pick_file_fn=pick_file_fn,
        open_fn=open_fn,
        include_root_json=True,
        mount_demo=True,
    )
    return app


def resolve_bind(
    host: str | None = None,
    port: int | None = None,
) -> tuple[str, int]:
    """Resolve API bind host/port from args or environment.

    Args:
        host: Explicit host, or ``None`` to use ``ACQSTORE_SERVER_HOST`` / default.
        port: Explicit port, or ``None`` to use ``ACQSTORE_SERVER_PORT`` / default.

    Returns:
        ``(host, port)`` suitable for localhost-only serving.

    Raises:
        ValueError: If the resolved host is not loopback.
    """
    resolved_host = (
        host
        if host is not None
        else os.environ.get('ACQSTORE_SERVER_HOST', DEFAULT_HOST)
    )
    if port is not None:
        resolved_port = int(port)
    else:
        resolved_port = int(os.environ.get('ACQSTORE_SERVER_PORT', str(DEFAULT_PORT)))
    if resolved_host not in {'127.0.0.1', 'localhost'}:
        raise ValueError(
            f'AcqStore Server binds localhost only; refused host={resolved_host!r}. '
            'Use host=127.0.0.1 or set ACQSTORE_SERVER_HOST=127.0.0.1'
        )
    return resolved_host, resolved_port


def resolve_ui_bind(
    host: str | None = None,
    port: int | None = None,
) -> tuple[str, int]:
    """Resolve NiceGUI status-window bind host/port.

    Args:
        host: Explicit host, or ``None`` to use ``ACQSTORE_SERVER_UI_HOST`` /
            ``ACQSTORE_SERVER_HOST`` / default.
        port: Explicit port, or ``None`` to use ``ACQSTORE_SERVER_UI_PORT`` /
            default UI port (``8766``).

    Returns:
        ``(host, port)`` for the status UI listener.

    Raises:
        ValueError: If the resolved host is not loopback.
    """
    resolved_host = (
        host
        if host is not None
        else os.environ.get(
            'ACQSTORE_SERVER_UI_HOST',
            os.environ.get('ACQSTORE_SERVER_HOST', DEFAULT_HOST),
        )
    )
    if port is not None:
        resolved_port = int(port)
    else:
        resolved_port = int(
            os.environ.get('ACQSTORE_SERVER_UI_PORT', str(DEFAULT_UI_PORT))
        )
    if resolved_host not in {'127.0.0.1', 'localhost'}:
        raise ValueError(
            f'AcqStore Server UI binds localhost only; refused host={resolved_host!r}.'
        )
    return resolved_host, resolved_port


def _resolve_bind() -> tuple[str, int]:
    """CLI API bind helper; exits the process on invalid host (legacy behavior)."""
    try:
        return resolve_bind()
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc


def _resolve_ui_bind() -> tuple[str, int]:
    """CLI UI bind helper; exits the process on invalid host."""
    try:
        return resolve_ui_bind()
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc


def main_uvicorn() -> None:
    """Run API-only uvicorn (no native window)."""
    from acqstore_server.runtime import (
        PortInUseError,
        ServerController,
        looks_like_running_desktop,
    )

    ensure_logging()
    host, port = _resolve_bind()
    ui_host, ui_port = _resolve_ui_bind()

    if looks_like_running_desktop(
        api_host=host,
        api_port=port,
        ui_host=ui_host,
        ui_port=ui_port,
    ):
        print(
            f'[acqstore_server] AcqStore Server desktop already looks running '
            f'(server {host}:{port}, UI {ui_host}:{ui_port}).\n'
            f'  Use the open status window, or Quit that window first.\n'
            f'  From the GUI: Free server port, then Start server if needed.',
            file=sys.stderr,
        )
        raise SystemExit(0)

    controller = ServerController()
    try:
        status = controller.start(host=host, port=port, app=create_app())
    except Exception as exc:  # noqa: BLE001 — CLI surfaces typed runtime errors
        if isinstance(exc, PortInUseError):
            logger.error('Port %s already in use: %s', port, exc)
            print(
                f'[acqstore_server] ERROR: port {port} is already in use.\n'
                f'  If a desktop window is open, Quit it or use Free server port there.\n'
                f'  Or inspect/kill the listener:\n'
                f'    lsof -nP -iTCP:{port} -sTCP:LISTEN\n'
                f'    kill $(lsof -nP -iTCP:{port} -sTCP:LISTEN -t)',
                file=sys.stderr,
            )
            raise SystemExit(1) from exc
        raise

    logger.info('%s v%s listening http://%s:%s', APP_NAME, APP_VERSION, host, port)
    logger.info('health http://%s:%s/api/v2/health', host, port)
    logger.info('demo http://%s:%s/demo/v2/', host, port)
    logger.info('log file %s', log_file_path())
    print(f'[acqstore_server] {APP_NAME} v{APP_VERSION}')
    print(f'[acqstore_server] listening {status.base_url}')
    print(f'[acqstore_server] demo {status.base_url}/demo/v2/')
    print(f'[acqstore_server] API docs {status.base_url}/docs')
    print(f'[acqstore_server] log {log_file_path()}')
    print('[acqstore_server] stop: Ctrl+C in this terminal')
    print(
        f'[acqstore_server] if port busy: '
        f'kill $(lsof -nP -iTCP:{port} -sTCP:LISTEN -t)'
    )

    try:
        controller.wait()
    except KeyboardInterrupt:
        controller.stop()


def native_ui_run_kwargs(*, host: str, port: int) -> dict[str, object]:
    """Return ``ui.run`` kwargs for the native status window.

    The status UI no longer serves API binary planes; ``gzip_middleware_factory``
    remains disabled so a future co-mount cannot regress plane latency.

    Window geometry (``x`` / ``y`` / ``width`` / ``height``) and
    ``confirm_close`` are set via :func:`configure_native_status_window` on
    ``app.native.window_args`` before ``ui.run`` — not via ``window_size``.

    Args:
        host: Bind host for ``ui.run`` (status UI only).
        port: Bind port for ``ui.run`` (status UI only; default ``8766``).

    Returns:
        Keyword arguments for :func:`nicegui.ui.run`.
    """
    return {
        'host': host,
        'port': port,
        'title': 'AcqStore Server',
        'native': True,
        'reload': False,
        'dark': True,
        'show': True,
        'storage_secret': 'acqstore-server-local',
        # API docs live on the ServerController port, not the status UI.
        'fastapi_docs': False,
        'show_welcome_message': False,
        'gzip_middleware_factory': None,
    }


# Hardcoded initial native status-window geometry (pywebview create_window).
_NATIVE_WINDOW_X = 80
_NATIVE_WINDOW_Y = 80
_NATIVE_WINDOW_WIDTH = 720
_NATIVE_WINDOW_HEIGHT = 380


def configure_native_status_window(nicegui_app: Any | None = None) -> None:
    """Set pywebview window geometry / confirm_close before ``ui.run``.

    Populates ``app.native.window_args`` so NiceGUI passes them to
    ``webview.create_window``. Call from the parent process before ``ui.run``,
    and again from ``__mp_main__`` on macOS spawn (configure only — never
    ``ui.run`` from the child).

    Args:
        nicegui_app: Optional NiceGUI ``app`` object. When ``None``, imports
            ``nicegui.app``.

    Returns:
        None.
    """
    if nicegui_app is None:
        from nicegui import app as nicegui_app  # noqa: PLC0415
    nicegui_app.native.window_args.update({
        'x': _NATIVE_WINDOW_X,
        'y': _NATIVE_WINDOW_Y,
        'width': _NATIVE_WINDOW_WIDTH,
        'height': _NATIVE_WINDOW_HEIGHT,
        'confirm_close': True,
    })
    logger.info(
        'native status window_args: %s',
        nicegui_app.native.window_args,
    )


def main_native() -> None:
    """Run NiceGUI status UI as a client of :class:`ServerController`.

    Requires the ``desktop`` extra (``acqstore-server[desktop]``). The HTTP
    server listens on the API bind (default ``127.0.0.1:8767``). The status
    window listens on the UI bind (default ``127.0.0.1:8766``).
    """
    try:
        from nicegui import app as nicegui_app
        from nicegui import ui
    except ImportError as exc:
        raise SystemExit(
            'NiceGUI is required for the desktop status window.\n'
            '  Install with: pip install \'acqstore-server[desktop]\'\n'
            '  Or in this repo: uv sync  (includes the desktop group)\n'
            '  For API-only: uv run python -m acqstore_server'
        ) from exc

    from acqstore_server.runtime import (
        PortInUseError,
        ServerController,
        ServerError,
        bind_available,
        looks_like_running_desktop,
    )
    from acqstore_server.status_ui import build_status_page

    ensure_logging()
    api_host, api_port = _resolve_bind()
    ui_host, ui_port = _resolve_ui_bind()

    if looks_like_running_desktop(
        api_host=api_host,
        api_port=api_port,
        ui_host=ui_host,
        ui_port=ui_port,
    ):
        print(
            f'[acqstore_server] AcqStore Server already looks running '
            f'(server {api_host}:{api_port}, UI {ui_host}:{ui_port}).\n'
            f'  Use the existing status window, or Quit it first.\n'
            f'  If no window is visible (stale process), free both ports:\n'
            f'    lsof -nP -iTCP:{ui_port} -sTCP:LISTEN\n'
            f'    lsof -nP -iTCP:{api_port} -sTCP:LISTEN\n'
            f'    kill $(lsof -nP -iTCP:{ui_port} -sTCP:LISTEN -t) '
            f'$(lsof -nP -iTCP:{api_port} -sTCP:LISTEN -t)',
            file=sys.stderr,
        )
        raise SystemExit(0)

    if not bind_available(ui_host, ui_port):
        print(
            f'[acqstore_server] ERROR: status UI port {ui_host}:{ui_port} is in use,\n'
            f'  but the server port {api_host}:{api_port} may still be free.\n'
            f'  Free or quit whatever holds {ui_port}, then retry:\n'
            f'    lsof -nP -iTCP:{ui_port} -sTCP:LISTEN\n'
            f'    kill $(lsof -nP -iTCP:{ui_port} -sTCP:LISTEN -t)',
            file=sys.stderr,
        )
        raise SystemExit(1)

    controller = ServerController()

    try:
        status = controller.start(host=api_host, port=api_port)
        logger.info('Server started at %s', status.base_url)
    except PortInUseError as exc:
        logger.error('Server port in use at startup: %s', exc)
        print(
            f'[acqstore_server] WARNING: could not auto-start server on '
            f'{api_host}:{api_port}: {exc}\n'
            f'  Status UI will still open. Use Free server port, then Start server.',
            file=sys.stderr,
        )
    except ServerError as exc:
        logger.error('Server failed to auto-start: %s', exc)
        print(
            f'[acqstore_server] WARNING: could not auto-start server: {exc}\n'
            f'  Use Start server in the status window to retry.',
            file=sys.stderr,
        )

    @nicegui_app.on_shutdown
    def _stop_api_on_shutdown() -> None:
        controller.stop()
        # Closing the native window (red X) must release ports for the next launch.
        from acqstore_server.status_ui import _force_process_exit

        _force_process_exit()

    @ui.page('/')
    def _status_page() -> None:
        build_status_page(
            controller=controller,
            api_host=api_host,
            api_port=api_port,
        )

    api_base = f'http://{api_host}:{api_port}'
    logger.info(
        '%s v%s status UI http://%s:%s (server %s)',
        APP_NAME,
        APP_VERSION,
        ui_host,
        ui_port,
        api_base,
    )
    print(f'[acqstore_server] {APP_NAME} v{APP_VERSION} (native status UI)')
    print(f'[acqstore_server] status UI http://{ui_host}:{ui_port}')
    print(f'[acqstore_server] server {api_base}')
    print(f'[acqstore_server] demo {api_base}/demo/v2/')
    print(f'[acqstore_server] log {log_file_path()}')
    print('[acqstore_server] Quit the status window to stop the server')

    configure_native_status_window(nicegui_app)
    ui.run(**native_ui_run_kwargs(host=ui_host, port=ui_port))


def main() -> None:
    """Entry: native status UI when ``ACQSTORE_SERVER_NATIVE=1``, else uvicorn.

    ``--version`` / ``-V`` prints the package version and exits.
    """
    if len(sys.argv) > 1 and sys.argv[1] in {'--version', '-V'}:
        print(f'acqstore-server {APP_VERSION}')
        return
    if _env_true('ACQSTORE_SERVER_NATIVE'):
        main_native()
    else:
        main_uvicorn()


# No module-level app: importing this module (as embedders such as CloudScope
# do, via ``ServerController``) must not build an app.
# ASGI target: ``uvicorn --factory acqstore_server.app:create_app``.
