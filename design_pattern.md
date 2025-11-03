# Design Patterns Summary Document

This document explains the design patterns we used in our project what they are, where we used them, why they fit, and any trade offs or alternatives we considered. We also call out which patterns are “new” (not taught in our lectures).
We’ve added in code tags for every design pattern we used, following the format [PATTERN: "pattern_name"] so it’s easy to locate them across files.

## All patterns we used
| Pattern                     | Where we used it                                                              | Why it fits                                                | New (not in lectures) |
| --------------------------- | ----------------------------------------------------------------------------- | ---------------------------------------------------------- | --------------------- |
| **Strategy** (+ Composite)  | `env_policy.py` (`AvgThresholdStrategy`, `ZScoreStrategy`, `CompositePolicy`) | Swap/compose room env policies without touching callers | (new)               |
| **Mediator**                | `mediator.py` (`MasterRoomMediator` used by `MasterRoomMQTT`)                 | Decouple MQTT handlers from bookings + audit side effects  | (new)               |
| **Observer (Pub/Sub)**      | MQTT topics in `mqtt_room.py` (`on_message`, `publish_*`)                     | Event driven updates from Room Pi -> Master Pi              | (new)               |
| **Factory (App Factory)**   | `create_app()` in `app/__init__.py`                                           | Clean startup, testability, config driven wiring           | (taught)            |
| **Decorator (Auth Guard)**  | `@admin_required` in `admin/routes.py`                                        | Cross cutting access control, minimal boilerplate          | (taught)            |
| **Facade / Proxy**          | `gateway.login_user()` -> `socket_client.send_request`; `MasterRoomMQTT`       | Hide socket/MQTT details behind simple calls               | (taught)            |
| **Singleton (per process)** | Single `app.mqtt_master` instance; config object                              | One bus, one source of truth                               | (taught)            |
| **Builder (report)**        | `report.build_usage_report(...)`                                              | Step by step assembly of a complex PNG report              | (taught)            |



## 1) Strategy(+ Composite) Prediction Policy Engine
### Where
app/env_policy.py:
  * PolicyStrategy (protocol)
  * AvgThresholdStrategy
  * ZScoreStrategy
  * CompositePolicy (combines multiple strategies)
  * build_baseline(...) (support for  z scores)

### How
We treat “room health” as a pluggable algorithm:
  * Each policy implements evaluate(readings, ctx) -> (severity, reason, stats).
  * The dashboard calls CompositePolicy([AvgThresholdStrategy(t), ZScoreStrategy(...)]).
  * CompositePolicy picks the worst severity across strategies and merges reasons/stats.

### Why it’s suitable
  * We can add/remove/tune policies without changing callers.
  * Admin thresholds (warn/fault) and anomaly detection (z score) are orthogonal and composable.
  * Keeps prediction logic isolated, testable, and easy to extend (e.g., add STL or EWMA later).

### Challenges / Alternatives
  * Challenge: Balancing policy precedence. We solved via a simple severity rank (OK < WARN < FAULT).
  * Alternative: A monolithic “if else” policy blob—hard to test/extend.

### Why this counts as “new”
Strategy + Composite weren’t covered in our lectures. We used them to build a non trivial, extensible prediction engine.

## 2) Mediator Decoupling Cross Service Side Effects

### here
* master_pi/app/mediator.py -> injected into MasterRoomMQTT in create_app().
* master_pi/app/__init__.py[where its being used]

### How
* MasterRoomMQTT handles MQTT I/O and writes DB records.
* After DB updates, it calls mediator hooks:
    * mediator.on_room_status(room_code, new_status) -> may publish the next booking.
    * mediator.on_fault_alert(room_code) -> may write audit records.
* The MQTT layer doesn’t know who listens or what else should happen.

### Why it’s suitable
* Simplifies the MQTT class; business choreography moves into the mediator.
* We can add new reactions (audit, notifications, policy actions) without touching MQTT code.

### Challenges / Alternatives
* Challenge: Keep mediator methods small and idempotent.
* Alternative: Hard wired callbacks inside MQTT code → tight coupling.

### Why this counts as “new”
Mediator wasn’t taught in lectures. We introduced it to make cross component coordination clean and testable.

## 3) Observer (Publish/Subscribe): MQTT Event Flow

### Where
master_pi/app/mqtt_room.py:
 * Subscriptions: STATUS_TOPIC, TELEM_TOPIC, EVENTS_TOPIC, ALERTS_TOPIC.
 * Callbacks: on_connect, on_message, _handle_status, _handle_telemetry, etc.
 * Publications: publish_set_status, publish_next_booking, publish_security_alert.

