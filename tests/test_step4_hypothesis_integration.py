from gui.components.workflow_steps.step4_generation import Step4Generation


class Validator:
    def __init__(self):
        self.seen = []

    def validate_template(self, expression, *, region, delay):
        self.seen.append((expression, region, delay))
        return expression != "invalid(", "invalid" if expression == "invalid(" else "", None


class Generator:
    def __init__(self, validator):
        self.template_validator = validator


def test_hypothesis_candidates_use_existing_validator_and_preserve_context():
    validator = Validator()
    templates = Step4Generation._validated_hypothesis_templates(
        Generator(validator),
        ["rank(close)", "invalid(", "ts_rank(volume, 20)"],
        "USA",
        "Short-term volume changes may precede price continuation.",
    )

    assert [item["template"] for item in templates] == [
        "rank(close)",
        "ts_rank(volume, 20)",
    ]
    assert all(item["region"] == "USA" for item in templates)
    assert all(item["hypothesis"].startswith("Short-term volume") for item in templates)
    assert validator.seen == [
        ("rank(close)", "USA", 1),
        ("invalid(", "USA", 1),
        ("ts_rank(volume, 20)", "USA", 1),
    ]
