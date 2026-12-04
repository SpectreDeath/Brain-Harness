"""Synthetic insecure code fixture for passive AST taint verification (never executed)."""

import pickle
import subprocess


def unsafe_handler(user_expr: str, raw_blob: bytes, cursor: object, table_name: str) -> object:
    val = eval(user_expr)
    subprocess.run(f"echo {user_expr}", shell=True, check=False)
    cursor.execute(f"SELECT * FROM {table_name}")
    return pickle.loads(raw_blob), val
