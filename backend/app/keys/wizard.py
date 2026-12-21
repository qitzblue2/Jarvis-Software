"""`./jarvis keys` - the easy API key manager.

Interactive:   ./jarvis keys
Scripted:      ./jarvis keys list | set <id> | test [id] | remove <id> | cloud on|off
               echo "$KEY" | ./jarvis keys set openai      (reads from stdin when piped)
"""

from __future__ import annotations

import getpass
import sys

from app.core.envfile import EnvFile, mask

from .providers import BY_ID, PROVIDERS, Provider, looks_valid, test_key

CYAN, GREEN, YELLOW, RED, DIM, BOLD, RESET = (
    ("\033[36m", "\033[32m", "\033[33m", "\033[31m", "\033[2m", "\033[1m", "\033[0m")
    if sys.stdout.isatty() else ("",) * 7
)

CATEGORY_TITLE = {
    "cloud_ai": "Cloud AI (optional - JARVIS uses your local model by default)",
    "data": "Online data",
    "downloads": "Model downloads",
    "smart_home": "Smart home",
}


def _status(env: dict[str, str], p: Provider) -> str:
    v = env.get(p.env)
    if not v:
        return f"{DIM}not set{RESET}"
    extra = ""
    if p.url_env and not env.get(p.url_env):
        extra = f" {YELLOW}(URL missing){RESET}"
    return f"{GREEN}set{RESET} {DIM}{mask(v)}{RESET}{extra}"


def print_table(store: EnvFile) -> None:
    env = store.read()
    cloud = env.get("JARVIS_CLOUD_ENABLED", "false").lower() == "true"
    print(f"\n{BOLD}{CYAN}J.A.R.V.I.S. - API keys{RESET}   {DIM}file: {store.path}{RESET}")
    print(f"Cloud AI providers: {GREEN + 'ENABLED' if cloud else YELLOW + 'DISABLED'}{RESET} "
          f"{DIM}(local Ollama is always the default){RESET}")
    n = 0
    for cat, title in CATEGORY_TITLE.items():
        print(f"\n  {BOLD}{title}{RESET}")
        for p in PROVIDERS:
            if p.category != cat:
                continue
            n = PROVIDERS.index(p) + 1
            print(f"   {n:>2}. {p.name:<24} {_status(env, p):<40}  {DIM}{p.used_for}{RESET}")
    print()


def _read_secret(prompt: str) -> str:
    if not sys.stdin.isatty():
        return sys.stdin.readline().strip()
    return getpass.getpass(prompt).strip()


def set_key(store: EnvFile, p: Provider, interactive: bool = True) -> int:
    if interactive:
        print(f"\n{BOLD}{p.name}{RESET} - {p.used_for}")
        print(f"  Get a key here: {CYAN}{p.get_key_url}{RESET}")
        if p.key_hint:
            print(f"  The key {p.key_hint}.")
        print(f"  {DIM}Privacy: {p.privacy}{RESET}")
    changes: dict[str, str | None] = {}
    if p.url_env:
        cur = store.get(p.url_env) or "http://homeassistant.local:8123"
        url = input(f"  {p.url_env} [{cur}]: ").strip() if sys.stdin.isatty() else cur
        url = url or cur
        if not url.startswith(("http://", "https://")):
            print(f"  {RED}URL must start with http:// or https://{RESET}")
            return 1
        changes[p.url_env] = url
    key = _read_secret("  Paste key (hidden, press Enter when done): ")
    if not key:
        print(f"  {YELLOW}Nothing entered - unchanged.{RESET}")
        return 1
    if any(c.isspace() for c in key):
        print(f"  {RED}The key contains spaces or line breaks - please copy it again.{RESET}")
        return 1
    if not looks_valid(p, key):
        print(f"  {YELLOW}Warning: that doesn't look like a typical {p.name} key"
              f"{' (' + p.key_hint + ')' if p.key_hint else ''}. Saving anyway.{RESET}")
    changes[p.env] = key
    store.update(changes)
    print(f"  {GREEN}✓ Saved{RESET} {DIM}{mask(key)} → {store.path} (permissions 600){RESET}")
    if interactive and sys.stdin.isatty():
        if input("  Test it now? [Y/n]: ").strip().lower() in ("", "y", "yes"):
            return run_test(store, p)
    return 0


