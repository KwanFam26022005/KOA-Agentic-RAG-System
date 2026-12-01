"""Small closed schemas used for the candidate's model exchange."""
from .common import Failure

STR = {"type": "string"}
INT = {"type": "integer"}
BOOL = {"type": "boolean"}


def obj(**properties):
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def array(items, upper, lower=0):
    return {"type": "array", "items": items, "minItems": lower, "maxItems": upper}


def one_of(*values):
    return {"type": "string", "enum": list(values)}


def check(value, schema):
    kind = schema["type"]
    expected = {"object": dict, "array": list, "boolean": bool, "string": str, "integer": int}[kind]
    if type(value) is not expected or ("enum" in schema and value not in schema["enum"]):
        raise Failure("STRUCTURED_OUTPUT_TYPE_OR_VALUE_MISMATCH")
    if kind == "object":
        if set(value) != schema["properties"].keys():
            raise Failure("STRUCTURED_OUTPUT_FIELDS_MISMATCH")
        for k, child in schema["properties"].items():
            check(value[k], child)
    elif kind == "array":
        if not schema["minItems"] <= len(value) <= schema["maxItems"]:
            raise Failure("STRUCTURED_OUTPUT_CARDINALITY_MISMATCH")
        for item in value:
            check(item, schema["items"])
    elif kind == "string" and not value.strip() and "enum" not in schema:
        raise Failure("STRUCTURED_OUTPUT_STRING_REQUIRED")


def ask(cell, stage, profile, instructions, contents, schema, **kwargs):
    result = cell.chat(stage, profile, instructions, contents, provider_schema(schema), **kwargs)
    check(result, schema)
    return result


def provider_schema(schema):
    """Keep exact shape and enums. Python enforces array cardinalities.

    Nested bounds crossed the Gemini structured-output state limit in a live
    fixture. Retaining them in the local validator preserves the application
    limits while keeping the native structured response.
    """
    if isinstance(schema, dict):
        return {k: provider_schema(v) for k, v in schema.items() if k not in {"minItems", "maxItems"}}
    if isinstance(schema, list):
        return [provider_schema(v) for v in schema]
    return schema


def choice(instructions, **criteria):
    return {"type": "choice", "instructions": instructions, "criteria": criteria}
