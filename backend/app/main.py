from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.routes import actions, admin, auth, documents, health, internal, opportunities, profile, search_now

FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    get_settings().validate_for_startup()
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="OppTracker API", version="0.2.0", lifespan=lifespan)

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(admin.router)
    app.include_router(profile.router)
    app.include_router(opportunities.router)
    app.include_router(actions.router)
    app.include_router(internal.router)
    app.include_router(search_now.router)
    app.include_router(documents.router)

    if FRONTEND_DIST.exists():
        assets_dir = FRONTEND_DIST / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str) -> FileResponse:
            if full_path.startswith(("api/", "internal/")):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")

            candidate = (FRONTEND_DIST / full_path).resolve()
            if candidate.is_file() and str(candidate).startswith(str(FRONTEND_DIST.resolve())):
                return FileResponse(candidate)

            return FileResponse(FRONTEND_DIST / "index.html")
    else:

        @app.get("/", include_in_schema=False)
        def root_placeholder() -> dict:
            return {
                "data": {
                    "app": "OppTracker",
                    "status": "Frontend not built yet. Run `npm run build` in frontend/.",
                }
            }

    return app


app = create_app()
