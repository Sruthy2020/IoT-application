import socket, json

MASTER_HOST = "0.0.0.0"   # Master Pi IP
MASTER_PORT = 6002          # Must match socket_server.PORT


# [PATTERN: FACADE] Minimal, reusable “send_request” for all commands over TCP socket.
def send_request(request_type, payload, src=None):
    """
    Thin TCP client used by UIs/agents to call Master's socket API.
    Blocks until one response frame is received (simple request/response).
    """
    request = {"type": request_type, "payload": payload, "src": src}
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.connect((MASTER_HOST, MASTER_PORT))
        s.sendall(json.dumps(request).encode())
        # Assumes the response fits in a single recv; if responses grow, add a length prefix.
        response = s.recv(4096)
        return json.loads(response.decode())
