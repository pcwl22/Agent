"""Aggregate evaluation-domain routers without owning route behavior."""
from fastapi import APIRouter, Depends

from app.auth import require_api_key
from app.routers import evaluation_runs, feedback, real_samples

router = APIRouter(dependencies=[Depends(require_api_key)])
router.include_router(evaluation_runs.router)
router.include_router(real_samples.router)
router.include_router(feedback.router)
