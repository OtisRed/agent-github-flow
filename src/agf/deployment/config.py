"""Select the deployment helpers' explicit controller validation profile."""
import json


POSTGRES_FLAG = "--postgres-release"


def read_config(path, *, postgres_release=False):
    from agf.controller.service import validate_config

    with open(path, encoding="utf-8") as source:
        options = {"postgres_test": True} if postgres_release else {}
        return validate_config(json.load(source), **options)


def read_helper_config(arguments):
    if len(arguments) == 1:
        return read_config(arguments[0])
    if len(arguments) == 2 and arguments[1] == POSTGRES_FLAG:
        return read_config(arguments[0], postgres_release=True)
    raise ValueError("Invalid deployment helper arguments")
