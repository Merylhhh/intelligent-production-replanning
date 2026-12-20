"""Mesures horodatees : aucune source LIVE sans connecteur physique implemente."""
from typing import Literal
from math import sqrt
from uuid import uuid4
from pydantic import AwareDatetime,Field,model_validator
from app.schemas.domain import Contract


class Reading(Contract):
    id: str = Field(default_factory=lambda:str(uuid4()),min_length=1,max_length=100)
    machine_id: str = Field(min_length=1,max_length=100)
    source: Literal['SIMULATED','IMPORTED','WOKWI','GENERATOR']
    timestamp: AwareDatetime
    time: int = Field(ge=0,le=1000000)
    temperature_c: float = Field(ge=-50,le=500,allow_inf_nan=False)
    acceleration_x_m_s2: float | None = Field(default=None,ge=-200,le=200,allow_inf_nan=False)
    acceleration_y_m_s2: float | None = Field(default=None,ge=-200,le=200,allow_inf_nan=False)
    acceleration_z_m_s2: float | None = Field(default=None,ge=-200,le=200,allow_inf_nan=False)
    accel_amplitude: float | None = Field(default=None,ge=0,le=400,allow_inf_nan=False)
    vibration_mm_s: float | None = Field(default=None,ge=0,le=100,allow_inf_nan=False)
    cycle_time_s: float | None = Field(default=None,ge=0,le=86400,allow_inf_nan=False,strict=True)
    current_a: float | None = Field(default=None,ge=0,le=1000,allow_inf_nan=False)
    pieces_per_min: float | None = Field(default=None,ge=0,le=100000,allow_inf_nan=False)
    produced_quantity: int | None = Field(default=None,ge=0,le=1000000,strict=True)
    running: bool | None = None
    fault_label: Literal['normal','thermique','vibration','arret'] | None = Field(default=None, exclude=True)
    fault_id: str | None = Field(default=None, max_length=100, exclude=True)

    @model_validator(mode='after')
    def consistent_cycle(self):
        if self.produced_quantity and self.cycle_time_s == 0:
            raise ValueError('Cycle nul incompatible avec une production positive.')
        if self.produced_quantity == 0 and self.cycle_time_s not in (None, 0):
            raise ValueError('Aucun cycle termine pour cette mesure.')
        if self.running is False and self.produced_quantity not in (None, 0):
            raise ValueError('Production impossible pendant un arret.')
        return self


class MonitorConfig(Contract):
    alpha: float = Field(default=.3,gt=0,le=1,allow_inf_nan=False)
    target_temperature: float = Field(default=60,ge=-50,le=400,allow_inf_nan=False)
    baseline_sigma: float = Field(default=1,gt=0,le=100,allow_inf_nan=False)
    limit_sigma: float = Field(default=3,ge=1,le=6,allow_inf_nan=False)
    warmup: int = Field(default=5,ge=2,le=100)
    consecutive: int = Field(default=2,ge=1,le=20)
    temperature_limit: float = Field(default=80,ge=-50,le=500,allow_inf_nan=False)
    stop_minutes: int = Field(default=120,ge=1,le=1440)
    precaution_minutes: int = Field(default=15,ge=1,le=1440)

    @model_validator(mode='after')
    def coherent_reference(self):
        if self.temperature_limit<=self.target_temperature:
            raise ValueError('Le seuil thermique doit etre superieur a la cible EWMA')
        return self


class IngestRequest(Contract):
    readings: list[Reading] = Field(min_length=1,max_length=500)
    config: MonitorConfig = Field(default_factory=MonitorConfig)
    policy_mode: Literal['REVIEW','AUTO_STOP'] = 'REVIEW'
    expected_revision: int | None = Field(default=None,ge=0)
    expected_plan_id: str | None = None


def with_acceleration_amplitude(reading: Reading) -> Reading:
    """Recompute gravity-free acceleration only when all three axes are present."""
    axes = (reading.acceleration_x_m_s2, reading.acceleration_y_m_s2, reading.acceleration_z_m_s2)
    amplitude = (sqrt(axes[0] ** 2 + axes[1] ** 2 + (axes[2] - 9.81) ** 2)
                 if all(value is not None for value in axes) else None)
    return reading.model_copy(update={"accel_amplitude": amplitude})


class StopConfirmation(Contract):
    duration_minutes: int = Field(ge=1, le=1000000, strict=True)
    review_id: str = Field(pattern=r'^[0-9a-f]{64}$')


class SensorSimulation(Contract):
    machine_id: str = Field(min_length=1,max_length=100)
    scenario: Literal['NORMAL','TEMPERATURE_DRIFT','STOP'] = 'TEMPERATURE_DRIFT'
    count: int = Field(default=18,ge=5,le=200)
    interval_minutes: int = Field(default=1,ge=1,le=60)
    start_time: int | None = Field(default=None,ge=0)
    seed: int = Field(default=42,ge=0,le=1000000)
    config: MonitorConfig = Field(default_factory=MonitorConfig)
    policy_mode: Literal['REVIEW','AUTO_STOP'] = 'REVIEW'
