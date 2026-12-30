# Sanjeevani

**The right hospital, ready when the ambulance arrives.**

The nearest hospital is not always the fastest place to get treated. Its cath lab may be busy, or its emergency room full. Sanjeevani is a prototype website that sends an ambulance to the hospital where the patient will be **treated soonest**, and alerts that hospital before the patient arrives.

Built for Singularity 2.0 (PS-01), using Mumbai as the example city.

| | |
|---|---|
| ![Nearest hospital 45 minutes to treatment, chosen hospital 12 minutes](docs/images/why.jpg) | ![Control room map of Mumbai hospitals](docs/images/control-room.jpg) |
| ![Hospital screen showing the patient's vitals before arrival](docs/images/hospital.jpg) | ![Heatmap of emergencies, using sample data](docs/images/heatmap.jpg) |

*Screenshots use test and sample data.*

## How it works

1. Dispatch adds the emergency and sends an ambulance.
2. The crew enters the patient's condition on a phone.
3. Sanjeevani compares hospitals and asks the nearby ones if they are ready.
4. It picks the hospital with the lowest total of **drive time + wait until ready + risk of being sent elsewhere**.
5. The hospital sees the patient's vitals and arrival time in advance.
6. If a road floods or the hospital refuses, the plan changes.

## Features

- Live map with ambulances, hospitals and routes
- Separate logins for dispatch, ambulance crews and hospitals
- Clear reasons for every choice, which staff can overrule
- Family tracking page with no medical details
- Heatmap of emergencies and ambulance waiting areas
- Audit trail that shows if a record was changed
- Demo mode with a simulated city and a what-if comparison

## Run it

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/).

```
git clone https://github.com/purva-rgb/Ambulance-ReadyRoute.git
cd Ambulance-ReadyRoute
docker compose up --build
```

Open http://localhost:8080 and create the first dispatch account. To try the simulated city, choose **Road conditions → Open demo**.

Before putting it online, set your own `VAULT_KEY` (see `.env.example`) and use HTTPS.

Run the tests:

```
docker compose run --rm --no-deps backend python -m pytest -q
```

## Built with

React, MapLibre, FastAPI, Google OR-Tools, NetworkX, SimPy, PostgreSQL with PostGIS, Redis and Docker.

## Simulation results

In 500 simulated emergencies, 9 in 10 patients were treated within **48 minutes** with Sanjeevani, compared with **96 minutes** when always going to the nearest hospital. These are not real patient outcomes.

## Limits

This is a prototype, not ready for real patients: hospital details are sample data, and driving times come from a road model, not live traffic.

## Future scope

- **Live traffic:** use real traffic data for driving times.
- **Real hospital data:** get bed, cath lab and ICU status directly from hospital systems.
- **108 integration:** receive emergencies and ambulance locations from the 108 service.
- **SMS alerts:** send families their tracking link automatically.
- **Green corridors:** ask the traffic police to clear the route for critical patients.
- **Voice reports:** let crews speak in Hindi, Marathi or English instead of typing.
- **Better predictions:** learn from past cases when each hospital is likely to be ready.
- **More cities:** add new cities with their own maps and hospitals.

## More

[Full design document (PDF)](docs/ReadyRoute_Architecture_FINAL.pdf). Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).
