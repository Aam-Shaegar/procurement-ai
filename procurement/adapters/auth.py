import secrets
import time

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.fernet import Fernet, InvalidToken

from procurement.domain.types import Failure


class Passwords:
    def __init__(self, key: str):
        self.hasher = PasswordHasher()
        self.cipher = Fernet(key)
        self.dummy = self.hasher.hash(pyotp.random_base32())

    def issue(self, password: str) -> tuple[str, str, str]:
        seed = pyotp.random_base32()
        return self.hasher.hash(password), self.cipher.encrypt(seed.encode()).decode(), seed

    def hash_password(self, password: str) -> str:
        return self.hasher.hash(password)

    def begin(self, binding: str, account: str) -> dict[str, str]:
        seed = pyotp.random_base32()
        proof = self.cipher.encrypt(f"enroll:{binding}:{seed}".encode()).decode()
        uri = pyotp.TOTP(seed).provisioning_uri(name=account, issuer_name="Procurement AI")
        return {"proof": proof, "seed": seed, "uri": uri}

    def finish(self, binding: str, proof: str, otp: str, password: str) -> tuple[str, str, int]:
        try:
            marker, seed = self.cipher.decrypt(proof.encode(), ttl=600).decode().rsplit(":", 1)
        except (InvalidToken, ValueError) as error:
            raise Failure("Начните подключение заново. Время подтверждения истекло") from error
        if not secrets.compare_digest(marker, "enroll:" + binding):
            raise Failure("Приглашение не соответствует коду подключения")
        totp = pyotp.TOTP(seed)
        counter = int(time.time()) // totp.interval
        if not pyotp.utils.strings_equal(totp.generate_otp(counter), otp):
            raise Failure("Код не подошёл. Сверьте часы и введите текущие шесть цифр")
        return self.hasher.hash(password), self.cipher.encrypt(seed.encode()).decode(), counter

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
