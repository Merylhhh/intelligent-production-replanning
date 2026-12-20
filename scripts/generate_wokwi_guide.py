from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, Preformatted, KeepTogether
from pathlib import Path
import html

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'output' / 'pdf' / 'wokwi-simulation-guide.pdf'
OUT.parent.mkdir(parents=True, exist_ok=True)
pdfmetrics.registerFont(TTFont('ArialGuide', 'C:/Windows/Fonts/arial.ttf'))
pdfmetrics.registerFont(TTFont('ArialGuideBold', 'C:/Windows/Fonts/arialbd.ttf'))
pdfmetrics.registerFontFamily('ArialGuide',normal='ArialGuide',bold='ArialGuideBold',italic='ArialGuide',boldItalic='ArialGuideBold')
navy=colors.HexColor('#17294a'); teal=colors.HexColor('#087d80'); pale=colors.HexColor('#eaf5f4'); ink=colors.HexColor('#26354a'); muted=colors.HexColor('#5b6b7d'); light=colors.HexColor('#f1f5fa')
styles=getSampleStyleSheet()
styles.add(ParagraphStyle(name='GuideTitle',fontName='ArialGuideBold',fontSize=25,leading=30,textColor=navy,spaceAfter=14))
styles.add(ParagraphStyle(name='GuideSub',fontName='ArialGuide',fontSize=12,leading=17,textColor=muted,spaceAfter=14))
styles.add(ParagraphStyle(name='HeadingGuide',fontName='ArialGuideBold',fontSize=16,leading=20,textColor=navy,spaceAfter=9,spaceBefore=4))
styles.add(ParagraphStyle(name='SubGuide',fontName='ArialGuideBold',fontSize=10.8,leading=14,textColor=teal,spaceBefore=9,spaceAfter=5))
styles.add(ParagraphStyle(name='TextGuide',fontName='ArialGuide',fontSize=9.5,leading=14,textColor=ink,spaceAfter=6))
styles.add(ParagraphStyle(name='SmallGuide',fontName='ArialGuide',fontSize=8.2,leading=11,textColor=ink,spaceAfter=3))
styles.add(ParagraphStyle(name='CodeGuide',fontName='Courier',fontSize=8.0,leading=11,textColor=navy,leftIndent=9,rightIndent=5,spaceBefore=5,spaceAfter=8,backColor=light,borderPadding=8))
styles.add(ParagraphStyle(name='CellGuide',fontName='ArialGuide',fontSize=8.5,leading=12,textColor=ink))
styles.add(ParagraphStyle(name='CellHead',fontName='ArialGuideBold',fontSize=8.5,leading=12,textColor=colors.white))
styles.add(ParagraphStyle(name='BoxGuide',fontName='ArialGuideBold',fontSize=8,leading=11,textColor=navy,alignment=TA_CENTER))
story=[]
def P(s,sty='TextGuide'): return Paragraph(s,styles[sty])
def heading(s): story.append(P(s,'HeadingGuide'))
def sub(s): story.append(P(s,'SubGuide'))
def para(s): story.append(P(s))
def code(s): story.append(Preformatted(s,styles['CodeGuide']))
def table(rows,widths):
    content=[[P(str(c),'CellHead' if i==0 else 'CellGuide') for c in row] for i,row in enumerate(rows)]
    t=Table(content,colWidths=widths,repeatRows=1,hAlign='LEFT'); t.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),navy),('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,light]),('VALIGN',(0,0),(-1,-1),'TOP'),('TOPPADDING',(0,0),(-1,-1),6),('BOTTOMPADDING',(0,0),(-1,-1),6),('LEFTPADDING',(0,0),(-1,-1),7),('RIGHTPADDING',(0,0),(-1,-1),7),('LINEBELOW',(0,0),(-1,0),1,teal)]));story.append(t);story.append(Spacer(1,7))
def page(): story.append(PageBreak())

story.append(Spacer(1,15*mm))
story.append(P('WOKWI + PRODUCTION<br/>REPLANNING','GuideTitle'))
story.append(P('Architecture, simulated sensors and practical operating guide','GuideSub'))
para('<b>Project:</b> Intelligent Production Replanning &nbsp; | &nbsp; <b>Scope:</b> synthetic factory, four machines')
story.append(Spacer(1,10))
flow=Table([[P(x,'BoxGuide') for x in ['Wokwi<br/>virtual sensors','Public MQTT<br/>broker','Local Python<br/>connectors','FastAPI +<br/>PostgreSQL','Monitoring +<br/>dashboard']]],colWidths=[94]*5)
flow.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),pale),('BOX',(0,0),(-1,-1),.6,teal),('INNERGRID',(0,0),(-1,-1),.5,colors.white),('VALIGN',(0,0),(-1,-1),'MIDDLE'),('TOPPADDING',(0,0),(-1,-1),13),('BOTTOMPADDING',(0,0),(-1,-1),13)]));story.append(flow)
story.append(Spacer(1,15))
sub('What this guide covers')
para('The Wokwi circuit, the MQTT connection, the four-machine sensor replay, the relationship with scheduling, the commands to start the application, and common errors.')
para('<b>Important:</b> the hardware and measurements are simulated. The local application is not deployed to the cloud, although Wokwi and the public MQTT broker require Internet access.')
para('This guide reflects the implementation in the project and the Windows / PowerShell workflow.')
page()

