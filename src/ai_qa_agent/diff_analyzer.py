def summarize_diff(diff: str, max_chars: int = 30000) -> str:
    if max_chars < 1:
        raise ValueError("max_chars must be positive")
    bounded = diff[:max_chars]
    omitted = len(diff) - len(bounded)
    if omitted:
        bounded += f"\n[TRUNCATED: {omitted} additional characters omitted]"
    return bounded


def changed_paths(diff: str) -> list[str]:
    paths = []
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            path = line.removeprefix("+++ b/")
            if path != "/dev/null" and path not in paths:
                paths.append(path)
    return paths
