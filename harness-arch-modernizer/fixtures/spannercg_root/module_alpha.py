"""Generic foundation module for synthetic code-graph fixtures."""

DEFAULT_FACTOR = 3


def compute_value(item: int) -> int:
    return item * DEFAULT_FACTOR


def format_record(label: str, value: int) -> str:
    return f"{label}:{value}"


class HelperNode:
    def __init__(self, label: str) -> None:
        self.label = label

    def run(self, item: int) -> str:
        computed = compute_value(item)
        return format_record(self.label, computed)
