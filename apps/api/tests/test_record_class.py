"""Record class: inheritance and the live-matter selection guard."""

from types import SimpleNamespace

import pytest

from app.core.errors import ValidationFailed
from app.services.record_class import guard_usable_on_matter, inherit_record_class


def test_a_child_inherits_its_parent_class_and_defaults_to_live():
    child = SimpleNamespace(record_class="live")
    assert inherit_record_class(child, SimpleNamespace(record_class="test")) == "test"
    assert child.record_class == "test"
    assert inherit_record_class(SimpleNamespace(), None) == "live"


def test_a_non_live_item_cannot_be_used_on_a_live_matter():
    matter = SimpleNamespace(record_class="live")
    item = SimpleNamespace(record_class="test")
    with pytest.raises(ValidationFailed) as raised:
        guard_usable_on_matter(matter, item, field="template_id", name="The template")
    assert "template_id" in raised.value.field_errors
    assert "Test" in raised.value.field_errors["template_id"]


def test_a_test_matter_may_use_anything_and_a_live_item_is_always_allowed():
    guard_usable_on_matter(
        SimpleNamespace(record_class="test"),
        SimpleNamespace(record_class="live"),
        field="template_id",
        name="The template",
    )
    guard_usable_on_matter(
        SimpleNamespace(record_class="live"),
        SimpleNamespace(record_class="live"),
        field="template_id",
        name="The template",
    )
