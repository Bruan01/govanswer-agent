"""Small knowledge graph and rule engine over the Foshan (Sanshui) government guides.

The graph is built from the twelve official guide JSON snapshots under
``data/kg/source``; every entity and relation keeps a pointer back to the
source field used to derive it.
"""

from .query import KnowledgeGraph
from .build import build_kg
from .contract import evaluate_case

__all__ = ["KnowledgeGraph", "build_kg", "evaluate_case"]
