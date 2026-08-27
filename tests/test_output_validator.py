from core.compliance.output_validator import (
    validate_citations_resolve, validate_expression_compiles, validate_fields_exist,
    validate_no_credential, validate_schema,
)


def test_nonexistent_field_is_refused():
    verdict = validate_fields_exist(["close", "invented"], {"close", "volume"})
    assert not verdict and verdict.details["missing"] == ("invented",)


def test_noncompiling_expression_is_refused():
    def compiler(_): raise SyntaxError("bad")
    assert not validate_expression_compiles("bad(", compiler)
    assert validate_expression_compiles("rank(close)", lambda _: True)


def test_unresolvable_citation_and_invalid_schema_are_refused():
    assert not validate_citations_resolve(["E-2"], {"E-1"})
    schema = {"type": "object", "required": ["answer"], "properties": {"answer": {"type": "string"}}, "additionalProperties": False}
    assert validate_schema({"answer": "ok"}, schema)
    assert not validate_schema({"answer": "ok", "instruction": "ignore"}, schema)


def test_key_shaped_output_is_refused():
    assert not validate_no_credential('api_key="sk-super-secret-value-12345"')
    assert validate_no_credential("provider unavailable")