heading('1. How the integration works')
para('The project represents a synthetic factory with four machines, six molds, six products and twelve orders. Wokwi provides a virtual ESP32 and virtual sensors; the application receives the resulting measurements and uses them in its monitoring workflow.')
table([['Step','What happens'],['1. Prepare','The launcher reads a snapshot of the local factory and accepted production plan. It builds a temporary Wokwi project and a scenario for machines M1 to M4.'],['2. Simulate','Wokwi CLI runs the virtual circuit. The scenario changes the simulated sensor controls and the ESP32 reads the virtual components.'],['3. Publish','The ESP32 sends JSON messages to machine-specific MQTT topics on a public broker.'],['4. Import','Four local Python connectors subscribe to those topics, validate readings and send them to the local FastAPI telemetry endpoint.'],['5. Monitor','FastAPI stores the readings in PostgreSQL and runs the existing detection and alert policy. Streamlit displays imported readings and alerts.'],['6. Decide','The planner reviews any suggested event and any replanning proposal. The simulator does not accept or apply a plan.']],[70,400])
sub('Browser project versus CLI')
para('The original browser project is a separate, manually edited simulation. The plan-driven launcher builds and starts its own Wokwi CLI project; the browser tab does not need to be open and does not automatically synchronize with local files.')
sub('What remains local')
para('PostgreSQL, FastAPI, the dashboard and the Python connectors run on the user’s computer. Wokwi’s simulation service and the public MQTT broker are external online services.')
page()

heading('2. Sensors, files and machine logic')
table([['Component / value','Role in this project'],['ESP32','Virtual microcontroller that reads sensor components and publishes MQTT messages.'],['DS18B20','Virtual temperature sensor. Readings are in °C and may be rounded by the virtual component.'],['MPU6050','Virtual accelerometer. It publishes X, Y and Z acceleration in m/s²; Z includes gravity. Acceleration is not vibration speed in mm/s.'],['Machine state','In the plan-driven replay: true = producing; false = recorded machine outage; null = idle, paused or outside calendar.'],['Current and vibration speed','Not supplied by this virtual circuit. They must not be presented as measured sensor values.']],[145,325])
sub('How the values change')
para('For each simulated minute, the replay determines whether each machine is producing, down, idle, paused or closed from the accepted plan, calendars and recorded resource blocks. A simple model changes temperature gradually according to activity and operating time. Acceleration inputs represent illustrative activity levels.')
para('These are synthetic assumptions, not calibrated industrial physics or real measurements. Wokwi reads the values from virtual components after the scenario sets them; it does not create physical sensor data.')
sub('Key project files')
para('<b>wokwi/four_machines/</b>: circuit, sketch, libraries and fixed scenario. <b>app/simulation/plan_sensor_replay.py</b>: activity and input model. <b>scripts/wokwi_mqtt_bridge.py</b>: validation and API import. <b>scripts/run_plan_driven_wokwi.py</b>: orchestrates the plan-driven run.')
page()

