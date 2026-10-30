from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from sqlalchemy import select

from workbench.issues.models import IssueDependency
from workbench.issues.service import assert_acyclic

from .conftest import create_single


def test_opposing_graph_edits_cannot_commit_a_cycle(client, database):
    first = create_single(client)
    second = create_single(client)
    barrier = Barrier(2)

    def edit(issue, other):
        body = {key: issue[key] for key in ("title", "parent_id", "dependency_ids", "config")}
        body.update(expected_revision=1, dependency_ids=[other["id"]])
        barrier.wait()
        return client.patch(f"/api/issues/{issue['id']}", json=body).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(edit, first, second)
        b = pool.submit(edit, second, first)
        codes = [a.result(), b.result()]
    assert sorted(codes) == [200, 422]
    with database.transaction() as session:
        graph = {}
        for edge in session.scalars(select(IssueDependency)):
            graph.setdefault(edge.target_id, []).append(edge.source_id)
        assert_acyclic(graph)
