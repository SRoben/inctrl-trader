from fastapi import APIRouter

from app.ai_routes import router as ai_router
from app.alpha_routes import router as alpha_router
from app.audit import router as audit_router
from app.decision_analytics_routes import router as decision_analytics_router
from app.event_routes import router as event_router
from app.health import router as health_router
from app.performance_routes import router as performance_router
from app.portfolio_allocation_routes import router as portfolio_allocation_router
from app.research_routes import router as research_router
from app.risk_intelligence_routes import router as risk_intelligence_router
from app.trading_routes import router as trading_router
from app.worker_routes import router as worker_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(audit_router)
api_router.include_router(trading_router)
api_router.include_router(decision_analytics_router)
api_router.include_router(event_router)
api_router.include_router(worker_router)
api_router.include_router(research_router)
api_router.include_router(performance_router)
api_router.include_router(ai_router)
api_router.include_router(alpha_router)
api_router.include_router(risk_intelligence_router)
api_router.include_router(portfolio_allocation_router)
