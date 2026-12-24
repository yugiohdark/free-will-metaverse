class Denied(Exception):
    """Safe operator-facing refusal; never include untrusted content."""