### How
* Room Pis publish status/telemetry; Master Pi subscribes.
* Master Pi publishes commands/events; Room Pis subscribe.
* It is a classic Observer pattern implemented by MQTT.

### Why it’s suitable
* Rooms and the backend are loosely coupled in time and space.
* Works naturally for fan out (many rooms) and real time updates.

### Challenges / Alternatives
* Challenge: Message ordering and idempotency—handled by ignoring stale status using timestamp checks.
* Alternative: Plain sockets only tighter coupling, no broadcast/topic routing.

### Why this counts as “new”
Observer wasn’t highlighted in our lectures, here we apply it explicitly via MQTT.

## 4) Factory (Flask App Factory)

### Where
* app/__init__.py::create_app().

### How
* Standard Flask app factory wires: config, DB, migrations, blueprints, MQTT, socket server, and background watcher.
* We guard background threads to avoid double start in debug (WERKZEUG_RUN_MAIN check).

### Why it’s suitable
* Enables testing (create multiple app instances with different configs).
* Centralizes wiring in one place.

### Challenges / Alternatives
* Challenge: Ensure long running threads start exactly once.
* Alternative: Global app instance harder to test.

## 5) Decorator (Access Control)

### Where
* admin/routes.py::@admin_required.

### How
* A simple decorator that checks session["role"] == "ADMIN", otherwise redirects to login.
* Reusable on multiple routes; keeps functions clean.

### Why it’s suitable
* authorization applied consistently and declaratively.

### Challenges / Alternatives
* Challenge: Don’t stack too many decorators with different redirect paths.
* Alternative: Inline checks in each route -> repetition and mistakes.

## 6) Facade / Proxy (Gateway + MQTT Facade)

### Where
* Proxy to socket API: gateway.login_user(...) -> socket_client.send_request(...).
* The web code talks to a simple function; the proxy sends/receives structured JSON.
* Facade over MQTT: MasterRoomMQTT hides topic strings, QoS, retain flags, timestamp parsing, and DB writebacks.

### Why it’s suitable
* Reduces coupling to low level protocols across the codebase.
* Improves readability and testability (easy to stub a single method).

### Challenges / Alternatives
* Challenge: Keep facade/proxy slim.
* Alternative: Have every caller publish/subscribe directly repetition and subtle bugs.

## 7) Singleton (per process)

### Where
* app.mqtt_master: one MQTT client per Flask process.
* Config: single settings source (env driven).

### How
* We don’t enforce Singleton with metaclasses; we constrain wiring in the app factory so only one instance exists.

### Why it’s suitable
* Only one broker connection and one shared bus is desired at runtime.

### Challenges / Alternatives
* Challenge: Avoid accidental duplicate instances in debug reloads.
* Alternative: Truly stateless bus wrapper created on demand more connection overhead.

## 8) Builder (Report Generation)

### Where
* report.build_usage_report(start, end, bucket, fmt).

### How
* We assemble a composite report image and six panel images step by step: fetch rows -> aggregate -> build charts -> save -> return URLs and metadata.
* A small internal helper (save_fig) encapsulates the repetitive “save + cache bust” steps.

### Why it’s suitable
* The output is a complex artifact built from multiple parts with shared themeing and layout.

### Challenges / Alternatives
* Challenge: Keep plotting code tidy and avoid duplication solved by small helpers and consistent styles.
* Alternative: Monolithic plotting function—harder to maintain or extend.

## Mapping Patterns -> Features
| Feature                                              | Patterns that make it work              |
| ---------------------------------------------------- | --------------------------------------- |
| **Prediction Dashboard** (OK/WARN/FAULT, PNG export) | Strategy (+ Composite), Builder, Facade |
| **MQTT ingest + cross service actions**              | Observer, Mediator, Facade, Singleton   |
| **Admin web** (RBAC, user/room mgmt, reports)        | Decorator, Factory, Facade              |
| **Agent Pi Gateway** (login/booking over socket)     | Proxy, Factory                          |
| **Room Pi status display / telemetry**               | Observer (pub/sub), Facade (topic API)  |

## Final Takeaways

We used patterns to lower coupling, raise cohesion, and enable change.

The “new” patterns (Strategy, Mediator, Observer) unlocked non trivial features like the prediction engine and cross service coordination without creating “god objects”.

The “classic” patterns (Factory, Decorator, Facade/Proxy, Singleton, Builder) made the app easier to wire, secure, test, and extend.