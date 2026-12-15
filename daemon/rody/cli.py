"""The `rody` command line.

Every subsystem is reachable without the UI: diagnostics, providers, memory,
twin, schedules, vault, personas, configuration, autostart and skills. All
commands accept `--json` where the output is structured.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .autostart import Autostart
from .bus import BusAuth
from .config import Settings
from .doctor import Doctor
from .errors import RodyError
from .history import History
from .memory.store import MemoryStore
from .memory.twin import Twin
from .personas import PersonaRegistry, new_persona
from .power import PowerController
from .proactive.cron import Scheduler, next_run, parse_schedule
from .providers.catalog import PROVIDERS
from .providers.gateway import Gateway, parse_entry
from .secrets import master_secret
from .settings_live import LiveConfig, update_setting
from .skills_forge import export_skill_md, import_skill_md
from .skills_forge import load as load_skill
from .skills_forge import save as save_skill
from .vault import Vault


def _settings(args) -> Settings:
    env_file = Path(getattr(args, "env_file", ".env") or ".env")
    return Settings.load(env_file=env_file if env_file.is_file() else None)


def _print(value: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(value, ensure_ascii=False, indent=2, default=str))
    elif isinstance(value, dict):
        for key, item in value.items():
            print(f"{key}: {item}")
    elif isinstance(value, list):
        for item in value:
            print(item)
    else:
        print(value)


def _vault(settings: Settings) -> Vault:
    secret = master_secret(settings.data_dir)
    return Vault(settings.data_dir / "vault.json", secret.value)


# ── commands ────────────────────────────────────────────────────────────────
def cmd_serve(args) -> int:
    from .server import BusServer, RodySession

    settings = _settings(args)
    token = settings.bus_token or settings.new_token()
    session = RodySession(settings=settings)
    server = BusServer(session, BusAuth(token), settings.ws_host, settings.ws_port)
    print(f"rody daemon listening on ws://{settings.ws_host}:{settings.ws_port} (token set)")
    try:
        asyncio.run(server.serve_forever())
    except KeyboardInterrupt:
        print("stopped")
    return 0


def cmd_doctor(args) -> int:
    settings = _settings(args)
    vault = _vault(settings) if (settings.data_dir / "vault.json").exists() else None
    doctor = Doctor(settings, vault=vault)
    if args.json:
        _print(doctor.run(), True)
    else:
        print(doctor.text_report())
    return 0 if doctor.run()["ok"] else 1


def cmd_providers(args) -> int:
    rows = [
        {
            "id": p.id,
            "name": p.name,
            "env": p.env,
            "local": p.local,
            "auth": p.auth,
            "base_url": p.base_url or "(set base URL)",
        }
        for p in PROVIDERS
    ]
    if args.json:
        _print(rows, True)
    else:
        print(f"{len(rows)} providers (BYOK unless local/free):\n")
        for row in rows:
            marker = "local" if row["local"] else ("free" if not row["env"] else row["env"])
            print(f"  {row['id']:<18} {row['name']:<28} {marker}")
    return 0


def cmd_routes(args) -> int:
    settings = _settings(args)
    gateway = Gateway(settings=settings)
    if args.check:
        failures = []
        for role, chain in gateway.routes.items():
            for entry in chain:
                try:
                    parse_entry(f"{entry.provider_id}:{entry.model}")
                except Exception as exc:
                    failures.append(f"{role}: {exc}")
        _print({"roles": gateway.describe()["roles"], "failures": failures}, True)
        return 0 if not failures else 1
    _print(gateway.describe(), True)
    return 0


def cmd_memory(args) -> int:
    settings = _settings(args)
    store = MemoryStore(settings.db_path)  # type: ignore[arg-type]
    if args.action == "add":
        note_id = store.add(args.text, kind=args.kind, tags=args.tags or "")
        _print({"id": note_id, "count": store.count()}, args.json)
    elif args.action == "search":
        _print(store.search(args.query, limit=args.limit), True)
    elif args.action == "list":
        _print(store.list(kind=args.kind, limit=args.limit), True)
    elif args.action == "forget":
        if args.match:
            removed = store.purge_matching(args.match)
        elif args.id:
            removed = int(store.forget(args.id))
        else:
            removed = store.forget_last(args.last)
        _print({"removed": removed, "count": store.count()}, args.json)
    return 0


def cmd_twin(args) -> int:
    settings = _settings(args)
    twin = Twin(settings.data_dir / "USER_TWIN.json")
    if args.action == "show":
        _print(twin.data, True)
    elif args.action == "set":
        try:
            value = json.loads(args.value)
        except ValueError:
            value = args.value
        twin.update(args.key, value)
        _print({"key": args.key, "value": twin.data[args.key]}, True)
    elif args.action == "forget":
        _print({"removed": twin.forget(args.text)}, True)
    return 0


def cmd_cron(args) -> int:
    settings = _settings(args)
    scheduler = Scheduler(settings.data_dir / "cron.json")
    if args.action == "add":
        entry = scheduler.add(args.name, args.schedule, args.command)
        _print(entry.__dict__, True)
    elif args.action == "list":
        _print([e.__dict__ for e in scheduler.list()], True)
    elif args.action == "remove":
        _print({"removed": scheduler.remove(args.id)}, True)
    elif args.action == "next":
        spec = parse_schedule(args.schedule)
        if spec is None:
            print("could not understand that schedule", file=sys.stderr)
            return 2
        from datetime import datetime

        _print({"spec": spec.__dict__, "next": next_run(spec, datetime.now()).isoformat()}, True)
    return 0


def cmd_vault(args) -> int:
    settings = _settings(args)
    vault = _vault(settings)
    if args.action == "set":
        value = args.value
        if value is None:
            value = sys.stdin.readline().strip()
        vault.set(args.name, value)
        _print({"stored": args.name, "records": vault.names()}, args.json)
    elif args.action == "get":
        value = vault.get(args.name)
        _print({"name": args.name, "value": value}, True)
    elif args.action == "list":
        _print(vault.names(), True)
    elif args.action == "delete":
        _print({"deleted": vault.delete(args.name)}, True)
    return 0


def cmd_personas(args) -> int:
    settings = _settings(args)
    registry = PersonaRegistry(settings.data_dir / "PERSONAS.json")
    if args.action == "list":
        _print([p.as_dict() for p in registry.list()], True)
    elif args.action == "add":
        registry.add(new_persona(args.name, role=args.role or "", prompt=args.prompt or ""))
        _print([p.id for p in registry.list()], True)
    elif args.action == "delete":
        _print({"deleted": registry.delete(args.id)}, True)
    return 0


def cmd_config(args) -> int:
    settings = _settings(args)
    config = LiveConfig(settings.data_dir / "RODY_CONFIG.json")
    if args.action == "show":
        _print(config.data, True)
    elif args.action == "get":
        _print({args.key: config.get(args.key)}, True)
    elif args.action == "set":
        try:
            value = json.loads(args.value)
        except ValueError:
            value = args.value
        _print(update_setting(config, args.key, value), True)
    return 0


def cmd_autostart(args) -> int:
    auto = Autostart()
    if args.action == "enable":
        _print({"enabled": auto.enable(args.command or Autostart.default_command()), "reason": auto.reason}, True)
    elif args.action == "disable":
        _print({"enabled": not auto.disable(), "reason": auto.reason}, True)
    else:
        _print(auto.status(), True)
    return 0


def cmd_skills(args) -> int:
    settings = _settings(args)
    skills_dir = settings.data_dir / "skills"
    if args.action == "list":
        rows = []
        if skills_dir.exists():
            for manifest in sorted(skills_dir.glob("*/skill.json")):
                rows.append(json.loads(manifest.read_text(encoding="utf-8")))
        _print(rows, True)
    elif args.action == "export":
        skill = load_skill(skills_dir, args.slug)
        if skill is None:
            print(f"no skill {args.slug!r}", file=sys.stderr)
            return 1
        print(export_skill_md(skill))
    elif args.action == "import":
        text = Path(args.path).read_text(encoding="utf-8")
        skill = import_skill_md(text)
        target = save_skill(skill, skills_dir)
        _print({"slug": skill.slug, "path": str(target), "steps": skill.step_count}, True)
    return 0


def cmd_history(args) -> int:
    settings = _settings(args)
    history = History(settings.data_dir / "history.db")
    if args.query:
        _print(history.search(args.query, limit=args.limit), True)
    else:
        _print(history.recent(limit=args.limit, kind=args.kind), True)
    return 0


def cmd_power(args) -> int:
    settings = _settings(args)
    power = PowerController(path=settings.data_dir / "power.json")
    if args.action == "set":
        power.enter(args.state, by="cli")
    elif args.action == "wake":
        power.wake(by="hotkey")
    _print(power.snapshot(), True)
    return 0


# ── parser ─────────────────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rody", description="Rody — spaceship-HUD voice, vision and computer-use companion.")
    parser.add_argument("--version", action="version", version=f"rody {__version__}")
    parser.add_argument("--env-file", default=".env", help="path to an env file (default: .env)")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("serve", help="run the localhost daemon bus")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("doctor", help="hardware and configuration diagnostics")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("providers", help="list the 64 BYOK providers")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_providers)

    p = sub.add_parser("routes", help="show or check role routing")
    p.add_argument("--check", action="store_true")
    p.set_defaults(func=cmd_routes)

    p = sub.add_parser("memory", help="inspect and edit memory")
    mem = p.add_subparsers(dest="action", required=True)
    a = mem.add_parser("add")
    a.add_argument("text")
    a.add_argument("--kind", default="fact")
    a.add_argument("--tags")
    a = mem.add_parser("search")
    a.add_argument("query")
    a.add_argument("--limit", type=int, default=5)
    a.add_argument("--json", action="store_true")
    a = mem.add_parser("list")
    a.add_argument("--kind")
    a.add_argument("--limit", type=int, default=50)
    a.add_argument("--json", action="store_true")
    a = mem.add_parser("forget")
    a.add_argument("--id", type=int)
    a.add_argument("--match")
    a.add_argument("--last", type=int, default=1)
    a.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_memory)

    p = sub.add_parser("twin", help="show or edit the personality twin")
    tw = p.add_subparsers(dest="action", required=True)
    tw.add_parser("show")
    a = tw.add_parser("set")
    a.add_argument("key")
    a.add_argument("value")
    a = tw.add_parser("forget")
    a.add_argument("text")
    p.set_defaults(func=cmd_twin)

    p = sub.add_parser("cron", help="natural-language schedules")
    cr = p.add_subparsers(dest="action", required=True)
    a = cr.add_parser("add")
    a.add_argument("name")
    a.add_argument("schedule")
    a.add_argument("command")
    cr.add_parser("list")
    a = cr.add_parser("remove")
    a.add_argument("id")
    a = cr.add_parser("next")
    a.add_argument("schedule")
    p.set_defaults(func=cmd_cron)

    p = sub.add_parser("vault", help="AES-256-GCM credential vault")
    va = p.add_subparsers(dest="action", required=True)
    a = va.add_parser("set")
    a.add_argument("name")
    a.add_argument("value", nargs="?")
    a = va.add_parser("get")
    a.add_argument("name")
    va.add_parser("list")
    a = va.add_parser("delete")
    a.add_argument("name")
    a.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_vault)

    p = sub.add_parser("personas", help="the persona crew")
    pe = p.add_subparsers(dest="action", required=True)
    pe.add_parser("list")
    a = pe.add_parser("add")
    a.add_argument("name")
    a.add_argument("--role")
    a.add_argument("--prompt")
    a = pe.add_parser("delete")
    a.add_argument("id")
    p.set_defaults(func=cmd_personas)

    p = sub.add_parser("config", help="live configuration")
    co = p.add_subparsers(dest="action", required=True)
    co.add_parser("show")
    a = co.add_parser("get")
    a.add_argument("key")
    a = co.add_parser("set")
    a.add_argument("key")
    a.add_argument("value")
    p.set_defaults(func=cmd_config)

    p = sub.add_parser("autostart", help="HKCU Run entry")
    au = p.add_subparsers(dest="action", required=True)
    a = au.add_parser("enable")
    a.add_argument("--command")
    au.add_parser("disable")
    au.add_parser("status")
    p.set_defaults(func=cmd_autostart)

    p = sub.add_parser("skills", help="distilled skills")
    sk = p.add_subparsers(dest="action", required=True)
    sk.add_parser("list")
    a = sk.add_parser("export")
    a.add_argument("slug")
    a = sk.add_parser("import")
    a.add_argument("path")
    p.set_defaults(func=cmd_skills)

    p = sub.add_parser("history", help="the Command Center ledger")
    p.add_argument("query", nargs="?")
    p.add_argument("--kind")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_history)

    p = sub.add_parser("power", help="hibernate / full pause / wake")
    po = p.add_subparsers(dest="action", required=True)
    a = po.add_parser("set")
    a.add_argument("state", choices=["active", "hibernate", "full_pause"])
    po.add_parser("wake")
    po.add_parser("status")
    p.set_defaults(func=cmd_power)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except RodyError as exc:
        hint = f"\n  hint: {exc.hint}" if getattr(exc, "hint", "") else ""
        print(f"error: {exc}{hint}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
