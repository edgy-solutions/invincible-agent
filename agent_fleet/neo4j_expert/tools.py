import os
from neo4j import GraphDatabase, unit_of_work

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
