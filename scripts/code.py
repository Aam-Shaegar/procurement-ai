import argparse
import json
from pathlib import Path

import pyotp

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("login")
    parser.add_argument("--file", type=Path, default=Path(".local/demo.json"))
    args = parser.parse_args()
    user = json.loads(args.file.read_text())[args.login]
    print(user["org"], user["login"], user["password"], pyotp.TOTP(user["seed"]).now())
