from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from app.api.health import router as health_router
from app.api.v1.auth import login, refresh_token
from app.api.v1.auth import router as auth_router
from app.api.v1.contact import router as contact_router
from app.api.v1.content import router as content_router
from app.api.v1.resume import router as resume_router
from app.api.v1.uploads import router as uploads_router
from app.core.config import settings
from app.services.uploads import upload_directory


def create_app() -> FastAPI:
    upload_directory()
    app = FastAPI(
        title=settings.app_name,
        debug=settings.debug,
        version="0.1.0",
    )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> Response:
        if request.scope.get("endpoint") in (login, refresh_token):
            # Validation errors can contain the entire submitted credentials object.
            return JSONResponse(
                status_code=422,
                content={
                    "detail": [
                        {
                            "loc": ["body"],
                            "msg": "Invalid authentication request.",
                            "type": "value_error",
                        }
                    ]
                },
            )
        return await request_validation_exception_handler(request, exc)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health_router, tags=["health"])
    app.include_router(auth_router, prefix=settings.api_v1_prefix)
    app.include_router(content_router, prefix=settings.api_v1_prefix)
    app.include_router(resume_router, prefix=settings.api_v1_prefix)
    app.include_router(contact_router, prefix=settings.api_v1_prefix)
    app.include_router(uploads_router, prefix=settings.api_v1_prefix)
    app.mount(
        settings.upload_mount_path,
        StaticFiles(directory=settings.upload_dir),
        name="uploads",
    )

    return app


app = create_app()
