"""Etat explicite des fonctions implementees et verification du solveur sans persistance."""
from datetime import datetime,timezone
from importlib.metadata import version,PackageNotFoundError

SCHEMA_REVISION = '0006'
_solver_check: dict = {'state':'NOT_CHECKED','reason':'Pas encore verifie dans ce processus backend.'}


def record_solver_result(plan) -> None:
    global _solver_check
    verified = plan.status in {'OPTIMAL','FEASIBLE','INFEASIBLE'}
    _solver_check = dict(state='VERIFIED' if verified else 'NO_USABLE_RESULT',last_status=plan.status,
        checked_at=datetime.now(timezone.utc).isoformat(),computation_seconds=plan.computation_seconds,
        reason='Solveur execute et resultat controle.' if verified else '; '.join(plan.explanation))


def capabilities() -> dict:
    try:
        installed = version('ortools')
    except PackageNotFoundError:
        installed = None
    from app.services.auto_replanning import mode
    return dict(hardware_connected=False,automatic_plan_application=mode() == "automatique",
        acquisition_sources=['SIMULATED','IMPORTED','WOKWI'],
        cp_sat=dict(version=installed,**_solver_check),
        implemented=['PostgreSQL','FastAPI','Streamlit','EDD','ATC','CP-SAT','SimPy',
                     'Simulation de mesures','Ingestion horodatee','Réception MQTT Wokwi','EWMA',
                     'Politique de detection','Validation humaine','Assistance Double DQN et observation FQI / PPO'],
        future=['Capteurs physiques','OPC UA','Connecteurs ERP/MES','CUSUM','Isolation Forest',
                'Gymnasium'])


def verify_solver() -> dict:
    from app.services.data_service import synthetic_factory
    from app.services.scheduling_service import generate
    from app.schemas.domain import SolveRequest
    plan = generate(synthetic_factory(),SolveRequest(method='CP-SAT',seconds=2))
    record_solver_result(plan)
    return dict(capabilities()['cp_sat'],persisted=False,objective=plan.objective,bound=plan.bound)
