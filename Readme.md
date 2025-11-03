# IoT Smart Room Management System

Trello: https://trello.com/b/fc94zyM3/piot

## Authors
This project was developed collaboratively by **Sukhman Singh** and **Sruthy Ramesh**, with equal contributions across design, implementation, debugging, testing, and documentation. All original branches and commits were made by us in the official GitHub Classroom repository as part of our coursework.

## Overview

This system was built to help manage and monitor rooms on campus using multiple Raspberry Pis working together. 
We designed it as three connected parts:

1. Master Pi: acts like the central brain

- Stores data (users, rooms, bookings, environment readings)
- Shows an admin dashboard for staff
- Publishes messages to the rooms

2. Agent Pi: used by students and staff

- Lets users book or cancel rooms, view schedules
- Includes our custom NLP booking assistant
- Handles logins, dashboards, and notifications

3. Room Pi: installed inside each room

- Reads temperature, humidity, pressure using sensors
- Displays room status on the Sense HAT (🟢 Available /🟠 Maintanence/ 🔵 In Use / 🔴 Fault)
- Publishes live data to the Master Pi

All Pis talk to each other using MQTT messages and Flask APIs
The system uses:

- **Flask** (web/UI)
- **MQTT (paho.mqtt)** for communication
- **SQLAlchemy** + **SQLite/MySQL** backend
- **Sense HAT** for visualization
- **Matplotlib** for report generation
- **Threading & Socket APIs** for async control

## Team Contributions

| Area / Feature                               | Description                                                                                                                                                          | Contributor(s)                     |
| -------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------- |
| **Communication Protocols**                  | Designed and implemented socket + MQTT message exchange between Agent Pi, Room Pi, and Master Pi for real-time room control.                                         | Sukhman                            |
| **Room Pi Display & Environment Monitoring** | Built the live Room Pi interface with continuous updates for temperature, humidity, pressure, and room status display.                                               | Sruthy                             |
| **Report Generation**                        | Implemented admin-side PNG report exports for usage trends, durations, and room status heatmaps.                                                                     | Sruthy                             |
| **User Management & Functionality**          | Developed user registration, login, and booking flows (students, staff, admin) with validation and error handling.                                                   | Sukhman                            |
| **Admin & Security Staff Functions**         | Created admin dashboards for monitoring rooms and bookings, plus staff-side fault management and room status updates.                                                | Sruthy & Sukhman                   |
| **Object-Oriented Design Patterns**          | Applied main design patterns across MQTT, Policy, and Mediator modules for modularity and extensibility.                                                             | Both                               |
| **Unit Test Suite**                          | Developed a complete set of Pytest-based tests covering routes, sockets, MQTT, and RBAC logic.                                                                       | Both                               |
| **Custom Enhancements**                      | 1. NLP Booking Assistant (Agent Pi) – Natural language room booking. <br> 2. Prediction Dashboard (Master Pi) – Room fault prediction based on environment readings. | NLP: Sukhman<br>Prediction: Sruthy |
| **Documentation & Collaboration**            | Maintained Trello board, managed branching and pull requests, and wrote README + design documents.                                                                   | Both                               |

## Tools
- Trello
- Google cloud
- MySQL for local database(dev)
- Raspberry pi with Sensehat

## System Architecture

```
flowchart LR
    subgraph MasterPi["Master Pi (Admin)"]
        A1["Flask Admin Dashboard"]
        A2["SQLite DB (Users, Rooms, Bookings, EnvReadings)"]
        A3["MQTT Client + Mediator"]
    end

    subgraph AgentPi["Agent Pi (Staff/Students)"]
        B1["Flask UI (Login, Dashboard, NLP Booking)"]
        B2["Gateway API → Master (Socket Client)"]
        B3["MQTT Notification Listener"]
    end

    subgraph RoomPi["Room Pi (Physical Room)"]
        C1["Sense HAT Display"]
        C2["Sensor Thread (Temp, Humidity, Pressure)"]
        C3["MQTT Publisher (Telemetry + Status)"]
    end

    AgentPi  -->|Book / Cancel / NLP| MasterPi
    MasterPi -->|Publish set_status / alerts| RoomPi
    RoomPi   -->|Telemetry + Fault Alerts| MasterPi
    MasterPi -->|Notifications| AgentPi
```

