def merge_documents(base: dict | None, patch: dict | None) -> dict:
    current = dict(base or {})
    for key, value in (patch or {}).items():
        existing = current.get(key)
        if isinstance(value, dict) and isinstance(existing, dict):
            current[key] = merge_documents(existing, value)
        else:
            current[key] = value
    return current
