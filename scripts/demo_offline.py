"""Demonstration du noyau sans serveur ; aucune persistance de remplacement."""
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services.data_service import synthetic_factory
from app.services.scheduling_service import generate
from app.services.event_service import apply_event
from app.schemas.domain import EventInput, SolveRequest
from app.kpis.metrics import calculate
from app.monitoring.rules import detect
from app.validation.plans import validate_plan


def main():
    factory = synthetic_factory()
    initial = generate(factory,SolveRequest(method='EDD'))
    report = {'mode':'DOMAIN_ONLY_NO_DATABASE','initial':calculate(factory,initial),'scenarios':[]}
    events = [dict(type='MACHINE_DOWN',resource_id='M2',time=50,duration=120),
              dict(type='MACHINE_DELAY',resource_id='M1',time=50,duration=40),
              dict(type='MOLD_UNAVAILABLE',resource_id='MO1',time=50,duration=120),
              dict(type='URGENT_ORDER',time=50,order=dict(id='URG-001',product_id='P2',quantity=40,
                                                        received=50,deadline=180,priority=10))]
    for payload in events:
        updated,affected = apply_event(factory,EventInput.model_validate(payload),initial)
        result = generate(updated,SolveRequest(method='ATC'),initial)
        errors = validate_plan(updated,result,initial)
        if errors:
            raise RuntimeError(errors)
        report['scenarios'].append(dict(event=payload['type'],status=result.status,affected=affected,
                                       alerts=len(detect(updated,initial)),kpis=calculate(updated,result,initial)))
    print(json.dumps(report,indent=2))


if __name__ == '__main__':
    main()