## How to Run

```
python3 -m venv .venv
source .venv/bin/activate
```

- Master Pi (Admin)

```
cd master_pi
pip install -r requirements.txt
flask db init; flask db migrate -m "init"; flask db upgrade
flask seed
flask run -p 5001
```

- Agent Pi

```
cd agent_pi
pip install Flask
export FLASK_APP="wsgi:app"
flask run -p 5002
```

- Room Pi

```
cd room_pi
pip install Flask
export FLASK_APP="wsgi:app"
flask run -p 5003
```

For Cloud:

```
cloud-sql-proxy --port 3306 a2iot-473007:australia-southeast2:iot-a2
gcloud sql users set-password root --host=% --instance=iot-a2 --password='Hello@123'
```

## Custom Enhancements

In addition to the main project requirements, we designed and implemented two unique enhancements that make our system smarter and more user friendly.

> **Where to find them in code:**
>
> - **NLP Booking Assistant** -> `agent_pi/app/nlp_booking.py`, `agent_pi/app/routes.py`  
>   Look for tags: `[ENHANCEMENT: NLP Booking Assistant]`
> - **Prediction Dashboard** -> `master_pi/app/env_policy.py`, `master_pi/app/admin/routes.py`
>   Look for tags: `[ENHANCEMENT: Prediction Dashboard]`

1. NLP Booking Assistant (Agent Pi)

We wanted to make the booking process feel more natural and interactive — not just typing dates and times in forms.
So, we built a Natural Language Processing (NLP) Booking Assistant inside our Agent Pi interface.
This feature lets students or staff type (or even say) a sentence like:
“Book room A101 tomorrow from 10 to 12.”
Our system then:

1. Parses the text -> extracts details like room code, date, start and end times.
2. Validates the extracted information (e.g., checks if the room exists, times are valid).
3. Sends the booking request to the Master Pi through our Gateway API.
4. Creates a real booking if all fields are valid otherwise, it asks for missing info.
5. Shows a confirmation message instantly on the dashboard.

We used Python’s dateparser for the NLP logic as well as used many different regular expressions to be able to extract the booking details into a well formatted Booking Request.
This enhancement makes the system feel more human and intelligent closer to a real-world smart assistant.

#### Why It’s Useful

- Users don’t have to manually fill date/time forms.
- It reduces booking errors (like overlapping times).
- It makes the interface accessible and fun to use.
- Removes prefixes like “I want to”, “Can you please”, “Book me a”, etc., for cleaner intent detection.
- Handles expressions like `9–9:30pm`, `from 2 to 4`, `in 30 minutes`, `tomorrow`, or `next Friday` so that it can recoginse different types of language's.
- Accurately interprets relative days (`today`, `tomorrow`, `next Monday`, `in 2 days`).

#### Technical Details

- Implemented in agent_pi/app/nlp_booking.py
- Integrated with routes.py via /ui/nlp/book endpoint.
- Uses Flask JSON API + validation via validate_parsed().
- Fully works with the existing Master Pi booking system.

#### Evaluation

| Criteria           | Explanation                                                                  |
| ------------------ | ---------------------------------------------------------------------------- |
| **Novelty (5)**    | Introduced conversational booking, not shown in lectures.                    |
| **Usefulness (5)** | Saves time for students and staff, improves usability.                       |
| **Complexity (5)** | Requires parsing text, checking room validity, and dynamic booking creation. |

2. Prediction Dashboard (Master Pi)

For our second enhancement, we wanted to help the Admin monitor the health of rooms and predict possible faults before they happen.
We built a full Environment Prediction Dashboard inside the Master Pi Admin panel.

This dashboard automatically collects readings from Room Pis including temperature, humidity, and pressure and compares them against thresholds set by the admin.

Each room is classified into one of three states:
| Status | Meaning |
| ---------- | --------------------------------------------- |
| ✅ OK | Room is operating normally |
| ⚠️ Warning | Room is approaching unsafe levels |
| 🔴 Fault | Room has exceeded limits or showing anomalies |

We used two combined strategies to make this prediction:

