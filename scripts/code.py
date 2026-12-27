import argparse
import json
from pathlib import Path
from time import sleep, time

import pyotp


def active_code(seed: str) -> str:
    totp = pyotp.TOTP(seed)
    while True:
        now = time()
        remaining = totp.interval - now % totp.interval
        if remaining >= 4:
            return totp.at(int(now))
        sleep(remaining + 0.02)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("login")
    parser.add_argument("--file", type=Path, default=Path(".local/demo.json"))
    args = parser.parse_args()
    user = json.loads(args.file.read_text())[args.login]
    print(user["org"], user["login"], user["password"], active_code(user["seed"]))
