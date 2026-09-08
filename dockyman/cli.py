"""dockyman CLI – orchestrate Docker Compose across a swarm."""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .config import load_config, render_config
from .executor import build, config, down, pull, push, run, status
from .hardware import detect_hardware, setup
from .ansible import run_playbooks
from . import logger


def _add_node_arg(parser: argparse.ArgumentParser) -> None:
    """Add the common --node filter argument."""
    parser.add_argument(
        "-n", "--node", default=None, metavar="NODE_ID",
        help="Limit to a specific node (default: all nodes).",
    )


def _parse_csv_profiles(values: list[str]) -> list[str]:
    """Parse repeated comma-separated profile options into a flat list."""
    profiles: list[str] = []
    for raw in values:
        for item in raw.split(","):
            profile = item.strip()
            if profile:
                profiles.append(profile)
    return profiles


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="dockyman",
        description="Orchestrate Docker Compose services across multiple machines.",
    )
    parser.add_argument(
        "-V", "--version", action="version", version=f"%(prog)s {__version__}"
    )
    parser.add_argument(
        "-f",
        "--file",
        default="dockyman.yaml",
        help="Path to the dockyman.yaml config file (default: dockyman.yaml)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print commands without executing them.",
    )
    # Removed --log argument; per-node logs only

    sub = parser.add_subparsers(dest="command", required=True)

    # -- status ----------------------------------------------------------------
    sub.add_parser("status", help="Check that all docker hosts are reachable.")

    # -- render ----------------------------------------------------------------
    sub.add_parser("render", help="Render dockyman configuration file.")

    # -- pull ------------------------------------------------------------------
    sub.add_parser("pull", help="Pull images on all nodes.")

    # -- push ------------------------------------------------------------------
    sub.add_parser("push", help="Push images on all nodes.")

    # -- build -----------------------------------------------------------------
    build_parser = sub.add_parser("build", help="Build images on all nodes.")
    build_parser.add_argument(
        "--build-profiles",
        action="append",
        default=None,
        metavar="PROFILES",
        help="Comma-separated profile names to use for this build (overrides configured build_profiles; can be repeated).",
    )
    build_parser.add_argument(
        "--build-services",
        action="append",
        default=None,
        metavar="SERVICES",
        help="Comma-separated service names to build (can be repeated).",
    )

    # -- run -------------------------------------------------------------------
    run_parser = sub.add_parser("run", help="Start services on all nodes.")
    run_parser.add_argument(
        "-d", "--detach", action="store_true",
        help="Run containers in the background and exit immediately.",
    )
    run_parser.add_argument(
        "--log-output", default=None, metavar="DIR",
        help="Save container logs to files in DIR instead of printing to stdout.",
    )

    # -- down ------------------------------------------------------------------
    sub.add_parser("down", help="Stop services on all nodes.")

    # -- config ----------------------------------------------------------------
    config_parser = sub.add_parser("config", help="Show resolved compose config on all nodes.")
    _add_node_arg(config_parser)
    config_parser.add_argument(
        "-p", "--profile",
        dest="profiles", action="append", default=None, metavar="PROFILE",
        help="Limit to this profile (can be repeated). Default: all profiles defined for each node.",
    )
    config_parser.add_argument(
        "--stage",
        choices=["build", "run"], default=None,
        help="Show config for a specific stage: 'build' uses build_shell_prefix + build_profiles, "
             "'run' uses run_shell_prefix + run_profiles. Default: all config regardless of stage.",
    )

    # -- info ------------------------------------------------------------------
    info_parser = sub.add_parser("info", help="Detect hardware on all nodes.")
    _add_node_arg(info_parser)

    # -- setup -----------------------------------------------------------------
    sub.add_parser("setup", help="Run Ansible setup playbooks on each node.")

    # -- ansible ---------------------------------------------------------------
    ansible_parser = sub.add_parser("ansible", help="Run Ansible playbooks defined in dockyman.yaml.")
    ansible_parser.add_argument(
        "-p", "--playbook", default=None, metavar="NAME",
        help="Run only the playbook with this name (default: all).",
    )
    _add_node_arg(ansible_parser)

    # ── Parse & dispatch ─────────────────────────────────────────────────────
    args = parser.parse_args(argv)

    if args.command == "render":
        try:
            render = render_config(args.file)
            print(render)
            sys.exit(0)
        except Exception as exc:
            print(f"Error: {exc}", file=sys.stderr)
            sys.exit(1)

    # No global log; per-node logs only

    # Load project configuration
    try:
        project = load_config(args.file)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)


    # Warn if the YAML-declared version doesn't match the installed one
    # Normalize versions by stripping 'v' prefix for comparison
    if __version__ != "unknown":
        installed_norm = __version__.lstrip("v")
        yaml_norm = project.dockyman_ref.lstrip("v")
        if installed_norm != yaml_norm:
            print(
                f"\033[33mWARNING: dockyman.yaml declares dockyman_ref '{project.dockyman_ref}' "
                f"but the installed version is '{__version__}'.\033[0m",
                file=sys.stderr,
            )

    dry = args.dry_run
    ok = True

    match args.command:
        # compose commands
        case "status":
            ok = status(project, dry_run=dry)
        case "pull":
            ok = pull(project, dry_run=dry)
        case "push":
            ok = push(project, dry_run=dry)
        case "build":
            build_profile_override = (
                _parse_csv_profiles(args.build_profiles)
                if args.build_profiles is not None
                else None
            )
            build_services = (
                _parse_csv_profiles(args.build_services)
                if args.build_services is not None
                else None
            )
            ok = run_playbooks(project, hook="before_build", dry_run=dry)
            ok = build(project, dry_run=dry,
                       build_profile_override=build_profile_override,
                       build_services=build_services) and ok
        case "run":
            log_dir = args.log_output if args.log_output else (project.container_log_dir or None)
            ok = run_playbooks(project, hook="before_run", dry_run=dry)
            ok = run(project, dry_run=dry, detach=args.detach,
                     log_dir=log_dir) and ok
            ok = run_playbooks(project, hook="after_run", dry_run=dry) and ok
        case "down":
            ok = down(project, dry_run=dry)
            ok = run_playbooks(project, hook="after_down", dry_run=dry) and ok
        case "config":
            ok = config(project, dry_run=dry,
                        node_filter=args.node,
                        profile_filter=args.profiles,
                        stage=args.stage)

        # hardware info
        case "info":
            ok = detect_hardware(project, dry_run=dry)

        # hardware setup
        case "setup":
            ok = setup(project, dry_run=dry)

        # ansible
        case "ansible":
            ok = run_playbooks(project,
                               playbook_filter=args.playbook,
                               node_filter=args.node,
                               dry_run=dry)

    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