1. Average Threshold Strategy: compares the current sensor averages to safe limits.
2. Z-Score Strategy: detects abnormal patterns compared to the room’s past data.

If a room’s readings look unusual, the dashboard immediately marks it as Warning or Fault, helping admins act before something goes wrong.

Admins can also:

- Adjust the thresholds directly from the page.
- View a full “Environment Guard” summary of all rooms.
- Generate PNG reports showing daily/weekly usage and status which is extra from the already existing report.

Why It’s Useful

- Helps prevent overheating, humidity damage, or sensor malfunction.
- Makes the admin dashboard more intelligent and data driven.
- Adds predictive capabilities beyond just logging data.

Technical Details

- Implemented in master_pi/app/env_policy.py and admin/routes.py
- Combines multiple Strategy classes under CompositePolicy.
- Uses Matplotlib to render graphs and generate exportable PNG reports.
- Admins access via /admin/env-guard or /admin/reports

#### Evaluation

| Criteria           | Explanation                                                                        |
| ------------------ | ---------------------------------------------------------------------------------- |
| **Novelty (5)**    | Turns static telemetry into predictive analytics.                                  |
| **Usefulness (5)** | Helps admins detect and respond to room faults faster.                             |
| **Complexity (5)** | Integrates two strategies, live readings, Matplotlib reporting, and admin control. |

### Summary of Enhancements

| Enhancement               | Location                                  | Description                               | Added Value                               |
| ------------------------- | ----------------------------------------- | ----------------------------------------- | ----------------------------------------- |
| **NLP Booking Assistant** | Agent Pi (`nlp_booking.py`)               | Lets users book rooms in natural language | Improves usability & accessibility        |
| **Prediction Dashboard**  | Master Pi (`env_policy.py`, `reports.py`) | Predicts room faults from sensor data     | Adds data intelligence & fault prevention |

## Reflection

These two features made our project feel alive and more real-world ready.
We didn’t just stop at basic room management we wanted our system to think, predict, and communicate with users naturally.
Through these enhancements, we learned how to combine IoT data, AI logic, and user experience into one connected ecosystem.

## Booking Logic (Check-In Flow)

When a user clicks “Check In” on the Agent Pi, our system securely verifies and updates the room’s status through all three Pis:

```
User clicks "Check In" on Agent Pi
        │
        ▼
Agent Pi sends token + room ID -> Room Pi (via socket)
        │
        ▼
Room Pi forwards token + room ID -> Master Pi (socket)
        │
        ▼
Master Pi checks database -> validates booking
        │
        ├── If valid -> returns approval
        └── If invalid -> returns rejection
        │
        ▼
Room Pi updates display (LED + UI) based on result
        │
        ▼
Master Pi informs Agent Pi check in was approved.
```

This real-time chain keeps all three systems in sync:

- The Master Pi acts as the single source of truth.
- The Room Pi visually reflects the current state (e.g., In Use).
- The Agent Pi shows the latest booking status to the user.

Together, this ensures every check in is authenticated, synchronized, and visible across the network.

## Database Design

Our Master Pi database uses SQLAlchemy ORM to define and manage all tables.
It stores users, rooms, bookings, sensor readings, announcements, and message logs.
| Table | Description | Main Fields |
| --------------------- | ---------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| **`users`** | Stores all system users (Admins, Staff, Students) | `id`, `email`, `name`, `uni_id`, `role`, `created_at` |
| **`rooms`** | Contains room details and current operational status | `id`, `code`, `name`, `capacity`, `status` |
| **`bookings`** | Links users to rooms with time slots and lifecycle state | `id`, `user_id`, `room_id`, `start_ts`, `end_ts`, `status` |
| **`access_tokens`** | Temporary tokens for authenticated room access | `id`, `booking_id`, `token`, `used`, `issued_ts`, `used_ts` |
| **`room_state_logs`** | History of each room’s status transitions | `id`, `room_id`, `old_state`, `new_state`, `by_user_id`, `ts` |
| **`env_readings`** | Stores temperature, humidity, and pressure readings from Room Pi | `id`, `room_id`, `temperature`, `humidity`, `pressure`, `ts` |
| **`announcements`** | Messages or alerts for different audiences | `id`, `title`, `body`, `audience`, `ts` |
| **`messages_log`** | General-purpose log of MQTT/socket communications | `id`, `direction`, `channel`, `topic_or_cmd`, `payload_json`, `src`, `dst`, `ts` |

