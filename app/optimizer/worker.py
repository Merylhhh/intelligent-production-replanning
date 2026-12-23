"""Protocole JSON du solveur natif ; execute dans un processus enfant uniquement."""
import json
import sys
from app.schemas.domain import Factory, Plan, SolveRequest


def main() -> None:
    payload = json.load(sys.stdin)
    try:
        from app.optimizer.cp_sat_model import _solve_native
        result = _solve_native(Factory.model_validate(payload['factory']),
                               SolveRequest.model_validate(payload['request']),
                               Plan.model_validate(payload['previous']) if payload.get('previous') else None,
                               excluded=payload.get('excluded', ()))
    except Exception as error:
        result = Plan(status='UNKNOWN',method='CP-SAT',
                      explanation=[f'Le processus solveur a echoue ({type(error).__name__}). Aucune solution appliquee.'])
    print(result.model_dump_json(),flush=True)


if __name__ == '__main__':
    main()
