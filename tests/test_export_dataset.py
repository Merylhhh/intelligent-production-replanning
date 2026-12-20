from datetime import datetime, timezone
from types import SimpleNamespace
import pytest

from scripts.export_dataset import FIELDS, export_record


def row(payload, **kwargs):
    return SimpleNamespace(id='reading-1',machine_id='M1',source='WOKWI',
        observed_at=datetime(2026,1,1,tzinfo=timezone.utc),planning_time=0,
        payload=payload,analysis={},fault_label=None,fault_id=None,**kwargs)


def test_export_has_requested_alias_columns_and_calculates_gravity_free_acceleration():
    record=export_record(row({'temperature_c':65,'acceleration_x_m_s2':.1,
        'acceleration_y_m_s2':-.2,'acceleration_z_m_s2':9.8,'current_a':12.1,
        'pieces_per_min':1.99,'cycle_time_s':30.1,'running':True}))
    assert all(name in FIELDS for name in ('accel_x','accel_y','accel_z','accel_amplitude','current','pieces_per_min'))
    assert record['accel_amplitude']==pytest.approx((.1**2+.2**2+(.01)**2)**.5)
    assert record['current']==record['current_a']==12.1
    assert record['pieces_per_min']==1.99


def test_export_keeps_legacy_missing_metrics_blank():
    record=export_record(row({'temperature_c':65,'vibration_mm_s':2,'running':True}))
    assert record['accel_x'] is None and record['accel_y'] is None and record['accel_z'] is None
    assert record['accel_amplitude'] is None and record['current'] is None
    assert record['pieces_per_min'] is None
