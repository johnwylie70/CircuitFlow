# triage-langgraph.py — a real LangGraph module that CircuitFlow and
# Circuitry Studio can project into an editable flow.
#
# The projection shows:
#   5 code nodes (named from the add_node literals), edges from the add_edge
#   calls, a condition node whose branch labels come from route()'s literals
#   ("notify" / "archive"), START/END mapped, module-level llm/store/@tool
#   detected as attached context by usage, TicketState as flow metadata,
#   function bodies as black boxes, and compile() as a config chip.
#
# It runs against the LangGraph/dependency stack and is used by tests to
# verify the projection against the model described above.
from typing import TypedDict, Literal
from langgraph.graph import StateGraph, START, END
from langchain_openai import ChatOpenAI, OpenAIEmbeddings
from langchain_postgres import PGVector
from langchain_core.tools import tool
import httpx, os

class TicketState(TypedDict):
    ticket: dict
    similar: list[dict]
    verdict: str
    escalated: bool

llm = ChatOpenAI(model="gpt-4o-mini", temperature=0)
store = PGVector(
    embeddings=OpenAIEmbeddings(),
    connection=os.environ["PG_DSN"],
    collection_name="past_tickets",
)

@tool
def lookup_customer(email: str) -> dict:
    """Fetch the customer record for a ticket email."""
    return httpx.get(f"https://crm.internal/api/customers/{email}").json()

def fetch_ticket(state: TicketState) -> dict:
    rows = httpx.get("https://helpdesk.internal/api/open_tickets").json()
    return {"ticket": rows[0]}

def find_similar(state: TicketState) -> dict:
    hits = store.similarity_search(state["ticket"]["subject"], k=3)
    return {"similar": [{"text": d.page_content} for d in hits]}

def classify(state: TicketState) -> dict:
    prompt = f"Classify severity: {state['ticket']}\nPast cases: {state['similar']}"
    return {"verdict": llm.invoke(prompt).content}

def route(state: TicketState) -> Literal["notify", "archive"]:
    return "notify" if state["verdict"].startswith("urgent") else "archive"

def notify(state: TicketState) -> dict:
    cust = lookup_customer.invoke({"email": state["ticket"]["email"]})
    httpx.post("https://hooks.slack.com/services/XXX",
               json={"text": f"ESCALATION {state['ticket']['id']} ({cust['name']})"})
    return {"escalated": True}

def archive(state: TicketState) -> dict:
    return {"escalated": False}

g = StateGraph(TicketState)
g.add_node("fetch_ticket", fetch_ticket)
g.add_node("find_similar", find_similar)
g.add_node("classify", classify)
g.add_node("notify", notify)
g.add_node("archive", archive)
g.add_edge(START, "fetch_ticket")
g.add_edge("fetch_ticket", "find_similar")
g.add_edge("find_similar", "classify")
g.add_conditional_edges("classify", route, ["notify", "archive"])
g.add_edge("notify", END)
g.add_edge("archive", END)
app = g.compile()
