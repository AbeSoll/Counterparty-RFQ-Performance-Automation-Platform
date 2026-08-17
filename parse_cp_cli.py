"""
parse_cp_cli.py
===============
Quick CLI tool to test the CP Response Parser.
Paste raw Bloomberg Chat text and see the parsed output immediately.

Usage:
    python parse_cp_cli.py

Then follow the prompts:
    CP name : CITI
    Paste text, then press Enter twice when done.
"""
from __future__ import annotations

import io
import sys
import json

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, ".")

from cp_parser import CPParserFactory

PYTHON_PATH = r"C:\Users\soleh\AppData\Local\Android\Sdk\ndk\28.2.13676358\toolchains\llvm\prebuilt\windows-x86_64\python3\python.exe"

def main():
    factory = CPParserFactory()

    print("\n" + "=" * 60)
    print("  CP RESPONSE PARSER  —  Interactive CLI")
    print("=" * 60)
    print(f"  Supported CPs: {', '.join(factory.supported_cps())}")
    print("  Type 'quit' to exit\n")

    while True:
        cp_name = input("CP name (e.g. CITI, MLIL, TOTSA) > ").strip()
        if cp_name.lower() in ("quit", "exit", "q"):
            break
        if not factory.is_supported(cp_name):
            print(f"  [!] '{cp_name}' not supported. Check spelling or add to factory.\n")
            continue

        print("Paste Bloomberg Chat text below. Press ENTER twice when done:")
        lines = []
        while True:
            try:
                line = input()
            except EOFError:
                break
            if line == "" and lines and lines[-1] == "":
                break
            lines.append(line)

        raw_text = "\n".join(lines).strip()
        if not raw_text:
            print("  [!] No text entered.\n")
            continue

        result = factory.parse(cp_name, raw_text)

        print("\n" + "-" * 60)
        print(result.summary())
        print("-" * 60)
        print(f"\nJSON output:\n{json.dumps(result.to_dict(), indent=2)}\n")


if __name__ == "__main__":
    main()
