"""Point d'entree FastAPI ; aucun acces reseau ni creation de schema a l'import."""
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from app.api.routes.production import router
from app.api.routes.telemetry import router as telemetry_router
from app.services.workflow import ConflictError

app = FastAPI(title="Replanification industrielle",version="0.2.0",
              description="MVP synthetique PostgreSQL ; propositions soumises a validation humaine.")
app.include_router(router,prefix="/api")
app.include_router(telemetry_router,prefix="/api")


@app.exception_handler(ConflictError)
async def conflict_handler(request, exc):
    return JSONResponse(status_code=409,content={"detail":str(exc)})


@app.exception_handler(LookupError)
async def not_found_handler(request, exc):
    return JSONResponse(status_code=404,content={"detail":str(exc)})


@app.exception_handler(ValueError)
async def invalid_handler(request, exc):
    # Pydantic errors in domain data are business errors, never raw database URLs.
    return JSONResponse(status_code=422,content={"detail":str(exc)})


@app.exception_handler(SQLAlchemyError)
async def database_handler(request, exc):
    return JSONResponse(status_code=503,content={"detail":"PostgreSQL indisponible ou migrations manquantes. Verifier la configuration locale."})


@app.exception_handler(RuntimeError)
async def configuration_handler(request, exc):
    return JSONResponse(status_code=503,content={"detail":"Configuration ou dependance manquante ; consulter le diagnostic local."})


@app.exception_handler(ImportError)
async def dependency_handler(request, exc):
    return JSONResponse(status_code=503,content={"detail":"Dependance optionnelle au demarrage absente ; installer requirements.txt."})
