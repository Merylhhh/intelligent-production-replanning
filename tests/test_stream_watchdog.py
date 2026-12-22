from unittest.mock import Mock
from app.services.wokwi import WokwiListener


def test_transport_is_not_a_live_feed(monkeypatch):
    clock = [100]
    monkeypatch.setattr("app.services.wokwi.time.monotonic", lambda: clock[0])
    listener = WokwiListener()
    assert listener.stream_health()["stream_status"] == "DISCONNECTED"
    listener.client = Mock()
    listener.client.subscribe.return_value = (0, 1)
    listener.connected = listener._started = listener.subscribed = True
    assert listener.stream_health()["stream_status"] == "SILENT"
    listener.supervise()
    listener.supervise()
    assert listener.client.subscribe.call_count == 1
    listener._recorded("M1")
    assert listener.stream_health()["stream_status"] == "PARTIAL"
    for m in ["M2", "M3", "M4"]:
        listener._recorded(m)
    assert listener.stream_health()["stream_status"] == "LIVE"
    clock[0] += 6
    assert listener.stream_health()["stream_status"] == "SILENT"
    clock[0] += 25
    listener.supervise()
    assert listener.client.subscribe.call_count == 2
