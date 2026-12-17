# Four-machine Wokwi sensor automation

For all nine metrics, run `scripts/start_wokwi.py` from the repository root.
The [plan-driven replay](../../docs/PLAN-DRIVEN-WOKWI.md) generates the ADC inputs
and cycle contacts and builds the ESP32 firmware with `PLAN_DRIVEN` enabled.
The dashboard reports simulated current, estimated vibration velocity, completed
parts per minute and mean active cycle time alongside temperature, acceleration
and machine state.

## Legacy fixed scenario

This is a separate prototype; it does not modify the existing M2 browser project.
One simulated ESP32 reads four independent DS18B20 sensors, four MPU6050 sensors
and four switches, then publishes to `PREFIX/M1` through `PREFIX/M4`. Temperature
and acceleration are Wokwi sensor values, not randomly generated firmware values.
Switches represent machine-state signals. Current and vibration velocity are absent.
MPU6050 acceleration in m/s² includes gravity and is not vibration velocity in mm/s.

`factory.scenario.yaml` changes the virtual temperature and X acceleration controls
for all four machines at 60-second simulated intervals; M2 briefly reaches 85 °C.
The switches stay in their initial positions. The sketch reads all four machines
at startup and then every 60 seconds of simulation. Simulation time can differ
from wall-clock time. The connector group chooses a common initial simulated minute
and uses the firmware sample index to align all four machines, including when a
sample is missed. A high temperature creates an alert; the connector uses
REVIEW, so it cannot automatically apply a production plan.

Wokwi CI requires an account, a CLI token and compiled firmware. Wokwi documents
50 minutes per rolling 30 days and a maximum 5-minute session for free users.
This is a short demo, not an always-on free production service. Availability and
plan terms may change. See https://docs.wokwi.com/wokwi-ci/getting-started and
https://docs.wokwi.com/wokwi-ci/automation-scenarios.

To prepare locally, install PlatformIO in an appropriate virtual environment and
the official Wokwi CLI. Copy this directory to an ignored runtime directory and
replace `ipr-demo/REMPLACER-PAR-ID-UNIQUE` in its sketch with a public, unique
topic prefix. Do not insert credentials into the sketch or a public Wokwi project.
Build the runtime directory with `platformio run`, then start the API and:

```
python scripts/wokwi_four_bridges.py --topic-prefix ipr-demo/YOUR-UNIQUE-ID
```

Set `WOKWI_CLI_TOKEN` privately in the terminal that starts the CLI, and run:

```
wokwi-cli RUNTIME_DIRECTORY --scenario factory.scenario.yaml --timeout 280000
```

The MQTT topics are public and anyone can publish to them; the unique prefix only
avoids accidental collisions. Use synthetic data only. Do not expose the local API.
Keep Wokwi tokens out of Git, terminal screenshots and chat. The program, circuit,
Wokwi Wi-Fi path and end-to-end delivery must be verified on the target setup.

On this workstation, after preparing `outputs/wokwi-four-machines` and compiling,
`python scripts/run_wokwi_four_demo.py` starts and stops the four bridges and the
short scenario together. It reads `WOKWI_CLI_TOKEN` from the process environment or
the root `.env`; the token must never be committed. The public broker is suitable
only for synthetic data and has no delivery or uptime guarantee.
