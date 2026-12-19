# INKFLOW — Ink Marker Production Line

This project is an educational four-stage production-line simulation for the SRH Advanced Programming assignment.

## Four assembly stages
1. Tip assembly
2. Ink container insertion
3. Marker body assembly
4. Cap installation

## Included services
- Python + Flask: simulation backend and HMI
- InfluxDB 2.7: time-series production measurements
- Grafana: provisioned production dashboard
- Docker Compose: starts the services together

## Run on Windows
1. Install and start Docker Desktop.
2. Extract this folder.
3. Open PowerShell in this folder (File Explorer address bar: type `powershell` and press Enter).
4. Run:

```powershell
docker compose up --build -d
```

5. Open:
   - HMI: http://localhost:5000
   - Grafana: http://localhost:3001 (user `admin`, password `inkmarker-grafana-2026`)
   - InfluxDB: http://localhost:8087 (user `admin`, password `inkmarker-admin-2026`)

## Controls
- START: runs the four assembly stages repeatedly.
- STOP: stops the simulation.
- RESET: resets counters and machine state.

## Quality rule
Each finished marker is inspected. The defect probability is 5 % and rises by 1 % for every °C above 36 °C. A rejected marker is counted as defective, the failing stage (1-4) is recorded, and the reason is shown in the HMI. Defects per stage are stored in InfluxDB.

## Machine faults
The machine changes to **FAULT** and stops when one of these happens:
- Over-temperature: the machine heats up while it runs and faults at 42 °C (it cools down while stopped).
- Ink container magazine empty: each marker uses 2 % ink; stage 2 faults when the magazine is empty.
- Mechanical jam: a random 0.5 % chance per stage.

The HMI shows a red fault banner with the reason and time, and START is blocked until RESET is pressed. RESET clears the fault, refills the ink, cools the machine down and zeroes the counters. All values (state, fault_active, fault_reason, ink_level, temperature, counts) are sent to InfluxDB and shown in Grafana.

## Testing without waiting
Set `STAGE_SECONDS` (default 1.0) in the `app` service of `docker-compose.yml` to a smaller value, e.g. `0.2`, to speed the simulation up.

## Notes
The HMI and database are separate from the public GitHub Pages website. GitHub Pages is static hosting; the Python simulation and database run locally through Docker unless deployed to a server.

Credentials above are for local coursework demonstration only. Change them before any public deployment.

## Repository ownership

Maintained by tonygaid2.
