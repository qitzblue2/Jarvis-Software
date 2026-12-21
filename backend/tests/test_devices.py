import json
import threading
import time

import paho.mqtt.client as mqtt
import pytest

from app.devices.hub import DeviceHub
from app.devices.protocol import CommandRejected, build_command
from app.devices.registry import DeviceRegistry, mosquitto_hash, verify_mosquitto_hash
from app.devices.simulator import SimDevice

# ---------------- pure unit tests ----------------


def test_password_hash_roundtrip():
    h = mosquitto_hash("pw")
    assert h.startswith("$7$101$")
    assert verify_mosquitto_hash("pw", h) and not verify_mosquitto_hash("bad", h)


def test_build_command_validates():
    c = build_command("esp32_status_panel", "led.set", {"on": True}, 3)
    assert c.args == {"on": True} and c.expires > time.time()
    with pytest.raises(CommandRejected):
        build_command("esp32_status_panel", "hud.notify", {"text": "x"}, 3)  # wrong device type
    with pytest.raises(CommandRejected):
        build_command("helmet_v0", "led.set", {"on": True, "extra": 1}, 3)
    with pytest.raises(CommandRejected):
        build_command("helmet_v0", "hud.notify", {"text": "x" * 65}, 3)


def test_no_motor_or_shell_commands_exist():
    from app.devices.protocol import DEVICE_TYPES

    every = {c for cmds in DEVICE_TYPES.values() for c in cmds}
    assert not any(w in c for c in every for w in ("motor", "servo", "faceplate", "shell", "exec", "pwm"))


def test_registry_rejects_bad_ids(jarvis_env):
    reg = DeviceRegistry()
    for bad in ("UPPER", "a/b", "#", "", "x" * 33, "jarvis-server"):
        with pytest.raises(ValueError):
            reg.add(bad, "esp32_status_panel")


def test_registry_acl_is_per_device(jarvis_env):
    reg = DeviceRegistry()
    reg.add("demo", "esp32_status_panel")
    acl = reg.acl.read_text()
    assert "user demo" in acl and "topic read jarvis/devices/demo/command" in acl
    assert "topic readwrite jarvis/devices/#" not in acl.split("user demo")[1]
    reg.set_enabled("demo", False)
    assert "user demo" not in reg.acl.read_text()


def test_send_unknown_device_without_broker(jarvis_env):
    hub = DeviceHub("127.0.0.1", 1, "x")
    assert hub.send("ghost", "ping").status == "rejected"


def test_not_connected_is_reported(jarvis_env):
    DeviceRegistry().add("demo", "esp32_status_panel")
    hub = DeviceHub("127.0.0.1", 1, "x")
    assert hub.send("demo", "ping").status == "not_connected"


# ---------------- integration with real mosquitto ----------------


def _sim(broker, dev_id, dev_type, **kw):
    _, pw = broker.registry.add(dev_id, dev_type)
    broker.reload()
    sim = SimDevice(dev_id, dev_type, pw, "127.0.0.1", broker.port, **kw)
    t = threading.Thread(target=sim.run, args=(0.2, 6), daemon=True)
    t.start()
    assert sim.connected.wait(3)
    return sim, pw


def _hub(broker):
    hub = DeviceHub("127.0.0.1", broker.port, broker.server_pw, registry=broker.registry)
    assert hub.start(3)
    time.sleep(0.4)
    return hub


@pytest.mark.broker
def test_command_acknowledged(broker):
    _sim(broker, "demo", "esp32_status_panel")
    hub = _hub(broker)
    res = hub.send("demo", "led.set", {"on": True}, timeout=2)
    assert res.ok and res.result["led_on"] is True and res.rtt_ms is not None
    assert hub.state["demo"].online
    hub.stop()


@pytest.mark.broker
def test_timeout_is_not_success(broker):
    _sim(broker, "demo", "esp32_status_panel", no_ack=True)
    hub = _hub(broker)
    res = hub.send("demo", "ping", timeout=0.7)
    assert res.status == "timeout" and not res.ok
    hub.stop()


@pytest.mark.broker
def test_device_failure_reported(broker):
    _sim(broker, "demo", "esp32_status_panel", fail=True)
    hub = _hub(broker)
    res = hub.send("demo", "ping", timeout=2)
    assert res.status == "device_error" and not res.ok
    hub.stop()


@pytest.mark.broker
def test_unauthenticated_client_refused(broker):
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    result = {}
    c.on_connect = lambda cl, u, f, rc, p=None: result.setdefault("rc", rc)
    c.connect("127.0.0.1", broker.port)
    c.loop_start()
    time.sleep(0.5)
    c.loop_stop()
    assert result["rc"].is_failure


@pytest.mark.broker
def test_device_cannot_forge_other_devices_ack(broker):
    """A paired device must not be able to acknowledge commands meant for another device."""
    _sim(broker, "demo", "esp32_status_panel", no_ack=True)
    _, evil_pw = broker.registry.add("evil", "esp32_sensor_demo")
    broker.reload()
    hub = _hub(broker)
    evil = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    evil.username_pw_set("evil", evil_pw)
    evil.connect("127.0.0.1", broker.port)
    evil.loop_start()
    stolen = {}
    # evil tries to read demo's commands (ACL denies) and to forge acks on demo's event topic
    evil.on_message = lambda c, u, m: stolen.setdefault("cmd", json.loads(m.payload))
    evil.subscribe("jarvis/devices/demo/command")
    time.sleep(0.3)

    def forge():
        time.sleep(0.2)
        for cid in list(hub._pending):
            evil.publish("jarvis/devices/demo/event", json.dumps({"v": 1, "type": "ack", "id": cid, "ok": True}))
            evil.publish("jarvis/devices/evil/event", json.dumps({"v": 1, "type": "ack", "id": cid, "ok": True}))

    threading.Thread(target=forge, daemon=True).start()
    res = hub.send("demo", "ping", timeout=1.0)
    assert res.status == "timeout"
    assert "cmd" not in stolen
    evil.loop_stop()
    hub.stop()


@pytest.mark.broker
def test_offline_after_graceful_disconnect(broker):
    sim, _ = _sim(broker, "demo", "esp32_status_panel")
    hub = _hub(broker)
    assert hub.state["demo"].online
    time.sleep(6.5)  # simulator duration ends -> publishes offline
    assert not hub.state["demo"].online
    assert hub.send("demo", "ping").status == "offline"
    hub.stop()


@pytest.mark.broker
def test_malformed_messages_dropped(broker):
    _, pw = broker.registry.add("demo", "esp32_status_panel")
    broker.reload()
    hub = _hub(broker)
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    c.username_pw_set("demo", pw)
    c.connect("127.0.0.1", broker.port)
    c.loop_start()
    time.sleep(0.2)
    c.publish("jarvis/devices/demo/telemetry", "not json")
    c.publish("jarvis/devices/demo/telemetry", json.dumps({"v": 1, "data": {"x": 1}, "evil": True}))
    time.sleep(0.4)
    assert hub.invalid_messages >= 2
    c.loop_stop()
    hub.stop()