def run_test(store: EnvFile, p: Provider) -> int:
    env = store.read()
    key = env.get(p.env)
    if not key:
        print(f"  {p.name}: {DIM}not set{RESET}")
        return 1
    print(f"  Testing {p.name}… ", end="", flush=True)
    res = test_key(p, key, env.get(p.url_env) if p.url_env else None)
    color = GREEN + "✓" if res.ok else RED + "✗"
    print(f"{color} {res.message}{RESET}")
    return 0 if res.ok else 2


def remove_key(store: EnvFile, p: Provider) -> int:
    store.update({p.env: None})
    print(f"  {GREEN}✓ Removed {p.name} key.{RESET} {DIM}(A backup of the old file is in data/backups/env/){RESET}")
    return 0


def set_cloud(store: EnvFile, on: bool) -> int:
    store.update({"JARVIS_CLOUD_ENABLED": "true" if on else "false"})
    if on:
        print(f"{YELLOW}Cloud AI providers enabled.{RESET} Your messages may be sent to the provider you pick "
              "in Settings. Local Ollama remains the default; JARVIS never switches to the cloud silently.")
    else:
        print(f"{GREEN}Cloud AI providers disabled.{RESET} Everything stays on this machine.")
    return 0


def interactive(store: EnvFile) -> int:
    while True:
        print_table(store)
        cloud = store.get("JARVIS_CLOUD_ENABLED") == "true"
        choice = input(f"Pick a number to add/change a key, {BOLD}t{RESET}=test all, "
                       f"{BOLD}c{RESET}=turn cloud AI {'off' if cloud else 'on'}, "
                       f"{BOLD}q{RESET}=quit: ").strip().lower()
        if choice in ("q", "quit", "exit", ""):
            return 0
        if choice == "t":
            for p in PROVIDERS:
                if store.get(p.env):
                    run_test(store, p)
            input(f"{DIM}Press Enter to continue…{RESET}")
            continue
        if choice == "c":
            set_cloud(store, not cloud)
            continue
        if not choice.isdigit() or not 1 <= int(choice) <= len(PROVIDERS):
            print(f"{RED}Unknown choice.{RESET}")
            continue
        p = PROVIDERS[int(choice) - 1]
        if store.get(p.env):
            act = input(f"  {p.name} is set. [r]eplace, [t]est, [d]elete, Enter=back: ").strip().lower()
            if act == "t":
                run_test(store, p)
            elif act == "d":
                if input(f"  Delete the {p.name} key? type 'yes': ").strip() == "yes":
                    remove_key(store, p)
            elif act == "r":
                set_key(store, p)
        else:
            set_key(store, p)


def main(argv: list[str]) -> int:
    store = EnvFile()
    if not argv:
        if not sys.stdin.isatty():
            print_table(store)
            return 0
        try:
            return interactive(store)
        except (KeyboardInterrupt, EOFError):
            print()
            return 130
    cmd, *rest = argv
    if cmd == "list":
        print_table(store)
        return 0
    if cmd == "cloud" and rest and rest[0] in ("on", "off"):
        return set_cloud(store, rest[0] == "on")
    if cmd in ("set", "test", "remove"):
        if cmd == "test" and not rest:
            rc = 0
            for p in PROVIDERS:
                if store.get(p.env):
                    rc = max(rc, run_test(store, p))
            return rc
        if not rest or rest[0] not in BY_ID:
            print(f"Unknown service. Choose one of: {', '.join(BY_ID)}")
            return 1
        p = BY_ID[rest[0]]
        if cmd == "set":
            return set_key(store, p, interactive=sys.stdin.isatty())
        if cmd == "test":
            return run_test(store, p)
        return remove_key(store, p)
    print(__doc__)
    return 1
