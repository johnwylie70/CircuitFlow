"""report — the AI document node over the model registry."""

from __future__ import annotations

import types

import pytest

from circuitflow import report as report_module


class FakeModel:
    name = "fake"

    def __init__(self, text="# Report\n\nFindings."):
        self._text = text
        self.calls = []

    def complete(self, messages, tools=None, **kwargs):
        self.calls.append(messages)
        return types.SimpleNamespace(text=self._text)


def test_report_markdown_shape_and_prompt():
    model = FakeModel()
    out = report_module.report([{"k": "a", "v": 1}], model=model)
    assert out["value"].startswith("# Report")
    assert out["name"] == "report.md"
    assert out["outputExt"] == "md"
    assert out["outputMimeType"] == "text/markdown"
    system, user = model.calls[0]
    assert "Markdown only" in system["content"]
    assert '"k": "a"' in user["content"]


def test_report_templates_and_html():
    model = FakeModel("<html>hi</html>")
    out = report_module.report({"x": 1}, model=model,
                               template="executive-summary", format="html")
    assert out["name"] == "report.html" and out["outputExt"] == "html"
    system = model.calls[0][0]["content"]
    assert "executive summary" in system.lower()
    assert "HTML document" in system


def test_report_custom_template_string():
    model = FakeModel()
    report_module.report([1], model=model, template="Write like a pirate.")
    assert "pirate" in model.calls[0][0]["content"]


def test_report_bad_format():
    with pytest.raises(ValueError, match="format must be"):
        report_module.report([], model=FakeModel(), format="pdf")


def test_report_data_truncation_is_labelled():
    model = FakeModel()
    report_module.report([{"blob": "x" * 5000}] * 30, model=model)
    user = model.calls[0][1]["content"]
    assert len(user) < 101_000 and "truncated" in user


def test_report_saved_by_save_files(tmp_path):
    from circuitflow import save
    doc = report_module.report([{"a": 1}], model=FakeModel("# Monthly\n\nUp."))
    out = save.files(str(tmp_path / "reports"), doc)
    assert out["written"] == 1
    assert (tmp_path / "reports" / "report.md").read_text() == "# Monthly\n\nUp."
