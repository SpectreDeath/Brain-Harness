"""Generic intermediate module importing module_alpha."""

from module_alpha import HelperNode, compute_value


def transform_item(item: int) -> int:
    return compute_value(item) + 1


def process_batch(items: list[int]) -> list[str]:
    node = HelperNode("batch")
    return [node.run(transform_item(x)) for x in items]
