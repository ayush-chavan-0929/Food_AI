from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.api.routes import router as api_router
from app.core.config import get_settings
from app.core.database import SessionLocal, init_db
from app.services.seed_data import seed_database_if_empty

APP_DIR = Path(__file__).resolve().parent


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    db = SessionLocal()
    try:
        seed_database_if_empty(db)
    finally:
        db.close()
    yield


settings = get_settings()
app = FastAPI(
    title=settings.app_name,
    description=(
        "AI-Based Food Surplus Prediction and Redistribution Optimisation Framework. "
        "Includes demand forecasting, deterministic food-safety filtering, recipient matching, "
        "OR-Tools optimisation, collection tracking, and optional Google Gemini free-tier assistant."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
app.include_router(api_router)


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def serve_dashboard(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")
