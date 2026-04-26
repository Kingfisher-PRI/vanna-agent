import json
from pathlib import Path

from vanna.core.tool import ToolContext
from vanna.core.user.models import User

from agent.core import create_agent

DATA_DIR = Path(__file__).parent / "data"


def _make_context(agent) -> ToolContext:
    """Create a ToolContext for training."""
    return ToolContext(
        user=User(id="trainer", username="trainer"),
        conversation_id="training",
        request_id="train",
        agent_memory=agent.agent_memory,
    )


async def train_ddl(agent) -> int:
    """Load DDL statements from training/data/ddl/ and save as text memories."""
    ddl_dir = DATA_DIR / "ddl"
    if not ddl_dir.exists():
        print("No DDL training directory found.")
        return 0

    ctx = _make_context(agent)
    count = 0
    for file in sorted(ddl_dir.glob("*.sql")):
        content = file.read_text(encoding="utf-8")
        for statement in content.split(";"):
            statement = statement.strip()
            if statement:
                await agent.agent_memory.save_text_memory(
                    content=f"DDL:\n{statement}",
                    context=ctx,
                )
                count += 1

    print(f"Loaded {count} DDL statements.")
    return count


async def train_qa_pairs(agent) -> int:
    """Load question-SQL pairs from training/data/qa_pairs.json."""
    qa_file = DATA_DIR / "qa_pairs.json"
    if not qa_file.exists():
        print("No QA pairs file found.")
        return 0

    ctx = _make_context(agent)
    pairs = json.loads(qa_file.read_text(encoding="utf-8"))
    count = 0
    for pair in pairs:
        await agent.agent_memory.save_tool_usage(
            question=pair["question"],
            tool_name="run_sql",
            args={"sql": pair["sql"]},
            context=ctx,
            success=True,
        )
        count += 1

    print(f"Loaded {count} question-SQL pairs.")
    return count


async def train_docs(agent) -> int:
    """Load documentation from training/data/docs/ and save as text memories."""
    docs_dir = DATA_DIR / "docs"
    if not docs_dir.exists():
        print("No docs training directory found.")
        return 0

    ctx = _make_context(agent)
    count = 0
    for file in sorted(docs_dir.glob("*.md")):
        content = file.read_text(encoding="utf-8")
        await agent.agent_memory.save_text_memory(
            content=content,
            context=ctx,
        )
        count += 1

    print(f"Loaded {count} documentation files.")
    return count


async def run_training() -> None:
    """Load all training data into agent memory."""
    print("Initializing agent...")
    agent = create_agent()

    print("Loading training data...")
    total = 0
    total += await train_ddl(agent)
    total += await train_qa_pairs(agent)
    total += await train_docs(agent)

    print(f"\nTraining complete. {total} items loaded into agent memory.")
    print("Note: DemoAgentMemory is in-memory only. Data will be lost on restart.")
    print("For production use, consider ChromaDB-backed AgentMemory.")
