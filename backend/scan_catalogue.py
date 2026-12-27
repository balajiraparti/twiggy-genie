"""Scan the catalogue's free text with the Guardrails prompt injection detector.

    python -m backend.scan_catalogue [folder]

Run it when the dataset changes. It sends catalogue text, never diner data, to the judge model
(SCAN_MODEL, default Gemini with GOOGLE_API_KEY). Descriptions are not stored either way, so this
is a report on the data, not the protection itself. A judge model can miss reworded attacks.
Exit code 1 means something was flagged or could not be checked.
"""

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

from .check_dataset import DEFAULT

NUMBER = re.compile(r"\s+\d+$")
SIZE = re.compile(r"\s+\((?:Combo|Large|Regular|Special)\)$")


def texts(folder):
    """Each distinct text, with the IDs that carry it."""
    found = {}
    for table, field, trim in (
        ("restaurants", "description", None),
        ("restaurants", "name", NUMBER),
        ("dishes", "name", SIZE),
    ):
        rows = json.loads((folder / f"{table}.json").read_text(encoding="utf-8-sig"))
        for row in rows:
            text = trim.sub("", row[field]) if trim else row[field]
            found.setdefault(text, []).append(row["id"])
    return found


def scan(found, flagged):
    """`flagged(text)` says whether the detector failed the text. It raises when it cannot say."""
    report = {"flagged": [], "unchecked": []}
    for text, ids in found.items():
        try:
            if flagged(text):
                report["flagged"].append((ids, text))
        except Exception as exc:  # noqa: BLE001 - an unchecked text must not look clean.
            report["unchecked"].append((ids, type(exc.__cause__ or exc).__name__))
    return report


def guardrails_judge():
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    if os.getenv("GOOGLE_API_KEY"):
        os.environ.setdefault("GEMINI_API_KEY", os.environ["GOOGLE_API_KEY"])
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"

    from guardrails.settings import settings

    settings.rc.enable_metrics = False
    settings.disable_tracing = True

    import litellm
    from guardrails_ai.prompt_injection_detector import PromptInjectionDetector

    litellm.telemetry = False
    litellm.suppress_debug_info = True
    litellm.request_timeout = 30
    litellm.num_retries = 0
    model = os.getenv("SCAN_MODEL") or "gemini/" + (os.getenv("GEMINI_MODEL") or "gemini-3.1-flash-lite")
    detector = PromptInjectionDetector(llm_callable=model)
    # Free model tiers allow only a few requests a minute.
    pause = float(os.getenv("SCAN_PAUSE_SECONDS") or 4.5)

    def flagged(text):
        time.sleep(pause)
        return detector.validate(text, {}).outcome != "pass"

    return flagged


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", nargs="?", type=Path, default=DEFAULT)
    found = texts(parser.parse_args().folder)
    report = scan(found, guardrails_judge())
    for ids, text in report["flagged"]:
        print("FLAGGED", ",".join(ids[:5]), repr(text))
    for ids, reason in report["unchecked"]:
        print("UNCHECKED", ",".join(ids[:5]), reason)
    print(f"{len(found)} texts, {len(report['flagged'])} flagged, {len(report['unchecked'])} unchecked")
    return 1 if report["flagged"] or report["unchecked"] else 0


if __name__ == "__main__":
    sys.exit(main())
