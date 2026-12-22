"""Command line: python -m threeway init | data | serve | evaluate | faults"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from pathlib import Path


def load_env(path: Path = Path(".env")) -> None:
    if path.is_file():
        for row in path.read_text(encoding="utf-8").splitlines():
            key, sign, value = row.strip().partition("=")
            if sign and not key.startswith("#"):
                os.environ.setdefault(key.strip(), value.strip())


def init() -> None:
    path = Path(".env")
    if path.exists():
        sys.exit(".env already exists, so nothing was changed.")
    users = f"asha:clerk:{secrets.token_urlsafe(24)},ravi:approver:{secrets.token_urlsafe(24)}"
    path.write_text(
        f"# Access tokens for the two sample users. Keep this file private.\nTHREEWAY_USERS={users}\n\n"
        "# Optional AI model: any OpenAI-compatible endpoint. Leave empty to use fixed rules only.\n"
        "LLM_MODEL=\nLLM_API_KEY=\nLLM_BASE_URL=\n",
        encoding="utf-8",
    )
    print("Created .env with two sample users. Open it to copy their access tokens.")


def main() -> None:
    parser = argparse.ArgumentParser(prog="threeway")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="create .env with random access tokens")
    commands.add_parser("data", help="make the sample invoices and purchasing records")
    commands.add_parser("faults", help="measure how many reading mistakes are caught")
    serve = commands.add_parser("serve", help="start the review screen")
    serve.add_argument("--port", type=int, default=8000)
    test = commands.add_parser("evaluate", help="measure the readers")
    test.add_argument("--reader", choices=["rules", "model"], default="rules")
    test.add_argument("--split", choices=["dev", "test"])
    args = parser.parse_args()
    load_env()
    reports = Path("reports")

    if args.command == "init":
        init()
    elif args.command == "data":
        from .dataset import build

        print(f"Made {build(Path('data'))} invoices in data/")
    elif args.command == "serve":
        import uvicorn

        uvicorn.run("threeway.app:from_env", factory=True, host=os.environ.get("HOST", "127.0.0.1"), port=args.port)
    elif args.command == "faults":
        from . import faults

        result = faults.run(Path("data"))
        reports.mkdir(exist_ok=True)
        (reports / "faults.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
        (reports / "faults.md").write_text(faults.markdown(result), encoding="utf-8")
        print(faults.markdown(result))
    else:
        from . import llm
        from .evaluate import markdown, run
        from .extraction import ModelReader, RuleReader

        reports.mkdir(exist_ok=True)
        if args.reader == "model":
            model = llm.from_env()
            if model is None:
                sys.exit("Set LLM_MODEL and LLM_API_KEY (or LLM_BASE_URL) in .env first.")
            result = run(Path("data"), ModelReader(model), args.split)
            result["usage"] = vars(model.usage)
            results = [result]
        else:
            results = [run(Path("data"), None, args.split), run(Path("data"), RuleReader(), args.split)]
        (reports / f"{args.reader}.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
        (reports / f"{args.reader}.md").write_text(markdown(results), encoding="utf-8")
        print(markdown(results))


if __name__ == "__main__":
    main()