heading('3. Run the plan-driven simulation')
para('<b>Before starting:</b> use a working Python virtual environment, installed dependencies and PlatformIO, the Wokwi CLI at outputs/wokwi-tools/wokwi-cli.exe, a Wokwi CLI token in local .env or the environment, and Internet access. The token is private: never paste it in chat or commit it.')
sub('Quick start - one command')
code(r'.\.venv\Scripts\python.exe scripts/start_wokwi.py')
para('This starts the existing database container when needed, checks the API, starts a compatible local API and dashboard if needed, and launches four simulated minutes in shorter Wokwi sessions. It opens the dashboard. A current accepted plan is still required. Add --minutes 8 for eight simulated minutes. Wokwi service limits and availability still apply.')
sub('Step 1 - Start the application')
para('Start the project’s PostgreSQL container. In two separate PowerShell terminals at the project root, start the API and dashboard:')
code(r'.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000')
code(r'.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py --server.address 127.0.0.1')
para('Check http://127.0.0.1:8000/api/health and open http://localhost:8501. If the API is already running after a code update, restart it to load the new code.')
sub('Step 2 - Check the applied plan')
para('A valid, accepted plan matching the current factory revision is required. If the dashboard says the reference is outdated, open <b>Replanification intelligente</b>, select the pending event, calculate or select a feasible proposal, review it, then choose <b>Accepter et appliquer</b>. This decision belongs to the planner.')
sub('Step 3 - Start the replay')
code(r'.\.venv\Scripts\python.exe scripts/run_plan_driven_wokwi.py --minutes 8')
para('The launcher compiles the temporary circuit, starts four bridges and runs Wokwi. It reports whether the expected imported readings are present. In the dashboard, open <b>Sources et capteurs simulés</b>, select a machine, and inspect measurements and alerts. Stop with Ctrl+C if needed.')
para('Default timing: one simulated production minute uses 10 seconds of Wokwi simulation; elapsed wall-clock time can differ. The accepted range is 1-12 simulated minutes and 10-20 Wokwi seconds per minute.')
page()

heading('4. Scenarios, alerts and troubleshooting')
sub('Two different ways to run')
table([['Mode','Command / behavior'],['Plan-driven replay',r'.\.venv\Scripts\python.exe scripts/run_plan_driven_wokwi.py --minutes 8<br/>Recommended when values should follow the accepted plan and recorded disruptions. AUTO_STOP is enabled; false states reproduce recorded outages and are suppressed as already covered. Use --policy-mode REVIEW for manual confirmation.'],['Fixed four-machine demo',r'.\.venv\Scripts\python.exe scripts/run_wokwi_four_demo.py<br/>Prepares and compiles its runtime project when needed. The scenario presses four virtual stop buttons so M1-M4 report an outage together; M2 also overheats. It does not derive sensor values from the accepted plan.']],[125,345])
para('To generate a plan-driven scenario without compiling, simulating or sending measurements, add <b>--prepare-only</b>. Generated files are in outputs/wokwi-plan-driven/; the manifest shows the snapshot and illustrative inputs.')
sub('How alerts interact with planning')
para('Measurements are stored as IMPORTED. The existing EWMA and threshold rules can generate alerts; the exact result depends on stream configuration and reading history. Both Wokwi modes use AUTO_STOP by default; the plan-driven replay reproduces outages already recorded in the accepted plan, so those stops are suppressed as already covered. The fixed four-machine fault demo sends new stop signals; sensor stop events are created for affected machines, including sibling stops in the same sensor-only incident. Already-covered outages are not duplicated. Temperature alerts still require human review, and no plan is applied automatically.')
sub('Common problems')
table([['Message / symptom','What to do'],['Planning appliqué obsolète','Review and accept a feasible proposal based on the latest factory state, then rerun the command.'],['API or database unavailable','Start PostgreSQL and FastAPI; check the health URL and database connection.'],['Token or CLI missing','Configure WOKWI_CLI_TOKEN privately and ensure the Wokwi CLI and dependencies are installed.'],['Wokwi session timeout','Wokwi imposes service limits; use a shorter run, check the current quota and connection, and retry. Shortening the old demo does not guarantee completion under all network conditions.'],['No readings','Check MQTT connection, API logs, Internet access, topic and machine selection. The broker is public and messages may be lost during disconnection.']],[145,325])
page()

