import subprocess
from types import SimpleNamespace
import pytest
from app.optimizer.cp_sat_model import solve_cp_sat
from app.schemas.domain import SolveRequest
from app.services.data_service import synthetic_factory


def test_native_crash_returns_unknown_instead_of_killing_api(monkeypatch):
    monkeypatch.setattr(subprocess,'run',lambda *args,**kwargs:SimpleNamespace(returncode=-1073741819,stdout='',stderr='private diagnostic'))
    result=solve_cp_sat(synthetic_factory(),SolveRequest(seconds=1))
    assert result.status=='UNKNOWN' and not result.tasks
    assert 'private diagnostic' not in str(result)


def test_native_timeout_is_bounded(monkeypatch):
    def timeout(*args,**kwargs):
        assert kwargs['timeout']==21
        assert kwargs.get('shell',False) is False
        raise subprocess.TimeoutExpired('solver',21)
    monkeypatch.setattr(subprocess,'run',timeout)
    assert solve_cp_sat(synthetic_factory(),SolveRequest(seconds=1)).status=='UNKNOWN'


def test_invalid_worker_response_is_not_accepted(monkeypatch):
    monkeypatch.setattr(subprocess,'run',lambda *a,**kw:SimpleNamespace(returncode=0,stdout='not json'))
    assert solve_cp_sat(synthetic_factory(),SolveRequest(seconds=1)).status=='UNKNOWN'
