from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

router = APIRouter()


@router.get("/status", include_in_schema=False)
async def status(request: Request):
    """Liveness/readiness probe for kamal-proxy and the deploy health check: 200 only if the database answers."""
    try:
        async with request.app.state.session_factory() as session:
            await session.execute(text("SELECT 1"))
    except DBAPIError:
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return {"status": "ok"}
