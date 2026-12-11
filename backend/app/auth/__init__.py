"""Sign in with Apple, backend access tokens and rotating refresh tokens (TRD ADR-007).

Pure token code lives in ``tokens``/``apple``; database state changes in ``service``;
HTTP wiring in ``app.api.auth``.
"""