### How this connects to your system:

- RoomStatus and BookingStatus Enums define valid room and booking states.
- Foreign keys link users -> bookings -> rooms.
- Environment readings and message logs help the admin dashboard display live updates and generate reports.
- The database is automatically seeded using flask seed for easy testing.

## Communication Topics (MQTT)

| Topic                                | Direction                  | Purpose                    |
| ------------------------------------ | -------------------------- | -------------------------- |
| `university/rooms/+/telemetry`       | Room -> Master             | Send sensor data           |
| `university/rooms/+/status`          | Room -> Master             | Update room status         |
| `university/rooms/+/events`          | Room -> Master             | Report faults or check-ins |
| `university/alerts/all`              | Master -> Agent            | Broadcast message          |
| `university/alerts/staff`            | Master -> Agent (Staff)    | Staff announcements        |
| `university/alerts/students`         | Master -> Agent (Students) | Student announcements      |
| `university/rooms/<code>/set_status` | Master -> Room             | Command room LED/status    |

## Design Patterns

We followed multiple Object Oriented Design Patterns to make our system modular, testable, and easy to extend.
Each pattern helps a different part of our multi Pi architecture (Agent, Room, Master) stay clean and loosely coupled.
| **Pattern** | **Where We Used It** | **Why We Used It** |
| ------------ | ---------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| **Observer** | MQTT Pub/Sub between Room Pi -> Master Pi | Keeps all Pis in sync without direct dependencies; allows real time updates and alerts using publish/subscribe. |
| **Strategy** | `env_policy.py` (AverageThresholdStrategy, ZScoreStrategy) | Lets us easily switch or combine different fault-detection algorithms for the Prediction Dashboard. |
| **State** | `RoomStatus` Enum in models | Clearly defines and manages room life-cycle transitions (Available -> In Use -> Fault, etc.) without hardcoding logic. |
| **Mediator** | `MasterRoomMediator` | Coordinates between database updates, MQTT events, and audit logging so each part remains decoupled. |
| **Facade** | `Agent Gateway` API and `MasterRoomMQTT` | Provides a simple interface for complex socket/MQTT communications, hiding low-level details from the rest of the app. |
| **Factory** | App factory in `create_app()` and Seeder helpers | Centralizes app creation and ensures consistent user/room/booking setup across environments. |

(See the full design_pattern.md for detailed explanations)

## Testing & Verification

We thoroughly tested our system to make sure each part works reliably across all three Pis Agent, Room, and Master.
Our goal was to catch logic errors early, verify communication between Pis, and ensure safe role-= based behavior.

We wrote unit tests covering:

- Input validation and form errors
- Authentication and booking logic
- Socket and MQTT message formats
- Room state transitions
- Error and exception handling

We also added tests for our extra feature Role Based Access Control (RBAC) to ensure that:

- STAFF cannot access the student booking page
- Unauthorized users are redirected to their correct dashboard

All these tests are lightweight, run offline, and use fakes for sockets and MQTT, so we can test logic without needing a real broker or database.

For the complete details of our test coverage, strategy, and mapping to the rubric, please refer to our full Test Plan in test_plan.md

## What We Learned / Challenges

- We learnt how to connect multiple Pis using MQTT and Flask.
- Working with real sensor data was tricky, especially handling missing values.
- Debugging MQTT topics and keeping everything in sync took time.
- We realised that using design patterns made our project easier to maintain.
- Adding NLP and prediction logic was challenging but very rewarding.
- We now understand how IoT systems can mix hardware, software, and data analysis.

## Future Improvements

- Add live WebSocket updates instead of page refreshes
- Improve NLP understanding with a small ML model
- Add email alerts for faulty rooms
- Build a mobile friendly dashboard
- Deploy all Pis

## Conclusion

This project taught us how IoT devices, web servers, and data analysis can work together.
We’re proud that our system runs across three Raspberry Pis and supports natural language booking, automatic fault detection, and real-time monitoring all connected through MQTT and Flask.
