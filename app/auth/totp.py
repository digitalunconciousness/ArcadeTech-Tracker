# Copyright Greybard Diagnostic and Design. AGPL-3.0 with an attribution term: see NOTICE.
"""TOTP (RFC 6238, 30 s steps, 6 digits) with replay protection: a code is accepted for
the previous, current or next step, and only for a step later than the last one used."""

import hmac
import time

import pyotp
import segno

STEP = 30
WINDOW = 1


def new_secret():
    return pyotp.random_base32()


def provisioning_uri(secret, username, issuer):
    return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name=issuer)


def qr_svg(uri):
    # Border 4: the quiet zone the QR spec requires; scanners (Google Authenticator in
    # particular) often fail with less.
    return segno.make(uri, error="m").svg_inline(scale=6, dark="#000", light="#fff", border=4)


def grouped(secret):
    """The key in blocks of four, for typing into an authenticator by hand."""
    return " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))


def matching_step(secret, code, last_step=None, now=None):
    """The step `code` belongs to, or None if it's wrong, stale or already used."""
    code = (code or "").strip().replace(" ", "")
    if len(code) != 6 or not code.isdigit():
        return None
    totp = pyotp.TOTP(secret)
    current = int((time.time() if now is None else now) // STEP)
    for step in range(current - WINDOW, current + WINDOW + 1):
        if last_step is not None and step <= last_step:
            continue
        if hmac.compare_digest(totp.at(step * STEP), code):
            return step
    return None
