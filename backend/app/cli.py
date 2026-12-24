"""`./jarvis` - one command for every J.A.R.V.I.S. tool.

  ./jarvis chat                 talk to JARVIS in the terminal
  ./jarvis serve                run the brain (web page + API + speaker link); ./start.sh runs it in background
  ./jarvis app enable           let the desktop app on your laptop connect (prints a connection code)
  ./jarvis model setup          find the AI model on this machine (Ollama / LM Studio), test it, use it
  ./jarvis admin create NAME    create a login for the web page
  ./jarvis satellites ...       pair Raspberry Pi speakers/microphones
  ./jarvis keys                 easy API key setup (interactive)
  ./jarvis secrets init         generate local passwords (DB, MQTT, session key)
  ./jarvis devices ...          pair, list, send commands to, and monitor ESP32 devices
  ./jarvis simulate ...         run a fake ESP32 device (LED panel, sensor or helmet)
  ./jarvis voice ...            text-to-speech, speech-to-text, wake word, training
  ./jarvis vision ...           object/motion detection (off by default)
  ./jarvis testpanel            web page with a test button for every app
  ./jarvis doctor               health check of this machine
  ./jarvis discover             non-sensitive hardware summary

Add --help after any command for details.
"""

from __future__ import annotations

import os
import signal
import sys


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(argv)
    except KeyboardInterrupt:
        print()
        return 130
    except (FileNotFoundError, ValueError, PermissionError, ConnectionError, TimeoutError) as exc:
        if os.environ.get("JARVIS_DEBUG"):
            raise
        if type(exc).__name__ == "ValidationError" and hasattr(exc, "errors"):
            print("✗ A setting in your .env file has an invalid value:", file=sys.stderr)
            for err in exc.errors():
                name = str(err["loc"][0]).upper() if err.get("loc") else "?"
                print(f"    {name}={err.get('input')!s}  →  {err.get('msg')}", file=sys.stderr)
            print("  Fix it with: nano .env", file=sys.stderr)
            return 1
        print(f"✗ {exc}\n  (set JARVIS_DEBUG=1 to see the full error)", file=sys.stderr)
        return 1


def _main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    if hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # quiet exit when piped into `head`
    from app.core import logging as jlog

    jlog.setup(os.environ.get("JARVIS_LOG_LEVEL", "WARNING"))
    if cmd == "keys":
        from app.keys.wizard import main as keys_main

        return keys_main(rest)
    if cmd == "secrets":
        from app.core.envfile import LOCAL_SECRETS, init_local_secrets

        if rest[:1] != ["init"]:
            print("usage: ./jarvis secrets init")
            return 1
        created = init_local_secrets()
        for k in LOCAL_SECRETS:
            state = "generated" if k in created else "already set (kept)"
            print(f"  {k:<20} {state:<20} {LOCAL_SECRETS[k]}")
        return 0
    if cmd == "devices":
        from app.devices.cli import main as dev_main

        return dev_main(rest)
    if cmd == "simulate":
        from app.devices.simulator import main as sim_main

        return sim_main(rest)
    if cmd == "voice":
        from app.voice.cli import main as voice_main

        return voice_main(rest)
    if cmd == "vision":
        from app.vision.cli import main as vision_main

        return vision_main(rest)
    if cmd == "serve":
        from app.brain.cli import serve

        return serve(rest)
    if cmd == "chat":
        from app.brain.cli import chat

        return chat(rest)
    if cmd == "app":
        from app.api.appcli import main as app_main

        return app_main(rest)
    if cmd == "model":
        from app.brain.modelcli import main as model_main

        return model_main(rest)
    if cmd == "admin":
        from app.brain.cli import admin

        return admin(rest)
    if cmd in ("satellites", "satellite"):
        from app.satellite.cli import main as sat_main

        return sat_main(rest)
    if cmd == "testpanel":
        from app.testpanel import main as panel_main

        return panel_main(rest)
    if cmd in ("doctor", "discover"):
        import runpy

        from app.core.paths import ROOT

        script = ROOT / "scripts" / ("jarvis_doctor.py" if cmd == "doctor" else "discover.py")
        sys.argv = [str(script), *rest]
        try:
            runpy.run_path(str(script), run_name="__main__")
        except SystemExit as exc:
            return int(exc.code or 0)
        return 0
    print(f"Unknown command '{cmd}'.\n")
    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
