"""Read and update the service-owned catalog cache."""

import json
import sqlite3
from datetime import UTC, datetime

from few_chat2agent.shared.contracts.wire import CATALOG_LIMIT, BannerCatalog


def read_state(db, backend):
    row = db.execute(
        """SELECT CASE WHEN length(CAST(payload AS BLOB)) <= ? THEN payload END
        FROM caches WHERE backend=? AND name='models'""",
        (CATALOG_LIMIT, backend.identifier),
    ).fetchone()
    if not row:
        return dict(current=None, previous=None, history=[])
    if row[0] is None:
        raise ValueError("Catalog exceeds size limit")
    return backend.model_catalog.validate_state(json.loads(row[0]))


def save_state(db, backend, state):
    payload = json.dumps(state, allow_nan=False)
    if len(payload.encode()) > CATALOG_LIMIT:
        raise ValueError("Catalog exceeds size limit")
    db.execute(
        """INSERT INTO caches VALUES (?,'models',?)
        ON CONFLICT(backend,name) DO UPDATE SET payload=excluded.payload""",
        (backend.identifier, payload),
    )


def compact(backend, view, diagnostic=""):
    models = None
    if view.models is not None:
        models = {
            name: dict(efforts=info["efforts"], default_effort=info["default_effort"])
            for name, info in view.models.items()
        }
    diff = None
    if view.diff is not None:
        diff = {key: list(view.diff[key]) for key in ("added", "removed", "changed")}
    response = BannerCatalog.model_validate(
        dict(
            type="few-chat2agent.banner-catalog",
            version=1,
            backend=backend.identifier,
            models=models,
            client=view.client,
            stale=view.stale,
            diff=diff,
            diagnostic=diagnostic,
        )
    )
    if len(response.model_dump_json().encode()) > CATALOG_LIMIT:
        raise ValueError("Catalog response exceeds size limit")
    return response.model_dump()


def banner_view(backend, settings, store, now):
    catalog = backend.model_catalog
    with store.snapshot() as db:
        state = read_state(db, backend)
    view = catalog.catalog_view(state, settings, now)
    if view.models is not None and not view.stale:
        return compact(backend, view)
    try:
        current = catalog.native_snapshot(settings, now)
        with store.transaction() as db:
            state = read_state(db, backend)
            view = catalog.catalog_view(state, settings, now)
            if view.models is not None and not view.stale:
                return compact(backend, view)
            updated = catalog.updated_state(state, current, now)
            response = compact(backend, catalog.catalog_view(updated, settings, now))
            save_state(db, backend, updated)
            return response
    except (OSError, ValueError, RecursionError, OverflowError, sqlite3.Error):
        return compact(
            backend,
            view,
            "Model catalog refresh unavailable: check the local native cache.\n",
        )


def catalog_view(action, load_settings, store):
    from few_chat2agent.worker.engines.backends import Capability, get_backend

    settings = load_settings()
    backend = get_backend(settings.backend)
    if Capability.MODEL_CATALOG not in backend.capabilities:
        if action != "status":
            raise ValueError("Model catalog: Not implemented")
        return dict(
            type="few-chat2agent.models",
            version=1,
            output="Model catalog: Not implemented\n",
        )

    catalog = backend.model_catalog
    now = datetime.now(UTC)
    if action == "banner":
        return banner_view(backend, settings, store, now)
    current = catalog.native_snapshot(settings, now) if action == "refresh" else None
    with store.transaction() if current else store.snapshot() as db:
        state = read_state(db, backend)
        if current:
            state = catalog.updated_state(state, current, now)
            save_state(db, backend, state)
    return catalog.render_service(state, settings, now)
