from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from database import init_db
from routers import encouragement, gmail, jobs


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="Olive & Gold · Career Command Center API",
    description="Personal job discovery, eligibility scoring, application tracking, and daily scripture encouragement API.",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(encouragement.router)
app.include_router(jobs.router)
app.include_router(gmail.router)

static_dir = Path("static")
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=static_dir), name="static")


@app.get("/", include_in_schema=False)
def serve_dashboard():
    return FileResponse("static/index.html")
