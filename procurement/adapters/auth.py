import time

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.fernet import Fernet, InvalidToken


class Passwords:
    def __init__(self, key: str):
        self.hasher = PasswordHasher()
        self.cipher = Fernet(key)
        self.dummy = self.hasher.hash(pyotp.random_base32())

    def issue(self, password: str) -> tuple[str, str, str]:
        seed = pyotp.random_base32()
        return self.hasher.hash(password), self.cipher.encrypt(seed.encode()).decode(), seed

    def authenticate(self, password: str, otp: str, entry: dict | None) -> int | None:
        at = int(time.time())
        try:
            self.hasher.verify(entry["password_hash"] if entry else self.dummy, password)
            if not entry or not entry["second_factor"]:
                return None
            totp = pyotp.TOTP(self.cipher.decrypt(entry["second_factor"]).decode())
            counter = at // totp.interval
            if counter <= entry["last_counter"] or not pyotp.utils.strings_equal(
                totp.generate_otp(counter), otp
            ):
                return None
            return counter
        except InvalidHashError, VerificationError, InvalidToken:
            return None
