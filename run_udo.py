"""
run_udo.py
Unified Hybrid Supervisor for Project Bailey (autobot-bailey).
- Primary engine: Baileys (main_baileys.py) — ~50 MB RAM, Human Pacer, Live Monitor
- Automatic emergency fallback: Selenium (main.py) — shares exact same udo_brain.db,
  chat_logs/, contact_list.xlsx, and schedule.xlsx so no memory is lost on switchover.

Usage:
  python run_udo.py                               # Hybrid auto mode (Baileys -> Selenium fallback)
  python run_udo.py --pair-phone 2348012345678    # Hybrid auto with 8-digit pairing code
  python run_udo.py --mode baileys                # Baileys only
  python run_udo.py --mode selenium               # Selenium emergency mode only
"""

import argparse
import os
import subprocess
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
except Exception:
    pass

from config import Config

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))


def _run_subprocess(cmd: list) -> int:
    proc = subprocess.Popen(cmd, cwd=PROJECT_DIR)
    try:
        return proc.wait()
    except KeyboardInterrupt:
        print("\n🛑 Ctrl+C received. Stopping active engine cleanly...")
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        return 0


def main():
    parser = argparse.ArgumentParser(description="Project Bailey — Unified Hybrid Supervisor")
    parser.add_argument(
        "--mode",
        choices=("auto", "baileys", "selenium"),
        default="auto",
        help="auto = Baileys primary with automatic Selenium failover",
    )
    parser.add_argument("--pair-phone", default="", help="Optional phone number for Baileys 8-digit pairing")
    parser.add_argument("--worker-port", type=int, default=8765)
    parser.add_argument("--callback-port", type=int, default=8766)
    args = parser.parse_args()

    baileys_cmd = [
        sys.executable,
        os.path.join(PROJECT_DIR, "main_baileys.py"),
        "--worker-port", str(args.worker_port),
        "--callback-port", str(args.callback_port),
    ]
    if args.pair_phone:
        baileys_cmd.extend(["--pair-phone", args.pair_phone])

    selenium_cmd = [sys.executable, os.path.join(PROJECT_DIR, "main.py")]

    if args.mode == "selenium":
        print("🌐 [Hybrid Supervisor] Launching Selenium Engine (Shared Project Bailey Memory)...")
        sys.exit(_run_subprocess(selenium_cmd))

    if args.mode == "baileys":
        print("⚡ [Hybrid Supervisor] Launching Baileys Engine (Baileys-only mode)...")
        sys.exit(_run_subprocess(baileys_cmd))

    # --- AUTO HYBRID MODE (BAILEYS PRIMARY -> SELENIUM EMERGENCY FAILOVER) ---
    allow_failover = bool(getattr(Config, "HYBRID_AUTO_FAILOVER", True))
    print("============================================================")
    print("⚡ PROJECT BAILEY — HYBRID AUTO-FAILOVER SUPERVISOR")
    print("   Primary  : Baileys (main_baileys.py + HumanPacer)")
    print(f"   Fallback : Selenium (main.py) [{'ENABLED' if allow_failover else 'DISABLED'}]")
    print("   Shared   : udo_brain.db • chat_logs/ • contact_list.xlsx")
    print("============================================================\n")

    rapid_crashes = 0
    while True:
        started_at = time.time()
        rc = _run_subprocess(baileys_cmd)
        elapsed = time.time() - started_at

        if rc == 0:
            print("✅ Project Bailey exited cleanly.")
            return

        if rc == 43:
            print("⚠️ Another Project Bailey instance is already running (auth lock active). Exiting.")
            sys.exit(43)

        if rc == 42:
            print("\n🚨 [Hybrid Supervisor] Baileys hit a fatal logout/protocol error (code 42).")
            if allow_failover:
                print("🔄 Switching automatically to SELENIUM FALLBACK (shared DB & chat logs)...")
                sys.exit(_run_subprocess(selenium_cmd))
            print("ℹ️ Auto-failover is disabled in config.py. Re-pair or run update_baileys.bat.")
            sys.exit(42)

        if elapsed < 30:
            rapid_crashes += 1
        else:
            rapid_crashes = 0

        if rapid_crashes >= 2 and allow_failover:
            print(f"\n🚨 [Hybrid Supervisor] Baileys crashed {rapid_crashes}x rapidly (last code={rc}).")
            print("🔄 Failing over automatically to SELENIUM FALLBACK (shared DB & chat logs)...")
            sys.exit(_run_subprocess(selenium_cmd))

        print(f"⚠️ Baileys exited (code={rc}). Retrying in 5s...")
        try:
            time.sleep(5)
        except KeyboardInterrupt:
            return


if __name__ == "__main__":
    main()
