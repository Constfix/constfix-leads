class WebSocketException(Exception): pass
class ConnectionClosed(WebSocketException): pass
class ConnectionClosedError(ConnectionClosed): pass
class ConnectionClosedOK(ConnectionClosed): pass
class InvalidStatus(WebSocketException): pass
class InvalidHandshake(WebSocketException): pass
