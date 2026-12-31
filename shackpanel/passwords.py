"""Passwords are kept only in scrambled form."""
import base64
import hashlib
import hmac
import secrets


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
    return base64.b64encode(salt + key).decode()


def password_ok(password, stored):
    return hmac.compare_digest(hash_password(password, base64.b64decode(stored)[:16]), stored)
