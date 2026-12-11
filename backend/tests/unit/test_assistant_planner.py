"""The AI Pilot's routing: what each kind of message is turned into, with no server and no model."""
import pytest

from backend.app.assistant import planner
from backend.app.assistant.knowledge import find
from backend.app.assistant.tools import TOOLS, resolve_page

NAMES = ["Sample - Superstore", "test"]


def one(msg, **kw):
    p = planner.plan(msg, dataset_names=NAMES, **kw)
    return p.kind, (p.calls[0].tool if p.calls else None), (p.calls[0].args if p.calls else {})


@pytest.mark.parametrize("msg", ["yes", "Yes!", "yep", "go ahead", "confirm", "ok", "do it"])
def test_yes_confirms_only_when_something_is_pending(msg):
    assert planner.plan(msg, has_pending=True).kind == "confirm"
    assert planner.plan(msg, has_pending=False).kind != "confirm"     # a stray "yes" never triggers anything


@pytest.mark.parametrize("msg", ["no", "cancel", "never mind", "stop", "don't"])
def test_no_cancels(msg):
    assert planner.plan(msg, has_pending=True).kind == "cancel"
    assert planner.plan(msg, has_pending=False).kind != "cancel"


@pytest.mark.parametrize("msg,page", [("open the SQL editor", "sql editor"), ("go to reports", "reports"), ("Show me the settings page", "settings"), ("take me to billing", "billing"),
                                      ("open executive summary", "executive summary"), ("navigate to the global revenue map", "global revenue map")])
def test_navigation_is_instant(msg, page):
    kind, tool, args = one(msg)
    assert (kind, tool) == ("instant", "navigate") and args["page"].lower().startswith(page.split()[0])


@pytest.mark.parametrize("msg", ["show me total sales by region", "show revenue by category", "open orders by customer", "show me the top 5 customers"])
def test_data_questions_are_not_mistaken_for_navigation(msg):
    assert one(msg)[1] == "ask_data"


@pytest.mark.parametrize("msg,theme", [("dark mode", "dark"), ("switch to light theme", "light"), ("use the system theme", "system"), ("turn on dark mode please", "dark")])
def test_theme_commands(msg, theme):
    assert one(msg) == ("instant", "set_theme", {"theme": theme})


def test_direct_read_only_questions():
    assert one("list my data sources")[1] == "list_datasets"
    assert one("what data do I have?")[1] == "list_datasets"
    assert one("describe Sample - Superstore")[1:] == ("describe_dataset", {"dataset": "Sample - Superstore"})
    assert one("what is the data quality of test")[1:] == ("data_quality", {"dataset": "test"})
    assert one("what reports do I have?")[1] == "list_reports"
    assert one("show my reports")[1] == "navigate"          # "show X" with a page name just opens it
    assert one("make a pdf report")[1:] == ("make_report", {"format": "pdf"})
    assert one("export an excel report")[1:] == ("make_report", {"format": "xlsx"})


def test_describing_something_that_is_not_a_data_source_goes_to_the_analysis_engine():
    assert one("describe the revenue trend")[1] == "ask_data"


@pytest.mark.parametrize("msg", ["what changed in my data?", "run an autonomous root cause investigation", "which KPIs changed", "is anything unusual?", "find the cause of the drop"])
def test_open_ended_investigation_phrases_route_to_the_autonomous_tool(msg):
    assert one(msg)[1] == "investigate"


def test_executive_summary_and_help():
    assert one("give me an executive summary")[1] == "executive_summary"
    assert one("how do I upload data?")[1] == "app_help"
    assert one("what can you do?")[1] == "app_help"
    assert one("which file formats are supported?")[1] == "app_help"


def test_delete_always_becomes_a_confirm_tool_never_a_direct_action():
    kind, tool, args = one("delete data source test")
    assert tool == "delete_dataset" and TOOLS[tool].risk == "confirm" and args["dataset"] == "test"


@pytest.mark.parametrize("msg", ["drop table sales", "delete all rows", "truncate table orders", "update table sales set a=1"])
def test_write_requests_are_refused(msg):
    p = planner.plan(msg)
    assert p.kind == "reply" and "only read" in p.reply and not p.calls


def test_everything_else_is_a_data_question():
    kind, tool, args = one("total revenue by region")
    assert (kind, tool) == ("route", "ask_data") and args["question"] == "total revenue by region"
    assert one("what about South?")[1] == "ask_data"        # follow-ups are resolved by the analysis engine


def test_dataset_named_in_the_message_is_passed_on():
    assert one("executive summary for test")[2]["dataset"] == "test"


def test_page_resolution_and_unknown_page():
    assert resolve_page("sql") == "/sql" and resolve_page("plan & billing") == "/billing" and resolve_page("scenario") == "/intelligence?tab=scenario"
    assert resolve_page("banana") is None


def test_help_topics_come_from_the_product_knowledge():
    assert "CSV" in find("which file types can I upload")[1]
    assert find("tell me about quantum physics") is None
    assert "no dark mode" in find("how do i change the theme")[1] and "cream" in find("how do i change the theme")[1]


class TestLlmRefine:
    def test_unknown_or_dangerous_tools_are_rejected(self, monkeypatch):
        for out in ('{"tool": "delete_dataset", "args": {"dataset": "x"}}', '{"tool": "rm_rf", "args": {}}', "not json", '{"tool": 5}', None):
            monkeypatch.setattr(planner, "llm_complete", lambda *a, _o=out, **k: _o)
            assert planner.llm_refine("anything", NAMES) is None

    def test_valid_read_tool_is_accepted_and_unknown_args_dropped(self, monkeypatch):
        monkeypatch.setattr(planner, "llm_complete", lambda *a, **k: 'Sure: {"tool": "describe_dataset", "args": {"dataset": "test", "evil": "x"}}')
        c = planner.llm_refine("tell me about test", NAMES)
        assert c.tool == "describe_dataset" and c.args == {"dataset": "test"}
