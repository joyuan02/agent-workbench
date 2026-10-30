from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select

from workbench.catalog.models import Agent, AgentVersion
from workbench.config import PROJECT_ROOT
from workbench.main import create_app


def test_upgrade_from_v010_preserves_custom_roles_and_old_json_defaults(database, settings):
    config = Config(str(PROJECT_ROOT / "backend" / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "backend" / "migrations"))
    with database.engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "fb418d705100")
    with database.transaction() as db:
        agent = Agent(name="旧版本自建角色", description="应被保留")
        db.add(agent)
        db.flush()
        identity = agent.id
        db.add(
            AgentVersion(
                agent_id=agent.id,
                version=1,
                config={
                    "instructions": "旧版指令",
                    "sop": [],
                    "skill_version_ids": [],
                    "model": {
                        "provider": "demo",
                        "model": "",
                        "temperature": 0.3,
                        "max_output_tokens": 2000,
                    },
                },
            )
        )
    with TestClient(create_app(settings, database)) as client:
        agents = client.get("/api/agents").json()
        assert len(agents) == 1 and agents[0]["id"] == identity
        assert agents[0]["config"]["instructions"] == "旧版指令"
        assert "capability_ids" not in agents[0]["config"]  # old immutable JSON was not rewritten
        assert client.get("/api/capabilities").status_code == 200
    with database.transaction() as db:
        assert db.scalar(select(AgentVersion)).version == 1
        assert db.connection().exec_driver_sql("PRAGMA foreign_key_check").first() is None