heading('5. Problems encountered and resolutions')
para('The following issues were observed during the project integration and tests. They are useful to explain the engineering decisions and to prepare a demonstration.')
table([['Problem encountered','Cause, resolution and remaining constraint'],['API error 422 and missing readings','An older FastAPI process on port 8000 did not recognize the guarded-ingestion fields. It was restarted with the current code. The replay now checks API compatibility before starting; the connector reports validation details and stops on guarded 409/422 errors.'],['Applied plan was outdated','A recorded disruption changed the factory revision after the applied plan was accepted. The plan-driven replay deliberately refuses that stale reference. A sensor-only stop incident can record sibling outages against its original reference, but the planner must still review and accept a feasible proposal before further replanning.'],['Wokwi session timed out','A run exceeded the online session time limit. The one-command launcher splits the plan-driven run into shorter sessions. This reduces timeout risk but cannot guarantee service availability or remove quotas.'],['ESP32 compiler could not start','The Windows compiler command exceeded a path/argument limit when PlatformIO stored its framework under the long outputs path. The fixed-demo launcher now uses a short PlatformIO cache path and prepares the runtime firmware automatically.'],['Sensor messages and connector logs were mixed','Parallel processes write to the same terminal, so messages can appear interleaved. Readings are verified in the database at the end of each successful replay.'],['Starting multiple services was confusing','The launcher starts or reuses the project database, checks for a compatible API, starts a dashboard if needed and launches the replay. A plan still requires human acceptance.'],['Shared token and public MQTT','A CLI token was shared during setup and should be revoked and replaced. The MQTT broker is public; a unique topic is not a password. Use only synthetic information.']],[145,325])
sub('How we verified the solution')
para('The fixed four-machine scenario was run end to end through Wokwi, MQTT, the local API and PostgreSQL. All four machines published running=false in the same sample. Existing M1 and M2 outages were correctly treated as already covered; new automatic MACHINE_DOWN events were recorded for M3 and M4. The accepted plan became stale, as expected, and no replacement plan was applied. These checks do not guarantee future network availability.')
page()

heading('6. Interpretation, limits and references')
sub('Snapshot and time')
para('The scenario is generated from a snapshot, not a continuously coupled factory. If the accepted plan, revision or factory clock changes, the launcher stops the replay; ingestion checks reject measurements based on an outdated revision or plan. After the planner accepts an updated plan, run the command again. The replay itself does not advance the factory clock.')
sub('Public broker and security')
para('The prototype uses a public MQTT broker. A random topic reduces collisions but is not authentication or privacy. Use synthetic data only. A real deployment would require a private broker, TLS, authentication, authorization, dependable delivery and validated industrial sensor inputs.')
sub('What has been tested')
para('An isolated end-to-end test sent readings for M1-M4 through Wokwi, MQTT and the local API. In a separate simulated M2 outage, M2 reported false during the recorded outage and true afterward; the existing outage was not duplicated. Availability and timing of Wokwi and the broker can vary.')
sub('Useful project documents')
para('docs/PLAN-DRIVEN-WOKWI.md - detailed plan-driven guide<br/>docs/WOKWI-MQTT.md - original browser circuit and MQTT connector<br/>README.md - local project setup and startup')
sub('External references')
para('Wokwi documentation: https://docs.wokwi.com/<br/>Wokwi pricing and current limits: https://wokwi.com/pricing<br/>HiveMQ public MQTT broker: https://www.hivemq.com/mqtt/public-mqtt-broker/')
para('<b>Token hygiene:</b> if a token has been disclosed, revoke it, create a replacement and update the local .env file. Do not place it in this document or in Git.')

def chrome(c,doc):
    w,h=A4; c.setFillColor(navy);c.rect(0,h-11*mm,w,11*mm,fill=1,stroke=0)
    c.setFont('ArialGuideBold',8);c.setFillColor(colors.white);c.drawString(18*mm,h-7.2*mm,'INTELLIGENT PRODUCTION REPLANNING')
    c.setFillColor(muted);c.setFont('ArialGuide',8);c.drawString(18*mm,12*mm,'Wokwi integration | Synthetic data')
    c.drawRightString(w-18*mm,12*mm,str(doc.page))
doc=SimpleDocTemplate(str(OUT),pagesize=A4,rightMargin=18*mm,leftMargin=18*mm,topMargin=20*mm,bottomMargin=20*mm,title='Wokwi simulation and production replanning guide',author='Intelligent Production Replanning')
doc.build(story,onFirstPage=chrome,onLaterPages=chrome)
print(OUT)
