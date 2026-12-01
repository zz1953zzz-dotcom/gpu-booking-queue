"""Verify the claim deadline on a copy of the configuration, in a new private database."""
import json
import shutil
from datetime import datetime
from pathlib import Path

from course import LOCAL, NO_WINDOW, ROOT, prepare, run


def main():
    LOCAL.mkdir(exist_ok=True)
    report = LOCAL / ("claim-config-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    report.mkdir()
    for name in ("verify_config_copy.py", "config_phase.py"):
        shutil.copyfile(ROOT / "tools/claim_config" / name, report / name)
    python, _, _, pg, data, env, started = prepare()
    try:
        env["POSTGRES_DB"] = "postgres"
        run([python, report / "verify_config_copy.py"], env=env, creationflags=NO_WINDOW)
        evidence = next(report.glob("config-probe-*/result.json"))
        result = json.loads(evidence.read_text(encoding="utf-8"))
        phases = result["phases"]
        if (result["status"] != "PASS" or [x["window_seconds"] for x in phases] != [600, 720, 600]
                or [x["skip_41"] for x in phases] != [False, True, False] or not result["configuration_restored"]):
            raise RuntimeError("领取窗口或空档边界不符合 PRD。")
        print("PASS", evidence, flush=True)
    finally:
        if started:
            run([pg, "-D", data, "-m", "fast", "-w", "stop"], creationflags=NO_WINDOW)


if __name__ == "__main__":
    main()
