# Test Plan
## 1) What we’re testing
We wrote unit tests to cover the core flows of our system:
* User input validation (forms and bad inputs)
* Authentication and booking logic
* Socket and MQTT message format correctness
* Room state transitions
* Error and exception handling

**Our extra feature (beyond the minimum)**
Role Based Access Control (RBAC) for the web routes e.g., STAFF should not use the student booking flow and must be redirected to the security dashboard. We picked RBAC because it is easy to break and directly affects safety and user experience.

## 2) Goals
* Catch common mistakes early (bad form data, wrong commands, wrong topics).
* Keep tests fast and offline by stubbing network calls.
* Make tests resilient to template wording (we look for tokens like “required”, “invalid” rather than exact sentences).
* Prove the contracts between parts of the system (web <-> gateway <-> master, Room Pi MQTT topics and state machine).

## 3) Test strategy (how we test)
#### Unit tests with pytest
  * We test functions, routes, and small classes in isolation.
  * We stub the gateway socket call (send_request) so we never talk to a real server.
  * We fake the MQTT client so we never connect to a broker.

#### Isolation and fakes
* Gateway stubbing: we replace agent_pi.app.gateway.send_request with a small fake that returns predictable data. This keeps tests deterministic and lets us assert the command and payload delivered by the web layer.
* Fake MQTT: in conftest.py we inject a minimal paho.mqtt.client.Client fake. It records .publish() and .subscribe() calls in memory.
* Env setup: we set required env vars early so imports never fail.
* Import: we make agent_pi, room_pi, master_pi importable even if the top level __init__.py files are missing.

#### Data and assertions
* For web routes, we send form data with the Flask test client and assert on:
    * HTTP status (200, 302, etc.)
    * The presence of validation tokens in HTML (e.g., “required”, “invalid”).
    * Redirects for RBAC (STAFF -> dashboard).
* For gateway, we assert:
    * The command names (e.g., booking, register, room_set_status).
    * The payload fields and their values.
    * That errors from the master are surfaced to the caller.
* For Room Pi, we assert the state machine behavior and emoji mapping.
* For Master Pi topics, we read topic constants from source and assert they follow the expected shape (we don’t import master modules to avoid side effects).

## 4) Mapping to the rubric
| Requirement                                  | Where we cover it                                                                                                                                                                 |
| -------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **User input validation**                    | `test/test_agent_routes_validation.py` -> tests for missing fields, invalid email, invalid time range                                                                              |
| **Authentication & booking logic**           | `test/test_agent_routes_validation.py` (login flow, booking flow) and `test/test_agent_gateway.py` (booking command payload)                                                      |
| **Socket & MQTT message format correctness** | `test/test_agent_gateway.py` (socket command names & payloads), `test/test_room_status_command.py` (room status command), `test/test_roompi_mqtt.py` (Master topic strings shape) |
| **Room state transitions**                   | `test/test_roompi_mqtt.py` (RoomState set/get, invalid code doesn’t change state)                                                                                                 |
| **Error & exception handling**               | `test/test_agent_gateway.py::test_login_error`, `test/test_roompi_on_message_errors.py` (bad JSON, unexpected topic, empty payload)                                               |

## Extra feature we decided to test:
RBAC: test/test_agent_routes_validation.py::test_staff_redirect_to_security_dashboard ensures STAFF does not use student booking. This guards a real world risk (wrong users accessing the wrong UI).

## 5) Why this strategy
* Fast and reliable: no real sockets, no real broker, no database needed.
* Contract focused: we check command names, payload shapes, and topic strings, the exact places where integrations break.
* Realistic UI checks: we exercise routes through the Flask test client, which is close to how the browser would hit them.
* Flexible: tests accept token based messages instead of exact sentences, so small copy edits don’t fail the suite.

## 6) What we did not test (on purpose)
* Full end to end flows across real network boundaries (out of scope for unit tests).
* Database migrations(not required for this unit test task).
* Visual look and feel of templates (unit tests focus on function, not CSS/UX).


## 7) How to run
pytest -q

## 8) Future improvements
* Add tests for security alerts publishing when a room enters FAULT.
* Add tests for session timeouts and logout flows.
* Add a tiny integration test that exercises one happy path with a lightweight in memory server fake.

## Summary:
We covered the required areas and added RBAC as our extra feature. Our tests are small, fast, and focused on the contracts between layers. They help us change code with confidence and catch regressions early, while staying friendly to the developer workflow.