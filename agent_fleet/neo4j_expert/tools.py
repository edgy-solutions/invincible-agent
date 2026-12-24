import os
import json
from neo4j import GraphDatabase, unit_of_work
from smolagents import tool

try:  # pragma: no cover - import path differs by runtime
    from utils.failure_text import failure, failure_reason
except ImportError:  # pragma: no cover
    from agent_fleet.utils.failure_text import failure, failure_reason

def get_neo4j_driver():
    """Returns a Neo4j driver configured from the environment."""
    uri = os.getenv("NEO4J_URI", "bolt://localhost:7687")
    user = os.getenv("NEO4J_USERNAME", "neo4j")
    password = os.getenv("NEO4J_PASSWORD", "").strip()
    if not password:
        raise RuntimeError("NEO4J_PASSWORD must be set: the graph store's password has no default")
    return GraphDatabase.driver(uri, auth=(user, password))


def read_rows(driver, cypher: str, params: dict, timeout_s: float) -> list:
    """The rows of one read, given up on by the database after `timeout_s`."""
    @unit_of_work(timeout=timeout_s)
    def rows(tx):
        return [dict(r) for r in tx.run(cypher, **params)]

    with driver.session() as session:
        return session.execute_read(rows)


@tool
def execute_cypher(query: str) -> str:
    """
    Executes a Cypher read query against the Neo4j military graph database.
    
    CRITICAL DATABASE SCHEMA & RULES:
    You are querying a graph of military technical manuals (S1000D, IADS, DITA, MIL-STD-40051).
    The graph was imported via Neosemantics with handleVocabUris: 'IGNORE'.

    DO NOT USE URI PREFIXES:
    Do NOT prefix labels or properties with `mil:` or any other namespace.
    Correct: MATCH (p:Procedure)
    Incorrect: MATCH (p:`mil:Procedure`)

    CASE SENSITIVITY:
    Neo4j CONTAINS is CASE-SENSITIVE. Always use toLower() for text matching:
    CORRECT:   WHERE toLower(p.name) CONTAINS 'fuel pump'
    INCORRECT: WHERE p.name CONTAINS 'fuel pump'

    STARTING STRATEGY:
    Start broad. First discover what exists with a simple query like:
    MATCH (p:Procedure) RETURN p.name LIMIT 20
    Then refine based on actual data.

    Args:
        query: The raw Cypher string to execute. Limit queries via `LIMIT 50` to prevent payload overflow.
    
    Returns:
        JSON stringified results from the Neo4j session.
    """
    try:
        driver = get_neo4j_driver()
        with driver.session() as session:
            result = session.execute_read(lambda tx: list(tx.run(query)))
            # Convert Neo4j Records to vanilla dicts for JSON serialization
            records = [dict(record) for record in result]
            return json.dumps(records, default=str)
    except Exception as e:
        print(f"[Engine E] execute_cypher failed: {failure(e, 'NEO4J_URI')}")
        return f"Neo4j Query Error: {failure_reason(e)}"
